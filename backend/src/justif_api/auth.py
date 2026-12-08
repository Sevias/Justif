from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from justif_api.config import get_settings
from justif_api.db import get_db
from justif_api.models import Membership, Organization, User, UserSession
from justif_api.security import hash_token, new_session_token, verify_password

COOKIE_NAME = "justif_session"

router = APIRouter(prefix="/auth", tags=["auth"])

DbSession = Annotated[Session, Depends(get_db)]


@dataclass
class CurrentUser:
    user: User
    organization: Organization
    membership: Membership


def get_current_user(
    db: DbSession,
    justif_session: Annotated[str | None, Cookie()] = None,
) -> CurrentUser:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Non connecté")
    if not justif_session:
        raise unauthorized
    session = db.get(UserSession, hash_token(justif_session))
    if session is None or session.expires_at <= datetime.now(UTC):
        raise unauthorized
    # MVP: one organization per user. When accountants arrive, the active
    # organization will come from the request instead.
    membership = db.scalars(
        select(Membership).where(Membership.user_id == session.user_id).limit(1)
    ).first()
    if membership is None:
        raise unauthorized
    return CurrentUser(membership.user, membership.organization, membership)


Authenticated = Annotated[CurrentUser, Depends(get_current_user)]


class LoginRequest(BaseModel):
    email: str
    password: str


class OrganizationOut(BaseModel):
    id: str
    name: str
    country: str


class MeOut(BaseModel):
    email: str
    role: str
    organization: OrganizationOut


def _me(current: CurrentUser) -> MeOut:
    org = current.organization
    return MeOut(
        email=current.user.email,
        role=current.membership.role.value,
        organization=OrganizationOut(id=str(org.id), name=org.name, country=org.country),
    )


@router.post("/login")
def login(body: LoginRequest, response: Response, db: DbSession) -> MeOut:
    settings = get_settings()
    user = db.scalars(select(User).where(User.email == body.email.strip().lower())).first()
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "E-mail ou mot de passe incorrect")

    token = new_session_token()
    expires = datetime.now(UTC) + timedelta(days=settings.session_days)
    db.add(UserSession(token_hash=hash_token(token), user_id=user.id, expires_at=expires))
    db.execute(delete(UserSession).where(UserSession.expires_at <= datetime.now(UTC)))
    db.commit()

    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return _me(get_current_user(db, token))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    db: DbSession,
    justif_session: Annotated[str | None, Cookie()] = None,
) -> None:
    if justif_session:
        db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(justif_session)))
        db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")


@router.get("/me")
def me(current: Authenticated) -> MeOut:
    return _me(current)
