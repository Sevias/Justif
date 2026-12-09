"""Mixed receipts: keep only the professional part, and who is owed what.

A person ticks the professional rows of a receipt (or types the professional amount).
Receipt amounts include VAT, so for each row: VAT = amount x rate / (100 + rate).
The API recomputes every amount from the ticked rows; the client only sends choices.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from justif_api.models import Document
from justif_api.pipeline.rules import ALL_RATES

CENT = Decimal("0.01")


class SplitLineIn(BaseModel):
    page: int = Field(ge=0)
    row: int = Field(ge=0)
    rate: Decimal | None = None  # None: no VAT on this row


class SplitIn(BaseModel):
    mode: Literal["lines", "manual"]
    lines: list[SplitLineIn] = Field(default_factory=list, max_length=500)
    # Manual mode: the professional amount incl. VAT, and its VAT rate.
    total: Decimal | None = Field(default=None, ge=0)
    rate: Decimal | None = None


class SplitError(ValueError):
    pass


def _q(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _check_rate(rate: Decimal | None) -> None:
    if rate is not None and float(rate) not in ALL_RATES and rate != 0:
        raise SplitError(f"Taux de TVA inconnu : {rate} %")


def compute_split(doc: Document, split: SplitIn) -> dict[str, Any]:
    """The stored form of a split, amounts included. Raises SplitError."""
    by_rate: dict[Decimal, Decimal] = {}
    lines: list[dict[str, Any]] = []
    if split.mode == "lines":
        items = {(p.index, it["row"]): it for p in doc.pages for it in (p.items or [])}
        seen = set()
        for ln in split.lines:
            item = items.get((ln.page, ln.row))
            if item is None:
                raise SplitError("Ligne inconnue sur ce justificatif")
            if (ln.page, ln.row) in seen:
                continue
            seen.add((ln.page, ln.row))
            _check_rate(ln.rate)
            amount = Decimal(item["amount"])
            rate = ln.rate or Decimal(0)
            by_rate[rate] = by_rate.get(rate, Decimal(0)) + amount
            lines.append(
                {
                    "page": ln.page,
                    "row": ln.row,
                    "rate": str(ln.rate) if ln.rate is not None else None,
                    "amount": str(amount),
                    "text": item["text"],
                }
            )
    else:
        if split.total is None:
            raise SplitError("Montant professionnel manquant")
        _check_rate(split.rate)
        by_rate[split.rate or Decimal(0)] = split.total

    vat = []
    for rate, gross in sorted(by_rate.items(), reverse=True):
        v = _q(gross * rate / (100 + rate))
        vat.append({"rate": str(rate), "base": str(_q(gross - v)), "vat": str(v)})
    pro_total = _q(sum(by_rate.values(), Decimal(0)))
    total = _doc_total(doc)
    if total is not None and pro_total > total:
        raise SplitError("La part professionnelle dépasse le total du justificatif")
    return {
        "mode": split.mode,
        "lines": lines,
        "total": str(pro_total),
        "vat": vat,
        "manual_rate": str(split.rate) if split.mode == "manual" and split.rate else None,
    }


def _doc_total(doc: Document) -> Decimal | None:
    value = next((f.value for f in doc.fields if f.name == "total"), None)
    return Decimal(value) if value else None


def amounts(doc: Document) -> dict[str, Decimal | None]:
    """Professional and personal parts, and who owes what to whom.

    Paid by the person: the company owes them the professional part.
    Paid by the company: the person owes it the personal part.
    """
    total = _doc_total(doc)
    if total is None:
        return {"pro": None, "personal": None, "owed_to_me": None, "owed_by_me": None}
    pro = Decimal(doc.pro_split["total"]) if doc.pro_split else total
    personal = _q(total - pro)
    paid_by = next((f.value for f in doc.fields if f.name == "paid_by"), None)
    return {
        "pro": pro,
        "personal": personal,
        "owed_to_me": pro if paid_by == "personal" else None,
        "owed_by_me": personal if paid_by == "company" and personal > 0 else None,
    }
