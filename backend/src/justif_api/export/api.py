import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from justif_api import storage
from justif_api.auth import Authenticated, DbSession
from justif_api.export import odoo
from justif_api.export.package import build_zip
from justif_api.export.plan import REGIMES, Plan, PlanDoc, build_plan, get_settings
from justif_api.models import ExportBatch, ExportBatchDocument, ExportSettings
from justif_api.pipeline.rules import CATEGORIES

router = APIRouter(prefix="/export", tags=["export"])


class SettingsIO(BaseModel):
    account_map: dict[str, str] = Field(default_factory=dict)
    tax_map: dict[str, str] = Field(default_factory=dict)
    journal: str = Field(default="", max_length=100)


class CategoryOut(BaseModel):
    key: str
    label: str
    hint: str


class SettingsOut(SettingsIO):
    categories: list[CategoryOut]
    rates: list[str]
    columns_verified: bool


class AnomalyOut(BaseModel):
    code: str
    severity: str
    message: str


class PreviewDoc(BaseModel):
    id: uuid.UUID
    date: str | None
    supplier: str
    number: str
    move_type: str
    currency: str
    total: str | None
    regime: str
    exported_at: str | None
    excluded: bool
    anomalies: list[AnomalyOut]


class PreviewOut(BaseModel):
    count: int
    excluded: int
    totals: dict[str, dict[str, str]]
    anomalies: dict[str, int]
    documents: list[PreviewDoc]
    columns_verified: bool


class BatchOut(BaseModel):
    id: uuid.UUID
    created_at: str
    period_start: date
    period_end: date
    document_count: int
    include_exported: bool
    totals: dict[str, Any]
    filename: str


RATES = ["17.00", "14.00", "8.00", "3.00", "0.00"]


def _check_period(start: date, end: date) -> None:
    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "La fin précède le début")


def _preview_doc(d: PlanDoc) -> PreviewDoc:
    return PreviewDoc(
        id=d.document_id,
        date=d.date.isoformat() if d.date else None,
        supplier=d.supplier_name,
        number=d.doc_number,
        move_type=d.move_type,
        currency=d.currency,
        total=None if d.total is None else format(d.total * d.sign, "f"),
        regime=REGIMES.get(d.regime, ""),
        exported_at=d.exported_at,
        excluded=d.blocked,
        anomalies=[
            AnomalyOut(code=a.code, severity=a.severity, message=a.message) for a in d.anomalies
        ],
    )


def _preview(plan: Plan) -> PreviewOut:
    return PreviewOut(
        count=len(plan.exportable),
        excluded=len(plan.docs) - len(plan.exportable),
        totals=plan.totals(),
        anomalies=plan.anomaly_counts(),
        documents=[_preview_doc(d) for d in plan.docs],
        columns_verified=odoo.COLUMNS_VERIFIED,
    )


def _settings_out(s: ExportSettings) -> SettingsOut:
    return SettingsOut(
        account_map=s.account_map,
        tax_map=s.tax_map,
        journal=s.journal,
        categories=[CategoryOut(key=c.key, label=c.label, hint=c.pcn) for c in CATEGORIES],
        rates=RATES,
        columns_verified=odoo.COLUMNS_VERIFIED,
    )


@router.get("/settings")
def read_settings(current: Authenticated, db: DbSession) -> SettingsOut:
    return _settings_out(get_settings(db, current.organization.id))


@router.put("/settings")
def write_settings(body: SettingsIO, current: Authenticated, db: DbSession) -> SettingsOut:
    s = db.get(ExportSettings, current.organization.id)
    if s is None:
        s = ExportSettings(organization_id=current.organization.id)
        db.add(s)
    s.account_map = {k: v.strip() for k, v in body.account_map.items() if v.strip()}
    s.tax_map = {k: v.strip() for k, v in body.tax_map.items() if v.strip()}
    s.journal = body.journal.strip()
    db.commit()
    return _settings_out(s)


@router.get("/preview")
def preview(
    start: date, end: date, current: Authenticated, db: DbSession, include_exported: bool = False
) -> PreviewOut:
    _check_period(start, end)
    return _preview(build_plan(db, current.organization, start, end, include_exported))


@router.post("")
def export(
    start: date, end: date, current: Authenticated, db: DbSession, include_exported: bool = False
) -> Response:
    _check_period(start, end)
    plan = build_plan(db, current.organization, start, end, include_exported)
    docs = plan.exportable
    if not docs:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Aucun document à exporter sur cette période"
        )
    data, missing = build_zip(plan, get_settings(db, current.organization.id), storage.get_object)
    filename = f"export-odoo_{start}_{end}.zip"
    batch = ExportBatch(
        organization_id=current.organization.id,
        created_by=current.user.id,
        period_start=start,
        period_end=end,
        document_count=len(docs),
        include_exported=include_exported,
        totals=plan.totals(),
        filename=filename,
    )
    db.add(batch)
    db.flush()
    db.add_all(ExportBatchDocument(batch_id=batch.id, document_id=d.document_id) for d in docs)
    db.commit()
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if missing:
        headers["X-Missing-Files"] = str(len(missing))
    return Response(data, media_type="application/zip", headers=headers)


@router.get("/history")
def history(current: Authenticated, db: DbSession) -> list[BatchOut]:
    rows = db.scalars(
        select(ExportBatch)
        .where(ExportBatch.organization_id == current.organization.id)
        .order_by(ExportBatch.created_at.desc())
        .limit(50)
    ).all()
    return [
        BatchOut(
            id=b.id,
            created_at=b.created_at.isoformat(),
            period_start=b.period_start,
            period_end=b.period_end,
            document_count=b.document_count,
            include_exported=b.include_exported,
            totals=b.totals,
            filename=b.filename,
        )
        for b in rows
    ]
