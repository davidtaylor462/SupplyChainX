"""Passwords are stored as scrypt hashes; sessions are short-lived signed tokens."""

import hashlib
import hmac
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session

from supplychainx.db import models as m

ROLES = ("viewer", "planner", "approver")  # each includes the ones before it
TOKEN_HOURS = 8
_bearer = HTTPBearer(auto_error=False)


class Identity(BaseModel):
    username: str
    role: str


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, expected = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), expected)


def create_user(session: Session, username: str, password: str, role: str) -> None:
    session.merge(m.User(username=username, role=role, password_hash=hash_password(password)))


def issue_token(identity: Identity, secret: str) -> str:
    expires = datetime.now(UTC) + timedelta(hours=TOKEN_HOURS)
    return jwt.encode({"sub": identity.username, "role": identity.role, "exp": expires}, secret, "HS256")


def require_role(needed: str) -> Callable[..., Identity]:
    def dependency(
        request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)
    ) -> Identity:
        if credentials is None:
            raise HTTPException(401, "sign in first")
        try:
            claims = jwt.decode(
                credentials.credentials, request.app.state.deps.settings.jwt_secret, algorithms=["HS256"])
            identity = Identity(username=claims["sub"], role=claims["role"])
            rank = ROLES.index(identity.role)
        except (jwt.PyJWTError, KeyError, ValueError) as error:
            raise HTTPException(401, "invalid or expired sign-in") from error
        if rank < ROLES.index(needed):
            raise HTTPException(403, f"this needs the {needed} role")
        return identity

    return dependency
