"""Accounts, statements, movements and their pairing with documents."""

import uuid
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from justif_api.auth import Authenticated, DbSession
from justif_api.bank.matching import fold, match_organization
from justif_api.ingest import MAX_BYTES, IngestedStatement, RejectedFile, ingest_any
from justif_api.models import (
    Account,
    BankTransaction,
    Document,
    RejectedLink,
    Statement,
    TransactionLink,
)

router = APIRouter(prefix="/bank", tags=["bank"])

# ------------------------------------------------------------------ accounts


class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["bank", "credit_card"]
    iban: str | None = None
    last4: str | None = None
    settles_to: uuid.UUID | None = None

    @field_validator("iban")
    @classmethod
    def _iban(cls, v: str | None) -> str | None:
        if not v:
            return None
        v = v.replace(" ", "").upper()
        if not (15 <= len(v) <= 34 and v[:2].isalpha() and v[2:4].isdigit()):
            raise ValueError("IBAN invalide")
        return v

    @field_validator("last4")
    @classmethod
    def _last4(cls, v: str | None) -> str | None:
        # Only the last four digits: a full card number is refused, not stored.
        if not v:
            return None
        if not (len(v) == 4 and v.isdigit()):
            raise ValueError("Indique seulement les 4 derniers chiffres de la carte")
        return v


class AccountOut(AccountIn):
    id: str
    transaction_count: int = 0
    last_movement: date | None = None


def _account_out(acc: Account, count: int, last: date | None) -> AccountOut:
    return AccountOut(
        id=str(acc.id),
        name=acc.name,
        kind=acc.kind,  # type: ignore[arg-type]
        iban=acc.iban,
        last4=acc.last4,
        settles_to=acc.settles_to,
        transaction_count=count,
        last_movement=last,
    )


def _get_account(db: DbSession, current: Authenticated, account_id: uuid.UUID) -> Account:
    acc = db.get(Account, account_id)
    if acc is None or acc.organization_id != current.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Compte introuvable")
    return acc


@router.get("/accounts")
def list_accounts(current: Authenticated, db: DbSession) -> list[AccountOut]:
    accounts = db.scalars(
        select(Account)
        .where(Account.organization_id == current.organization.id)
        .order_by(Account.created_at)
    ).all()
    out = []
    for acc in accounts:
        dates = db.scalars(
            select(BankTransaction.booking_date).where(BankTransaction.account_id == acc.id)
        ).all()
        out.append(_account_out(acc, len(dates), max(dates) if dates else None))
    return out


@router.post("/accounts", status_code=status.HTTP_201_CREATED)
def create_account(body: AccountIn, current: Authenticated, db: DbSession) -> AccountOut:
    acc = Account(organization_id=current.organization.id, **body.model_dump())
    if acc.settles_to:
        _get_account(db, current, acc.settles_to)
    db.add(acc)
    db.commit()
    return _account_out(acc, 0, None)


@router.put("/accounts/{account_id}")
def update_account(
    account_id: uuid.UUID, body: AccountIn, current: Authenticated, db: DbSession
) -> AccountOut:
    acc = _get_account(db, current, account_id)
    if body.settles_to:
        _get_account(db, current, body.settles_to)
    for k, v in body.model_dump().items():
        setattr(acc, k, v)
    db.commit()
    return _account_out(acc, 0, None)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(account_id: uuid.UUID, current: Authenticated, db: DbSession) -> None:
    """Deletes the account with its movements; documents are kept."""
    db.delete(_get_account(db, current, account_id))
    db.commit()


# ---------------------------------------------------------------- statements


class StatementOut(BaseModel):
    id: str
    account_id: str | None
    filename: str | None
    format: str
    status: str
    error: str | None
    period_start: date | None
    period_end: date | None
    total: Decimal | None
    transaction_count: int


@router.get("/statements")
def list_statements(current: Authenticated, db: DbSession) -> list[StatementOut]:
    rows = db.scalars(
        select(Statement)
        .where(Statement.organization_id == current.organization.id)
        .order_by(Statement.imported_at.desc())
        .limit(200)
    )
    return [
        StatementOut(
            id=str(s.id),
            account_id=str(s.account_id) if s.account_id else None,
            filename=s.filename,
            format=s.format,
            status=s.status,
            error=s.error,
            period_start=s.period_start,
            period_end=s.period_end,
            total=s.total,
            transaction_count=s.transaction_count,
        )
        for s in rows
    ]


class StatementUpload(BaseModel):
    id: str
    filename: str | None
    duplicate: bool
    kind: Literal["document", "statement"]


@router.post("/statements", status_code=status.HTTP_201_CREATED)
def upload_statements(
    current: Authenticated,
    db: DbSession,
    files: Annotated[list[UploadFile], File(description="CAMT.053, CSV ou relevé de carte PDF")],
    account_id: Annotated[uuid.UUID | None, Form()] = None,
) -> list[StatementUpload]:
    """Same as dropping files in the inbox, with the account chosen for files that do not
    name it (CSV). A PDF goes through the worker, which tells a card statement apart."""
    if account_id:
        _get_account(db, current, account_id)
    out = []
    for upload in files:
        try:
            got = ingest_any(
                db,
                organization_id=current.organization.id,
                user_id=current.user.id,
                filename=upload.filename,
                data=upload.file.read(MAX_BYTES + 1),
                account_id=account_id,
            )
        except RejectedFile as exc:
            raise HTTPException(exc.status, str(exc)) from None
        if isinstance(got, IngestedStatement):
            out.append(
                StatementUpload(
                    id=str(got.statement.id),
                    filename=got.statement.filename,
                    duplicate=got.duplicate,
                    kind="statement",
                )
            )
        else:
            out.append(
                StatementUpload(
                    id=str(got.document.id),
                    filename=got.document.original_filename,
                    duplicate=got.duplicate,
                    kind="document",
                )
            )
    return out


# --------------------------------------------------------------- movements


class LinkedDoc(BaseModel):
    id: str
    status: str  # suggested | confirmed
    score: float
    supplier_name: str | None
    date: str | None
    total: str | None
    owed_to_me: Decimal | None = None


class TransactionOut(BaseModel):
    id: str
    account_id: str
    booking_date: date
    amount: Decimal
    currency: str
    description: str
    counterparty: str | None
    card_last4: str | None
    kind: str
    status: str
    label: str | None
    settles_statement_id: str | None
    links: list[LinkedDoc]


def _tx_out(tx: BankTransaction, docs: dict[uuid.UUID, Document]) -> TransactionOut:
    from justif_api.split import amounts

    links = []
    for ln in sorted(tx.links, key=lambda x: (x.status != "confirmed", -x.score)):
        d = docs.get(ln.document_id)
        if d is None:
            continue
        f = {x.name: x.value for x in d.fields}
        links.append(
            LinkedDoc(
                id=str(d.id),
                status=ln.status,
                score=round(ln.score, 2),
                supplier_name=f.get("supplier_name"),
                date=f.get("date"),
                total=f.get("total"),
                owed_to_me=amounts(d)["owed_to_me"] if tx.kind == "reimbursement" else None,
            )
        )
    return TransactionOut(
        id=str(tx.id),
        account_id=str(tx.account_id),
        booking_date=tx.booking_date,
        amount=tx.amount,
        currency=tx.currency,
        description=tx.description,
        counterparty=tx.counterparty,
        card_last4=tx.card_last4,
        kind=tx.kind,
        status=tx.status,
        label=tx.label,
        settles_statement_id=str(tx.settles_statement_id) if tx.settles_statement_id else None,
        links=links,
    )


def _docs_for(db: DbSession, txs: list[BankTransaction]) -> dict[uuid.UUID, Document]:
    ids = {ln.document_id for tx in txs for ln in tx.links}
    if not ids:
        return {}
    docs = db.scalars(
        select(Document).options(selectinload(Document.fields)).where(Document.id.in_(ids))
    )
    return {d.id: d for d in docs}


@router.get("/transactions")
def list_transactions(
    current: Authenticated,
    db: DbSession,
    state: Literal["all", "open", "matched", "ignored"] = "all",
    account_id: uuid.UUID | None = None,
) -> list[TransactionOut]:
    q = (
        select(BankTransaction)
        .options(selectinload(BankTransaction.links))
        .where(BankTransaction.organization_id == current.organization.id)
        .order_by(BankTransaction.booking_date.desc(), BankTransaction.amount)
        .limit(2000)
    )
    if state != "all":
        q = q.where(BankTransaction.status == state)
    if account_id:
        q = q.where(BankTransaction.account_id == account_id)
    txs = list(db.scalars(q))
    docs = _docs_for(db, txs)
    return [_tx_out(tx, docs) for tx in txs]


def _get_tx(db: DbSession, current: Authenticated, tx_id: uuid.UUID) -> BankTransaction:
    tx = db.get(BankTransaction, tx_id)
    if tx is None or tx.organization_id != current.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mouvement introuvable")
    return tx


class LinkIn(BaseModel):
    # Confirm these documents (one payment, or several expense reports reimbursed).
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    kind: Literal["payment", "reimbursement"] | None = None


@router.post("/transactions/{tx_id}/link")
def link_transaction(
    tx_id: uuid.UUID, body: LinkIn, current: Authenticated, db: DbSession
) -> TransactionOut:
    tx = _get_tx(db, current, tx_id)
    for doc_id in body.document_ids:
        doc = db.get(Document, doc_id)
        if doc is None or doc.organization_id != current.organization.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Justificatif introuvable")
    keep = set(body.document_ids)
    tx.links = [ln for ln in tx.links if ln.status == "confirmed" or ln.document_id in keep]
    tx.rejections = [r for r in tx.rejections if r.document_id not in keep]  # changed their mind
    have = {ln.document_id: ln for ln in tx.links}
    for doc_id in keep:
        ln = have.get(doc_id)
        if ln is None:
            tx.links.append(
                TransactionLink(document_id=doc_id, status="confirmed", score=1.0, method="user")
            )
        else:
            ln.status, ln.method = "confirmed", "user"
    tx.status = "matched"
    if body.kind:
        tx.kind = body.kind
    db.commit()
    match_organization(db, current.organization.id)  # other suggestions may change
    db.refresh(tx)
    return _tx_out(tx, _docs_for(db, [tx]))


@router.delete("/transactions/{tx_id}/links/{document_id}")
def unlink_transaction(
    tx_id: uuid.UUID, document_id: uuid.UUID, current: Authenticated, db: DbSession
) -> TransactionOut:
    """This document does not justify this movement: remove it and do not propose it again."""
    tx = _get_tx(db, current, tx_id)
    if any(ln.document_id == document_id for ln in tx.links):
        tx.links = [ln for ln in tx.links if ln.document_id != document_id]
        if all(r.document_id != document_id for r in tx.rejections):
            tx.rejections.append(RejectedLink(document_id=document_id))
    if tx.status == "matched" and not any(ln.status == "confirmed" for ln in tx.links):
        tx.status = "open"
        if tx.kind == "reimbursement":
            tx.kind = "payment"
    db.commit()
    match_organization(db, current.organization.id)  # the next possibility shows up
    db.refresh(tx)
    return _tx_out(tx, _docs_for(db, [tx]))


@router.delete("/transactions/{tx_id}/rejections")
def restore_rejected(tx_id: uuid.UUID, current: Authenticated, db: DbSession) -> TransactionOut:
    """Forget the documents rejected for this movement: they can be proposed again."""
    tx = _get_tx(db, current, tx_id)
    tx.rejections = []
    db.commit()
    match_organization(db, current.organization.id)
    db.refresh(tx)
    return _tx_out(tx, _docs_for(db, [tx]))


class IgnoreIn(BaseModel):
    ignored: bool
    # Why no receipt is expected (bank fees, a donation...): reused for the next ones.
    label: str | None = Field(default=None, max_length=200)


@router.post("/transactions/{tx_id}/ignore")
def ignore_transaction(
    tx_id: uuid.UUID, body: IgnoreIn, current: Authenticated, db: DbSession
) -> TransactionOut:
    """No document to expect (bank fees, taxes, salaries...), or back to open."""
    tx = _get_tx(db, current, tx_id)
    if body.ignored:
        tx.links = [ln for ln in tx.links if ln.status == "confirmed"]
        tx.status = "ignored"
        if body.label is not None:  # without one, keep the label already there
            tx.label = body.label.strip() or None
    else:
        tx.status = "matched" if any(ln.status == "confirmed" for ln in tx.links) else "open"
        tx.label = None
    db.commit()
    db.refresh(tx)
    return _tx_out(tx, _docs_for(db, [tx]))


class InternalIn(BaseModel):
    internal: bool


@router.post("/transactions/{tx_id}/internal")
def internal_transaction(
    tx_id: uuid.UUID, body: InternalIn, current: Authenticated, db: DbSession
) -> TransactionOut:
    """A transfer between the company's own accounts (cash box included): no receipt, no label."""
    tx = _get_tx(db, current, tx_id)
    if body.internal:
        tx.links = [ln for ln in tx.links if ln.status == "confirmed"]
        tx.status = "internal"
    else:
        tx.status = "matched" if any(ln.status == "confirmed" for ln in tx.links) else "open"
    db.commit()
    db.refresh(tx)
    return _tx_out(tx, _docs_for(db, [tx]))


@router.get("/labels")
def reuse_labels(current: Authenticated, db: DbSession) -> list[str]:
    """Labels already given to movements accepted without a receipt, most used first.

    Spellings that differ only by case or accents count as one: the most used one is kept.
    """
    counts: Counter[str] = Counter()
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for label in db.scalars(
        select(BankTransaction.label).where(
            BankTransaction.organization_id == current.organization.id,
            BankTransaction.label.is_not(None),
        )
    ):
        if label is None:  # the query excludes them; narrows the type for the checker
            continue
        key = fold(label).strip()
        counts[key] += 1
        spellings[key][label] += 1
    return [spellings[k].most_common(1)[0][0] for k, _ in counts.most_common()]


@router.post("/match")
def rematch(current: Authenticated, db: DbSession) -> dict[str, int]:
    return match_organization(db, current.organization.id)
