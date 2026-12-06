"""One-time password links: the only way a password is ever handed to a user.

The system never generates, displays, or emails a plaintext password.  New
accounts get an unusable random hash plus a *setup* link; forgotten passwords
and administrator-initiated resets get a *reset* link.
"""

import secrets
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.auth import _token_hash, hash_password
from app.config import settings
from app.models import PasswordResetToken, User
from app.utils import taipei_now

LinkPurpose = Literal["reset", "setup"]


def unusable_password_hash() -> str:
    """A bcrypt hash of a discarded random secret: nobody can log in with it."""
    return hash_password(secrets.token_urlsafe(32))


def link_purpose_for(user: User) -> LinkPurpose:
    """Accounts that have never chosen their own password get setup wording."""
    return "setup" if user.must_change_password else "reset"


def link_lifetime(purpose: LinkPurpose) -> timedelta:
    hours = (
        settings.ACCOUNT_SETUP_EXPIRE_HOURS
        if purpose == "setup"
        else settings.PASSWORD_RESET_EXPIRE_HOURS
    )
    return timedelta(hours=hours)


def build_link_url(raw_token: str) -> str:
    return (
        f"{settings.PUBLIC_BASE_URL.rstrip('/')}/reset-password?token="
        f"{quote(raw_token, safe='')}"
    )


def issue_password_link(
    db: Session,
    user: User,
    *,
    purpose: LinkPurpose,
    issued_by: User | None = None,
    request_ip: str | None = None,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Stage a new one-time link in the caller's transaction.

    Any earlier unused link for the same user stops working, so only the most
    recent email is ever valid.  Returns ``(url, expires_at)``; the caller
    commits before sending the email.
    """
    now = now or taipei_now()
    raw_token = secrets.token_urlsafe(32)
    expires_at = now + link_lifetime(purpose)
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.used_at.is_(None),
    ).update({"used_at": now}, synchronize_session=False)
    db.add(PasswordResetToken(
        user_id=user.id,
        token_hash=_token_hash(raw_token),
        request_ip=request_ip,
        purpose=purpose,
        issued_by_admin_id=issued_by.id if issued_by else None,
        created_at=now,
        expires_at=expires_at,
    ))
    return build_link_url(raw_token), expires_at
