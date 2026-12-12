import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Response, status
from sqlalchemy import text

from justif_api import auth, documents, mail, storage, worker
from justif_api.bank import api as bank
from justif_api.bank import reconciliation
from justif_api.db import get_engine
from justif_api.export import api as export_api

log = logging.getLogger("justif")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        storage.ensure_bucket()
    except Exception:  # storage may start after the API; /api/health reports it
        log.warning("Could not reach object storage at startup", exc_info=True)
    # The API only defers jobs: a sync connection pool is enough.
    worker.app.open()
    try:
        yield
    finally:
        worker.app.close()


app = FastAPI(
    title="Justif API", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json"
)

api = APIRouter(prefix="/api")
api.include_router(auth.router)
api.include_router(documents.router)
api.include_router(mail.router)
api.include_router(bank.router)
api.include_router(reconciliation.router)
api.include_router(export_api.router)


@api.get("/health")
def health(response: Response) -> dict[str, bool]:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("select 1"))
        db_ok = True
    except Exception:
        db_ok = False
    s3_ok = storage.bucket_reachable()
    if not (db_ok and s3_ok):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"database": db_ok, "storage": s3_ok}


app.include_router(api)
