import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.apitokens.models import ApiToken, TokenScope
from core.audit.service import Actor, record
from core.auth import crypto
from core.errors import ConflictError, ForbiddenError, NotFoundError
from core.users.models import User

TOKEN_PREFIX = "obk_"
LAST_USED_EVERY = timedelta(minutes=5)  # do not write on every call


@dataclass(frozen=True)
class NewToken:
    token: ApiToken
    plaintext: str  # shown once, never stored


@dataclass(frozen=True)
class Authenticated:
    token: ApiToken
    user: User

    def can(self, scope: TokenScope) -> bool:
        return scope.value in self.token.scopes


def create_token(
    session: Session, user: User, name: str, scopes: set[TokenScope], days: int, max_days: int
) -> NewToken:
    name = " ".join(name.split())[:100]
    if not name:
        raise ConflictError("the token needs a name")
    if not 1 <= days <= max_days:
        raise ConflictError(f"a token is valid for 1 to {max_days} days")
    plaintext = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = ApiToken(
        user_id=user.id,
        name=name,
        token_hash=crypto.sha256(plaintext),
        prefix=plaintext[:10],
        scopes=sorted({TokenScope.READ.value, *(s.value for s in scopes)}),
        expires_at=datetime.now(UTC) + timedelta(days=days),
    )
    session.add(token)
    session.flush()
    record(
        session,
        Actor.user(user.id, role=user.role.value),
        "api_token.create",
        "api_token",
        token.id,
        {"scopes": token.scopes, "days": days},
    )
    session.commit()
    return NewToken(token, plaintext)


def list_tokens(session: Session, user_id: uuid.UUID) -> list[ApiToken]:
    return list(
        session.scalars(
            select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.created_at.desc())
        )
    )


def revoke_token(session: Session, user: User, token_id: uuid.UUID) -> None:
    token = session.get(ApiToken, token_id)
    if token is None:
        raise NotFoundError("token", token_id)
    if token.user_id != user.id and not user.is_admin:
        raise ForbiddenError("only the owner or an admin can revoke a token")
    if token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        record(
            session,
            Actor.user(user.id, role=user.role.value),
            "api_token.revoke",
            "api_token",
            token.id,
        )
        session.commit()


def authenticate(session: Session, authorization: str | None) -> Authenticated | None:
    """The token and its user for an ``Authorization: Bearer obk_…`` header, if valid."""
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value.startswith(TOKEN_PREFIX):
        return None
    token = session.scalar(select(ApiToken).where(ApiToken.token_hash == crypto.sha256(value)))
    now = datetime.now(UTC)
    if token is None or token.revoked_at is not None or token.expires_at <= now:
        return None
    user = session.get(User, token.user_id)
    if user is None or not user.is_active:
        return None
    if token.last_used_at is None or now - token.last_used_at > LAST_USED_EVERY:
        token.last_used_at = now
        session.commit()
    return Authenticated(token, user)
