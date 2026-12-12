import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from justif_api import storage
from justif_api.auth import Authenticated, DbSession
from justif_api.confidence import is_safe
from justif_api.ingest import (
    MAX_BYTES,
    IngestedStatement,
    RejectedFile,
    defer_processing,
    ingest_any,
    sniff_content_type,
)
from justif_api.models import (
    Correction,
    Document,
    DocumentStatus,
    ExtractedField,
    PaymentCard,
    Supplier,
    TransactionLink,
    VatLine,
)
from justif_api.pipeline.rules import (
    CATEGORIES,
    CATEGORY_BY_KEY,
    DOC_TYPES,
    PAID_BY,
    PAYMENT_METHODS,
)
from justif_api.split import SplitError, SplitIn, amounts, compute_split

router = APIRouter(prefix="/documents", tags=["documents"])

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
    "card",
    "paid_by",
)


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
    page_index: int | None = None
    bbox: list[float] | None = None


class PageOut(BaseModel):
    index: int
    width: int
    height: int
    clean_method: str | None
    crop: list[list[float]] | None = None
    version: int = 0
    items: list[dict[str, Any]] = Field(default_factory=list)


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
    source: str = "upload"
    source_detail: str | None = None
    paid_by: str | None = None
    mixed: bool = False  # only part of it is professional
    pro_total: Decimal | None = None
    owed_to_me: Decimal | None = None  # paid personally: the company owes this back
    owed_by_me: Decimal | None = None  # personal part paid by the company
    paid_on: str | None = None  # booking date of the matched bank or card movement
    reimbursed: bool = False  # expense report paid back by the company
    has_thumbnail: bool = False
    image_version: int = 0
    # Other documents with the same date and total: probably the same receipt twice.
    same_as: list[str] = Field(default_factory=list)


class DocumentDetail(DocumentOut):
    error: str | None
    content_type: str | None
    pro_split: dict[str, Any] | None
    fields: dict[str, FieldOut]
    vat_lines: list[VatLineIO]
    pages: list[PageOut]


class UploadResult(BaseModel):
    id: str
    original_filename: str | None
    duplicate: bool
    kind: Literal["document", "statement"] = "document"


class DocumentPatch(BaseModel):
    fields: dict[str, str | None] = Field(default_factory=dict)
    vat_lines: list[VatLineIO] | None = None
    # Mixed receipt; null makes the whole document professional again (absent: unchanged).
    split: SplitIn | None = None
    validate_document: bool = Field(default=False, alias="validate")


class Option(BaseModel):
    value: str
    label: str
    hint: str | None = None


class Options(BaseModel):
    doc_types: list[Option]
    payment_methods: list[Option]
    paid_by: list[Option]
    categories: list[Option]


def _summary(doc: Document, same_as: list[str] | None = None) -> DocumentOut:
    f = {x.name: x for x in doc.fields}
    split = amounts(doc)
    confirmed = [ln.transaction for ln in doc.bank_links if ln.status == "confirmed"]
    reimbursed = any(t.kind == "reimbursement" for t in confirmed)
    paid_on = next(
        (t.booking_date.isoformat() for t in confirmed if t.kind != "reimbursement"), None
    )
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
        # Once validated, every value was confirmed by a person.
        to_check=0
        if doc.status in (DocumentStatus.VALIDATED, DocumentStatus.EXPORTED)
        else sum(1 for x in doc.fields if x.value and not is_safe(x.name, x.confidence)),
        has_thumbnail=bool(doc.pages),
        image_version=doc.pages[0].image_version if doc.pages else 0,
        source=doc.source,
        source_detail=doc.source_detail,
        paid_by=f["paid_by"].value if "paid_by" in f else None,
        mixed=doc.pro_split is not None,
        pro_total=split["pro"],
        owed_to_me=None if reimbursed else split["owed_to_me"],
        paid_on=paid_on,
        reimbursed=reimbursed,
        owed_by_me=split["owed_by_me"],
        same_as=same_as or [],
    )


def _duplicates(docs: list[Document]) -> dict[str, list[str]]:
    """Documents sharing their date and total with another one of the list."""
    groups: dict[tuple[str, str], list[str]] = {}
    for d in docs:
        f = {x.name: x.value for x in d.fields}
        if f.get("date") and f.get("total"):
            groups.setdefault((f["date"] or "", f["total"] or ""), []).append(str(d.id))
    same: dict[str, list[str]] = {}
    for ids in groups.values():
        if len(ids) > 1:
            for i in ids:
                same[i] = [j for j in ids if j != i]
    return same


def _detail(doc: Document) -> DocumentDetail:
    return DocumentDetail(
        **_summary(doc).model_dump(),
        error=doc.error,
        content_type=doc.content_type,
        pro_split=doc.pro_split,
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
            VatLineIO(
                rate=v.rate,
                base=v.base,
                vat=v.vat,
                confidence=v.confidence,
                page_index=v.page_index,
                bbox=v.bbox,
            )
            for v in doc.vat_lines
        ],
        pages=[
            PageOut(
                index=p.index,
                width=p.width,
                height=p.height,
                clean_method=p.clean_method,
                crop=p.crop,
                version=p.image_version,
                items=p.items or [],
            )
            for p in doc.pages
        ],
    )


def _get_doc(db: Session, current: Authenticated, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != current.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable")
    return doc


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
        paid_by=[Option(value=k, label=v) for k, v in PAID_BY.items()],
        categories=[Option(value=c.key, label=c.label, hint=c.pcn) for c in CATEGORIES],
    )


@router.get("")
def list_documents(current: Authenticated, db: DbSession) -> list[DocumentOut]:
    rows = db.scalars(
        select(Document)
        .where(Document.organization_id == current.organization.id)
        .options(
            selectinload(Document.fields),
            selectinload(Document.pages),
            selectinload(Document.bank_links).selectinload(TransactionLink.transaction),
        )
        .order_by(Document.created_at.desc())
        .limit(2000)  # filtered in the browser; paginate when an organization outgrows this
    )
    docs = list(rows)
    same = _duplicates(docs)
    return [_summary(d, same.get(str(d.id))) for d in docs]


@router.post("", status_code=status.HTTP_201_CREATED)
def upload_documents(
    current: Authenticated,
    db: DbSession,
    files: Annotated[list[UploadFile], File(description="Photos, scans, PDF ou relevés")],
) -> list[UploadResult]:
    results = []
    for upload in files:
        try:
            got = ingest_any(
                db,
                organization_id=current.organization.id,
                user_id=current.user.id,
                filename=upload.filename,
                data=upload.file.read(MAX_BYTES + 1),
            )
        except RejectedFile as exc:
            raise HTTPException(exc.status, str(exc)) from None
        if isinstance(got, IngestedStatement):
            results.append(
                UploadResult(
                    id=str(got.statement.id),
                    original_filename=got.statement.filename,
                    duplicate=got.duplicate,
                    kind="statement",
                )
            )
        else:
            results.append(_upload_result(got.document, duplicate=got.duplicate))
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


@router.get("/{document_id}/file")
def original_pdf(document_id: uuid.UUID, current: Authenticated, db: DbSession) -> Response:
    """The PDF as received. Photos are not served as uploaded (their metadata holds GPS)."""
    doc = _get_doc(db, current, document_id)
    if doc.content_type != "application/pdf" or doc.original_key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pas de PDF pour ce document")
    name = quote(doc.original_filename or f"justif-{doc.id}.pdf")
    return Response(
        storage.get_object(doc.original_key),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=\"justif.pdf\"; filename*=UTF-8''{name}"
        },
    )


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
    if name == "paid_by" and value not in PAID_BY:
        raise bad
    if name == "card" and not (len(value) == 4 and value.isdigit()):
        raise bad
    if name == "category" and value not in CATEGORY_BY_KEY:
        raise bad
    if name == "supplier_vat":
        return value.upper().replace(" ", "").replace(".", "")
    if name == "currency":
        return value.upper()[:3]
    return value[:300]


def _remember_card(db: Session, doc: Document) -> None:
    """Next receipts paid with this card will know who paid."""
    f = {x.name: x.value for x in doc.fields}
    last4, paid_by = f.get("card"), f.get("paid_by")
    if not last4 or not paid_by:
        return
    card = db.scalars(
        select(PaymentCard).where(
            PaymentCard.organization_id == doc.organization_id, PaymentCard.last4 == last4
        )
    ).first()
    if card is None:
        db.add(PaymentCard(organization_id=doc.organization_id, last4=last4, paid_by=paid_by))
    else:
        card.paid_by = paid_by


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
                        page_index=v.page_index,
                        bbox=v.bbox,
                    )
                )
    if "split" in patch.model_fields_set:
        try:
            new_split = compute_split(doc, patch.split) if patch.split else None
        except SplitError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
        if new_split != doc.pro_split:
            db.add(
                Correction(
                    document_id=doc.id,
                    user_id=current.user.id,
                    field="pro_split",
                    old_value=(doc.pro_split or {}).get("total"),
                    new_value=(new_split or {}).get("total"),
                )
            )
            doc.pro_split = new_split
    if patch.validate_document:
        doc.status = DocumentStatus.VALIDATED
        doc.validated_at = datetime.now(UTC)
        _remember_supplier(db, doc)
        _remember_card(db, doc)
        db.flush()
        from justif_api.bank.matching import match_organization

        match_organization(db, doc.organization_id)  # it may pair with a movement now
    db.commit()
    db.refresh(doc)
    return _detail(doc)


@router.post("/{document_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
def reprocess_document(document_id: uuid.UUID, current: Authenticated, db: DbSession) -> None:
    doc = _get_doc(db, current, document_id)
    doc.status = DocumentStatus.UPLOADED
    db.commit()
    defer_processing(doc.id)


class CropIn(BaseModel):
    # Four corners on the original photo (normalized): top-left, top-right, bottom-right,
    # bottom-left of the result. None = back to the automatic crop.
    quad: list[tuple[float, float]] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("quad")
    @classmethod
    def _check(cls, quad: list[tuple[float, float]] | None) -> list[tuple[float, float]] | None:
        if quad is None:
            return None
        if any(not (-0.01 <= v <= 1.01) for pt in quad for v in pt):
            raise ValueError("coins hors de l’image")
        quad = [(min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)) for x, y in quad]
        # Shoelace area; the corners must enclose a real part of the photo.
        area = 0.5 * abs(
            sum(quad[i][0] * quad[i - 3][1] - quad[i - 3][0] * quad[i][1] for i in range(4))
        )
        if area < 0.01:
            raise ValueError("zone trop petite")
        return quad


@router.put("/{document_id}/pages/{index}/crop", status_code=status.HTTP_202_ACCEPTED)
def crop_page(
    document_id: uuid.UUID, index: int, body: CropIn, current: Authenticated, db: DbSession
) -> None:
    """Re-crop a photo by hand (perspective and quarter turns included), in the worker."""
    from justif_api.worker import recrop_page

    doc = _get_doc(db, current, document_id)
    if doc.content_type == "application/pdf":
        raise HTTPException(status.HTTP_409_CONFLICT, "Les PDF ne se recadrent pas")
    if doc.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Traitement en cours, réessaie dans un instant"
        )
    if not any(p.index == index for p in doc.pages):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page inconnue")
    previous = doc.status
    doc.status = DocumentStatus.PROCESSING
    db.commit()
    recrop_page.defer(
        document_id=str(doc.id),
        index=index,
        quad=[list(p) for p in body.quad] if body.quad else None,
        status=str(previous),
    )


MAX_EXTRA_PHOTOS = 4  # a receipt with its verso and a few more pages


@router.post("/{document_id}/pages", status_code=status.HTTP_202_ACCEPTED)
def add_page(
    document_id: uuid.UUID,
    current: Authenticated,
    db: DbSession,
    file: Annotated[UploadFile, File(description="La face suivante, en photo")],
) -> None:
    """Add a photo to a document: the verso of a receipt, or its next page. Values
    edited by hand are kept when the pages are read again."""
    from justif_api.worker import process_document

    doc = _get_doc(db, current, document_id)
    if not (doc.content_type or "").startswith("image/"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Seules les photos reçoivent une face")
    if doc.status in (DocumentStatus.UPLOADED, DocumentStatus.PROCESSING):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Traitement en cours, réessaie dans un instant"
        )
    extra = list(doc.extra_original_keys or [])
    if len(extra) >= MAX_EXTRA_PHOTOS:
        raise HTTPException(status.HTTP_409_CONFLICT, "Trop de photos pour ce justificatif")
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Photo trop lourde")
    content_type = sniff_content_type(data[:16])
    if content_type is None or content_type == "application/pdf":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Photo attendue")
    key = f"org/{doc.organization_id}/{doc.id}/original-{len(extra) + 1}"
    storage.put_object(key, data, content_type)
    doc.extra_original_keys = [*extra, key]
    doc.status = DocumentStatus.UPLOADED
    db.commit()
    process_document.defer(document_id=str(doc.id), keep_edits=True)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: uuid.UUID, current: Authenticated, db: DbSession) -> None:
    doc = _get_doc(db, current, document_id)
    storage.delete_prefix(f"org/{doc.organization_id}/{doc.id}/")
    db.delete(doc)
    db.commit()
