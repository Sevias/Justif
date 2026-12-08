"""Document processing: render pages, OCR, extract fields. Runs in the worker.

The pipeline (OCR models, image libraries) is imported lazily: the API image does not
ship it, only the worker image does.
"""

import logging
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from justif_api import storage
from justif_api.models import (
    Document,
    DocumentStatus,
    ExtractedField,
    Organization,
    Page,
    Supplier,
    VatLine,
)

log = logging.getLogger("justif.processing")


def page_keys(doc: Document, index: int) -> tuple[str, str]:
    prefix = f"org/{doc.organization_id}/{doc.id}"
    return f"{prefix}/page-{index}-display.jpg", f"{prefix}/page-{index}-thumb.jpg"


def extraction_context(db: Session, org: Organization) -> "object":
    from justif_api.pipeline.extract import Context, SupplierHint

    suppliers = db.scalars(select(Supplier).where(Supplier.organization_id == org.id))
    return Context(
        own_vat_numbers=frozenset({org.vat_number} if org.vat_number else set()),
        own_names=(org.name,),
        suppliers=tuple(SupplierHint(s.name, s.vat_number, s.category) for s in suppliers),
        today=date.today(),
    )


def process(db: Session, document_id: uuid.UUID) -> None:
    from justif_api.pipeline.extract import Context, extract
    from justif_api.pipeline.images import UnsupportedFile, derive
    from justif_api.pipeline.ocr import ENGINE_NAME, run_ocr

    doc = db.get(Document, document_id)
    if doc is None or doc.original_key is None:
        log.warning("document %s not found", document_id)
        return
    doc.status = DocumentStatus.PROCESSING
    doc.error = None
    db.commit()

    try:
        data = storage.get_object(doc.original_key)
        derived = derive(data)
    except UnsupportedFile as exc:
        doc.status = DocumentStatus.FAILED
        doc.error = str(exc)
        db.commit()
        return

    display_key, thumb_key = page_keys(doc, 0)
    storage.put_object(display_key, derived.display_jpeg, "image/jpeg")
    storage.put_object(thumb_key, derived.thumb_jpeg, "image/jpeg")
    lines = run_ocr(derived.image)

    org = db.get(Organization, doc.organization_id)
    assert org is not None
    ctx = extraction_context(db, org)
    assert isinstance(ctx, Context)
    result = extract(lines, ctx)

    # Reprocessing replaces the pipeline output (corrections stay in `correction`).
    for table in (Page, ExtractedField, VatLine):
        db.execute(delete(table).where(table.document_id == doc.id))
    db.add(
        Page(
            document_id=doc.id,
            index=0,
            display_key=display_key,
            thumb_key=thumb_key,
            width=derived.width,
            height=derived.height,
            ocr_engine=ENGINE_NAME,
            ocr=[ln.to_json() for ln in lines],
        )
    )
    for name, f in result.fields.items():
        db.add(
            ExtractedField(
                document_id=doc.id,
                name=name,
                value=f.value,
                extracted_value=f.value,
                confidence=round(f.confidence, 3),
                method=f.method,
                page_index=0 if f.box else None,
                bbox=list(f.box) if f.box else None,
            )
        )
    for pos, v in enumerate(result.vat_lines):
        db.add(
            VatLine(
                document_id=doc.id,
                position=pos,
                rate=v.rate,
                base=v.base,
                vat=v.vat,
                confidence=round(v.confidence, 3),
                bbox=list(v.box) if v.box else None,
            )
        )
    doc.status = DocumentStatus.NEEDS_REVIEW
    doc.processed_at = datetime.now(UTC)
    db.commit()
    log.info("document %s processed: %d OCR lines", doc.id, len(lines))
