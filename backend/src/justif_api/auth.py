from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from justif_api.config import get_settings
from justif_api.db import get_db
from justif_api.models import Membership, Organization, Role, User, UserSession
from justif_api.pipeline.rules import valid_vat_number
from justif_api.security import hash_password, hash_token, new_session_token, verify_password

COOKIE_NAME = "justif_session"

router = APIRouter(prefix="/auth", tags=["auth"])

DbSession = Annotated[Session, Depends(get_db)]


@dataclass
class CurrentUser:
    user: User
    organization: Organization
    membership: Membership
    session: UserSession | None = None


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
    return CurrentUser(membership.user, membership.organization, membership, session)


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


# ------------------------------------------------------------------ profile

MIN_PASSWORD = 12


class ProfileOut(BaseModel):
    email: str
    role: str
    created_at: datetime
    other_sessions: int  # other browsers or devices signed in
    organization_name: str
    organization_vat: str | None
    country: str
    members: list[dict[str, str]]


def _profile(db: Session, current: CurrentUser) -> ProfileOut:
    now = datetime.now(UTC)
    others = db.scalar(
        select(func.count())
        .select_from(UserSession)
        .where(
            UserSession.user_id == current.user.id,
            UserSession.expires_at > now,
            UserSession.token_hash != (current.session.token_hash if current.session else ""),
        )
    )
    members = db.scalars(
        select(Membership).where(Membership.organization_id == current.organization.id)
    ).all()
    return ProfileOut(
        email=current.user.email,
        role=current.membership.role.value,
        created_at=current.user.created_at,
        other_sessions=others or 0,
        organization_name=current.organization.name,
        organization_vat=current.organization.vat_number,
        country=current.organization.country,
        members=[{"email": m.user.email, "role": m.role.value} for m in members],
    )


@router.get("/profile")
def profile(current: Authenticated, db: DbSession) -> ProfileOut:
    return _profile(db, current)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


@router.put("/password")
def change_password(body: PasswordChange, current: Authenticated, db: DbSession) -> ProfileOut:
    """Changing the password signs out every other browser or device."""
    if not verify_password(current.user.password_hash, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mot de passe actuel incorrect")
    new = body.new_password
    if len(new) < MIN_PASSWORD:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Le nouveau mot de passe doit faire au moins {MIN_PASSWORD} caractères",
        )
    if new == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choisis un mot de passe différent")
    if new.strip().lower() == current.user.email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ne choisis pas ton e-mail")
    current.user.password_hash = hash_password(new)
    _close_other_sessions(db, current)
    db.commit()
    return _profile(db, current)


def _close_other_sessions(db: Session, current: CurrentUser) -> None:
    keep = current.session.token_hash if current.session else ""
    db.execute(
        delete(UserSession).where(
            UserSession.user_id == current.user.id, UserSession.token_hash != keep
        )
    )


@router.post("/sessions/close-others")
def close_other_sessions(current: Authenticated, db: DbSession) -> ProfileOut:
    _close_other_sessions(db, current)
    db.commit()
    return _profile(db, current)


class OrganizationIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    vat_number: str | None = Field(default=None, max_length=20)


@router.put("/organization")
def update_organization(body: OrganizationIn, current: Authenticated, db: DbSession) -> ProfileOut:
    if current.membership.role != Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Réservé au propriétaire du compte")
    current.organization.name = body.name.strip()
    vat = (body.vat_number or "").replace(" ", "").replace(".", "").upper() or None
    if vat and not valid_vat_number(vat):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "N° de TVA invalide (ex. LU12345613)")
    current.organization.vat_number = vat
    db.commit()
    return _profile(db, current)
