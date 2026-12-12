"""Document processing: render pages, OCR, extract fields. Runs in the worker.

The pipeline (OCR models, image libraries) is imported lazily: the API image does not
ship it, only the worker image does.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from justif_api import storage
from justif_api.models import (
    Document,
    DocumentStatus,
    ExtractedField,
    Organization,
    Page,
    PaymentCard,
    Supplier,
    VatLine,
)

if TYPE_CHECKING:
    from justif_api.pipeline.clean import Cleaned
    from justif_api.pipeline.ocr import OcrLine

log = logging.getLogger("justif.processing")

Box = tuple[float, float, float, float]


def original_keys(doc: Document) -> list[str]:
    """Stored originals, in page order: the first photo, then the extra ones (verso...)."""
    keys = [doc.original_key] if doc.original_key else []
    return keys + list(doc.extra_original_keys or [])


def original_key_of(doc: Document, index: int) -> str:
    """The original that page `index` was rendered from (one photo per page)."""
    keys = original_keys(doc)
    assert keys, "document without original"
    return keys[index] if index < len(keys) else keys[0]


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
    cards = db.scalars(select(PaymentCard).where(PaymentCard.organization_id == org.id))
    return Context(
        own_vat_numbers=frozenset({org.vat_number} if org.vat_number else set()),
        own_names=(org.name,),
        suppliers=tuple(SupplierHint(s.name, s.vat_number, s.category) for s in suppliers),
        today=date.today(),
        cards={c.last4: c.paid_by for c in cards},
    )


def _stack(page_lines: list[list["OcrLine"]]) -> list["OcrLine"]:
    """All pages' lines in one coordinate space (pages one above the other)."""
    from justif_api.pipeline.ocr import OcrLine

    n = len(page_lines)
    out = []
    for p, lines in enumerate(page_lines):
        for ln in lines:
            x0, y0, x1, y1 = ln.box
            out.append(OcrLine(ln.text, ln.score, (x0, (p + y0) / n, x1, (p + y1) / n), ln.angle))
    return out


def _unstack(box: tuple[float, float, float, float], n: int) -> tuple[int, Box]:
    x0, y0, x1, y1 = box
    p = min(int(y0 * n), n - 1)
    return p, (x0, y0 * n - p, x1, min(y1 * n - p, 1.0))


def process(db: Session, document_id: uuid.UUID, keep_edits: bool = False) -> None:
    """Read every original of the document. `keep_edits` (a page was added after the
    values were checked by a person) keeps the values edited by hand."""
    from justif_api.pipeline.clean import Cleaned, clean
    from justif_api.pipeline.extract import Context, extract
    from justif_api.pipeline.images import UnsupportedFile, jpeg, load_pages
    from justif_api.pipeline.ocr import ENGINE_NAME, run_ocr

    doc = db.get(Document, document_id)
    if doc is None or doc.original_key is None:
        log.warning("document %s not found", document_id)
        return
    doc.status = DocumentStatus.PROCESSING
    doc.error = None
    db.commit()

    datas = [storage.get_object(key) for key in original_keys(doc)]
    if doc.content_type == "application/pdf" and _became_statement(db, doc, datas[0]):
        return
    try:
        sources = [load_pages(data) for data in datas]
    except UnsupportedFile as exc:
        doc.status = DocumentStatus.FAILED
        doc.error = str(exc)
        db.commit()
        return
    # One entry per page: (kind, image). Each photo is one page.
    frames = [(src.kind, image) for src in sources for image in src.images]
    truncated = any(src.truncated for src in sources)

    # OCR reads the original pixels (that is what extraction is tuned on). Photos also
    # get a cleaned copy for people (archive, review screen, exports); PDF pages are
    # already clean.
    pages: list[Page] = []
    page_lines = []
    cleaned_pages: list[Cleaned | None] = []
    for index, (kind, image) in enumerate(frames):
        lines = run_ocr(image)
        cleaned = None
        if kind == "photo":
            try:
                cleaned = clean(image, lines)
            except Exception:
                log.exception("cleanup failed for %s; keeping the photo as is", doc.id)
        shown = cleaned.image if cleaned else image
        keys = page_keys(doc, index)
        storage.put_object(keys["archive"], jpeg(shown, 3500, quality=88), "image/jpeg")
        storage.put_object(keys["display"], jpeg(shown, 1600), "image/jpeg")
        storage.put_object(keys["thumb"], jpeg(shown, 400), "image/jpeg")
        storage.put_object(keys["original"], jpeg(image, 1600), "image/jpeg")
        pages.append(
            Page(
                document_id=doc.id,
                index=index,
                display_key=keys["display"],
                thumb_key=keys["thumb"],
                archive_key=keys["archive"],
                original_display_key=keys["original"],
                width=shown.width,
                height=shown.height,
                ocr_engine=ENGINE_NAME,
                ocr=[ln.to_json() for ln in lines],
                clean_method=cleaned.method if cleaned else ("pdf" if kind == "pdf" else "none"),
                transform=cleaned.transform.tolist() if cleaned else None,
                crop=_crop_of(cleaned, image.size),
                items=_items(lines, _mapper(cleaned, image.size)),
            )
        )
        page_lines.append(lines)
        cleaned_pages.append(cleaned)

    n = len(pages)

    def locate(box: Box | None) -> tuple[int | None, list[float] | None]:
        """Stacked box -> (page index, box on that page's displayed image)."""
        if box is None:
            return None, None
        p, local = _unstack(box, n)
        cleaned = cleaned_pages[p]
        if cleaned is None:
            return p, list(local)
        mapped = cleaned.map_box(local, frames[p][1].size)
        return p, list(mapped) if mapped else None

    org = db.get(Organization, doc.organization_id)
    assert org is not None
    ctx = extraction_context(db, org)
    assert isinstance(ctx, Context)
    result = extract(_stack(page_lines), ctx)

    # Reprocessing replaces the pipeline output (corrections stay in `correction`).
    edited: dict[str, str | None] = {}
    if keep_edits:
        edited = {f.name: f.value for f in doc.fields if f.value != f.extracted_value}
    for table in (Page, ExtractedField, VatLine):
        db.execute(delete(table).where(table.document_id == doc.id))
    db.add_all(pages)
    for name, f in result.fields.items():
        page_index, bbox = locate(f.box)
        db.add(
            ExtractedField(
                document_id=doc.id,
                name=name,
                value=edited.get(name, f.value),
                extracted_value=f.value,
                confidence=round(f.confidence, 3),
                method=f.method,
                page_index=page_index,
                bbox=bbox,
            )
        )
    for pos, v in enumerate(result.vat_lines):
        page_index, bbox = locate(v.box)
        db.add(
            VatLine(
                document_id=doc.id,
                position=pos,
                rate=v.rate,
                base=v.base,
                vat=v.vat,
                confidence=round(v.confidence, 3),
                page_index=page_index,
                bbox=bbox,
            )
        )
    doc.status = DocumentStatus.NEEDS_REVIEW
    doc.processed_at = datetime.now(UTC)
    if truncated:
        doc.error = f"Seules les {n} premières pages ont été lues."
    db.commit()
    log.info("document %s processed: %d page(s)", doc.id, n)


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
    image = open_image(storage.get_object(original_key_of(doc, 0)))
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
    page.crop = _crop_of(cleaned, image.size)
    page.items = _items(lines, _mapper(cleaned, image.size))
    page.image_version += 1
    if previous is None:  # boxes were relative to the original photo until now
        items: list[ExtractedField | VatLine] = [*doc.fields, *doc.vat_lines]
        for item in items:
            if item.bbox:
                x0, y0, x1, y1 = item.bbox
                mapped = cleaned.map_box((x0, y0, x1, y1), image.size)
                item.bbox = list(mapped) if mapped else None
    db.commit()
    return True


def _items(
    lines: list["OcrLine"], to_shown: Callable[[Box], Box | None] | None = None
) -> list[dict[str, object]]:
    """Receipt rows with an amount, boxed on the image people see."""
    from justif_api.pipeline.extract import receipt_items

    out = []
    for item in receipt_items(lines):
        box = to_shown(item["box"]) if to_shown else item["box"]
        if box is not None:  # else cropped away
            out.append({**item, "box": [round(v, 5) for v in box]})
    return out


def _mapper(
    cleaned: "Cleaned | None", src_size: tuple[int, int]
) -> Callable[[Box], Box | None] | None:
    return (lambda b: cleaned.map_box(b, src_size)) if cleaned else None


def _became_statement(db: Session, doc: Document, data: bytes) -> bool:
    """A card statement PDF dropped with the receipts: import it as a statement and
    remove the document."""
    from justif_api.bank.importer import import_statement, pdf_text
    from justif_api.bank.parsers import looks_like_card_statement
    from justif_api.ingest import ingest_statement

    try:
        text = pdf_text(data)
    except Exception:
        return False
    if not looks_like_card_statement(text):
        return False
    got = ingest_statement(
        db, doc.organization_id, doc.original_filename, data, "card_pdf", defer=False
    )
    storage.delete_prefix(f"org/{doc.organization_id}/{doc.id}/")
    db.delete(doc)
    db.commit()
    log.info("document %s was a card statement: imported as %s", doc.id, got.statement.id)
    if not got.duplicate:
        import_statement(db, got.statement.id)
    return True


def _crop_of(cleaned: "Cleaned | None", src_size: tuple[int, int]) -> list[list[float]] | None:
    from justif_api.pipeline.clean import crop_quad

    if cleaned is None:
        return None
    return [list(p) for p in crop_quad(cleaned.transform, cleaned.image.size, src_size)]


def recrop(db: Session, doc: Document, index: int, quad: list[list[float]] | None) -> None:
    """Re-render a photo page from the original: corners chosen by hand, or automatic
    when `quad` is None. Values are kept; the boxes on the image follow the new crop."""
    import numpy as np

    from justif_api.pipeline.clean import clean, clean_manual, remap_box
    from justif_api.pipeline.images import jpeg, open_image
    from justif_api.pipeline.ocr import OcrLine

    page = next((p for p in doc.pages if p.index == index), None)
    if page is None or doc.original_key is None:
        raise ValueError("page not found")
    image = open_image(storage.get_object(original_key_of(doc, index)))
    if quad is None:
        cleaned = clean(image, [OcrLine.from_json(d) for d in page.ocr])
    else:
        cleaned = clean_manual(image, [(float(x), float(y)) for x, y in quad])
    old = np.array(page.transform, np.float64) if page.transform else np.eye(3)
    old_size = (page.width, page.height)

    keys = page_keys(doc, index)
    storage.put_object(keys["archive"], jpeg(cleaned.image, 3500, quality=88), "image/jpeg")
    storage.put_object(keys["display"], jpeg(cleaned.image, 1600), "image/jpeg")
    storage.put_object(keys["thumb"], jpeg(cleaned.image, 400), "image/jpeg")
    items: list[ExtractedField | VatLine] = [*doc.fields, *doc.vat_lines]
    for item in items:
        if item.bbox and (item.page_index or 0) == index:
            x0, y0, x1, y1 = item.bbox
            mapped = remap_box((x0, y0, x1, y1), old, old_size, cleaned, image.size)
            item.bbox = list(mapped) if mapped else None
    page.width, page.height = cleaned.image.size
    page.clean_method = cleaned.method
    page.transform = cleaned.transform.tolist()
    page.crop = _crop_of(cleaned, image.size)
    page.items = _items([OcrLine.from_json(d) for d in page.ocr], _mapper(cleaned, image.size))
    page.image_version += 1
    db.commit()
