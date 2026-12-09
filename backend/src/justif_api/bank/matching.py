"""Pair bank and card movements with documents.

Score of a movement / document pair (0..1):
- the amount must be equal to the cent (the document total, what was paid);
- date: the movement is booked on the receipt date or a few days later (card),
  up to two months later for an invoice paid by transfer;
- the card's last four digits, when both sides show them;
- the supplier name found in the movement text.
A pair is confirmed automatically when it is clearly the best for both sides,
otherwise suggested for a person to confirm.

Two special movements:
- the monthly debit of a credit card on the bank account settles its statement;
- a transfer from the company to the person reimburses expense reports
  (documents paid personally) whose professional parts add up to its amount.
"""

import re
import unicodedata
import uuid
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from justif_api.models import (
    Account,
    BankTransaction,
    Document,
    DocumentStatus,
    Statement,
    TransactionLink,
)
from justif_api.split import amounts

AUTO = 0.8  # confirm without asking from this score
SUGGEST = 0.45


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s)


_STOP = {"sa", "sarl", "sas", "srl", "sprl", "gmbh", "ltd", "the", "de", "la", "le", "les", "du"}


def _name_hit(name: str | None, text: str) -> bool:
    if not name:
        return False
    words = [w for w in _fold(name).split() if len(w) >= 3 and w not in _STOP]
    hay = f" {_fold(text)} "
    return any(f" {w} " in hay or (len(w) >= 5 and w in hay) for w in words)


def _field(doc: Document, name: str) -> str | None:
    return next((f.value for f in doc.fields if f.name == name), None)


def score(tx: BankTransaction, doc: Document) -> float:
    total = _field(doc, "total")
    if total is None or Decimal(total) != -tx.amount:
        return 0.0
    s = 0.45
    d = _field(doc, "date")
    if d:
        lag = (tx.booking_date - date.fromisoformat(d)).days
        invoice = _field(doc, "doc_type") == "invoice"
        if 0 <= lag <= 3:
            s += 0.3
        elif -2 <= lag <= (60 if invoice else 10):
            s += 0.3 * (1 - min(abs(lag), 60) / 60) if invoice else 0.15
        else:
            return 0.0  # same amount, but too far apart to be the same payment
    card = _field(doc, "card")
    if card and tx.card_last4:
        if card != tx.card_last4:
            return 0.0
        s += 0.15
    if _name_hit(_field(doc, "supplier_name"), f"{tx.description} {tx.counterparty or ''}"):
        s += 0.2
    return min(s, 1.0)


def _candidates(db: Session, org: uuid.UUID) -> list[Document]:
    """Documents paid by the company (or not known yet) and not matched yet."""
    linked = select(TransactionLink.document_id).where(TransactionLink.status == "confirmed")
    docs = db.scalars(
        select(Document)
        .options(selectinload(Document.fields))
        .where(
            Document.organization_id == org,
            Document.status.in_([DocumentStatus.NEEDS_REVIEW, DocumentStatus.VALIDATED]),
            Document.id.not_in(linked),
        )
    ).all()
    return [d for d in docs if _field(d, "paid_by") != "personal"]


def match_organization(db: Session, org: uuid.UUID) -> dict[str, int]:
    """(Re)match every open movement of the organization. Confirmed links are kept."""
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.organization_id == org))}
    open_txs = db.scalars(
        select(BankTransaction)
        .options(selectinload(BankTransaction.links))
        .where(BankTransaction.organization_id == org, BankTransaction.status == "open")
        .order_by(BankTransaction.booking_date)
    ).all()
    stats = {"matched": 0, "suggested": 0, "settlements": 0, "reimbursements": 0}

    for tx in open_txs:  # drop old suggestions: they are recomputed
        tx.links = [ln for ln in tx.links if ln.status == "confirmed"]
    db.flush()

    # 1. Monthly card debits on a bank account settle a card statement.
    statements = db.scalars(
        select(Statement).where(
            Statement.organization_id == org,
            Statement.format == "card_pdf",
            Statement.total.is_not(None),
        )
    ).all()
    for tx in open_txs:
        acc = accounts.get(tx.account_id)
        if acc is None or acc.kind != "bank" or tx.amount >= 0:
            continue
        for st in statements:
            card = accounts.get(st.account_id) if st.account_id else None
            if card is None or card.settles_to not in (None, acc.id) or st.total != -tx.amount:
                continue
            end = st.period_end or tx.booking_date
            if timedelta(0) <= tx.booking_date - end <= timedelta(days=45):
                tx.kind, tx.status, tx.settles_statement_id = "card_settlement", "matched", st.id
                stats["settlements"] += 1
                break

    # 2. Payments: the best document for each movement, and the reverse.
    docs = _candidates(db, org)
    pairs: list[tuple[float, BankTransaction, Document]] = []
    for tx in open_txs:
        if tx.status != "open" or tx.amount >= 0:
            continue
        for doc in docs:
            sc = score(tx, doc)
            if sc >= SUGGEST:
                pairs.append((sc, tx, doc))
    pairs.sort(key=lambda p: -p[0])
    best_for_tx: dict[uuid.UUID, list[float]] = {}
    best_for_doc: dict[uuid.UUID, list[float]] = {}
    for sc, tx, doc in pairs:
        best_for_tx.setdefault(tx.id, []).append(sc)
        best_for_doc.setdefault(doc.id, []).append(sc)
    used_docs: set[uuid.UUID] = set()
    for sc, tx, doc in pairs:
        if tx.status != "open" or doc.id in used_docs:
            continue
        rivals = best_for_tx[tx.id][1:2] + best_for_doc[doc.id][1:2]
        clear = all(sc - r >= 0.15 for r in rivals)
        if sc >= AUTO and clear:
            tx.links.append(
                TransactionLink(document_id=doc.id, status="confirmed", score=sc, method="auto")
            )
            tx.status, tx.kind = "matched", "payment"
            used_docs.add(doc.id)
            stats["matched"] += 1
        elif len([ln for ln in tx.links if ln.status == "suggested"]) < 3:
            tx.links.append(
                TransactionLink(document_id=doc.id, status="suggested", score=sc, method="auto")
            )
            stats["suggested"] += 1

    # 3. Transfers that pay back expense reports (suggested: a person confirms).
    owed = _unreimbursed(db, org)
    for tx in open_txs:
        acc = accounts.get(tx.account_id)
        if tx.status != "open" or tx.amount >= 0 or acc is None or acc.kind != "bank":
            continue
        if any(ln.status == "suggested" for ln in tx.links):
            continue
        found = _subset(owed, -tx.amount, tx.booking_date)
        if found:
            tx.kind = "reimbursement"
            for doc in found:
                tx.links.append(
                    TransactionLink(
                        document_id=doc.id, status="suggested", score=0.7, method="auto"
                    )
                )
            stats["reimbursements"] += 1
    db.commit()
    return stats


def _unreimbursed(db: Session, org: uuid.UUID) -> list[tuple[Document, Decimal]]:
    linked = select(TransactionLink.document_id).where(TransactionLink.status == "confirmed")
    docs = db.scalars(
        select(Document)
        .options(selectinload(Document.fields))
        .where(
            Document.organization_id == org,
            Document.status.in_([DocumentStatus.NEEDS_REVIEW, DocumentStatus.VALIDATED]),
            Document.id.not_in(linked),
        )
    ).all()
    out = []
    for d in docs:
        owed = amounts(d)["owed_to_me"]
        if owed:
            out.append((d, owed))
    return out


def _subset(owed: list[tuple[Document, Decimal]], target: Decimal, before: date) -> list[Document]:
    """Expense reports dated before the transfer whose amounts add up to it exactly:
    all of them, else the smallest exact combination (few documents, so brute force)."""
    pool = [(d, a) for d, a in owed if (_field(d, "date") or "9999") <= before.isoformat()]
    if not pool:
        return []
    if sum(a for _, a in pool) == target:
        return [d for d, _ in pool]
    pool = pool[-16:]  # the most recent ones; 2^16 combinations at most
    for size in range(1, min(len(pool), 8) + 1):
        for combo in combinations(pool, size):
            if sum(a for _, a in combo) == target:
                return [d for d, _ in combo]
    return []
