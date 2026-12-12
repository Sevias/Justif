"""Bank and card statement files -> movements.

- CAMT.053: the ISO 20022 XML statement European banks export (BIL included).
- CSV: header detected by keywords (FR/EN/DE), one signed amount column or
  separate debit/credit columns, decimal comma or point.
- Card statement PDF: the text layer of the issuer's monthly statement; one
  movement per line that starts with a date and ends with an amount.
Amounts: negative = money out of the account (or spent on the card).
"""

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import Element

from defusedxml import ElementTree


class StatementError(ValueError):
    pass


@dataclass
class ParsedTransaction:
    booking_date: date
    amount: Decimal
    description: str
    value_date: date | None = None
    currency: str = "EUR"
    counterparty: str | None = None
    card_last4: str | None = None


@dataclass
class ParsedStatement:
    format: str
    transactions: list[ParsedTransaction] = field(default_factory=list)
    iban: str | None = None
    last4: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    total: Decimal | None = None  # card statement: amount debited from the bank


# ------------------------------------------------------------------ detection


def detect_format(data: bytes) -> str | None:
    """camt053 / csv for files the API can tell apart; PDFs are checked by the worker."""
    head = data[:4096].lstrip(b"\xef\xbb\xbf \r\n\t")
    if head.startswith(b"<?xml") or head.startswith(b"<Document"):
        return "camt053" if b"camt.053" in data[:4096] else None
    if data[:5] == b"%PDF-":
        return None
    try:
        text = _decode(data[:8192])
    except StatementError:
        return None
    # Some exports put a few title lines above the header.
    if any(_header_columns(line) for line in text.splitlines()[:15]):
        return "csv"
    return None


# --------------------------------------------------------------------- shared

_CARD_IN_TEXT = re.compile(
    r"(?:(?:\*|x|X|•){2,}\s?|carte\s*(?:n[°o.]?\s*)?|card\s*(?:no\.?\s*)?)(\d{4})\b", re.IGNORECASE
)


def card_in(text: str) -> str | None:
    m = _CARD_IN_TEXT.search(text)
    return m.group(1) if m else None


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise StatementError("Encodage du fichier non reconnu")


def parse_amount(raw: str) -> Decimal | None:
    s = raw.strip().replace(" ", "").replace(" ", "").replace("'", "").replace("EUR", "")
    s = s.replace("€", "")
    neg = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-+()")
    if not s:
        return None
    if "," in s and "." in s:  # 1.234,56 or 1,234.56: the last separator is decimal
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


_DATE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2}|\d{4})$")


def parse_date(raw: str) -> date | None:
    s = raw.strip()
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s[:10])
        m = _DATE.match(s)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return date(y + 2000 if y < 100 else y, mo, d)
    except ValueError:
        return None
    return None


# -------------------------------------------------------------------- CAMT.053


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el: Element, path: str) -> Element | None:
    """Namespace-agnostic child lookup: "Bal/Amt"."""
    cur = el
    for part in path.split("/"):
        nxt = None
        for child in cur:
            if _local(child.tag) == part:
                nxt = child
                break
        if nxt is None:
            return None
        cur = nxt
    return cur


def _findall(el: Element, name: str) -> list[Element]:
    return [c for c in el.iter() if _local(c.tag) == name]


def _text(el: Element, path: str) -> str | None:
    found = _find(el, path)
    text = found.text if found is not None else None
    return text.strip() if text else None


def parse_camt053(data: bytes) -> ParsedStatement:
    try:
        root = ElementTree.fromstring(data)
    except Exception as e:
        raise StatementError("Fichier CAMT.053 illisible") from e
    stmts = _findall(root, "Stmt")
    if not stmts:
        raise StatementError("Aucun relevé dans ce fichier CAMT.053")
    out = ParsedStatement("camt053")
    for stmt in stmts:
        out.iban = out.iban or _text(stmt, "Acct/Id/IBAN")
        start, end = _text(stmt, "FrToDt/FrDtTm"), _text(stmt, "FrToDt/ToDtTm")
        if start and (d := parse_date(start)):
            out.period_start = min(filter(None, [out.period_start, d]))
        if end and (d := parse_date(end)):
            out.period_end = max(filter(None, [out.period_end, d]))
        for entry in [c for c in stmt if _local(c.tag) == "Ntry"]:
            amount_el = _find(entry, "Amt")
            raw = amount_el.text if amount_el is not None else None
            booked = _text(entry, "BookgDt/Dt") or _text(entry, "BookgDt/DtTm")
            if raw is None or booked is None:
                continue
            amount = Decimal(raw.strip())
            if _text(entry, "CdtDbtInd") == "DBIT":
                amount = -amount
            currency = amount_el.get("Ccy", "EUR") if amount_el is not None else "EUR"
            # The other party: the creditor of a payment, the debtor of an income.
            role = "Cdtr" if amount < 0 else "Dbtr"
            party = _text(entry, f"NtryDtls/TxDtls/RltdPties/{role}/Nm") or _text(
                entry, f"NtryDtls/TxDtls/RltdPties/{role}/Pty/Nm"
            )
            parts = [_text(entry, "AddtlNtryInf"), *[u.text for u in _findall(entry, "Ustrd")]]
            description = " · ".join(dict.fromkeys(p.strip() for p in parts if p and p.strip()))
            value = _text(entry, "ValDt/Dt")
            out.transactions.append(
                ParsedTransaction(
                    booking_date=parse_date(booked) or date.min,
                    value_date=parse_date(value) if value else None,
                    amount=amount,
                    currency=currency,
                    description=description[:1000],
                    counterparty=party[:200] if party else None,
                    card_last4=card_in(description),
                )
            )
    _fill_period(out)
    return out


# ------------------------------------------------------------------------ CSV

_COLS = {
    "date": re.compile(
        r"^(date|date comptable|date d.?op[ée]ration|buchungsdatum|booking date|"
        r"transaction date|date op)"
    ),
    "value_date": re.compile(r"^(date valeur|date de valeur|valuta|value date)"),
    "amount": re.compile(r"^(montant|amount|betrag|somme)"),
    "debit": re.compile(r"^(d[ée]bit|soll|withdrawal)"),
    "credit": re.compile(r"^(cr[ée]dit|haben|deposit)"),
    "description": re.compile(
        r"^(libell[ée]|description|communication|d[ée]tail|verwendungszweck|texte|motif|"
        r"op[ée]ration|message)"
    ),
    # BILnet: "Name" is the kind of movement ("Monthly Visa payment"), not a person.
    "label": re.compile(r"^(name|type|nature)$"),
    "counterparty": re.compile(
        r"^(contrepartie|b[ée]n[ée]ficiaire|nom|counterparty|payee|empf[äa]nger)"
    ),
    "currency": re.compile(r"^(devise|currency|w[äa]hrung)"),
}


_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")


def _iban_in(text: str) -> str | None:
    """The first valid IBAN (checksum) in free text, spaces removed."""
    for m in _IBAN.finditer(text):
        iban = m.group(0).replace(" ", "")
        digits = "".join(str(int(c, 36)) for c in iban[4:] + iban[:4])
        if int(digits) % 97 == 1:
            return iban
    return None


def _sniff_delimiter(line: str) -> str:
    return max(";,\t|", key=line.count)


def _header_columns(line: str) -> dict[str, int] | None:
    cells = [c.strip().strip('"').lower() for c in line.split(_sniff_delimiter(line))]
    cols: dict[str, int] = {}
    for i, cell in enumerate(cells):
        for key, rx in _COLS.items():
            if key not in cols and rx.search(cell):
                cols[key] = i
                break
    has_amount = "amount" in cols or ("debit" in cols and "credit" in cols)
    return cols if "date" in cols and has_amount else None


def parse_csv(data: bytes) -> ParsedStatement:
    text = _decode(data)
    lines = text.splitlines()
    # Some exports put a few title lines above the header.
    found = next(
        ((i, c) for i, line in enumerate(lines[:15]) if (c := _header_columns(line))), None
    )
    if found is None:
        raise StatementError("En-tête CSV non reconnu (colonnes date et montant attendues)")
    start, cols = found
    delimiter = _sniff_delimiter(lines[start])
    # The account is often named in the title lines ("LU29 0024 ... Current account").
    iban = _iban_in("\n".join(lines[:start]))
    reader = csv.reader(io.StringIO("\n".join(lines[start + 1 :])), delimiter=delimiter)
    out = ParsedStatement("csv", iban=iban)
    for cells in reader:

        def get(key: str, cells: list[str] = cells) -> str:
            i = cols.get(key)
            return cells[i].strip() if i is not None and i < len(cells) else ""

        booked = parse_date(get("date"))
        if booked is None:
            continue
        if "amount" in cols:
            amount = parse_amount(get("amount"))
        else:
            debit, credit = parse_amount(get("debit")), parse_amount(get("credit"))
            amount = (credit or Decimal(0)) - abs(debit or Decimal(0))
        if amount is None:
            continue
        description = " · ".join(x for x in (get("label"), get("description")) if x)
        out.transactions.append(
            ParsedTransaction(
                booking_date=booked,
                value_date=parse_date(get("value_date")),
                amount=amount,
                currency=(get("currency") or "EUR")[:3].upper(),
                description=description[:1000],
                counterparty=get("counterparty")[:200] or None,
                card_last4=card_in(description),
            )
        )
    if not out.transactions:
        raise StatementError("Aucun mouvement lisible dans ce CSV")
    _fill_period(out)
    return out


# ------------------------------------------------------------ card statement

_STATEMENT_WORDS = re.compile(
    r"relev[ée]|d[ée]compte|statement|extrait de compte|kontoauszug|abrechnung", re.IGNORECASE
)
_CARD_WORDS = re.compile(r"visa|mastercard|master card|amex|american express|carte", re.IGNORECASE)
_LINE = re.compile(
    r"^\s*(?P<d1>\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?)\s+"
    r"(?:(?P<d2>\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?)\s+)?"
    r"(?P<desc>.*?\S)\s+"
    # BIL prints "- 58,40" (sign apart) in older statements, "-58,40" in newer ones.
    r"(?P<amount>[-+]?\s?\d{1,3}(?:[ .' ]?\d{3})*[.,]\d{2})\s*(?P<sign>CR|DB|-|\+)?\s*$",
    re.IGNORECASE,
)
# Not purchases: carried-over balances and totals printed like a dated line.
_NOT_A_PURCHASE = re.compile(
    r"^(report|solde pr[ée]c[ée]dent|previous balance|total (?:des|du|of|[àa])\b)", re.IGNORECASE
)
_TOTAL = re.compile(
    r"montant (?:total )?(?:à|a) (?:d[ée]biter|payer)|total (?:du |à |a )?(?:d[ée]bit|relev[ée])|"
    r"solde (?:à|a) payer|nouveau solde|amount due|new balance|total (?:à|a) payer",
    re.IGNORECASE,
)
# BIL / Worldline: "Le montant de 279,91 EUR sera débité en date du 02/10/2026 du compte
# IBAN LU29 0024 ..." (or "sera crédité ... sur le compte" when refunds exceed purchases).
_SETTLEMENT = re.compile(
    r"montant de\s+(?P<amount>\d[\d .'\u00a0]*[.,]\d{2})\s*EUR\s+sera\s+"
    r"(?P<way>d[ée]bit[ée]|cr[ée]dit[ée])\b"
    r"(?:[^\n]*?IBAN\s+(?P<iban>[A-Z]{2}\d{2}[A-Z0-9 ]{11,40}))?",
    re.IGNORECASE,
)
# One monthly statement; a file downloaded for several months repeats it.
_STATEMENT_START = re.compile(
    r"relev[ée] global de carte(?:\(s\)|s)? au (\d{1,2}/\d{1,2}/\d{4})", re.IGNORECASE
)
# "Mouvements de la carte BIL VISA Business N° 4940 3627 0483 4810": only the last 4 are kept.
_CARD_SECTION = re.compile(
    r"\b(?:carte|card)\b[^\n]*?\bN[°o]\.?\s*(?:\d{4}[ ]?){3}(\d{4})\b", re.IGNORECASE
)
# "STRIKINGLY 60,77 USD" then "(0,920026)" then "- 55,91": the EUR amount comes later.
_FOREIGN_END = re.compile(r"\d[.,]\d{2}\s+[A-Z]{3}\s*$")
_AMOUNT_ONLY = re.compile(r"^\s*(?:\([\d.,]+\)\s*)?[-+]?\s?\d{1,3}(?:[ .' ]?\d{3})*[.,]\d{2}\s*$")
# An amount, not a date: "05.12.2026" is not 5.12.
_MONEY = re.compile(r"(?<![\d./])\d{1,3}(?:[ .'\u00a0]?\d{3})*[.,]\d{2}(?![\d./])")
_PERIOD_DATE = re.compile(r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b")


def looks_like_card_statement(text: str) -> bool:
    if not (_STATEMENT_WORDS.search(text) and _CARD_WORDS.search(text)):
        return False
    return sum(1 for ln in _joined_lines(text) if _LINE.match(ln)) >= 2


def parse_card_statements(text: str) -> list[ParsedStatement]:
    """Every monthly statement in the text: issuers let you download several months as one
    PDF, and each month is debited from the bank on its own."""
    starts = [m.start() for m in _STATEMENT_START.finditer(text)]
    if len(starts) <= 1:
        return [parse_card_statement(text)]
    negative = _purchases_negative(text)  # one convention for the whole file
    out = []
    for a, b in zip(starts, [*starts[1:], len(text)], strict=True):
        try:
            out.append(parse_card_statement(text[a:b], negative))
        except StatementError:
            continue  # a month without movements
    if not out:
        raise StatementError("Aucun mouvement reconnu dans ce relevé de carte")
    return out


def _joined_lines(text: str) -> list[str]:
    """Lines, with a foreign-currency purchase joined to its EUR amount further down."""
    lines = text.splitlines()
    out, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if _FOREIGN_END.search(ln) and re.match(r"^\s*\d{1,2}[./-]\d{1,2}", ln):
            for j in range(i + 1, min(i + 4, len(lines))):
                if _AMOUNT_ONLY.match(lines[j]):
                    ln = " ".join([ln, *(x.strip() for x in lines[i + 1 : j + 1])])
                    i = j
                    break
        out.append(ln)
        i += 1
    return out


def _purchases_negative(text: str) -> bool:
    """Most issuers list purchases as positive amounts and mark credits; BIL prints
    purchases negative and credits with "+", as the bank does."""
    signs = [m.group("amount").lstrip()[:1] for ln in _joined_lines(text) if (m := _LINE.match(ln))]
    return "+" in signs or signs.count("-") > len(signs) / 2


def parse_card_statement(text: str, purchases_negative: bool | None = None) -> ParsedStatement:
    out = ParsedStatement("card_pdf")
    sections = _CARD_SECTION.findall(text)
    # A statement that spans a card renewal lists both; the bank debit names the new one.
    out.last4 = sections[-1] if sections else card_in(text)
    if m := _STATEMENT_START.search(text):
        out.period_end = parse_date(m.group(1))
    dates = [d for d in (parse_date(m) for m in _PERIOD_DATE.findall(text)) if d]
    year = max(dates).year if dates else date.today().year
    latest = max(dates) if dates else None
    rows: list[tuple[date, Decimal, str, str | None, str | None]] = []
    card = sections[0] if sections else None
    for ln in _joined_lines(text):
        if sec := _CARD_SECTION.search(ln):
            card = sec.group(1)
        m = _LINE.match(ln)
        if not m:
            continue
        raw = m.group("d1")
        booked = parse_date(raw)
        if booked is None:  # "05.06" without a year
            parts = re.split(r"[./-]", raw)
            try:
                booked = date(year, int(parts[1]), int(parts[0]))
            except (ValueError, IndexError):
                continue
            if latest and booked > latest:  # December purchases on a January statement
                booked = booked.replace(year=year - 1)
        amount = parse_amount(m.group("amount"))
        desc = m.group("desc").strip()
        if amount is None or _NOT_A_PURCHASE.search(desc):
            continue
        rows.append((booked, amount, desc, (m.group("sign") or "").upper() or None, card))
    if purchases_negative is None:
        purchases_negative = _purchases_negative(text)
    for booked, amount, desc, sign, card in rows:
        if purchases_negative and sign is None:
            signed = amount
        else:
            credit = sign in ("CR", "+") or amount < 0
            signed = abs(amount) if credit else -abs(amount)
        out.transactions.append(
            ParsedTransaction(
                booking_date=booked, amount=signed, description=desc[:1000], card_last4=card
            )
        )
    if m := _SETTLEMENT.search(text):
        amount = parse_amount(m.group("amount"))
        if amount is not None:
            out.total = amount if m.group("way").lower().startswith("d") else -amount
        out.iban = _iban_in(m.group("iban") or "")
    if out.total is None:
        for ln in text.splitlines():
            if _TOTAL.search(ln) and (money := _MONEY.findall(ln)):
                out.total = parse_amount(money[-1])
                break
    if out.total is None and out.transactions:
        out.total = -sum((tx.amount for tx in out.transactions), Decimal(0))
    if not out.transactions:
        raise StatementError("Aucun mouvement reconnu dans ce relevé de carte")
    _fill_period(out)
    return out


def _fill_period(out: ParsedStatement) -> None:
    days = [t.booking_date for t in out.transactions if t.booking_date != date.min]
    if days:
        out.period_start = out.period_start or min(days)
        out.period_end = out.period_end or max(days)
