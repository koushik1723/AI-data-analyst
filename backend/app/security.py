"""Authentication: bcrypt password hashes + short-lived JWT access tokens."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import text

from app.config import JWT_EXPIRE_MINUTES, JWT_SECRET
from app.db import auth_engine

ALGORITHM = "HS256"
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/v1/auth/token")

# Compared against when the username doesn't exist, so a wrong username takes as long as
# a wrong password (no timing hint about which usernames exist).
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt())


@dataclass
class User:
    username: str
    role: str


def hash_password(password: str) -> str:
    if len(password.encode()) > 72:
        raise ValueError("Password too long (max 72 bytes for bcrypt)")
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _check(password: str, hashed: bytes) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed)
    except ValueError:  # e.g. password longer than 72 bytes
        return False


def authenticate(username: str, password: str) -> User | None:
    with auth_engine.connect() as conn:
        row = conn.execute(
            text("SELECT username, password_hash, role FROM auth.users "
                 "WHERE username = :u AND is_active"),
            {"u": username},
        ).first()
    if row is None:
        _check(password, _DUMMY_HASH)
        return None
    if not _check(password, row.password_hash.encode()):
        return None
    return User(username=row.username, role=row.role)


def create_access_token(user: User, minutes: int = JWT_EXPIRE_MINUTES) -> str:
    if not JWT_SECRET:
        raise RuntimeError("JWT_SECRET is not set in .env")
    now = datetime.now(timezone.utc)
    claims = {"sub": user.username, "role": user.role, "iat": now,
              "exp": now + timedelta(minutes=minutes)}
    return jwt.encode(claims, JWT_SECRET, algorithm=ALGORITHM)


def current_user(token: str = Depends(oauth2_scheme)) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        claims = jwt.decode(token, JWT_SECRET, algorithms=[ALGORITHM],
                            options={"require": ["sub", "exp"]})
    except jwt.PyJWTError:
        raise unauthorized
    return User(username=claims["sub"], role=claims.get("role", "analyst"))
