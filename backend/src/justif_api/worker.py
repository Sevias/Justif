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
def process_document(document_id: str, keep_edits: bool = False) -> None:
    from justif_api.db import get_sessionmaker
    from justif_api.models import Document, DocumentStatus
    from justif_api.processing import process

    doc_id = uuid.UUID(document_id)
    with get_sessionmaker()() as db:
        try:
            process(db, doc_id, keep_edits=keep_edits)
        except Exception as exc:
            db.rollback()
            doc = db.get(Document, doc_id)
            if doc is not None:
                doc.status = DocumentStatus.FAILED
                doc.error = "Erreur de traitement, réessaie plus tard."
                db.commit()
            log.exception("processing failed for %s", document_id)
            raise exc


@app.task(name="recrop_page", queue="documents", retry=0)
def recrop_page(document_id: str, index: int, quad: list[list[float]] | None, status: str) -> None:
    """Re-render a page after a manual crop; the document returns to `status`."""
    from justif_api.db import get_sessionmaker
    from justif_api.models import Document, DocumentStatus
    from justif_api.processing import recrop

    with get_sessionmaker()() as db:
        doc = db.get(Document, uuid.UUID(document_id))
        if doc is None:
            return
        try:
            recrop(db, doc, index, quad)
            doc.error = None
        except Exception:
            db.rollback()
            log.exception("recrop failed for %s", document_id)
            doc = db.get(Document, uuid.UUID(document_id))
            if doc is None:
                return
            doc.error = "Le recadrage a échoué ; l’image précédente est conservée."
        doc.status = DocumentStatus(status)
        db.commit()


@app.task(name="import_statement", queue="documents", retry=0)
def import_statement(statement_id: str) -> None:
    from justif_api.bank.importer import import_statement as run
    from justif_api.db import get_sessionmaker
    from justif_api.models import Statement

    with get_sessionmaker()() as db:
        try:
            run(db, uuid.UUID(statement_id))
        except Exception:
            db.rollback()
            log.exception("statement import failed for %s", statement_id)
            st = db.get(Statement, uuid.UUID(statement_id))
            if st is not None:
                st.status, st.error = "failed", "Erreur pendant l’import du relevé."
                db.commit()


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
