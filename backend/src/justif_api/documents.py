import hashlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from justif_api import storage
from justif_api.auth import Authenticated, DbSession
from justif_api.models import (
    Correction,
    Document,
    DocumentStatus,
    ExtractedField,
    Supplier,
    VatLine,
)
from justif_api.pipeline.rules import CATEGORIES, CATEGORY_BY_KEY, DOC_TYPES, PAYMENT_METHODS

router = APIRouter(prefix="/documents", tags=["documents"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
EDITABLE_FIELDS = (
    "doc_type",
    "supplier_name",
    "supplier_vat",
    "date",
    "doc_number",
    "total",
    "currency",
    "payment_method",
    "category",
)


def sniff_content_type(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
        return "image/heic"
    return None


# ------------------------------------------------------------------- schemas


class FieldOut(BaseModel):
    value: str | None
    confidence: float
    method: str
    page_index: int | None
    bbox: list[float] | None


class VatLineIO(BaseModel):
    rate: Decimal
    base: Decimal | None
    vat: Decimal | None
    confidence: float = 1.0
    bbox: list[float] | None = None


class PageOut(BaseModel):
    index: int
    width: int
    height: int
    clean_method: str | None


class DocumentOut(BaseModel):
    id: str
    status: str
    original_filename: str | None
    created_at: datetime
    supplier_name: str | None = None
    date: str | None = None
    total: str | None = None
    currency: str | None = None
    doc_type: str | None = None
    category: str | None = None
    to_check: int = 0  # fields below the "safe" threshold
    has_thumbnail: bool = False


class DocumentDetail(DocumentOut):
    error: str | None
    fields: dict[str, FieldOut]
    vat_lines: list[VatLineIO]
    pages: list[PageOut]


class UploadResult(BaseModel):
    id: str
    original_filename: str | None
    duplicate: bool


class DocumentPatch(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict)
    vat_lines: list[VatLineIO] | None = None
    validate_document: bool = Field(default=False, alias="validate")


class Option(BaseModel):
    value: str
    label: str
    hint: str | None = None


class Options(BaseModel):
    doc_types: list[Option]
    payment_methods: list[Option]
    categories: list[Option]


SAFE = 0.85


def _summary(doc: Document) -> DocumentOut:
    f = {x.name: x for x in doc.fields}
    return DocumentOut(
        id=str(doc.id),
        status=doc.status.value,
        original_filename=doc.original_filename,
        created_at=doc.created_at,
        supplier_name=f["supplier_name"].value if "supplier_name" in f else None,
        date=f["date"].value if "date" in f else None,
        total=f["total"].value if "total" in f else None,
        currency=f["currency"].value if "currency" in f else None,
        doc_type=f["doc_type"].value if "doc_type" in f else None,
        category=f["category"].value if "category" in f else None,
        to_check=sum(1 for x in doc.fields if x.confidence < SAFE),
        has_thumbnail=bool(doc.pages),
    )


def _detail(doc: Document) -> DocumentDetail:
    return DocumentDetail(
        **_summary(doc).model_dump(),
        error=doc.error,
        fields={
            x.name: FieldOut(
                value=x.value,
                confidence=x.confidence,
                method=x.method,
                page_index=x.page_index,
                bbox=x.bbox,
            )
            for x in doc.fields
        },
        vat_lines=[
            VatLineIO(rate=v.rate, base=v.base, vat=v.vat, confidence=v.confidence, bbox=v.bbox)
            for v in doc.vat_lines
        ],
        pages=[
            PageOut(index=p.index, width=p.width, height=p.height, clean_method=p.clean_method)
            for p in doc.pages
        ],
    )


def _get_doc(db: Session, current: Authenticated, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != current.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable")
    return doc


def _defer(document_id: uuid.UUID) -> None:
    from justif_api.worker import process_document

    process_document.defer(document_id=str(document_id))


def _upload_result(doc: Document, duplicate: bool) -> UploadResult:
    return UploadResult(
        id=str(doc.id), original_filename=doc.original_filename, duplicate=duplicate
    )


# ----------------------------------------------------------------- endpoints


@router.get("/options")
def options(_: Authenticated) -> Options:
    return Options(
        doc_types=[Option(value=k, label=v) for k, v in DOC_TYPES.items()],
        payment_methods=[Option(value=k, label=v) for k, v in PAYMENT_METHODS.items()],
        categories=[Option(value=c.key, label=c.label, hint=c.pcn) for c in CATEGORIES],
    )


@router.get("")
def list_documents(current: Authenticated, db: DbSession) -> list[DocumentOut]:
    rows = db.scalars(
        select(Document)
        .where(Document.organization_id == current.organization.id)
        .options(selectinload(Document.fields), selectinload(Document.pages))
        .order_by(Document.created_at.desc())
        .limit(2000)  # filtered in the browser; paginate when an organization outgrows this
    )
    return [_summary(d) for d in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def upload_documents(
    current: Authenticated,
    db: DbSession,
    files: Annotated[list[UploadFile], File(description="Photos ou scans")],
) -> list[UploadResult]:
    results = []
    for upload in files:
        data = upload.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{upload.filename} : fichier trop lourd"
            )
        content_type = sniff_content_type(data[:16])
        if content_type is None:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                f"{upload.filename} : format non pris en charge (JPEG, PNG, WebP, HEIC)",
            )
        sha = hashlib.sha256(data).hexdigest()
        existing = db.scalars(
            select(Document).where(
                Document.organization_id == current.organization.id, Document.sha256 == sha
            )
        ).first()
        if existing is not None:
            results.append(_upload_result(existing, duplicate=True))
            continue
        doc = Document(
            id=uuid.uuid4(),
            organization_id=current.organization.id,
            uploaded_by=current.user.id,
            original_filename=(upload.filename or "")[:300] or None,
            sha256=sha,
            content_type=content_type,
            size_bytes=len(data),
        )
        doc.original_key = f"org/{doc.organization_id}/{doc.id}/original"
        storage.put_object(doc.original_key, data, content_type)
        db.add(doc)
        db.commit()
        _defer(doc.id)
        results.append(_upload_result(doc, duplicate=False))
    return results


@router.get("/{document_id}")
def get_document(document_id: uuid.UUID, current: Authenticated, db: DbSession) -> DocumentDetail:
    return _detail(_get_doc(db, current, document_id))


@router.get("/{document_id}/pages/{index}/{kind}")
def page_image(
    document_id: uuid.UUID,
    index: int,
    kind: Literal["display", "thumb", "original", "archive"],
    current: Authenticated,
    db: DbSession,
) -> Response:
    """Cleaned images (display, thumb, archive) or the uncleaned photo (original).

    All are re-encoded JPEGs without metadata; the uploaded file itself is never served.
    """
    doc = _get_doc(db, current, document_id)
    page = next((p for p in doc.pages if p.index == index), None)
    key = (
        {
            "display": page.display_key,
            "thumb": page.thumb_key,
            "original": page.original_display_key,
            "archive": page.archive_key,
        }[kind]
        if page
        else None
    )
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Image introuvable")
    headers = {"Cache-Control": "private, max-age=86400"}
    if kind == "archive":
        headers["Content-Disposition"] = f'attachment; filename="justif-{doc.id}-p{index + 1}.jpg"'
    return Response(storage.get_object(key), media_type="image/jpeg", headers=headers)


def _clean(name: str, value: str | None) -> str | None:
    value = (value or "").strip() or None
    if value is None:
        return None
    bad = HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Valeur invalide pour {name}")
    if name == "total":
        try:
            return str(Decimal(value.replace(",", ".").replace(" ", "")).quantize(Decimal("0.01")))
        except InvalidOperation:
            raise bad from None
    if name == "date":
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            raise bad from None
    if name == "doc_type" and value not in DOC_TYPES:
        raise bad
    if name == "payment_method" and value not in PAYMENT_METHODS:
        raise bad
    if name == "category" and value not in CATEGORY_BY_KEY:
        raise bad
    if name == "supplier_vat":
        return value.upper().replace(" ", "").replace(".", "")
    if name == "currency":
        return value.upper()[:3]
    return value[:300]


def _remember_supplier(db: Session, doc: Document) -> None:
    f = {x.name: x.value for x in doc.fields}
    name, vat, category = f.get("supplier_name"), f.get("supplier_vat"), f.get("category")
    if not name:
        return
    query = select(Supplier).where(Supplier.organization_id == doc.organization_id)
    query = query.where(Supplier.vat_number == vat) if vat else query.where(Supplier.name == name)
    supplier = db.scalars(query).first()
    if supplier is None:
        supplier = Supplier(organization_id=doc.organization_id, vat_number=vat, document_count=0)
        db.add(supplier)
    supplier.name = name
    supplier.category = category
    supplier.document_count += 1


@router.patch("/{document_id}")
def update_document(
    document_id: uuid.UUID, patch: DocumentPatch, current: Authenticated, db: DbSession
) -> DocumentDetail:
    doc = _get_doc(db, current, document_id)
    if doc.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING):
        raise HTTPException(status.HTTP_409_CONFLICT, "Document en cours de traitement")
    existing = {x.name: x for x in doc.fields}
    for name, raw in patch.fields.items():
        if name not in EDITABLE_FIELDS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Champ inconnu : {name}")
        value = _clean(name, raw)
        f = existing.get(name)
        if f is None:
            f = ExtractedField(document_id=doc.id, name=name, confidence=0.0, method="user")
            doc.fields.append(f)
        if f.value == value and f.method == "user":
            continue
        db.add(
            Correction(
                document_id=doc.id,
                user_id=current.user.id,
                field=name,
                old_value=f.value,
                new_value=value,
                old_confidence=f.confidence,
            )
        )
        f.value, f.confidence, f.method = value, 1.0, "user"
    if patch.vat_lines is not None:
        old = "; ".join(f"{v.rate}:{v.base}:{v.vat}" for v in doc.vat_lines)
        new = "; ".join(f"{v.rate}:{v.base}:{v.vat}" for v in patch.vat_lines)
        if old != new:
            db.add(
                Correction(
                    document_id=doc.id,
                    user_id=current.user.id,
                    field="vat_lines",
                    old_value=old,
                    new_value=new,
                )
            )
            doc.vat_lines.clear()
            db.flush()
            for pos, v in enumerate(patch.vat_lines):
                doc.vat_lines.append(
                    VatLine(
                        document_id=doc.id,
                        position=pos,
                        rate=v.rate,
                        base=v.base,
                        vat=v.vat,
                        confidence=1.0,
                        bbox=v.bbox,
                    )
                )
    if patch.validate_document:
        doc.status = DocumentStatus.VALIDATED
        doc.validated_at = datetime.now(UTC)
        _remember_supplier(db, doc)
    db.commit()
    db.refresh(doc)
    return _detail(doc)


@router.post("/{document_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
def reprocess_document(document_id: uuid.UUID, current: Authenticated, db: DbSession) -> None:
    doc = _get_doc(db, current, document_id)
    doc.status = DocumentStatus.UPLOADED
    db.commit()
    _defer(doc.id)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: uuid.UUID, current: Authenticated, db: DbSession) -> None:
    doc = _get_doc(db, current, document_id)
    storage.delete_prefix(f"org/{doc.organization_id}/{doc.id}/")
    db.delete(doc)
    db.commit()
