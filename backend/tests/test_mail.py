import io
import uuid
from collections.abc import Iterator
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from justif_api import mail
from justif_api.config import Settings
from justif_api.db import get_sessionmaker
from justif_api.models import Document, MailMessage, MailSender, Membership, Statement, User
from tests.conftest import PASSWORD
from tests.test_upload import logged_in  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def job_queue() -> Iterator[None]:
    """Mail is handled in the worker, where the job queue is open."""
    from justif_api.worker import app

    app.open()
    try:
        yield
    finally:
        app.close()


AUTH_OK = (
    "mx.example; dkim=pass header.i=@example.com; spf=pass; dmarc=pass header.from=example.com"
)


def settings(**kw: object) -> Settings:
    base: dict[str, object] = {
        "mail_imap_host": "imap.example",
        "mail_imap_user": "justif@example.net",
        "mail_require_auth": True,
    }
    return Settings(**{**base, **kw})  # type: ignore[arg-type]


def pdf_bytes(text: str = "TOTAL 10.30") -> bytes:
    from PIL import ImageDraw, ImageFont

    im = Image.new("RGB", (800, 1100), "white")
    ImageDraw.Draw(im).text((80, 120), text, fill="black", font=ImageFont.load_default(size=40))
    buf = io.BytesIO()
    im.save(buf, "PDF", resolution=100)
    return buf.getvalue()


def photo_bytes(size: int = 900) -> bytes:
    import os

    # Noise does not compress: a realistic photo size without a large fixture.
    im = Image.frombytes("RGB", (size, size), os.urandom(size * size * 3))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def message(
    sender: str = "owner@example.com",
    auth: str | None = AUTH_OK,
    attach: list[tuple[str, bytes, str, str]] | None = None,
    message_id: str | None = None,
    subject: str = "Fwd: Votre facture",
) -> bytes:
    msg = EmailMessage()
    msg["From"] = f"Owner <{sender}>"
    msg["To"] = "justif@example.net"
    msg["Subject"] = subject
    msg["Message-ID"] = message_id or f"<{uuid.uuid4()}@example.com>"
    if auth:
        msg["Authentication-Results"] = auth
    msg.set_content("Voir pièce jointe")
    for name, data, maintype, subtype in attach or []:
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return bytes(msg)


def handle(raw: bytes, **kw: object) -> MailMessage:
    with get_sessionmaker()() as db:
        entry = mail.handle_message(db, raw, settings(**kw))
        db.expunge(entry)
        return entry


def documents() -> list[Document]:
    with get_sessionmaker()() as db:
        return list(db.scalars(select(Document)))


def test_forwarded_pdf_and_photo_become_documents(owner: str) -> None:
    raw = message(
        attach=[
            ("facture.pdf", pdf_bytes(), "application", "pdf"),
            ("ticket.jpg", photo_bytes(), "image", "jpeg"),
        ]
    )
    entry = handle(raw)
    assert (entry.status, entry.document_count) == ("accepted", 2)
    docs = documents()
    assert {d.content_type for d in docs} == {"application/pdf", "image/jpeg"}
    assert {d.source for d in docs} == {"email"}
    assert docs[0].source_detail == "Fwd: Votre facture — owner@example.com"
    # The same message read twice is not ingested twice.
    assert handle(raw).id == entry.id
    assert len(documents()) == 2


def test_reconciliation_subject_sends_pdfs_to_statements(owner: str) -> None:
    assert mail.is_for_reconciliation("Relevé Visa novembre")
    assert mail.is_for_reconciliation("TR: releves carte")
    assert mail.is_for_reconciliation("Mouvements comptes")
    assert not mail.is_for_reconciliation("Fwd: Votre facture")
    assert not mail.is_for_reconciliation(None)

    entry = handle(
        message(
            subject="Relevé Visa novembre",
            attach=[("visa.pdf", pdf_bytes("VISA 4810"), "application", "pdf")],
        )
    )
    assert (entry.status, entry.document_count) == ("accepted", 1)
    assert entry.detail == "visa.pdf : relevé de carte importé"
    assert documents() == []  # never shown as a receipt
    with get_sessionmaker()() as db:
        [st] = db.scalars(select(Statement))
        assert (st.format, st.filename) == ("card_pdf", "visa.pdf")


def test_unknown_sender_is_ignored(owner: str) -> None:
    entry = handle(
        message(sender="someone@example.com", attach=[("f.pdf", pdf_bytes(), "application", "pdf")])
    )
    assert entry.status == "unknown_sender"
    assert documents() == []


def test_spoofed_sender_is_refused(owner: str) -> None:
    forged = (
        "mx.example; dkim=fail header.i=@example.com; spf=softfail;"
        " dmarc=fail header.from=example.com"
    )
    for auth in (None, forged):
        entry = handle(message(auth=auth, attach=[("f.pdf", pdf_bytes(), "application", "pdf")]))
        assert entry.status == "not_authenticated"
    assert documents() == []


def declare_sender(address: str, owner_email: str) -> None:
    with get_sessionmaker()() as db:
        user = db.scalars(select(User).where(User.email == owner_email)).one()
        membership = db.scalars(select(Membership).where(Membership.user_id == user.id)).one()
        db.add(
            MailSender(organization_id=membership.organization_id, user_id=user.id, address=address)
        )
        db.commit()


def test_declared_sender_maps_to_account(owner: str) -> None:
    auth = "mx.example; dkim=pass header.d=gmail.com; dmarc=pass header.from=gmail.com"
    raw = message(
        sender="perso@gmail.com", auth=auth, attach=[("f.pdf", pdf_bytes(), "application", "pdf")]
    )
    assert handle(raw).status == "unknown_sender"
    declare_sender("perso@gmail.com", owner)
    entry = handle(
        message(
            sender="perso@gmail.com",
            auth=auth,
            attach=[("f.pdf", pdf_bytes(), "application", "pdf")],
        ),
    )
    assert entry.status == "accepted"


def test_sender_list_is_managed_by_owner(logged_in: TestClient, owner: str) -> None:  # noqa: F811
    assert logged_in.post("/api/mail/senders", json={"address": "bad"}).status_code == 400
    added = logged_in.post("/api/mail/senders", json={"address": " Perso@Gmail.com "})
    assert added.status_code == 201, added.text
    assert added.json()["address"] == "perso@gmail.com"
    assert added.json()["account_email"] == owner
    dup = logged_in.post("/api/mail/senders", json={"address": "perso@gmail.com"})
    assert dup.status_code == 409
    assert [s["address"] for s in logged_in.get("/api/mail/senders").json()] == ["perso@gmail.com"]
    assert "perso@gmail.com" in logged_in.get("/api/mail/info").json()["senders"]

    sender_id = added.json()["id"]
    assert logged_in.delete(f"/api/mail/senders/{sender_id}").status_code == 204
    assert logged_in.get("/api/mail/senders").json() == []
    assert logged_in.delete(f"/api/mail/senders/{sender_id}").status_code == 404


def test_members_can_read_but_not_change_senders(logged_in: TestClient, owner: str) -> None:  # noqa: F811
    with get_sessionmaker()() as db:
        user = db.scalars(select(User).where(User.email == owner)).one()
        membership = db.scalars(select(Membership).where(Membership.user_id == user.id)).one()
        membership.role = "member"  # type: ignore[assignment]
        db.commit()
    assert logged_in.get("/api/mail/senders").status_code == 200
    assert logged_in.post("/api/mail/senders", json={"address": "a@b.lu"}).status_code == 403


def test_signature_logos_are_not_documents(owner: str) -> None:
    entry = handle(message(attach=[("logo.png", photo_bytes(40)[:5000], "image", "jpeg")]))
    assert entry.status == "no_attachment"


class FakeImap:
    instances: list["FakeImap"] = []

    def __init__(self, host: str, port: int, timeout: int) -> None:
        self.capabilities = ("IMAP4REV1", "MOVE")
        self.moved: list[bytes] = []
        self.searches: list[object] = []
        self.messages = {b"7": message(attach=[("f.pdf", pdf_bytes(), "application", "pdf")])}
        FakeImap.instances.append(self)

    def login(self, user: str, password: str) -> None: ...
    def create(self, folder: str) -> tuple[str, list[bytes]]:
        return "NO", [b"exists"]

    def select(self, folder: str) -> tuple[str, list[bytes]]:
        return "OK", [b"1"]

    def uid(self, command: str, *args: object) -> tuple[str, list[object]]:
        if command == "SEARCH":
            self.searches.append(args[0])
            return "OK", [b" ".join(self.messages)]
        if command == "FETCH":
            uid = args[0]
            assert isinstance(uid, bytes)
            return "OK", [(b"7 (BODY[] {123}", self.messages[uid]), b")"]
        if command == "MOVE":
            uid = args[0]
            assert isinstance(uid, bytes)
            self.moved.append(uid)
            return "OK", []
        raise AssertionError(command)

    def logout(self) -> None: ...


def test_poll_reads_and_moves_new_messages(owner: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", FakeImap)
    with get_sessionmaker()() as db:
        assert mail.poll(db, settings()) == 1
    assert FakeImap.instances[-1].moved == [b"7"]
    # Messages already opened in webmail are still picked up.
    assert FakeImap.instances[-1].searches == ["ALL"]
    assert len(documents()) == 1


def test_mail_api(client: TestClient, owner: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JUSTIF_MAIL_IMAP_HOST", "imap.example")
    monkeypatch.setenv("JUSTIF_MAIL_IMAP_USER", "justif@example.net")
    from justif_api.config import get_settings

    get_settings.cache_clear()
    try:
        handle(message(sender="owner@example.com", auth=None))
        client.post("/api/auth/login", json={"email": owner, "password": PASSWORD})
        info = client.get("/api/mail/info").json()
        assert info == {
            "enabled": True,
            "address": "justif@example.net",
            "senders": ["owner@example.com"],
        }
        [log] = client.get("/api/mail/messages").json()
        assert log["status"] == "not_authenticated"
    finally:
        get_settings.cache_clear()
