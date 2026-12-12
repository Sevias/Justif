"""Everything that depends on how Odoo names things, in one place.

PROVISIONAL: the column names below are Odoo's usual technical names for
res.partner and account.move, not yet checked against an export from the user's own
database. Once a sample export of a vendor bill is available, fix them here only.
"""

import hashlib
import unicodedata
import uuid

COLUMNS_VERIFIED = False

PARTNER_COLUMNS = ("id", "name", "vat", "country_id/id", "company_type", "supplier_rank")

MOVE_COLUMNS = (
    "id",
    "move_type",
    "partner_id/id",
    "invoice_date",
    "date",
    "ref",
    "currency_id",
    "journal_id",
    "narration",
    "invoice_line_ids/id",
    "invoice_line_ids/name",
    "invoice_line_ids/account_id",
    "invoice_line_ids/quantity",
    "invoice_line_ids/price_unit",
    "invoice_line_ids/tax_ids",
)

MOVE_TYPES = {"invoice": "in_invoice", "credit_note": "in_refund"}

EU_COUNTRIES = frozenset(
    [
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
    ]
)


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def country_of_vat(vat: str | None) -> str:
    """ISO country from the VAT prefix ("EL" is Greece's VAT prefix); "" when unknown."""
    if not vat or len(vat) < 3 or not vat[:2].isalpha():
        return ""
    prefix = vat[:2].upper()
    return "GR" if prefix == "EL" else prefix


def supplier_key(vat: str | None, name: str) -> str:
    basis = (vat or "").replace(" ", "").upper() or " ".join(fold(name).split())
    return hashlib.sha256(basis.encode()).hexdigest()[:12]


def partner_xmlid(key: str) -> str:
    return f"justif_partner_{key}"


def move_xmlid(document_id: uuid.UUID) -> str:
    return f"justif_move_{document_id.hex}"


def line_xmlid(document_id: uuid.UUID, n: int) -> str:
    return f"{move_xmlid(document_id)}_l{n}"


def country_xmlid(iso: str) -> str:
    return f"base.{iso.lower()}" if iso else ""
