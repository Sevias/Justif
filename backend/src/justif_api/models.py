import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from justif_api.db import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Role(enum.StrEnum):
    OWNER = "owner"
    MEMBER = "member"
    ACCOUNTANT = "accountant"


class DocumentStatus(enum.StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"
    VALIDATED = "validated"
    EXPORTED = "exported"
    FAILED = "failed"
    DUPLICATE = "duplicate"


class Organization(Base):
    __tablename__ = "organization"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str] = mapped_column(String(2), default="LU")
    vat_number: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "user_account"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[list["Membership"]] = relationship(back_populates="user")


class Membership(Base):
    __tablename__ = "membership"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), primary_key=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[Role] = mapped_column(
        Enum(Role, name="membership_role", values_callable=lambda e: [m.value for m in e])
    )

    user: Mapped[User] = relationship(back_populates="memberships")
    organization: Mapped[Organization] = relationship()


class UserSession(Base):
    """Login session. Only a SHA-256 hash of the cookie token is stored."""

    __tablename__ = "user_session"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Document(Base):
    """One uploaded file. The original in object storage is never modified."""

    __tablename__ = "document"
    __table_args__ = (UniqueConstraint("organization_id", "sha256", name="uq_document_org_sha256"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(
            DocumentStatus,
            name="document_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        default=DocumentStatus.UPLOADED,
    )
    original_filename: Mapped[str | None] = mapped_column(String(300))
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # Where it came from: "upload" (web app) or "email" (forwarded to the mailbox).
    source: Mapped[str] = mapped_column(String(20), default="upload", server_default="upload")
    source_detail: Mapped[str | None] = mapped_column(String(300))
    # Mixed receipt: only part of it is professional. None = all professional.
    # {"mode": "lines"|"manual", "lines": [{"page", "row", "rate"}], "total": "12.30",
    #  "vat": [{"rate", "base", "vat"}]}; amounts are recomputed by the API on save.
    pro_split: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Bank movements paired with this document (payment, or reimbursement to the person).
    bank_links: Mapped[list["TransactionLink"]] = relationship(viewonly=True)
    original_key: Mapped[str | None] = mapped_column(String(300))
    # Other photos of the same document (verso, next page), after `original_key`, in order.
    extra_original_keys: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    content_type: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pages: Mapped[list["Page"]] = relationship(
        order_by="Page.index", cascade="all, delete-orphan", passive_deletes=True
    )
    fields: Mapped[list["ExtractedField"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )
    vat_lines: Mapped[list["VatLine"]] = relationship(
        order_by="VatLine.position", cascade="all, delete-orphan", passive_deletes=True
    )


class Page(Base):
    """A rendered page: cleaned archive, display and thumbnail JPEGs (no metadata), raw OCR."""

    __tablename__ = "page"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True
    )
    index: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_key: Mapped[str] = mapped_column(String(300))
    thumb_key: Mapped[str] = mapped_column(String(300))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    ocr_engine: Mapped[str] = mapped_column(String(50))
    # OCR boxes are relative to the original photo; `transform` maps them onto the
    # cleaned image (display, thumbnail and archive are all cleaned).
    ocr: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    original_display_key: Mapped[str | None] = mapped_column(String(300))
    archive_key: Mapped[str | None] = mapped_column(String(300))
    clean_method: Mapped[str | None] = mapped_column(String(20))  # paper|text|manual|none|pdf
    transform: Mapped[list[list[float]] | None] = mapped_column(JSONB)
    # Corners of the cleaned image on the original photo (normalized), for manual cropping.
    crop: Mapped[list[list[float]] | None] = mapped_column(JSONB)
    # Rows of the receipt that carry an amount, with their box on the cleaned image:
    # [{"row", "text", "amount", "box"}]; ticked to split a mixed receipt.
    items: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # Bumped whenever the images are re-rendered (busts browser caches).
    image_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ExtractedField(Base):
    """Current value of a field. `extracted_value` keeps what the pipeline proposed."""

    __tablename__ = "extracted_field"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(20))  # rule | memory | computed | user
    extracted_value: Mapped[str | None] = mapped_column(Text)
    page_index: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSONB)


class VatLine(Base):
    __tablename__ = "vat_line"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    base: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    vat: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    confidence: Mapped[float] = mapped_column(Float)
    page_index: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSONB)


class Correction(Base):
    """Every manual change, to measure and improve extraction."""

    __tablename__ = "correction"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    field: Mapped[str] = mapped_column(String(50))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    old_confidence: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Supplier(Base):
    """Supplier memory, learnt from validated documents."""

    __tablename__ = "supplier"
    __table_args__ = (
        UniqueConstraint("organization_id", "vat_number", name="uq_supplier_org_vat"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    vat_number: Mapped[str | None] = mapped_column(String(20))
    category: Mapped[str | None] = mapped_column(String(50))
    document_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PaymentCard(Base):
    """Cards seen on payment slips (last four digits), and who they belong to."""

    __tablename__ = "payment_card"
    __table_args__ = (UniqueConstraint("organization_id", "last4", name="uq_card_org_last4"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    last4: Mapped[str] = mapped_column(String(4))
    paid_by: Mapped[str] = mapped_column(String(20))  # company | personal
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MailMessage(Base):
    """Every email read from the ingestion mailbox, accepted or not (dedupe and audit)."""

    __tablename__ = "mail_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(500), unique=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    sender: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(String(500))
    # accepted | no_attachment | unknown_sender | not_authenticated | error
    status: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str | None] = mapped_column(Text)
    document_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailSender(Base):
    """An address whose forwarded documents are accepted, filed under the account `user_id`."""

    __tablename__ = "mail_sender"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id", ondelete="CASCADE"))
    address: Mapped[str] = mapped_column(String(320), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user: Mapped["User"] = relationship()


# --------------------------------------------------------------------- banking


class Account(Base):
    """A company bank account or credit card whose statements are imported.

    Card numbers are never stored, only their last four digits.
    """

    __tablename__ = "account"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20))  # bank | credit_card
    iban: Mapped[str | None] = mapped_column(String(34))
    last4: Mapped[str | None] = mapped_column(String(4))
    # Credit card: the bank account its monthly total is debited from.
    settles_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("account.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Statement(Base):
    """One imported statement file (CAMT.053, CSV or card statement PDF)."""

    __tablename__ = "statement"
    __table_args__ = (
        UniqueConstraint("organization_id", "sha256", name="uq_statement_org_sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str | None] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    file_key: Mapped[str] = mapped_column(String(300))
    format: Mapped[str] = mapped_column(String(20))  # camt053 | csv | card_pdf
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|done|failed
    error: Mapped[str | None] = mapped_column(Text)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    # Card statement: the amount debited from the bank account for this period.
    total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    transaction_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class BankTransaction(Base):
    """A movement on an account. Negative amount = money out."""

    __tablename__ = "bank_transaction"
    __table_args__ = (
        # Overlapping statements import the same movement once.
        UniqueConstraint("account_id", "fingerprint", name="uq_transaction_fingerprint"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), index=True
    )
    statement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("statement.id", ondelete="SET NULL")
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    booking_date: Mapped[date] = mapped_column(Date, index=True)
    value_date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    description: Mapped[str] = mapped_column(Text, default="")
    counterparty: Mapped[str | None] = mapped_column(String(200))
    card_last4: Mapped[str | None] = mapped_column(String(4))
    # payment (to a supplier) | card_settlement (monthly card debit) | reimbursement
    # (expense reports paid back to the person) | income | other
    kind: Mapped[str] = mapped_column(String(20), default="payment")
    # Why it is accepted without a receipt (ignored movements): reused across months.
    label: Mapped[str | None] = mapped_column(String(200))
    # Matched, nothing to match (bank fees...), or still open.
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|matched|ignored
    settles_statement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("statement.id", ondelete="SET NULL")
    )
    links: Mapped[list["TransactionLink"]] = relationship(
        cascade="all, delete-orphan", back_populates="transaction"
    )
    rejections: Mapped[list["RejectedLink"]] = relationship(cascade="all, delete-orphan")


class TransactionLink(Base):
    """A movement paired with a document: suggested by the matcher or confirmed."""

    __tablename__ = "transaction_link"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_transaction.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20))  # suggested | confirmed
    score: Mapped[float] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(20))  # auto | user
    transaction: Mapped[BankTransaction] = relationship(back_populates="links")


class RejectedLink(Base):
    """A document a person said does not justify this movement: never proposed again."""

    __tablename__ = "rejected_link"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_transaction.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class ExportSettings(Base):
    """Per-organization mapping used by the accounting export (Odoo)."""

    __tablename__ = "export_settings"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), primary_key=True
    )
    # category key -> Odoo account (code or name, exactly as in the chart of accounts)
    account_map: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    # VAT rate ("17.00") -> exact Odoo tax name
    tax_map: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    journal: Mapped[str] = mapped_column(String(100), default="")


class ExportBatch(Base):
    """One generated export, kept so already exported documents can be flagged."""

    __tablename__ = "export_batch"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    document_count: Mapped[int] = mapped_column(Integer)
    include_exported: Mapped[bool] = mapped_column(default=False)
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    filename: Mapped[str] = mapped_column(String(200))


class ExportBatchDocument(Base):
    __tablename__ = "export_batch_document"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("export_batch.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True, index=True
    )
