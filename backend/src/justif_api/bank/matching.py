"""Pair bank and card movements with documents.

Score of a movement / document pair (0..1):
- the amount must be equal to the cent (the document total, what was paid): the
  main clue, a pair with the same amount is always at least suggested;
- date: a card purchase is booked on the receipt date or a few days later;
  a transfer or direct debit can be up to 20 days before the document date
  (payment in advance) or up to two months after it, the closer the better;
  a date outside these windows only keeps the pair as a suggestion;
- the card's last four digits, when both sides show them;
- the supplier name found in the movement text;
- the document's reference number (invoice, ticket) written in the movement text:
  with the same amount it settles the choice, with another amount it is suggested.
A pair a person rejected is never proposed again.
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
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from justif_api.models import (
    Account,
    BankTransaction,
    Document,
    DocumentStatus,
    Statement,
    TransactionLink,
)
from justif_api.pipeline.rules import ARCHIVE_TYPES
from justif_api.split import amounts

AMOUNT = 0.6  # same amount to the cent: the main clue
DATE_OK = 0.2  # date inside its window: with the amount, enough to confirm alone
DATE_RANK = 0.05  # closer dates rank higher
AUTO = 0.8  # confirm without asking from this score
SUGGEST = 0.45  # the amount alone is enough to suggest a pair
PER_DOCUMENT = 3  # at most this many suggested movements for one document
PER_MOVEMENT = 5  # at most this many suggested documents for one movement
REFERENCE_ONLY = 0.75  # the reference number with another amount: a person decides


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s)


# Payments that need no receipt: each group must appear in the movement text (folded),
# and the label it gets is the one the accountant reads.
NO_RECEIPT: tuple[tuple[tuple[str, ...], str], ...] = (
    (("frais bancaires",), "Frais bancaires"),
    (("tenue de compte",), "Frais bancaires"),
    (("commission bancaire",), "Frais bancaires"),
    (("charge package",), "Frais bancaires"),  # monthly package fee of the bank
    (("observatoire", "environ"), "Don Observatoire environnement"),  # environement too
)


def no_receipt_label(description: str) -> str | None:
    text = fold(description)
    for words, label in NO_RECEIPT:
        if all(word in text for word in words):
            return label
    return None


def _own_transfer(tx: BankTransaction, ibans: dict[uuid.UUID, str]) -> bool:
    """A movement whose text names another account of the company: a transfer between them."""
    text = re.sub(r"\s+", "", f"{tx.description} {tx.counterparty or ''}").upper()
    return any(
        iban.replace(" ", "").upper() in text
        for acc_id, iban in ibans.items()
        if acc_id != tx.account_id
    )


_STOP = {"sa", "sarl", "sas", "srl", "sprl", "gmbh", "ltd", "the", "de", "la", "le", "les", "du"}


def _name_hit(name: str | None, text: str) -> bool:
    if not name:
        return False
    words = [w for w in fold(name).split() if len(w) >= 3 and w not in _STOP]
    hay = f" {fold(text)} "
    return any(f" {w} " in hay or (len(w) >= 5 and w in hay) for w in words)


def _field(doc: Document, name: str) -> str | None:
    return next((f.value for f in doc.fields if f.name == name), None)


def reference_hit(tx: BankTransaction, doc: Document) -> bool:
    """The document's number written in the movement text.

    Separators may differ ("FA 2026/0042", "FA2026-0042"), but it must stand on its own, and
    be long enough with enough digits not to be found by chance."""
    chars = fold(_field(doc, "doc_number") or "").replace(" ", "")
    if len(chars) < 5 or sum(c.isdigit() for c in chars) < 4:
        return False
    pattern = r"(?<![a-z0-9])" + " ?".join(chars) + r"(?![a-z0-9])"
    return re.search(pattern, fold(f"{tx.description} {tx.counterparty or ''}")) is not None


def _same_amount(tx: BankTransaction, doc: Document) -> bool:
    total = _field(doc, "total")
    return total is not None and Decimal(total) == -tx.amount


def _alternatives(doc: Document) -> list[Decimal]:
    """The other totals read on the document (one per page, several salaries)."""
    value = _field(doc, "total_alternatives")
    return [Decimal(x) for x in value.split(", ")] if value else []


def _candidate_amounts(doc: Document) -> set[Decimal]:
    """The amounts a document with several totals may have been paid with: each total read,
    and all of them at once (one transfer for the whole document)."""
    total = Decimal(_field(doc, "total") or 0)
    alternatives = _alternatives(doc)
    return {total, *alternatives, total + sum(alternatives, Decimal(0))}


def score(tx: BankTransaction, doc: Document) -> float:
    """The amount decides whether a pair is a candidate; the dates and names only rank it.

    A date inside its window makes the pair automatic (when it is the only one); a date
    outside its window, or no date, keeps it a suggestion for a person. A document with
    several totals is never automatic: a person says which amount was paid."""
    card = _field(doc, "card")
    if card and tx.card_last4 and card != tx.card_last4:
        return 0.0
    reference = reference_hit(tx, doc)
    alternatives = _alternatives(doc)
    if not _same_amount(tx, doc) and not (alternatives and -tx.amount in _candidate_amounts(doc)):
        return REFERENCE_ONLY if reference else 0.0
    if reference and not alternatives:
        return 1.0
    s = AMOUNT
    d = _field(doc, "date")
    # A card purchase is booked on its day. Anything else (transfer, direct debit,
    # cheque...) can be paid before the document date or weeks after it.
    card_purchase = card is not None or _field(doc, "doc_type") == "card_slip"
    in_window = False
    if d:
        lag = (tx.booking_date - date.fromisoformat(d)).days
        if 0 <= lag <= 3:
            in_window = True
            s += DATE_OK + DATE_RANK * (1 - lag / 3)
        elif not card_purchase and -20 <= lag <= 60:
            in_window = True
            s += DATE_OK + DATE_RANK * (1 - min(abs(lag), 60) / 60)
        elif card_purchase and -2 <= lag <= 10:
            in_window = True
            s += DATE_OK
    if card and tx.card_last4:
        s += 0.15
    if _name_hit(_field(doc, "supplier_name"), f"{tx.description} {tx.counterparty or ''}"):
        s += 0.2
    if not in_window or alternatives:
        s = min(s, AUTO - 0.01)  # same amount only, or several totals: a person decides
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
    return [
        d
        for d in docs
        if _field(d, "paid_by") != "personal" and _field(d, "doc_type") not in ARCHIVE_TYPES
    ]


def match_organization(db: Session, org: uuid.UUID) -> dict[str, int]:
    """(Re)match every open movement of the organization. Confirmed links are kept."""
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.organization_id == org))}
    # A card debit whose statement was removed is to be matched again.
    db.execute(
        update(BankTransaction)
        .where(
            BankTransaction.organization_id == org,
            BankTransaction.kind == "card_settlement",
            BankTransaction.settles_statement_id.is_(None),
        )
        .values(kind="payment", status="open")
    )
    # A movement "matched" whose confirmed receipt was deleted since (the link went with it):
    # it is open again, else it would never be proposed a receipt.
    db.execute(
        update(BankTransaction)
        .where(
            BankTransaction.organization_id == org,
            BankTransaction.kind == "payment",
            BankTransaction.status == "matched",
            BankTransaction.settles_statement_id.is_(None),
            ~select(TransactionLink.transaction_id)
            .where(
                TransactionLink.transaction_id == BankTransaction.id,
                TransactionLink.status == "confirmed",
            )
            .exists(),
        )
        .values(status="open")
    )
    # Transfers to another company account, and payments that need no receipt (bank fees,
    # a donation), are settled as they are: no receipt is expected for them.
    ibans = {a.id: a.iban for a in accounts.values() if a.iban}
    for tx in db.scalars(
        select(BankTransaction)
        .options(selectinload(BankTransaction.links))
        .where(BankTransaction.organization_id == org, BankTransaction.status == "open")
    ).all():
        if _own_transfer(tx, ibans):
            tx.status = "internal"
        elif tx.kind == "payment" and tx.amount < 0 and (label := no_receipt_label(tx.description)):
            tx.status = "ignored"
            tx.label = tx.label or label
        else:
            continue
        tx.links = [ln for ln in tx.links if ln.status == "confirmed"]
    db.flush()

    open_txs = db.scalars(
        select(BankTransaction)
        .options(selectinload(BankTransaction.links), selectinload(BankTransaction.rejections))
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
        # A debit, or a credit when the month's refunds exceeded the purchases.
        if acc is None or acc.kind != "bank" or tx.amount == 0:
            continue
        for st in statements:
            card = accounts.get(st.account_id) if st.account_id else None
            if card is None or card.settles_to not in (None, acc.id) or st.total != -tx.amount:
                continue
            # "Monthly Visa payment 49403627****4810": the debit names its card.
            if tx.card_last4 and card.last4 and tx.card_last4 != card.last4:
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
        rejected = _rejected(tx)
        for doc in docs:
            if doc.id in rejected:
                continue
            sc = score(tx, doc)
            if sc >= SUGGEST:
                pairs.append((sc, tx, doc))
    pairs = _best_per_document(pairs)
    best_for_tx: dict[uuid.UUID, list[float]] = {}
    best_for_doc: dict[uuid.UUID, list[float]] = {}
    for sc, tx, doc in pairs:
        best_for_tx.setdefault(tx.id, []).append(sc)
        best_for_doc.setdefault(doc.id, []).append(sc)
    # Same amount and reference number: only another such pair can contest it.
    sure = {
        (tx.id, doc.id)
        for _sc, tx, doc in pairs
        if reference_hit(tx, doc) and _same_amount(tx, doc)
    }
    sure_txs = Counter(t for t, _ in sure)
    sure_docs = Counter(d for _, d in sure)
    used_docs: set[uuid.UUID] = set()
    for sc, tx, doc in pairs:
        if tx.status != "open" or doc.id in used_docs:
            continue
        rivals = best_for_tx[tx.id][1:2] + best_for_doc[doc.id][1:2]
        clear = all(sc - r >= 0.15 for r in rivals)
        if (tx.id, doc.id) in sure:
            clear = sure_txs[tx.id] == 1 and sure_docs[doc.id] == 1
        if sc >= AUTO and clear:
            tx.links.append(
                TransactionLink(document_id=doc.id, status="confirmed", score=sc, method="auto")
            )
            tx.status, tx.kind = "matched", "payment"
            used_docs.add(doc.id)
            stats["matched"] += 1
        elif len([ln for ln in tx.links if ln.status == "suggested"]) < PER_MOVEMENT:
            tx.links.append(
                TransactionLink(document_id=doc.id, status="suggested", score=sc, method="auto")
            )
            stats["suggested"] += 1

    # 2b. Same day, same amount (several 4 EUR parking tickets on one day): nothing in the
    # bank line tells them apart, so equal counts are paired one by one.
    # 2c. What is left, same amount within three days: the closest date first.
    _pair_identical(pairs, used_docs, stats)
    _pair_nearby(pairs, used_docs, stats)

    # A document that found its movement is no longer a possibility for the others.
    for tx in open_txs:
        if tx.status == "open":
            tx.links = [ln for ln in tx.links if ln.document_id not in used_docs]

    # 3. Transfers that pay back expense reports (suggested: a person confirms).
    owed = _unreimbursed(db, org)
    for tx in open_txs:
        acc = accounts.get(tx.account_id)
        if tx.status != "open" or tx.amount >= 0 or acc is None or acc.kind != "bank":
            continue
        if any(ln.status == "suggested" for ln in tx.links):
            continue
        rejected = _rejected(tx)
        allowed = [(d, a) for d, a in owed if d.id not in rejected]
        found = _subset(allowed, -tx.amount, tx.booking_date)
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


def _rejected(tx: BankTransaction) -> set[uuid.UUID]:
    return {r.document_id for r in tx.rejections}


def _gap(tx: BankTransaction, doc: Document) -> int:
    d = _doc_date(doc)
    return abs((tx.booking_date - d).days) if d else 10_000


def _best_per_document(
    pairs: list[tuple[float, BankTransaction, Document]],
) -> list[tuple[float, BankTransaction, Document]]:
    """A document with many same-amount movements (a 4 EUR fee...) keeps its best few only.

    Card windows score every day within reach the same (the score is capped at 1), so ties
    are broken by the closest date: otherwise the same-day movement could be cut away."""
    ranked = sorted(
        pairs,
        key=lambda p: (-p[0], not reference_hit(p[1], p[2]), _gap(p[1], p[2]), str(p[1].id)),
    )
    per_doc: dict[uuid.UUID, int] = {}
    best: list[tuple[float, BankTransaction, Document]] = []
    for pair in ranked:
        n = per_doc.get(pair[2].id, 0)
        if n < PER_DOCUMENT:
            per_doc[pair[2].id] = n + 1
            best.append(pair)
    return best


def _doc_date(doc: Document) -> date | None:
    value = _field(doc, "date")
    return date.fromisoformat(value) if value else None


def _confirm(tx: BankTransaction, doc: Document, score_: float, method: str) -> None:
    """Confirm the pair, dropping the suggestions the movement carried."""
    tx.links = [ln for ln in tx.links if ln.status == "confirmed"]
    tx.links.append(
        TransactionLink(document_id=doc.id, status="confirmed", score=score_, method=method)
    )
    tx.status, tx.kind = "matched", "payment"


def _pair_identical(
    pairs: list[tuple[float, BankTransaction, Document]],
    used_docs: set[uuid.UUID],
    stats: dict[str, int],
) -> None:
    """Movements and receipts of the same day and amount, all compatible with each other.

    Only when both sides have the same count: nothing tells identical items apart, so any
    one-to-one pairing is equally right. Otherwise a person decides, as before."""
    compatible: set[tuple[uuid.UUID, uuid.UUID]] = set()
    txs: dict[tuple[date, Decimal], dict[uuid.UUID, BankTransaction]] = {}
    docs: dict[tuple[date, Decimal], dict[uuid.UUID, Document]] = {}
    for _sc, tx, doc in pairs:
        if tx.status != "open" or doc.id in used_docs or _doc_date(doc) != tx.booking_date:
            continue
        key = (tx.booking_date, tx.amount)
        txs.setdefault(key, {})[tx.id] = tx
        docs.setdefault(key, {})[doc.id] = doc
        compatible.add((tx.id, doc.id))
    for key, tmap in txs.items():
        dmap = docs[key]
        if len(tmap) != len(dmap):
            continue
        if any((t, d) not in compatible for t in tmap for d in dmap):
            continue
        by_number = sorted(dmap.values(), key=lambda d: (_field(d, "doc_number") or "", str(d.id)))
        movements = sorted(tmap.values(), key=lambda t: str(t.id))
        for tx, doc in zip(movements, by_number, strict=True):
            _confirm(tx, doc, AUTO, "auto_group")
            used_docs.add(doc.id)
            stats["matched"] += 1


NEAR_DAYS = 3  # the largest gap between a movement and its receipt, for the second pass


def _pair_nearby(
    pairs: list[tuple[float, BankTransaction, Document]],
    used_docs: set[uuid.UUID],
    stats: dict[str, int],
) -> None:
    """Same amount, a few days apart, for the movements and receipts still unpaired.

    Closest date first, so an exact-day pair is never taken by a neighbour."""
    candidates = []
    for sc, tx, doc in pairs:
        dd = _doc_date(doc)
        if dd is None or sc < AUTO:
            continue
        gap = abs((tx.booking_date - dd).days)
        if gap <= NEAR_DAYS:
            candidates.append((gap, -sc, str(tx.id), tx, doc))
    for _gap, neg_sc, _id, tx, doc in sorted(candidates, key=lambda c: c[:3]):
        if tx.status != "open" or doc.id in used_docs:
            continue
        _confirm(tx, doc, -neg_sc, "auto_near")
        used_docs.add(doc.id)
        stats["matched"] += 1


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
        if _field(d, "doc_type") in ARCHIVE_TYPES:
            continue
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
