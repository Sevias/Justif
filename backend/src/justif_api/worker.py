"""Background jobs (Procrastinate, backed by PostgreSQL).

Run with: procrastinate --app=justif_api.worker.app worker
The document pipeline (OCR, extraction) will be added here from phase 1.
"""

import logging

from procrastinate import App, PsycopgConnector

from justif_api.config import get_settings

log = logging.getLogger("justif.worker")

app = App(connector=PsycopgConnector(conninfo=get_settings().libpq_url))


@app.task(name="ping")
def ping(message: str = "pong") -> str:
    log.info("ping: %s", message)
    return message
