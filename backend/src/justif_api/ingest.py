"""Store a received file as a document and queue its processing.

Shared by the web upload and the email mailbox, so both apply the same checks:
accepted formats, size limit, exact-duplicate detection, immutable original.
"""

import hashlib
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from justif_api import storage
from justif_api.models import Document, Statement

MAX_BYTES = 25 * 1024 * 1024
FORMATS_HINT = "JPEG, PNG, WebP, HEIC ou PDF"


class RejectedFile(ValueError):
    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


def sniff_content_type(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
        return "image/heic"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    return None


@dataclass
class Ingested:
    document: Document
    duplicate: bool


def ingest_file(
    db: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID | None,
    filename: str | None,
    data: bytes,
    source: str = "upload",
    source_detail: str | None = None,
) -> Ingested:
    """Store the original and queue processing. Commits. Raises RejectedFile."""
    name = (filename or "")[:300] or None
    if len(data) > MAX_BYTES:
        raise RejectedFile(f"{name or 'Fichier'} : fichier trop lourd (25 Mo maximum)", 413)
    content_type = sniff_content_type(data[:16])
    if content_type is None:
        raise RejectedFile(f"{name or 'Fichier'} : format non pris en charge ({FORMATS_HINT})", 415)
    sha = hashlib.sha256(data).hexdigest()
    existing = db.scalars(
        select(Document).where(Document.organization_id == organization_id, Document.sha256 == sha)
    ).first()
    if existing is not None:
        return Ingested(existing, duplicate=True)
    doc = Document(
        id=uuid.uuid4(),
        organization_id=organization_id,
        uploaded_by=user_id,
        original_filename=name,
        sha256=sha,
        content_type=content_type,
        size_bytes=len(data),
        source=source,
        source_detail=(source_detail or "")[:300] or None,
    )
    doc.original_key = f"org/{organization_id}/{doc.id}/original"
    storage.put_object(doc.original_key, data, content_type)
    db.add(doc)
    db.commit()
    defer_processing(doc.id)
    return Ingested(doc, duplicate=False)


@dataclass
class IngestedStatement:
    statement: Statement
    duplicate: bool


def ingest_any(
    db: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID | None,
    filename: str | None,
    data: bytes,
    source: str = "upload",
    source_detail: str | None = None,
    account_id: uuid.UUID | None = None,
    statements_only: bool = False,
) -> "Ingested | IngestedStatement":
    """A document, or a bank statement (CAMT.053 XML, CSV). Card statement PDFs are
    told apart by the worker, which reads their text; with `statements_only` (the sender
    said so), a PDF is imported as a card statement without being read as a receipt."""
    from justif_api.bank.parsers import detect_format

    content_type = sniff_content_type(data[:16])
    if statements_only and content_type == "application/pdf" and len(data) <= MAX_BYTES:
        return ingest_statement(db, organization_id, filename, data, "card_pdf", account_id)
    is_media = content_type is not None
    if not is_media and len(data) <= MAX_BYTES and (fmt := detect_format(data)):
        return ingest_statement(db, organization_id, filename, data, fmt, account_id)
    return ingest_file(
        db,
        organization_id=organization_id,
        user_id=user_id,
        filename=filename,
        data=data,
        source=source,
        source_detail=source_detail,
    )


def ingest_statement(
    db: Session,
    organization_id: uuid.UUID,
    filename: str | None,
    data: bytes,
    fmt: str,
    account_id: uuid.UUID | None = None,
    defer: bool = True,
) -> IngestedStatement:
    sha = hashlib.sha256(data).hexdigest()
    existing = db.scalars(
        select(Statement).where(
            Statement.organization_id == organization_id, Statement.sha256 == sha
        )
    ).first()
    if existing is not None:
        return IngestedStatement(existing, duplicate=True)
    st = Statement(
        id=uuid.uuid4(),
        organization_id=organization_id,
        account_id=account_id,
        filename=(filename or "")[:300] or None,
        sha256=sha,
        format=fmt,
        status="pending",
    )
    st.file_key = f"org/{organization_id}/statements/{st.id}"
    storage.put_object(st.file_key, data, "application/octet-stream")
    db.add(st)
    db.commit()
    if defer:
        from justif_api.worker import import_statement

        import_statement.defer(statement_id=str(st.id))
    return IngestedStatement(st, duplicate=False)


def defer_processing(document_id: uuid.UUID) -> None:
    from justif_api.worker import process_document

    process_document.defer(document_id=str(document_id))
