import io
import zipfile
from collections import Counter
from collections.abc import Callable
from datetime import datetime

from justif_api.export import odoo
from justif_api.export.csvio import write_csv
from justif_api.export.plan import REGIMES, Plan, PlanDoc
from justif_api.models import ExportSettings

RECAP_COLUMNS = (
    "id",
    "statut",
    "date",
    "fournisseur",
    "tva_fournisseur",
    "pays",
    "numero",
    "type",
    "regime_tva",
    "devise",
    "ht",
    "tva",
    "ttc",
    "categorie",
    "compte",
    "paiement_date",
    "paiement_moyen",
    "paiement_compte",
    "paiement_libelle",
    "fichier",
    "fichier_source",
    "sha256",
    "anomalies",
)


def partners_csv(docs: list[PlanDoc]) -> bytes:
    names: dict[str, Counter[str]] = {}
    first: dict[str, PlanDoc] = {}
    for d in docs:
        names.setdefault(d.supplier_key, Counter())[d.supplier_name] += 1
        first.setdefault(d.supplier_key, d)
    rows = []
    for key, d in first.items():
        name = names[key].most_common(1)[0][0]
        rows.append(
            (
                odoo.partner_xmlid(key),
                name,
                d.supplier_vat,
                odoo.country_xmlid(d.supplier_country),
                "company",
                1,
            )
        )
    return write_csv(odoo.PARTNER_COLUMNS, rows)


def _narration(d: PlanDoc) -> str:
    text = f"Justif {d.document_id}"
    if d.source_filename:
        text += f" | {d.source_filename}"
    if d.payment.get("date"):
        text += f" | payé le {d.payment['date']} ({d.payment.get('account', '')})"
    return text


def moves_csv(docs: list[PlanDoc], settings: ExportSettings) -> bytes:
    """One row per bill line; the bill's own columns are filled on its first row only."""
    rows: list[list[object]] = []
    for d in docs:
        for n, line in enumerate(d.lines, start=1):
            head: list[object] = [""] * 9
            if n == 1:
                head = [
                    odoo.move_xmlid(d.document_id),
                    d.move_type,
                    odoo.partner_xmlid(d.supplier_key),
                    d.date,
                    d.date,
                    d.doc_number,
                    d.currency,
                    settings.journal,
                    _narration(d),
                ]
            rows.append(
                [
                    *head,
                    odoo.line_xmlid(d.document_id, n),
                    line.name,
                    line.account,
                    1,
                    line.base,
                    line.tax,
                ]
            )
    return write_csv(odoo.MOVE_COLUMNS, rows)


def recap_csv(plan: Plan) -> bytes:
    rows = []
    for d in plan.docs:
        rows.append(
            (
                odoo.move_xmlid(d.document_id),
                "exclu" if d.blocked else "exporté",
                d.date,
                d.supplier_name,
                d.supplier_vat,
                d.supplier_country,
                d.doc_number,
                d.move_type,
                REGIMES.get(d.regime, ""),
                d.currency,
                None if d.ht is None else d.ht * d.sign,
                None if d.vat is None else d.vat * d.sign,
                None if d.total is None else d.total * d.sign,
                d.category_label or d.category,
                d.lines[0].account if d.lines else "",
                d.payment.get("date", ""),
                d.payment.get("means", ""),
                d.payment.get("account", ""),
                d.payment.get("label", ""),
                " ; ".join(d.file_names),
                d.source_filename,
                d.sha256,
                " | ".join(a.message for a in d.anomalies),
            )
        )
    return write_csv(RECAP_COLUMNS, rows)


def summary_text(plan: Plan) -> str:
    out = [
        f"Export Justif — période {plan.period_start} au {plan.period_end}",
        f"Généré le {datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"Documents exportés : {len(plan.exportable)}",
        f"Documents exclus (champ obligatoire manquant) : {len(plan.docs) - len(plan.exportable)}",
        "",
        "Totaux (notes de crédit en négatif) :",
    ]
    for cur, t in plan.totals().items():
        out.append(f"  {cur} : HT {t['ht']}  TVA {t['vat']}  TTC {t['ttc']}")
        if t["sans_detail_tva"] != "0.00":
            out.append(
                f"    dont {t['sans_detail_tva']} sans détail de TVA (compté en TTC seulement)"
            )
    counts = plan.anomaly_counts()
    out += [
        "",
        f"Anomalies : {counts['error']} erreur(s), {counts['warning']} avertissement(s), "
        f"{counts['info']} information(s)",
    ]
    for d in plan.docs:
        for a in d.anomalies:
            if a.severity != "info":
                who = f"{d.date or '?'} {d.supplier_name or '?'} {d.doc_number}".strip()
                out.append(f"  [{a.severity}] {who} : {a.message}")
    if not odoo.COLUMNS_VERIFIED:
        out += [
            "",
            "ATTENTION : les noms de colonnes Odoo de ces fichiers sont provisoires",
            "(non vérifiés sur une exportation de votre base). Testez l'import avec",
            "quelques factures avant d'importer le reste.",
        ]
    out += ["", "Procédure : voir « Procédure d'import dans Odoo » dans Justif."]
    return "\n".join(out) + "\n"


def build_zip(
    plan: Plan, settings: ExportSettings, fetch: Callable[[str], bytes]
) -> tuple[bytes, list[str]]:
    """The ZIP, and the names of files that could not be fetched."""
    docs = plan.exportable
    missing: list[str] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("1_fournisseurs.csv", partners_csv(docs))
        z.writestr("2_factures_fournisseurs.csv", moves_csv(docs, settings))
        z.writestr("recapitulatif.csv", recap_csv(plan))
        z.writestr("resume.txt", summary_text(plan))
        for d in docs:
            for key, name in zip(d.file_keys, d.file_names, strict=True):
                try:
                    z.writestr(f"pieces/{name}", fetch(key))
                except Exception:
                    missing.append(name)
    return buf.getvalue(), missing
