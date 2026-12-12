"""What an export would contain, computed without inventing anything.

A value the document does not show stays empty and is reported as an anomaly.
Only validated documents are exported.
"""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from justif_api.export import odoo
from justif_api.models import (
    Account,
    BankTransaction,
    Document,
    DocumentStatus,
    ExportBatch,
    ExportBatchDocument,
    ExportSettings,
    Organization,
    TransactionLink,
)
from justif_api.pipeline.rules import (
    ARCHIVE_TYPES,
    CATEGORIES,
    PAYMENT_METHODS,
    REVERSE_CHARGE,
)
from justif_api.split import amounts

CENT = Decimal("0.01")
TOLERANCE = Decimal("0.02")
LU_RATES = {Decimal(r) for r in ("0", "3", "8", "14", "17")}
ERROR, WARNING, INFO = "error", "warning", "info"
REGIMES = {
    "national": "National",
    "intracommunautaire": "Intracommunautaire",
    "hors_ue": "Hors UE",
    "autoliquidation": "Autoliquidation",
}


def rate_key(rate: Decimal) -> str:
    return format(rate.quantize(CENT), "f")


def _q(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Anomaly:
    code: str
    severity: str
    message: str


@dataclass
class PlanLine:
    name: str
    rate: Decimal | None
    base: Decimal  # excl. VAT, or the whole amount when no VAT detail is known
    vat: Decimal
    account: str
    tax: str


@dataclass
class PlanDoc:
    document_id: uuid.UUID
    supplier_name: str
    supplier_vat: str
    supplier_country: str
    supplier_key: str
    move_type: str
    doc_type: str
    date: date | None
    doc_number: str
    currency: str
    category: str
    category_label: str
    total: Decimal | None
    ht: Decimal | None
    vat: Decimal | None
    regime: str
    lines: list[PlanLine]
    payment: dict[str, str]
    anomalies: list[Anomaly] = field(default_factory=list)
    file_names: list[str] = field(default_factory=list)
    file_keys: list[str] = field(default_factory=list)
    sha256: str = ""
    source_filename: str = ""
    exported_at: str | None = None

    @property
    def blocked(self) -> bool:
        return any(a.severity == ERROR for a in self.anomalies)

    @property
    def sign(self) -> int:
        return -1 if self.move_type == "in_refund" else 1


@dataclass
class Plan:
    period_start: date
    period_end: date
    docs: list[PlanDoc]

    @property
    def exportable(self) -> list[PlanDoc]:
        return [d for d in self.docs if not d.blocked]

    def totals(self) -> dict[str, dict[str, str]]:
        """Per currency, credit notes counted negative. `sans_detail_tva` is the amount of
        documents whose VAT detail is unknown: it is in `ttc` but neither in `ht` nor `vat`."""
        acc: dict[str, dict[str, Decimal]] = defaultdict(
            lambda: {
                "ht": Decimal(0),
                "vat": Decimal(0),
                "ttc": Decimal(0),
                "sans_detail_tva": Decimal(0),
            }
        )
        for d in self.exportable:
            t = acc[d.currency or "EUR"]
            ttc = (d.total or Decimal(0)) * d.sign
            t["ttc"] += ttc
            if d.ht is None or d.vat is None:
                t["sans_detail_tva"] += ttc
            else:
                t["ht"] += d.ht * d.sign
                t["vat"] += d.vat * d.sign
        return {c: {k: format(v, "f") for k, v in t.items()} for c, t in acc.items()}

    def anomaly_counts(self) -> dict[str, int]:
        counts = {ERROR: 0, WARNING: 0, INFO: 0}
        for d in self.docs:
            for a in d.anomalies:
                counts[a.severity] += 1
        return counts


def get_settings(db: Session, organization_id: uuid.UUID) -> ExportSettings:
    settings = db.get(ExportSettings, organization_id)
    if settings is None:
        settings = ExportSettings(
            organization_id=organization_id, account_map={}, tax_map={}, journal=""
        )
    return settings


def _fields(doc: Document) -> dict[str, str]:
    return {f.name: f.value for f in doc.fields if f.value}


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _decimal(value: str | None) -> Decimal | None:
    try:
        return Decimal(value) if value else None
    except ArithmeticError:
        return None


def slug(text: str, limit: int = 40) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", odoo.fold(text)).strip("-")
    return text[:limit].strip("-")


def _extension(key: str, content_type: str | None) -> str:
    suffix = key.rsplit(".", 1)[-1].lower() if "." in key.rsplit("/", 1)[-1] else ""
    if suffix:
        return suffix
    return {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}.get(
        content_type or "", "bin"
    )


def _vat_details(doc: Document, total: Decimal) -> list[tuple[Decimal, Decimal, Decimal]] | None:
    """(rate, base, vat) of the exported part, or None when the VAT detail is unknown."""
    if doc.pro_split:
        return [
            (Decimal(v["rate"]), Decimal(v["base"]), Decimal(v["vat"]))
            for v in doc.pro_split.get("vat", [])
        ] or None
    lines = sorted(doc.vat_lines, key=lambda v: v.position)
    if not lines:
        return None
    if len(lines) == 1 and lines[0].base is None:
        v = lines[0].vat or Decimal(0)
        return [(lines[0].rate, _q(total - v), v)]
    if any(v.base is None or v.vat is None for v in lines):
        return None
    return [(v.rate, v.base, v.vat) for v in lines if v.base is not None and v.vat is not None]


def _regime(
    doc: Document, country: str, org_country: str, rates: list[Decimal]
) -> tuple[str, list[Anomaly]]:
    text = odoo.fold(" ".join(it.get("text", "") for p in doc.pages for it in p.ocr))
    if REVERSE_CHARGE.search(text):
        return "autoliquidation", [
            Anomaly("regime_check", INFO, "Autoliquidation détectée dans le texte : à confirmer")
        ]
    if not country:
        return "", [Anomaly("regime_unknown", INFO, "Régime TVA non déterminé (pas de n° de TVA)")]
    if country == org_country:
        if all(r in LU_RATES for r in rates):
            return "national", []
        return "", [Anomaly("regime_unknown", INFO, "Régime TVA non déterminé (taux inhabituel)")]
    if country in odoo.EU_COUNTRIES:
        return "intracommunautaire", [
            Anomaly(
                "regime_check", INFO, "Fournisseur d'un autre pays de l'UE : régime à confirmer"
            )
        ]
    return "hors_ue", [Anomaly("regime_check", INFO, "Fournisseur hors UE : régime à confirmer")]


def _payment(doc: Document, f: dict[str, str], db: Session) -> dict[str, str]:
    link = db.execute(
        select(BankTransaction, Account)
        .join(TransactionLink, TransactionLink.transaction_id == BankTransaction.id)
        .join(Account, Account.id == BankTransaction.account_id)
        .where(TransactionLink.document_id == doc.id, TransactionLink.status == "confirmed")
        .order_by(BankTransaction.booking_date)
        .limit(1)
    ).first()
    pay: dict[str, str] = {}
    if f.get("payment_method"):
        pay["means"] = PAYMENT_METHODS.get(f["payment_method"], f["payment_method"])
    if link is not None:
        tx, acc = link
        pay["date"] = tx.booking_date.isoformat()
        pay["account"] = acc.name + (f" ···{acc.last4}" if acc.last4 else "")
        pay["label"] = (tx.label or tx.description or "")[:120]
    return pay


def build_plan(
    db: Session,
    org: Organization,
    start: date,
    end: date,
    include_exported: bool = False,
) -> Plan:
    settings = get_settings(db, org.id)
    exported = {
        row.document_id: row.created_at
        for row in db.execute(
            select(ExportBatchDocument.document_id, ExportBatch.created_at)
            .join(ExportBatch, ExportBatch.id == ExportBatchDocument.batch_id)
            .where(ExportBatch.organization_id == org.id)
            .order_by(ExportBatch.created_at)
        )
    }
    candidates = db.scalars(
        select(Document)
        .where(
            Document.organization_id == org.id,
            Document.status.in_([DocumentStatus.VALIDATED, DocumentStatus.EXPORTED]),
        )
        .options(
            selectinload(Document.fields),
            selectinload(Document.vat_lines),
            selectinload(Document.pages),
        )
    ).all()

    docs: list[PlanDoc] = []
    for doc in candidates:
        f = _fields(doc)
        if f.get("doc_type") == "statement" or f.get("doc_type") in ARCHIVE_TYPES:
            continue
        day = _date(f.get("date"))
        if day is not None and not start <= day <= end:
            continue
        if doc.id in exported and not include_exported:
            continue
        docs.append(_plan_doc(db, org, settings, doc, f, day, exported.get(doc.id)))

    docs.sort(key=lambda d: (d.date or date.min, d.supplier_name, d.doc_number))
    _flag_duplicates(docs)
    _name_files(docs)
    return Plan(start, end, docs)


def _plan_doc(
    db: Session,
    org: Organization,
    settings: ExportSettings,
    doc: Document,
    f: dict[str, str],
    day: date | None,
    exported_at: Any,
) -> PlanDoc:
    an: list[Anomaly] = []
    name = f.get("supplier_name", "")
    vat_no = (f.get("supplier_vat") or "").replace(" ", "")
    country = odoo.country_of_vat(vat_no)
    doc_type = f.get("doc_type", "")
    category = f.get("category", "")
    cat_label = next((c.label for c in CATEGORIES if c.key == category), "")
    full_total = _decimal(f.get("total"))
    total = amounts(doc)["pro"] if full_total is not None else None
    number = f.get("doc_number", "")
    currency = f.get("currency") or ""

    if not name:
        an.append(Anomaly("no_supplier", ERROR, "Fournisseur manquant"))
    if day is None:
        an.append(Anomaly("no_date", ERROR, "Date manquante"))
    if total is None:
        an.append(Anomaly("no_total", ERROR, "Montant manquant"))
    if not number:
        an.append(Anomaly("no_number", WARNING, "Numéro de document manquant"))
    if not currency:
        an.append(Anomaly("no_currency", WARNING, "Devise manquante"))
    elif currency != "EUR":
        an.append(Anomaly("foreign_currency", WARNING, f"Devise {currency} : à vérifier"))
    if not vat_no:
        an.append(Anomaly("no_supplier_vat", INFO, "N° de TVA du fournisseur absent"))
    if doc.pro_split:
        an.append(
            Anomaly("mixed", INFO, "Ticket mixte : seule la part professionnelle est exportée")
        )

    is_credit = doc_type == "credit_note"
    if total is not None and total < 0 and not is_credit:
        an.append(
            Anomaly(
                "negative",
                WARNING,
                "Montant négatif sur un document qui n'est pas une note de crédit",
            )
        )

    if category == "salary" or doc_type == "payslip":
        an.append(
            Anomaly(
                "salary",
                WARNING,
                "Salaire : ce n'est pas une facture fournisseur, à confirmer avec le comptable",
            )
        )

    account = settings.account_map.get(category, "")
    if not category:
        an.append(Anomaly("no_category", WARNING, "Catégorie manquante"))
    elif not account:
        an.append(
            Anomaly("no_account", WARNING, f"Catégorie « {cat_label or category} » sans compte")
        )

    lines: list[PlanLine] = []
    ht: Decimal | None = None
    vat_total: Decimal | None = None
    rates: list[Decimal] = []
    if total is not None:
        sign = Decimal(-1) if total < 0 and is_credit else Decimal(1)
        total = total * sign
        details = _vat_details(doc, total)
        label = cat_label or "Achat"
        if details is None:
            an.append(
                Anomaly(
                    "no_vat", WARNING, "Pas de détail de TVA : montant repris en TTC, TVA à saisir"
                )
            )
            lines.append(PlanLine(label, None, total, Decimal(0), account, ""))
        else:
            ht = sum((abs(b) for _, b, _ in details), Decimal(0))
            vat_total = sum((abs(v) for _, _, v in details), Decimal(0))
            rates = [r for r, _, _ in details]
            if abs(ht + vat_total - abs(total)) > TOLERANCE:
                an.append(Anomaly("sum_mismatch", WARNING, "HT + TVA ≠ TTC"))
            for rate, base, vat in details:
                tax = settings.tax_map.get(rate_key(rate), "")
                if not tax:
                    an.append(Anomaly("no_tax", WARNING, f"Taux {rate_key(rate)} % sans taxe Odoo"))
                lines.append(
                    PlanLine(
                        f"{label} — TVA {rate_key(rate)} %", rate, abs(base), abs(vat), account, tax
                    )
                )

    regime, regime_an = _regime(doc, country, org.country, rates)
    an += regime_an

    keys = [k for k in [doc.original_key, *(doc.extra_original_keys or [])] if k]
    if not keys:
        an.append(Anomaly("no_file", WARNING, "Pas de fichier justificatif"))
    if exported_at is not None:
        an.append(Anomaly("already_exported", INFO, f"Déjà exporté le {exported_at:%Y-%m-%d}"))

    return PlanDoc(
        document_id=doc.id,
        supplier_name=name,
        supplier_vat=vat_no,
        supplier_country=country,
        supplier_key=odoo.supplier_key(vat_no, name) if name else "",
        move_type=odoo.MOVE_TYPES["credit_note" if is_credit else "invoice"],
        doc_type=doc_type,
        date=day,
        doc_number=number,
        currency=currency,
        category=category,
        category_label=cat_label,
        total=total,
        ht=ht,
        vat=vat_total,
        regime=regime,
        lines=lines,
        payment=_payment(doc, f, db),
        anomalies=an,
        file_keys=keys,
        sha256=doc.sha256 or "",
        source_filename=doc.original_filename or "",
        exported_at=f"{exported_at:%Y-%m-%d}" if exported_at else None,
    )


def _flag_duplicates(docs: list[PlanDoc]) -> None:
    """Same supplier and number, or (numbers unknown) same supplier, date and amount.
    Two tickets of the same day and amount with different numbers are not duplicates."""
    groups: dict[tuple[object, ...], list[PlanDoc]] = defaultdict(list)
    for d in docs:
        if not d.supplier_key:
            continue
        if d.doc_number:
            groups[("n", d.supplier_key, d.doc_number)].append(d)
        else:
            groups[("a", d.supplier_key, d.date, d.total)].append(d)
    for group in groups.values():
        if len(group) > 1:
            for d in group:
                d.anomalies.append(Anomaly("duplicate", WARNING, "Doublon probable"))


def _name_files(docs: list[PlanDoc]) -> None:
    """`date_fournisseur_numéro`, unique within the export."""
    used: set[str] = set()
    for d in docs:
        base = "_".join(
            p
            for p in (
                d.date.isoformat() if d.date else "sans-date",
                slug(d.supplier_name) or "sans-fournisseur",
                slug(d.doc_number) or d.document_id.hex[:8],
            )
            if p
        )
        stem = base
        n = 2
        while stem in used:
            stem = f"{base}_{n}"
            n += 1
        used.add(stem)
        for i, key in enumerate(d.file_keys):
            ext = _extension(key, None)
            d.file_names.append(f"{stem}.{ext}" if i == 0 else f"{stem}-p{i + 1}.{ext}")
