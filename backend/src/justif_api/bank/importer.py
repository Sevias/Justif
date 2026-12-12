"""Import a statement file: parse it, find or create its account, store new movements,
then match. Runs in the worker (card statements need the PDF library)."""

import hashlib
import logging
import uuid
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from justif_api import storage
from justif_api.bank.matching import match_organization
from justif_api.bank.parsers import (
    ParsedStatement,
    StatementError,
    parse_camt053,
    parse_card_statements,
    parse_csv,
)
from justif_api.models import Account, BankTransaction, PaymentCard, Statement

log = logging.getLogger("justif.bank")


def pdf_text(data: bytes, max_pages: int = 20) -> str:
    """The text layer of a PDF (empty for a scan). Telling a statement apart needs the
    first pages; importing one reads them all (a year of statements is ~60 pages)."""
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    pdf = pdfium.PdfDocument(data)
    try:
        pages = range(min(len(pdf), max_pages))
        return "\n".join(pdf[i].get_textpage().get_text_range() for i in pages)
    finally:
        pdf.close()


def parse(statement: Statement, data: bytes) -> list[ParsedStatement]:
    """The statements in the file: one, except card PDFs downloaded for several months."""
    if statement.format == "camt053":
        return [parse_camt053(data)]
    if statement.format == "csv":
        return [parse_csv(data)]
    if statement.format == "card_pdf":
        return parse_card_statements(pdf_text(data, max_pages=500))
    raise StatementError(f"Format inconnu : {statement.format}")


def _account(db: Session, st: Statement, parsed: ParsedStatement) -> Account:
    org = st.organization_id
    accounts = db.scalars(select(Account).where(Account.organization_id == org)).all()
    if st.account_id:
        chosen = next((a for a in accounts if a.id == st.account_id), None)
        if chosen:
            return chosen
    if parsed.format == "card_pdf":
        if parsed.last4:
            found = next(
                (a for a in accounts if a.kind == "credit_card" and a.last4 == parsed.last4), None
            )
            if found:
                return found
        banks = [a for a in accounts if a.kind == "bank"]
        # The statement names the account it is debited from; else the only one there is.
        debited = next((a for a in banks if parsed.iban and a.iban == parsed.iban), None)
        if debited is None and len(banks) == 1:
            debited = banks[0]
        acc = Account(
            organization_id=org,
            name=f"Carte de crédit ···{parsed.last4}" if parsed.last4 else "Carte de crédit",
            kind="credit_card",
            last4=parsed.last4,
            settles_to=debited.id if debited else None,
        )
    else:
        iban = (parsed.iban or "").replace(" ", "").upper() or None
        if iban:
            found = next((a for a in accounts if a.iban == iban), None)
            if found:
                return found
        banks = [a for a in accounts if a.kind == "bank"]
        if not iban and len(banks) == 1:
            return banks[0]
        if not iban and banks:
            raise StatementError("Ce fichier n’indique pas le compte : choisis-le à l’import")
        acc = Account(
            organization_id=org,
            name=f"Compte ···{iban[-4:]}" if iban else "Compte bancaire",
            kind="bank",
            iban=iban,
        )
    db.add(acc)
    db.flush()
    return acc


def _fingerprint(tx_key: tuple[str, ...], n: int) -> str:
    return hashlib.sha256("|".join((*tx_key, str(n))).encode()).hexdigest()


def import_statement(db: Session, statement_id: uuid.UUID) -> None:
    st = db.get(Statement, statement_id)
    if st is None:
        return
    try:
        parts = parse(st, storage.get_object(st.file_key))
    except StatementError as exc:
        st.status, st.error = "failed", str(exc)
        db.commit()
        return
    base = (st.filename or "relevé").split(" — ")[0]  # without a month added earlier
    chosen = st.account_id  # picked at upload: applies to every month; else per month
    for i, parsed in enumerate(parts):
        target, new = (st, False) if i == 0 else _part(db, st, chosen, i)
        if len(parts) > 1 and parsed.period_end:
            target.filename = f"{base} — {parsed.period_end:%d/%m/%Y}"[:300]
        try:
            _store(db, target, parsed, new_part=new)
        except StatementError as exc:
            target.status, target.error = "failed", str(exc)
            db.commit()
            return
    match_organization(db, st.organization_id)


def _part(
    db: Session, st: Statement, account_id: uuid.UUID | None, index: int
) -> tuple[Statement, bool]:
    """The statement row for one month of a multi-month file (same file, own total),
    and whether it was just created."""
    sha = hashlib.sha256(f"{st.sha256}#{index}".encode()).hexdigest()
    found = db.scalars(
        select(Statement).where(
            Statement.organization_id == st.organization_id, Statement.sha256 == sha
        )
    ).first()
    if found is not None:
        return found, False
    part = Statement(
        organization_id=st.organization_id,
        account_id=account_id,
        filename=st.filename,
        sha256=sha,
        file_key=st.file_key,
        format=st.format,
        status="pending",
    )
    db.add(part)
    db.flush()
    return part, True


def _same_month_known(db: Session, st: Statement, acc: Account, parsed: ParsedStatement) -> bool:
    return (
        db.scalars(
            select(Statement.id).where(
                Statement.account_id == acc.id,
                Statement.id != st.id,
                Statement.period_end == parsed.period_end,
                Statement.total == parsed.total,
            )
        ).first()
        is not None
    )


def _store(db: Session, st: Statement, parsed: ParsedStatement, new_part: bool = False) -> None:
    acc = _account(db, st, parsed)
    if new_part and parsed.period_end and _same_month_known(db, st, acc, parsed):
        db.delete(st)  # the same month, already imported from another download
        db.commit()
        return
    st.account_id = acc.id
    st.period_start, st.period_end, st.total = parsed.period_start, parsed.period_end, parsed.total
    if acc.kind == "credit_card" and acc.last4:
        # Statements are only imported for the company's own cards.
        card = db.scalars(
            select(PaymentCard).where(
                PaymentCard.organization_id == st.organization_id, PaymentCard.last4 == acc.last4
            )
        ).first()
        if card is None:
            db.add(
                PaymentCard(organization_id=st.organization_id, last4=acc.last4, paid_by="company")
            )
            db.flush()

    existing = set(
        db.scalars(select(BankTransaction.fingerprint).where(BankTransaction.account_id == acc.id))
    )
    seen: Counter[tuple[str, ...]] = Counter()
    added = 0
    for t in parsed.transactions:
        key = (t.booking_date.isoformat(), str(t.amount), " ".join(t.description.lower().split()))
        seen[key] += 1
        fp = _fingerprint(key, seen[key])
        if fp in existing:
            continue  # already imported from an overlapping statement
        existing.add(fp)
        db.add(
            BankTransaction(
                organization_id=st.organization_id,
                account_id=acc.id,
                statement_id=st.id,
                fingerprint=fp,
                booking_date=t.booking_date,
                value_date=t.value_date,
                amount=t.amount,
                currency=t.currency,
                description=t.description,
                counterparty=t.counterparty,
                card_last4=t.card_last4 or (acc.last4 if acc.kind == "credit_card" else None),
                kind="income" if t.amount > 0 else "payment",
            )
        )
        added += 1
    st.transaction_count = added
    st.status, st.error = "done", None
    db.commit()
    log.info("statement %s: %d new movement(s) on %s", st.id, added, acc.name)
