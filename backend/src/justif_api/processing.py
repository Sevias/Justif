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


def page_keys(doc: Document, index: int) -> dict[str, str]:
    prefix = f"org/{doc.organization_id}/{doc.id}/page-{index}"
    return {
        "archive": f"{prefix}-clean.jpg",
        "display": f"{prefix}-display.jpg",
        "thumb": f"{prefix}-thumb.jpg",
        "original": f"{prefix}-original-display.jpg",
    }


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
    from justif_api.pipeline.clean import clean
    from justif_api.pipeline.extract import Context, extract
    from justif_api.pipeline.images import UnsupportedFile, jpeg, open_image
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
        image = open_image(data)
    except UnsupportedFile as exc:
        doc.status = DocumentStatus.FAILED
        doc.error = str(exc)
        db.commit()
        return

    # OCR reads the original photo (that is what extraction is tuned on); the cleaned
    # copy is for people: archive, review screen, exports.
    lines = run_ocr(image)
    try:
        cleaned = clean(image, lines)
    except Exception:
        log.exception("cleanup failed for %s; keeping the photo as is", doc.id)
        cleaned = None
    shown = cleaned.image if cleaned else image
    keys = page_keys(doc, 0)
    storage.put_object(keys["archive"], jpeg(shown, 3500, quality=88), "image/jpeg")
    storage.put_object(keys["display"], jpeg(shown, 1600), "image/jpeg")
    storage.put_object(keys["thumb"], jpeg(shown, 400), "image/jpeg")
    storage.put_object(keys["original"], jpeg(image, 1600), "image/jpeg")

    def to_shown(box: tuple[float, float, float, float] | None) -> list[float] | None:
        if box is None:
            return None
        if cleaned is None:
            return list(box)
        mapped = cleaned.map_box(box, image.size)
        return list(mapped) if mapped else None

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
            display_key=keys["display"],
            thumb_key=keys["thumb"],
            archive_key=keys["archive"],
            original_display_key=keys["original"],
            width=shown.width,
            height=shown.height,
            ocr_engine=ENGINE_NAME,
            ocr=[ln.to_json() for ln in lines],
            clean_method=cleaned.method if cleaned else "none",
            transform=cleaned.transform.tolist() if cleaned else None,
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
                bbox=to_shown(f.box),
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
                bbox=to_shown(v.box),
            )
        )
    doc.status = DocumentStatus.NEEDS_REVIEW
    doc.processed_at = datetime.now(UTC)
    db.commit()
    log.info("document %s processed: %d OCR lines", doc.id, len(lines))


def rebuild_images(db: Session, doc: Document) -> bool:
    """Produce the cleaned images of an already processed document from its stored OCR.

    Fields, VAT lines and status are kept; only the images and highlight boxes change.
    Used for documents processed before the cleanup step existed.
    """
    from justif_api.pipeline.clean import clean
    from justif_api.pipeline.images import jpeg, open_image
    from justif_api.pipeline.ocr import OcrLine

    page = next((p for p in doc.pages if p.index == 0), None)
    if page is None or doc.original_key is None:
        return False
    image = open_image(storage.get_object(doc.original_key))
    lines = [OcrLine.from_json(d) for d in page.ocr]
    previous = page.transform
    cleaned = clean(image, lines)
    keys = page_keys(doc, 0)
    storage.put_object(keys["archive"], jpeg(cleaned.image, 3500, quality=88), "image/jpeg")
    storage.put_object(keys["display"], jpeg(cleaned.image, 1600), "image/jpeg")
    storage.put_object(keys["thumb"], jpeg(cleaned.image, 400), "image/jpeg")
    storage.put_object(keys["original"], jpeg(image, 1600), "image/jpeg")
    page.display_key, page.thumb_key = keys["display"], keys["thumb"]
    page.archive_key, page.original_display_key = keys["archive"], keys["original"]
    page.width, page.height = cleaned.image.size
    page.clean_method = cleaned.method
    page.transform = cleaned.transform.tolist()
    if previous is None:  # boxes were relative to the original photo until now
        items: list[ExtractedField | VatLine] = [*doc.fields, *doc.vat_lines]
        for item in items:
            if item.bbox:
                x0, y0, x1, y1 = item.bbox
                mapped = cleaned.map_box((x0, y0, x1, y1), image.size)
                item.bbox = list(mapped) if mapped else None
    db.commit()
    return True
