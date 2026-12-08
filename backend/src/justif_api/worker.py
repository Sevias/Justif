"""Background jobs (Procrastinate, backed by PostgreSQL).

Run with: procrastinate --app=justif_api.worker.app worker
The API only defers jobs; the worker image has the OCR pipeline installed.
"""

import logging
import uuid

from procrastinate import App, PsycopgConnector

from justif_api.config import get_settings

log = logging.getLogger("justif.worker")

app = App(connector=PsycopgConnector(conninfo=get_settings().libpq_url))


@app.task(name="ping")
def ping(message: str = "pong") -> str:
    log.info("ping: %s", message)
    return message


@app.task(name="process_document", queue="documents", retry=2)
def process_document(document_id: str) -> None:
    from justif_api.db import get_sessionmaker
    from justif_api.models import Document, DocumentStatus
    from justif_api.processing import process

    doc_id = uuid.UUID(document_id)
    with get_sessionmaker()() as db:
        try:
            process(db, doc_id)
        except Exception as exc:
            db.rollback()
            doc = db.get(Document, doc_id)
            if doc is not None:
                doc.status = DocumentStatus.FAILED
                doc.error = "Erreur de traitement, réessaie plus tard."
                db.commit()
            log.exception("processing failed for %s", document_id)
            raise exc


@app.periodic(cron="* * * * *")
@app.task(name="poll_mailbox", queue="mail", queueing_lock="poll_mailbox")
def poll_mailbox(timestamp: int) -> int:
    """Read the ingestion mailbox (no-op until JUSTIF_MAIL_IMAP_HOST is set)."""
    from justif_api.db import get_sessionmaker
    from justif_api.mail import poll

    settings = get_settings()
    if not settings.mail_enabled:
        return 0
    with get_sessionmaker()() as db:
        return poll(db, settings)
