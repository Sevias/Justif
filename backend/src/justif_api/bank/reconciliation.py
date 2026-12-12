"""Reconciliation by month: bank account <- card statement <- receipts.

Each bank movement is shown with what justifies it: a receipt, or for the monthly card
debit, the card statement whose lines are in turn justified by receipts. Card lines are
filed under the month of the bank debit that pays them (else their statement's closing
date); receipts that justify nothing under their own date.
"""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from justif_api.auth import Authenticated, DbSession
from justif_api.bank.matching import reference_hit
from justif_api.models import Account, BankTransaction, Document, DocumentStatus, Statement
from justif_api.pipeline.rules import ARCHIVE_TYPES

router = APIRouter(prefix="/bank/reconciliation", tags=["bank"])

State = Literal["justified", "card", "suggested", "missing", "ignored", "internal", "income"]


class DocRef(BaseModel):
    id: str
    supplier_name: str | None
    date: str | None
    # invoice / ticket number: tells apart same-day, same-amount documents
    doc_number: str | None = None
    total: str | None
    paid_by: str | None
    # A card receipt dated after its card's last imported statement: not "without payment" yet.
    awaiting_statement: bool = False
    statement_until: str | None = None  # ISO day the card's imported statements reach
    reference_match: bool = False  # its number is written in the movement text
    processing: bool = False  # still being read
    # Other totals read on the document (one per page): a person must say which was paid
    alternatives: list[str] = []


class Line(BaseModel):
    id: str
    date: date
    amount: Decimal
    description: str
    state: State
    docs: list[DocRef]  # the confirmed receipts, else every possibility, best first
    kind: str = "payment"
    rejected: int = 0  # documents a person said do not justify it
    label: str | None = None  # why it is accepted without a receipt


class CardBlock(BaseModel):
    statement_id: str
    card: str
    closing: date | None
    total: Decimal | None
    settled: bool  # its monthly debit was found on the bank account
    lines: list[Line]


class BankLine(Line):
    account: str
    card: CardBlock | None = None


class MonthSummary(BaseModel):
    month: str
    bank: dict[str, int]  # state -> count of bank movements
    card: dict[str, int]  # state -> count of card lines paid that month
    missing_amount: Decimal  # spent, with nothing to justify it
    card_unsettled: int  # card statements whose bank debit is not found
    orphan_docs: int  # receipts that justify no movement


class MonthDetail(BaseModel):
    month: str
    bank: list[BankLine]
    card_unsettled: list[CardBlock]
    orphan_docs: list[DocRef]


def _state(tx: BankTransaction) -> State:
    if tx.kind == "card_settlement":
        return "card"
    if tx.status == "internal":
        return "internal"
    if tx.status == "ignored":
        return "ignored"
    if any(ln.status == "confirmed" for ln in tx.links):
        return "justified"
    if tx.amount > 0:
        return "income"
    if tx.links:
        return "suggested"
    return "missing"


def _doc_ref(doc: Document) -> DocRef:
    f = {x.name: x.value for x in doc.fields}
    return DocRef(
        id=str(doc.id),
        supplier_name=f.get("supplier_name") or doc.original_filename,
        date=f.get("date"),
        doc_number=f.get("doc_number"),
        total=f.get("total"),
        paid_by=f.get("paid_by"),
        processing=doc.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING),
        alternatives=[x for x in (f.get("total_alternatives") or "").split(", ") if x],
    )


def _build(db: Session, org: uuid.UUID) -> dict[str, MonthDetail]:
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.organization_id == org))}
    statements = {
        s.id: s
        for s in db.scalars(
            select(Statement).where(
                Statement.organization_id == org, Statement.format == "card_pdf"
            )
        )
    }
    docs = {
        d.id: d
        for d in db.scalars(
            select(Document)
            .options(selectinload(Document.fields))
            .where(Document.organization_id == org)
        )
    }
    txs = db.scalars(
        select(BankTransaction)
        .options(selectinload(BankTransaction.links), selectinload(BankTransaction.rejections))
        .where(BankTransaction.organization_id == org)
        .order_by(BankTransaction.booking_date, BankTransaction.amount)
    ).all()

    justified_docs: set[uuid.UUID] = set()

    def line(tx: BankTransaction) -> Line:
        links = sorted(tx.links, key=lambda ln: (ln.status != "confirmed", -ln.score))
        confirmed = [ln for ln in links if ln.status == "confirmed"]
        refs = []
        for ln in confirmed or links:
            if doc := docs.get(ln.document_id):
                ref = _doc_ref(doc)
                ref.reference_match = reference_hit(tx, doc)
                refs.append(ref)
        justified_docs.update(ln.document_id for ln in tx.links if ln.status == "confirmed")
        return Line(
            id=str(tx.id),
            date=tx.booking_date,
            amount=tx.amount,
            description=tx.description,
            state=_state(tx),
            docs=refs,
            kind=tx.kind,
            rejected=len(tx.rejections),
            label=tx.label,
        )

    blocks: dict[uuid.UUID, CardBlock] = {}
    for tx in txs:
        acc = accounts.get(tx.account_id)
        if acc is None or acc.kind != "credit_card" or tx.statement_id not in statements:
            continue
        st = statements[tx.statement_id]
        block = blocks.get(st.id)
        if block is None:
            block = blocks[st.id] = CardBlock(
                statement_id=str(st.id),
                card=acc.name,
                closing=st.period_end,
                total=st.total,
                settled=False,
                lines=[],
            )
        block.lines.append(line(tx))

    months: dict[str, MonthDetail] = defaultdict(
        lambda: MonthDetail(month="", bank=[], card_unsettled=[], orphan_docs=[])
    )

    def month(d: date) -> MonthDetail:
        m = months[d.strftime("%Y-%m")]
        m.month = d.strftime("%Y-%m")
        return m

    for tx in txs:
        acc = accounts.get(tx.account_id)
        if acc is None or acc.kind != "bank":
            continue
        out = BankLine(**line(tx).model_dump(), account=acc.name)
        if tx.settles_statement_id and (block := blocks.get(tx.settles_statement_id)):
            block.settled = True
            out.card = block
        month(tx.booking_date).bank.append(out)
    for block in blocks.values():
        if not block.settled and block.closing:
            month(block.closing).card_unsettled.append(block)
    # The last day each card's imported statements reach: a receipt after it is not
    # "without payment" yet, its statement simply is not imported.
    covered: dict[str, date] = {}
    for st in statements.values():
        acc = accounts.get(st.account_id) if st.account_id else None
        if acc and acc.last4 and st.period_end and st.period_end > covered.get(acc.last4, date.min):
            covered[acc.last4] = st.period_end
    for doc in docs.values():
        unreadable = doc.status in (DocumentStatus.FAILED, DocumentStatus.DUPLICATE)
        if unreadable or doc.id in justified_docs:
            continue
        if any(x.name == "doc_type" and x.value in ARCHIVE_TYPES for x in doc.fields):
            continue  # a record, not a receipt waiting for its payment
        ref = _doc_ref(doc)
        try:
            day = date.fromisoformat(ref.date or "")
        except ValueError:
            day = doc.created_at.date()
        card = next((x.value for x in doc.fields if x.name == "card"), None)
        if card and day > covered.get(card, date.min):
            ref.awaiting_statement = True
            ref.statement_until = covered[card].isoformat() if card in covered else None
        month(day).orphan_docs.append(ref)
    return months


def _summary(m: MonthDetail) -> MonthSummary:
    bank: dict[str, int] = defaultdict(int)
    card: dict[str, int] = defaultdict(int)
    missing = Decimal(0)
    card_lines = [ln for b in m.bank if b.card for ln in b.card.lines]
    card_lines += [ln for blk in m.card_unsettled for ln in blk.lines]
    for b in m.bank:
        bank[b.state] += 1
    for ln in card_lines:
        card[ln.state] += 1
    for ln in [*m.bank, *card_lines]:
        if ln.state in ("missing", "suggested"):
            missing -= ln.amount
    return MonthSummary(
        month=m.month,
        bank=dict(bank),
        card=dict(card),
        missing_amount=missing,
        card_unsettled=len(m.card_unsettled),
        orphan_docs=len(m.orphan_docs),
    )


@router.get("")
def reconciliation_months(current: Authenticated, db: DbSession) -> list[MonthSummary]:
    months = _build(db, current.organization.id)
    return [_summary(months[k]) for k in sorted(months, reverse=True)]


@router.get("/{month}")
def reconciliation_month(month: str, current: Authenticated, db: DbSession) -> MonthDetail:
    months = _build(db, current.organization.id)
    return months.get(month) or MonthDetail(month=month, bank=[], card_unsettled=[], orphan_docs=[])
