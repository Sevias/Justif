from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from justif_api.auth import Authenticated, DbSession
from justif_api.models import Document

router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: str
    status: str
    original_filename: str | None
    created_at: datetime


@router.get("")
def list_documents(current: Authenticated, db: DbSession) -> list[DocumentOut]:
    rows = db.scalars(
        select(Document)
        .where(Document.organization_id == current.organization.id)
        .order_by(Document.created_at.desc())
        .limit(200)
    )
    return [
        DocumentOut(
            id=str(d.id),
            status=d.status.value,
            original_filename=d.original_filename,
            created_at=d.created_at,
        )
        for d in rows
    ]
