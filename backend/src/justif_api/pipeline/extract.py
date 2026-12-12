"""Rule-based field extraction from OCR lines, with a confidence per field.

Confidence is built from evidence: keyword strength, OCR score, how many places
agree on a value, and arithmetic checks (VAT lines must add up to the total).
A field the document does not show stays empty: guessing would be worse than asking.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from justif_api.pipeline.ocr import OcrLine
from justif_api.pipeline.rules import (
    ALL_RATES,
    ARCHIVE_TYPES,
    CATEGORIES,
    REVERSE_CHARGE,
    valid_vat_number,
)

Box = tuple[float, float, float, float]

FIELD_NAMES = (
    "doc_type",
    "supplier_name",
    "supplier_vat",
    "date",
    "doc_number",
    "total",
    "currency",
    "payment_method",
    "category",
    "card",
    "paid_by",
)


@dataclass
class Field:
    value: str | None
    confidence: float
    method: str = "rule"
    box: Box | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "confidence": round(self.confidence, 3),
            "method": self.method,
            "box": list(self.box) if self.box else None,
        }


@dataclass
class VatLine:
    rate: Decimal
    base: Decimal | None
    vat: Decimal | None
    confidence: float
    box: Box | None = None


@dataclass
class Extraction:
    fields: dict[str, Field]
    vat_lines: list[VatLine] = field(default_factory=list)


@dataclass
class SupplierHint:
    name: str
    vat_number: str | None
    category: str | None


@dataclass
class Context:
    """What the extractor knows about the organization receiving the document."""

    own_vat_numbers: frozenset[str] = frozenset()
    own_names: tuple[str, ...] = ()
    suppliers: tuple[SupplierHint, ...] = ()
    today: date = field(default_factory=date.today)
    # Cards already seen, by last four digits: "company" or "personal".
    cards: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------- text helpers


def fold(s: str) -> str:
    """Lowercase without accents, for keyword matching."""
    return "".join(
        c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c)
    )


@dataclass
class Row:
    lines: list[OcrLine]

    @property
    def text(self) -> str:
        return " ".join(ln.text for ln in self.lines)

    @property
    def folded(self) -> str:
        return fold(self.text)

    @property
    def score(self) -> float:
        return min(ln.score for ln in self.lines)

    @property
    def box(self) -> Box:
        return (
            min(ln.box[0] for ln in self.lines),
            min(ln.box[1] for ln in self.lines),
            max(ln.box[2] for ln in self.lines),
            max(ln.box[3] for ln in self.lines),
        )


def group_rows(lines: list[OcrLine]) -> list[Row]:
    """Group OCR lines printed on the same visual line (label left, value right)."""
    rows: list[list[OcrLine]] = []
    for ln in sorted(lines, key=lambda x: x.cy):
        if rows:
            last = rows[-1]
            ref_cy = sum(x.cy for x in last) / len(last)
            ref_h = min(min(x.height for x in last), ln.height)
            if abs(ln.cy - ref_cy) < 0.5 * ref_h:
                last.append(ln)
                continue
        rows.append([ln])
    return [Row(sorted(r, key=lambda x: x.box[0])) for r in rows]


# ------------------------------------------------------------------- amounts

_AMOUNT = re.compile(
    r"(?<![\d.,/:])(-?\d{1,3}(?:[.\s']\d{3})+|-?\d+)[.,](\d{2})(?![\d]|[.,/]\d|\s*%)"
)
CENT = Decimal("0.01")


def amounts_in(text: str) -> list[Decimal]:
    out = []
    for m in _AMOUNT.finditer(text):
        whole = re.sub(r"[.\s']", "", m.group(1))
        out.append(Decimal(f"{whole}.{m.group(2)}"))
    return out


def q(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------- total

_TOTAL_STRONG = re.compile(
    r"montant total|total\s*(a|:)?\s*payer|net\s*a\s*payer|montant\s*a\s*payer|total\s*ttc|"
    r"total payable|amount due|gesamtbetrag|total incl|^\s*total\b|\btotal\s*:|\bttc\b|"
    r"\ba payer\b|total eur|summe|a prelever|nouveau solde"
)
_TOTAL_NEGATIVE = re.compile(
    r"hors tax|htva|h\.t\.|excl|sub\s*total|subtotal|total\s*(tva|vat)|marchandise|"
    r"ancien solde|base|netto\b|^\s*net\b"
)
_PAYMENT_ROW = re.compile(
    r"visa|mastercard|maestro|bancontact|credit card|carte|\beft\b|card|sale|payconiq|"
    r"especes|cash|paiement|cb\b"
)


# A highlighter stroke often adds a digit: "€ 92.115" for 92.11. Not a unit price
# with three decimals ("€ 1.782/l", the "l" often read as "8" or "1").
_AMOUNT_LENIENT = re.compile(r"(?<![\d.,])(\d{1,5})[.,](\d{2})\d(?![\d.,]|\s*/)")


def extract_total(rows: list[Row]) -> tuple[Field, list[Decimal], list[Decimal]]:
    """The total, every amount voted for as a total, and the other strong totals (a document
    with one total per page: the reader keeps one, the others are alternatives)."""
    votes: dict[Decimal, float] = defaultdict(float)
    boxes: dict[Decimal, Box] = {}
    sources: dict[Decimal, set[int]] = defaultdict(set)

    def vote(a: Decimal, score: float, j: int) -> None:
        sources[a].add(j)
        if score > votes[a]:
            votes[a] = score
            boxes[a] = rows[j].box

    for i, row in enumerate(rows):
        t = row.folded
        if _TOTAL_STRONG.search(t) and not _TOTAL_NEGATIVE.search(t):
            found = [a for a in amounts_in(row.text) if a > 0]
            if found:
                vote(max(found), 0.7 * row.score, i)
                continue
            lenient = [
                Decimal(f"{m.group(1)}.{m.group(2)}") for m in _AMOUNT_LENIENT.finditer(row.text)
            ]
            if lenient:
                vote(max(lenient), 0.55 * row.score, i)
                continue
            for j in (i - 1, i + 1):  # value printed just above or below its label
                if 0 <= j < len(rows):
                    near = [a for a in amounts_in(rows[j].text) if a > 0]
                    if near:
                        gap = abs(rows[j].box[1] - row.box[1])
                        vote(max(near), (0.4 - min(gap, 0.1) * 2) * rows[j].score, j)
        elif _PAYMENT_ROW.search(t):
            for a in amounts_in(row.text):
                if a > 0:
                    sources[a].add(i)
                    boxes.setdefault(a, row.box)
    hits = {a: len(js) for a, js in sources.items()}
    if votes:
        scored = {a: s + 0.1 * min(hits[a] - 1, 3) for a, s in votes.items()}
        best = max(scored, key=lambda a: (scored[a], a))
        alternatives = sorted(a for a, s in votes.items() if a != best and s >= STRONG_TOTAL)
        return (
            Field(str(best), min(scored[best], 0.9), "rule", boxes[best]),
            list(votes),
            alternatives,
        )
    # No total keyword: the most repeated amount, else the largest one. Weak evidence.
    all_amounts = [(a, r) for r in rows for a in amounts_in(r.text) if a > 0]
    if not all_amounts:
        return Field(None, 0.0), [], []
    repeated = [a for a, n in hits.items() if n >= 2]
    best = max(repeated) if repeated else max(a for a, _ in all_amounts)
    box = next(r.box for a, r in all_amounts if a == best)
    return Field(str(best), 0.35 if repeated else 0.2, "rule", box), [best], []


STRONG_TOTAL = 0.5  # a vote this strong for another amount makes the total ambiguous


# ------------------------------------------------------------------ VAT lines

_RATE = re.compile(r"(?<![\d.,])(\d{1,2})(?:[.,/](\d{1,2}))?\s*%")


def _rates_in(row: Row) -> list[Decimal]:
    rates = []
    for m in _RATE.finditer(row.text):
        r = Decimal(f"{m.group(1)}.{m.group(2) or '0'}")
        if float(r) in ALL_RATES:
            rates.append(r)
    if not rates:
        # Tables like "1  17.00  € 68.09  € 11.57" print the rate without "%".
        for a in amounts_in(row.text):
            if float(a) in ALL_RATES:
                rates.append(a)
    return rates


def _vat_ok(base: Decimal, vat: Decimal, rate: Decimal) -> bool:
    return abs(base * rate / 100 - vat) <= Decimal("0.015") + base * Decimal("0.0002")


# "TVA (0%)" printed on a receipt: the supplier states that no VAT is charged.
_ZERO_VAT = re.compile(r"\btva\s*\(?\s*0(?:[.,]0+)?\s*%\s*\)?")


def zero_vat_stated(folded_text: str) -> bool:
    return bool(_ZERO_VAT.search(folded_text))


def extract_vat_lines(rows: list[Row]) -> list[VatLine]:
    best: dict[Decimal, VatLine] = {}
    for i, row in enumerate(rows):
        for rate in _rates_in(row):
            candidates: list[tuple[float, VatLine]] = []
            for offset, weight in ((0, 0.85), (1, 0.7), (-1, 0.6), (2, 0.55), (-2, 0.45)):
                j = i + offset
                if not 0 <= j < len(rows):
                    continue
                pool = amounts_in(row.text)
                if offset:
                    pool += amounts_in(rows[j].text)
                pool = [a for a in pool if a > 0 and a != rate]
                for b in pool:
                    for v in pool:
                        if b <= v:
                            continue
                        if _vat_ok(b, v, rate):
                            bonus = 0.2 if q(b + v) in pool else 0.0
                            candidates.append(
                                (weight + bonus, VatLine(rate, b, v, weight + bonus, row.box))
                            )
                        elif _vat_ok(q(b - v), v, rate) and offset == 0:
                            # "Base" column that actually holds amounts incl. VAT.
                            candidates.append(
                                (weight - 0.15, VatLine(rate, q(b - v), v, weight - 0.15, row.box))
                            )
                if candidates:
                    break
            if candidates:
                score, line = max(candidates, key=lambda c: (c[0], c[1].base or 0))
                line.confidence = min(score * row.score, 0.9)
                if rate not in best or best[rate].confidence < line.confidence:
                    best[rate] = line
            elif rate not in best:
                single = [a for a in amounts_in(row.text) if a > 0 and a != rate]
                if len(single) == 1 and single[0] < 1000:
                    best[rate] = VatLine(rate, None, single[0], 0.3 * row.score, row.box)
    return sorted(best.values(), key=lambda v: v.rate, reverse=True)


def reconcile(total: Field, total_candidates: list[Decimal], lines: list[VatLine]) -> None:
    """Cross-check total and VAT lines; adjust confidences in place."""
    if total.value is not None and len(lines) == 1:
        ln, t = lines[0], Decimal(total.value)
        # Only the VAT amount is printed, or the "base" is the total incl. VAT.
        if (
            ln.vat is not None
            and (ln.base is None or ln.base == t)
            and t > ln.vat
            and _vat_ok(t - ln.vat, ln.vat, ln.rate)
        ):
            ln.base = t - ln.vat
            ln.confidence = max(ln.confidence, 0.5)
    complete = [ln for ln in lines if ln.base is not None and ln.vat is not None]
    if not complete or len(complete) != len(lines):
        if total.value is not None and lines:
            total.confidence = max(total.confidence - 0.1, 0.05)
        return
    bases = q(sum((ln.base or Decimal(0) for ln in complete), Decimal(0)))
    s = q(bases + sum((ln.vat or Decimal(0) for ln in complete), Decimal(0)))
    if total.value is not None and Decimal(total.value) == bases and s != bases:
        # Summary row "HT  TVA  TTC" where the TTC column was not read.
        total.value, total.confidence, total.method = str(s), 0.7, "computed"
        return
    if total.value is not None and abs(s - Decimal(total.value)) <= Decimal("0.02"):
        # Base x rate = VAT and base + VAT = total: three amounts that agree.
        total.confidence = min(max(total.confidence + 0.25, 0.8), 0.97)
        for ln in lines:
            ln.confidence = min(ln.confidence + 0.2, 0.95)
    elif s in total_candidates or total.value is None or total.confidence < 0.5:
        total.value = str(s)
        total.confidence = 0.75
        total.method = "computed"
        for ln in lines:
            ln.confidence = min(ln.confidence + 0.1, 0.9)
    else:
        total.confidence = max(total.confidence - 0.25, 0.1)
        for ln in lines:
            ln.confidence = max(ln.confidence - 0.25, 0.1)


# ---------------------------------------------------------------------- items

# Rows that sum up rather than sell something: totals, VAT, payment, change.
_SUMMARY_ROW = re.compile(
    r"total|tva|\bvat\b|mwst|btw|\bnet\b|netto|base|\bht\b|htva|ttc|a payer|solde|rendu|"
    r"monnaie|change|paiement|payment|visa|master|maestro|bancontact|carte|card|cash|"
    r"especes|\beft\b|montant|brut|\d\s*%|remise globale"
)


_VOLUME = re.compile(r"volume|litre|\bltr\b")

# Fuel volume rows quote the price per litre: "30,49 l x 1,764 EUR/l".
_UNIT_PRICE = re.compile(r"\d[.,]\d{3}\s*(?:eur|€)?\s*/")


def _adds_up(amounts: list[Decimal]) -> bool:
    if len(amounts) < 3:
        return False
    for a in amounts:
        for b in amounts:
            if a < b and q(a + b) in amounts:
                return True
            if float(a) in ALL_RATES and a != b and any(_vat_ok(b, v, a) for v in amounts):
                return True
    return False


def receipt_items(lines: list[OcrLine]) -> list[dict[str, Any]]:
    """The rows of one page that sell something, with their amount (last one on the
    row): what a person ticks to keep only the professional part of a receipt."""
    out = []
    label_above = False  # a "TOTAL" label whose value is printed on the next row
    for i, row in enumerate(group_rows(lines)):
        after_label, label_above = label_above, False
        if _SUMMARY_ROW.search(row.folded):
            label_above = not amounts_in(row.text)
            continue
        if after_label or _VOLUME.search(row.folded):
            continue
        amounts = amounts_in(row.text)
        if not amounts or amounts[-1] == 0 or _UNIT_PRICE.search(row.folded):
            continue
        if _adds_up(amounts):
            continue  # "53,26  8,02  61,28" or a VAT table row: a summary
        out.append({"row": i, "text": row.text[:120], "amount": str(amounts[-1]), "box": row.box})
    return out


# ----------------------------------------------------------------------- date

_MONTHS = {
    "jan": 1, "janv": 1, "janvier": 1, "january": 1, "januar": 1,
    "feb": 2, "fev": 2, "fevr": 2, "fevrier": 2, "february": 2, "februar": 2,
    "mar": 3, "mars": 3, "march": 3, "marz": 3,
    "apr": 4, "avr": 4, "avril": 4, "april": 4,
    "may": 5, "mai": 5,
    "jun": 6, "juin": 6, "june": 6, "juni": 6,
    "jul": 7, "juil": 7, "juillet": 7, "july": 7, "juli": 7,
    "aug": 8, "aout": 8, "august": 8,
    "sep": 9, "sept": 9, "septembre": 9, "september": 9,
    "oct": 10, "octobre": 10, "october": 10, "okt": 10, "oktober": 10,
    "nov": 11, "novembre": 11, "november": 11,
    "dec": 12, "decembre": 12, "december": 12, "dez": 12, "dezember": 12,
}  # fmt: skip
_DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})\s?[./-]\s?(\d{1,2})\s?[./-]\s?(\d{4}|\d{2})(?![\d])")
_DATE_ISO = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)")
_DATE_TXT_DMY = re.compile(r"(?<!\d)(\d{1,2})(?:er)?\s+([a-z]{3,9})\.?\s+(20\d{2})")
_DATE_TXT_MDY = re.compile(r"\b([a-z]{3,9})\.?\s+(\d{1,2}),?\s+(20\d{2})")
_DATE_GOOD = re.compile(
    r"date|datum|le\b|edite|facture|document|issue|emission|heure|constat|extrait|recu"
)
_DATE_BAD = re.compile(
    r"echeance|due|expir|valable|immatr|livraison|prelever|preleve|naissance|"
    r"jusqu|validite|\bau\b|period"
)


def _mkdate(d: int, m: int, y: int) -> date | None:
    if y < 100:
        y += 2000
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _dates_in(folded: str) -> list[date]:
    out = []
    for m in _DATE_ISO.finditer(folded):
        dt = _mkdate(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if dt:
            out.append(dt)
    for m in _DATE_NUM.finditer(folded):
        dt = _mkdate(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt:
            out.append(dt)
    for m in _DATE_TXT_DMY.finditer(folded):
        mo = _MONTHS.get(m.group(2))
        if mo and (dt := _mkdate(int(m.group(1)), mo, int(m.group(3)))):
            out.append(dt)
    for m in _DATE_TXT_MDY.finditer(folded):
        mo = _MONTHS.get(m.group(1))
        if mo and (dt := _mkdate(int(m.group(2)), mo, int(m.group(3)))):
            out.append(dt)
    return out


def extract_date(rows: list[Row], today: date) -> Field:
    scores: dict[date, float] = {}
    boxes: dict[date, Box] = {}
    count: dict[date, int] = defaultdict(int)
    for i, row in enumerate(rows):
        t = row.folded
        prev = rows[i - 1].folded if i else ""
        for dt in _dates_in(t):
            if not (date(2015, 1, 1) <= dt <= today + timedelta(days=1)):
                continue
            s = 0.65
            if _DATE_GOOD.search(t) or _DATE_GOOD.search(prev):
                s += 0.2
            if _DATE_BAD.search(t) or (_DATE_BAD.search(prev) and not _DATE_GOOD.search(t)):
                s -= 0.3
            s *= row.score
            count[dt] += 1
            if s > scores.get(dt, -1):
                scores[dt] = s
                boxes[dt] = row.box
    if not scores:
        return Field(None, 0.0)
    final = {dt: s + 0.1 * min(count[dt] - 1, 2) for dt, s in scores.items()}
    best = max(final, key=lambda dt: (final[dt], -boxes[dt][1]))
    conf = final[best]
    if len(final) > 1:
        runner_up = sorted(final.values())[-2]
        if final[best] - runner_up < 0.1:
            conf -= 0.15  # two plausible dates: ask
    return Field(best.isoformat(), max(min(conf, 0.95), 0.05), "rule", boxes[best])


# ------------------------------------------------------------------ VAT number

_VAT = re.compile(r"\b(LU|BE|FR)\s*[:.]?\s*([0-9A-Z]{2}[\d\s.]*\d)")
_VAT_DIGITS = {"LU": (8,), "BE": (9, 10), "FR": (11,)}
_VAT_LABEL = re.compile(r"tva|vat|btw|mwst|ust|steuer|identification|gesellschaft|societe")
_VAT_SECONDARY = re.compile(r"station|bill to|client|customer|facturation")


def vat_candidates(rows: list[Row]) -> list[tuple[str, Row]]:
    out = []
    for row in rows:
        for m in _VAT.finditer(row.text.upper()):
            country = m.group(1)
            digits = re.sub(r"[\s.]", "", m.group(2))
            if len(digits) not in _VAT_DIGITS[country]:
                continue  # IBAN, phone number...
            vat = country + digits
            if valid_vat_number(vat):
                out.append((vat, row))
    return out


def extract_supplier_vat(rows: list[Row], ctx: Context) -> Field:
    found = [(v, r) for v, r in vat_candidates(rows) if v not in ctx.own_vat_numbers]
    if not found:
        return Field(None, 0.0)

    def rank(item: tuple[str, Row]) -> float:
        t = item[1].folded
        return (0.1 if _VAT_LABEL.search(t) else 0.0) - (0.2 if _VAT_SECONDARY.search(t) else 0.0)

    vat, row = max(found, key=rank)
    conf = 0.85 * row.score + rank((vat, row))
    if len({v for v, _ in found}) > 1:
        conf -= 0.15  # several numbers on the page: ask
    return Field(vat, max(min(conf, 0.97), 0.1), "rule", row.box)


# --------------------------------------------------------------- supplier name

_NAME_SKIP = re.compile(
    r"^(ticket|client|facture|invoice|recu|justificatif|quittance|copie|approuve|transaction|"
    r"shop|snop|&\s*go|&90|\d+\s*d.?lhaize|delhaize|we're drivers|note d'honoraires|merci|"
    r"bienvenue|welcome|"
    r"restaurant|restaurant japonais|resto|bill to|facturation|page)\b|"
    r"\d{4,}|rue|route|avenue|place|boulevard|\bbd\b|tel|fax|@|www|http|tva|vat|"
    r"\bl-\d{4}|\b\d{4}\s+[a-z]"
)


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(s))


_LEGAL_FORM = re.compile(
    r"\b(s\.?a\.?r\.?l\.?|sarl|s\.?a\.?|s\.?a r\.?l\.?|sprl|srl|gmbh|ag|pbc|inc|ltd|llc|"
    r"sas|bv|nv)\b"
)


def extract_supplier_name(rows: list[Row], ctx: Context) -> Field:
    """Best guess from the header: large print or a legal form, not an address or noise."""
    own = {_norm_name(n) for n in ctx.own_names}
    candidates: list[tuple[float, Row]] = []
    for idx, row in enumerate(rows):
        if row.box[1] > 0.4:
            break
        t = row.folded.strip()
        letters = sum(c.isalpha() for c in t)
        if letters < 4 or _NAME_SKIP.search(t) or row.score < 0.8:
            continue
        if any(o and o in _norm_name(t) for o in own):
            continue
        height = max(ln.height for ln in row.lines)
        score = height * 20 + (0.5 if _LEGAL_FORM.search(t) else 0.0) - idx * 0.02
        candidates.append((score, row))
    if not candidates:
        return Field(None, 0.0)
    _, row = max(candidates, key=lambda c: c[0])
    return Field(row.text.strip(" -*|:\"'"), 0.45 * row.score, "rule", row.box)


def match_supplier(rows: list[Row], vat: Field, ctx: Context) -> SupplierHint | None:
    if vat.value:
        for s in ctx.suppliers:
            if s.vat_number == vat.value:
                return s
    header = _norm_name(" ".join(r.text for r in rows if r.box[1] < 0.35))
    for s in ctx.suppliers:
        n = _norm_name(s.name)
        if len(n) >= 4 and n in header:
            return s
    return None


# ------------------------------------------------------------------ doc number

_DOCNUM = re.compile(
    r"(?:re[cç]u\s*n[o°]\.?|facture\s*(?:n[°o]\.?\s*)?(?=[-–:\s]*[a-z/\-]*\d)|"
    r"invoice\s*(?:number|no\.?)|ticket\s*(?:#|n[°o]\.?)|n[°o]\.?\s*(?:de\s*)?(?:ticket|facture)|"
    r"no\.?\s*ticket|beleg-?nr\.?|r[ée]f[ée]rence\s*:|ticket\s*:?\s*(?=\d))\s*[:#\-–]?\s*"
    r"([A-Z0-9][A-Z0-9/\-]{1,})",
    re.IGNORECASE,
)
_DOCNUM_LABEL = re.compile(
    r"^(n[°o]\s*document|document\s*n[°o]|invoice number|n[°o]\s*facture|r[ée]f[ée]rence|"
    r"justificatif\s*de\s*paiement)\s*:?$",
    re.IGNORECASE,
)


def extract_doc_number(rows: list[Row]) -> Field:
    for row in rows:
        text = _DATE_NUM.sub(" ", row.text)
        m = _DOCNUM.search(text)
        if m and any(c.isdigit() for c in m.group(1)):
            return Field(m.group(1).rstrip(".-"), 0.6 * row.score, "rule", row.box)
    # Table header cell with the value in the same column underneath
    # ("N° Document" / "2602915", "Référence" / "ELEZ250652949").
    for i, row in enumerate(rows):
        for label in row.lines:
            if not _DOCNUM_LABEL.match(label.text.strip()):
                continue
            for below in rows[i + 1 : i + 3]:
                for ln in below.lines:
                    overlap = min(ln.box[2], label.box[2]) - max(ln.box[0], label.box[0])
                    tok = re.fullmatch(r"[A-Z0-9][A-Z0-9/\-]{2,}", ln.text.replace(" ", ""))
                    if overlap > 0 and tok and any(c.isdigit() for c in tok.group(0)):
                        return Field(tok.group(0), 0.5 * ln.score, "rule", ln.box)
    return Field(None, 0.0)


# ------------------------------------------------------ type, payment, currency


def _archive_type(text: str) -> str | None:
    """Records, told apart by their title. An invoice that mentions one (a fiduciary's fee
    for the annual accounts, an insurance "contrat") is still an invoice."""
    if re.search(r"facture|invoice|honoraires|ticket de caisse", text):
        return None
    if re.search(
        r"declaration (pour l.|de l.|d.)?impot|declaration fiscale|declaration (de )?(la )?tva|"
        r"declaration.{0,40}modele (100|500)",
        text,
    ):
        return "tax_return"
    if re.search(
        r"bilan (au|de l.exercice|annuel|comptable)|comptes annuels|"
        r"compte de profits et pertes|compte de resultat",
        text,
    ):
        return "annual_accounts"
    if re.search(
        r"contrat de (bail|travail|prestation|service|location|pret|maintenance)|"
        r"entre les soussignes|il a ete convenu",
        text,
    ):
        return "contract"
    return None


def _payslip_title(text: str) -> bool:
    """A payslip's title and its amounts. "Fiches de salaire" (plural) is what a fiduciary
    bills for preparing them."""
    return bool(
        re.search(r"(fiche|bulletin) de (salaire|paie)(?!s)", text)
        and re.search(r"salaire (brut|net)|net a payer", text)
    )


def extract_doc_type(text: str) -> Field:
    # The title first: a payslip may mention the "contrat de travail". The account line
    # last: annual accounts list the debts to the staff too.
    if _payslip_title(text):
        return Field("payslip", 0.8)
    if archive := _archive_type(text):
        return Field(archive, 0.7)
    if _SALARY_DEBT.search(text):
        return Field("payslip", 0.7)
    if re.search(r"police", text) and re.search(r"infraction|constat|amende", text):
        return Field("fine", 0.85)
    if re.search(r"note de credit|credit note|facture d'avoir|\bavoir\b|gutschrift", text):
        return Field("credit_note", 0.7)
    if re.search(r"extrait de compte|releve de compte|cotisations employeur", text):
        return Field("statement", 0.75)
    if re.search(
        r"facture[ \t]*(-|n[°o]|#|fac|\d)|invoice|note d'honoraires|date d'echeance|bill to|"
        r"facturation|date facture|ticket de caisse",
        text,
    ):
        return Field("invoice", 0.7)
    if re.search(r"quittance|cardholder copy|ticket client", text) and not re.search(
        r"tva|mwst|vat|net", text
    ):
        return Field("card_slip", 0.5)
    return Field("receipt", 0.6)


def extract_payment(text: str) -> Field:
    for pattern, value, conf in (
        (r"payconiq", "payconiq", 0.75),
        (r"domiciliation|prelev", "direct_debit", 0.75),
        (r"visa|mastercard|maestro|bancontact|contactless|sans contact|carte|card|\bcb\b|\beft\b",
         "card", 0.75),
        (r"especes|cash|bar\b", "cash", 0.6),
        (r"virement|sur ce compte|iban|communication de paiement", "bank_transfer", 0.6),
    ):  # fmt: skip
        if re.search(pattern, text):
            return Field(value, conf)
    return Field(None, 0.0)


# Masked card number on the payment slip: "494036******4810", "XXXXXXXXXXXX4810",
# "**** **** **** 4810".
_CARD = re.compile(r"(?:[\dX*•]{2,6}[\s-]?)?(?:[X*•][\s-]?){4,}(\d{4})(?!\d)", re.IGNORECASE)


_CARD_NOT = re.compile(r"merchant|commer|terminal|\b(?:t|m)?id\b|stan|autor|iban|compte")


def extract_card(rows: list[Row]) -> Field:
    for row in rows:
        if _CARD_NOT.search(row.folded):
            continue
        m = _CARD.search(row.text)
        if m:
            return Field(m.group(1), 0.9 * row.score, "rule", row.box)
    return Field(None, 0.0)


def extract_paid_by(card: Field, payment: Field, ctx: Context) -> Field:
    """The company or the person: from the cards already seen, else a guess from cash."""
    if card.value and card.value in ctx.cards:
        return Field(ctx.cards[card.value], 0.95, "memory")
    if payment.value == "cash":
        return Field("personal", 0.6)  # out of one's pocket, unless there is a petty cash
    return Field(None, 0.0)


def extract_currency(text: str) -> Field:
    if re.search(r"€|\beur\b|euro", text):
        return Field("EUR", 0.95)
    if re.search(r"\bchf\b", text):
        return Field("CHF", 0.8)
    if re.search(r"\$|\busd\b", text):
        return Field("USD", 0.7)
    return Field("EUR", 0.6)


# The amount of a salary document is what is owed to the employee (PCN account 4714), which
# is also what the transfer pays: not the gross salary, not the total cost.
_SALARY_DEBT = re.compile(
    r"(?<!\d)4714\d*\b.*personnel|dettes? envers (le|les) (personnel|salaries)"
)
_SALARY_ACCOUNT = re.compile(r"^\W*4714\d*\b|dettes? envers (le|les) (personnel|salaries)")
_SALARY_NET = re.compile(r"net a payer|salaire net")


def salary_total(rows: list[Row]) -> tuple[Field | None, list[Decimal]]:
    """The amount on the 4714 line, else the net to pay, and the other amounts found there
    (one per page or employee: a person picks)."""
    for pattern, confidence in ((_SALARY_ACCOUNT, 0.85), (_SALARY_NET, 0.75)):
        found = [
            (max(values), row)
            for row in rows
            if pattern.search(row.folded)
            and (values := [abs(a) for a in amounts_in(row.text) if a != 0])
        ]
        if found:
            value, row = found[0]
            others = sorted({v for v, _ in found} - {value})
            if others:
                confidence = 0.5  # several employees or months: a person picks
            return Field(str(value), confidence, "rule", row.box), others
    return None, []


def extract_category(text: str, doc_type: str | None, hint: SupplierHint | None) -> Field:
    if hint and hint.category:
        return Field(hint.category, 0.88, "memory")
    if doc_type == "payslip":
        return Field("salary", 0.85)
    if doc_type == "fine":
        return Field("fines", 0.85)
    if _SALARY_DEBT.search(text):
        return Field("salary", 0.85)
    # A payslip names the social charges it withholds: its title and its amounts decide.
    if _payslip_title(text):
        return Field("salary", 0.8)
    if doc_type == "statement" and re.search(r"ccss|cotisation", text):
        return Field("social_charges", 0.8)
    scores = {}
    for cat in CATEGORIES:
        hits = sum(1 for kw in cat.keywords if re.search(rf"(?<![a-z]){re.escape(kw)}", text))
        if hits:
            scores[cat.key] = hits
    if not scores:
        return Field("other", 0.2)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, hits = ranked[0]
    margin = hits - (ranked[1][1] if len(ranked) > 1 else 0)
    conf = min(0.45 + 0.08 * hits + 0.07 * margin, 0.8)
    return Field(best, conf)


# ---------------------------------------------------------------------- main


def extract(lines: list[OcrLine], ctx: Context | None = None) -> Extraction:
    ctx = ctx or Context()
    rows = group_rows(lines)
    full = fold("\n".join(r.text for r in rows))

    total, total_candidates, alternatives = extract_total(rows)
    vat_lines = extract_vat_lines(rows)
    reverse = bool(REVERSE_CHARGE.search(full))
    if total.value is not None and (reverse or (not vat_lines and zero_vat_stated(full))):
        vat_lines = [VatLine(Decimal(0), Decimal(total.value), Decimal(0), 0.7)]
    reconcile(total, total_candidates, vat_lines)

    supplier_vat = extract_supplier_vat(rows, ctx)
    hint = match_supplier(rows, supplier_vat, ctx)
    if hint:
        supplier_name = Field(hint.name, 0.9 if supplier_vat.value else 0.75, "memory")
        if not supplier_vat.value and hint.vat_number:
            supplier_vat = Field(hint.vat_number, 0.7, "memory")
    else:
        supplier_name = extract_supplier_name(rows, ctx)

    doc_type = extract_doc_type(full)
    payment = extract_payment(full)
    card = extract_card(rows)
    category = extract_category(full, doc_type.value, hint)
    if category.value == "salary":
        salary, others = salary_total(rows)
        if salary is not None:
            total, alternatives = salary, others
        vat_lines = []  # a salary carries no VAT
    if doc_type.value in ARCHIVE_TYPES:
        # No amount to pay, no expense category: a balance sheet total would only mislead.
        total, category, vat_lines = Field(None, 0.0), Field(None, 0.0), []
    fields = {
        "doc_type": doc_type,
        "supplier_name": supplier_name,
        "supplier_vat": supplier_vat,
        "date": extract_date(rows, ctx.today),
        "doc_number": extract_doc_number(rows),
        "total": total,
        "currency": extract_currency(full),
        "payment_method": payment,
        "category": category,
        "card": card,
        "paid_by": extract_paid_by(card, payment, ctx),
    }
    # Strong totals that disagree (one per page, several salaries) and no VAT cross-check
    # that settles them: the reader keeps one and says so, so a person can look.
    if (
        alternatives
        and total.value is not None
        and total.confidence < 0.8
        and total.method == "rule"
    ):
        total.confidence = min(total.confidence, 0.6)
        fields["total_alternatives"] = Field(
            ", ".join(str(a) for a in alternatives), 0.6, "rule", total.box
        )
    return Extraction(fields, vat_lines)
