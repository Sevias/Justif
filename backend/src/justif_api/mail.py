"""Email ingestion: forward a receipt or an invoice to a dedicated mailbox.

The worker reads the mailbox over IMAP every minute. Each new message is accepted
only if its sender is a known account (or one of the senders declared in Mon compte) and, by
default, if the receiving mail server vouches for the sender's domain (DKIM/DMARC):
otherwise anyone could put documents into the books by spoofing a From line.
Accepted attachments (PDF and photos) go through the same path as a web upload.
Every message read is logged in `mail_message`, then moved out of the inbox.
"""

import contextlib
import email
import email.policy
import hashlib
import imaplib
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import getaddresses

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from justif_api.auth import Authenticated, DbSession
from justif_api.config import Settings, get_settings
from justif_api.ingest import IngestedStatement, RejectedFile, ingest_any, sniff_content_type
from justif_api.models import MailMessage, MailSender, Membership, Role, User

log = logging.getLogger("justif.mail")

# Images below this size are logos, signatures and tracking pixels, not documents.
MIN_IMAGE_BYTES = 20 * 1024


@dataclass
class Attachment:
    filename: str | None
    data: bytes


@dataclass
class Outcome:
    status: str
    detail: str | None = None
    documents: list[str] = field(default_factory=list)


def parse(raw: bytes) -> EmailMessage:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    assert isinstance(msg, EmailMessage)
    return msg


def sender_address(msg: EmailMessage) -> str:
    pairs = getaddresses([str(msg.get("From", ""))])
    return pairs[0][1].strip().lower() if pairs else ""


def is_authenticated(msg: EmailMessage, sender: str) -> bool:
    """Trust only the topmost Authentication-Results header, added by our mail server."""
    results = msg.get_all("Authentication-Results") or []
    if not results or "@" not in sender:
        return False
    verdict = str(results[0]).lower()
    domain = sender.rsplit("@", 1)[1]
    if re.search(r"\bdmarc=pass\b", verdict) and f"header.from={domain}" in verdict:
        return True
    for m in re.finditer(r"\bdkim=pass\b[^;]*", verdict):
        signed = re.search(r"header\.(?:d|i)=@?([\w.-]+)", m.group(0))
        if signed and (signed.group(1) == domain or domain.endswith("." + signed.group(1))):
            return True
    return False


def attachments(msg: EmailMessage) -> list[Attachment]:
    """PDFs, photos and bank statements attached to the message, forwarded ones included."""
    from justif_api.bank.parsers import detect_format

    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        # The body itself is not a document; CSV/XML statements come as attachments.
        if part.get_content_maintype() == "text" and part.get_filename() is None:
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        kind = sniff_content_type(payload[:16])
        if kind is None:
            if detect_format(payload):
                out.append(Attachment(part.get_filename(), payload))
            continue
        if kind.startswith("image/") and len(payload) < MIN_IMAGE_BYTES:
            continue
        out.append(Attachment(part.get_filename(), payload))
    return out


# A subject with one of these words sends the PDFs to reconciliation (card statements),
# never to the receipts: "Relevé Visa novembre", "Réconciliation", "Mouvements compte".
RECONCILIATION_WORDS = re.compile(
    r"\b(relev[ée]s?|r[ée]conciliations?|rapprochements?|mouvements?|statements?)\b",
    re.IGNORECASE,
)


def is_for_reconciliation(subject: str | None) -> bool:
    return bool(subject and RECONCILIATION_WORDS.search(subject))


def resolve_sender(db: Session, sender: str) -> tuple[User, Membership] | None:
    """The account a sender files under: the one its declared sender points to, else the
    sender's own account when its address is a login. None when neither exists."""
    declared = db.scalars(select(MailSender).where(MailSender.address == sender)).first()
    if declared is not None:
        user = db.get(User, declared.user_id)
        membership = db.scalars(
            select(Membership).where(
                Membership.user_id == declared.user_id,
                Membership.organization_id == declared.organization_id,
            )
        ).first()
    else:
        user = db.scalars(select(User).where(func.lower(User.email) == sender)).first()
        membership = (
            db.scalars(select(Membership).where(Membership.user_id == user.id)).first()
            if user
            else None
        )
    if user is None or membership is None:
        return None
    return user, membership


def handle_message(db: Session, raw: bytes, settings: Settings) -> MailMessage:
    """Process one raw message; returns its log entry (already committed)."""
    msg = parse(raw)
    message_id = (
        str(msg.get("Message-ID", "")).strip() or "sha256:" + hashlib.sha256(raw).hexdigest()
    )
    seen = db.scalars(select(MailMessage).where(MailMessage.message_id == message_id)).first()
    if seen is not None:
        return seen
    sender = sender_address(msg)
    subject = str(msg.get("Subject", ""))[:500] or None
    entry = MailMessage(
        message_id=message_id[:500], sender=sender[:320], subject=subject, status="received"
    )
    db.add(entry)

    resolved = resolve_sender(db, sender)
    if resolved is None:
        entry.status, entry.detail = "unknown_sender", "Expéditeur inconnu : message ignoré."
        db.commit()
        return entry
    user, membership = resolved
    entry.organization_id = membership.organization_id
    if settings.mail_require_auth and not is_authenticated(msg, sender):
        entry.status = "not_authenticated"
        entry.detail = "Le serveur mail n’a pas pu confirmer l’expéditeur (DKIM/DMARC)."
        db.commit()
        return entry

    for_reconciliation = is_for_reconciliation(subject)
    files = attachments(msg)
    if not files:
        entry.status = "no_attachment"
        entry.detail = "Aucune pièce jointe PDF ou photo."
        db.commit()
        return entry

    created, notes = 0, []
    for att in files:
        try:
            got = ingest_any(
                db,
                organization_id=membership.organization_id,
                user_id=user.id,
                filename=att.filename,
                data=att.data,
                source="email",
                source_detail=f"{subject or '(sans objet)'} — {sender}",
                statements_only=for_reconciliation,
            )
        except RejectedFile as exc:
            notes.append(str(exc))
            continue
        if isinstance(got, IngestedStatement):
            if got.duplicate:
                notes.append(f"{att.filename or 'relevé'} : déjà importé")
            else:
                card = got.statement.format == "card_pdf"
                what = "relevé de carte" if card else "relevé bancaire"
                notes.append(f"{att.filename or 'relevé'} : {what} importé")
                created += 1
            continue
        if got.duplicate:
            notes.append(f"{att.filename or 'pièce jointe'} : déjà reçu")
        else:
            created += 1
    entry.status = "accepted" if created else "no_attachment"
    entry.document_count = created
    entry.detail = "; ".join(notes) or None
    db.commit()
    return entry


# ------------------------------------------------------------------- IMAP


def poll(db: Session, settings: Settings, limit: int = 50) -> int:
    """Read new messages from the mailbox. Returns how many were handled."""
    if not settings.mail_enabled:
        return 0
    imap = imaplib.IMAP4_SSL(settings.mail_imap_host, settings.mail_imap_port, timeout=60)
    try:
        imap.login(settings.mail_imap_user, settings.mail_imap_password)
        done = settings.mail_done_folder
        if done:
            imap.create(_quote(done))  # fails harmlessly when it exists
        typ, _ = imap.select(_quote(settings.mail_imap_folder))
        if typ != "OK":
            raise RuntimeError(f"cannot open folder {settings.mail_imap_folder}")
        # With a done folder, everything still in the source folder is unprocessed, even
        # if someone opened it in webmail first; without one, the \Seen flag is the marker.
        typ, data = imap.uid("SEARCH", "ALL" if done else "UNSEEN")
        uids = data[0].split()[:limit] if typ == "OK" and data and data[0] else []
        for uid in uids:
            typ, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None) if typ == "OK" else None
            if not isinstance(raw, bytes):
                continue
            try:
                entry = handle_message(db, raw, settings)
                log.info("mail %s from %s: %s", uid.decode(), entry.sender, entry.status)
            except Exception:
                db.rollback()
                log.exception("mail %s could not be handled; left unread", uid.decode())
                continue
            if done:
                if "MOVE" in imap.capabilities:
                    imap.uid("MOVE", uid, _quote(done))
                else:
                    imap.uid("COPY", uid, _quote(done))
                    imap.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
                    imap.expunge()
            else:
                imap.uid("STORE", uid, "+FLAGS", "(\\Seen)")
        return len(uids)
    finally:
        with contextlib.suppress(Exception):  # connection already gone
            imap.logout()


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


# -------------------------------------------------------------------- API

router = APIRouter(prefix="/mail", tags=["mail"])


class MailInfo(BaseModel):
    enabled: bool
    address: str | None
    senders: list[str]


class MailMessageOut(BaseModel):
    sender: str
    subject: str | None
    status: str
    detail: str | None
    document_count: int
    created_at: datetime


@router.get("/info")
def mail_info(current: Authenticated, db: DbSession) -> MailInfo:
    settings = get_settings()
    me = current.user.email.lower()
    declared = db.scalars(select(MailSender.address).where(MailSender.user_id == current.user.id))
    return MailInfo(
        enabled=settings.mail_enabled,
        address=settings.mail_address or settings.mail_imap_user or None,
        senders=[me, *declared],
    )


@router.get("/messages")
def mail_messages(current: Authenticated, db: DbSession) -> list[MailMessageOut]:
    """Recent messages from this organization's senders (accepted or not)."""
    me = current.user.email.lower()
    mine = [
        me,
        *db.scalars(select(MailSender.address).where(MailSender.user_id == current.user.id)),
    ]
    rows = db.scalars(
        select(MailMessage)
        .where(
            (MailMessage.organization_id == current.organization.id) | MailMessage.sender.in_(mine)
        )
        .order_by(MailMessage.created_at.desc())
        .limit(20)
    )
    return [
        MailMessageOut(
            sender=m.sender,
            subject=m.subject,
            status=m.status,
            detail=m.detail,
            document_count=m.document_count,
            created_at=m.created_at,
        )
        for m in rows
    ]


# ---------------------------------------------------------- accepted senders

ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class MailSenderIn(BaseModel):
    address: str = Field(min_length=3, max_length=320)


class MailSenderOut(BaseModel):
    id: int
    address: str
    account_email: str
    created_at: datetime


def _sender_out(row: MailSender) -> MailSenderOut:
    return MailSenderOut(
        id=row.id, address=row.address, account_email=row.user.email, created_at=row.created_at
    )


@router.get("/senders")
def list_senders(current: Authenticated, db: DbSession) -> list[MailSenderOut]:
    """Addresses whose forwarded documents are accepted in this organization."""
    rows = db.scalars(
        select(MailSender)
        .where(MailSender.organization_id == current.organization.id)
        .order_by(MailSender.address)
    )
    return [_sender_out(r) for r in rows]


@router.post("/senders", status_code=status.HTTP_201_CREATED)
def add_sender(body: MailSenderIn, current: Authenticated, db: DbSession) -> MailSenderOut:
    """Accept an address; its documents are filed under the owner's account."""
    if current.membership.role != Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Réservé au propriétaire du compte")
    address = body.address.strip().lower()
    if not ADDRESS.match(address):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Adresse e-mail invalide")
    if db.scalars(select(MailSender).where(MailSender.address == address)).first() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cette adresse est déjà acceptée")
    row = MailSender(
        organization_id=current.organization.id, user_id=current.user.id, address=address
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _sender_out(row)


@router.delete("/senders/{sender_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_sender(sender_id: int, current: Authenticated, db: DbSession) -> Response:
    if current.membership.role != Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Réservé au propriétaire du compte")
    row = db.get(MailSender, sender_id)
    if row is None or row.organization_id != current.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Expéditeur introuvable")
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
