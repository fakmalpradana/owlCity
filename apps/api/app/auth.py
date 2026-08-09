"""Accounts, sessions, and the role gate on every write route.

Two deliberate choices, both to avoid a dependency for something the standard
library already does correctly:

- Passwords use `hashlib.scrypt`. It is memory-hard, it is in the stdlib, and
  the cost parameters are stored next to each hash so they can be raised later
  without invalidating anyone's password.
- The session is an HMAC-signed cookie, not a row in a table. One server, one
  process: a stateless cookie needs no storage and no cleanup. The cost is that
  logout is client-side and a stolen cookie stays valid until it expires, which
  is why SESSION_TTL is short and rotating SESSION_SECRET revokes everything.

ponytail: no refresh tokens, no per-session revocation list. Add a session table
the day one account needs to be kicked out without rotating the secret.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db import get_connection, get_reader_connection

Role = Literal["viewer", "editor", "admin"]
ROLES: tuple[Role, ...] = ("viewer", "editor", "admin")
# Ascending authority: a route asking for "editor" also accepts "admin".
RANK: dict[str, int] = {role: index for index, role in enumerate(ROLES)}

COOKIE_NAME = "owlcity_session"
SESSION_TTL_S = 12 * 60 * 60

# scrypt cost. n=2**15 with r=8 is ~32 MB and a few tens of milliseconds, which
# is the usual interactive-login trade-off.
SCRYPT_N = 1 << 15
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32

# Verifying against this when the account does not exist keeps the "no such
# user" and "wrong password" paths the same length, so the response time does
# not say which one happened.
DUMMY_HASH_INPUT = b"owlcity-account-does-not-exist"


class AuthError(Exception):
    """Credentials or a session that we are not willing to accept."""


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    email: str
    role: Role


# --- passwords ---------------------------------------------------------------


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    if len(password) < 12:
        raise AuthError("Kata sandi minimal 12 karakter")
    if len(password.encode("utf-8")) > 1024:
        raise AuthError("Kata sandi terlalu panjang")
    salt = salt or secrets.token_bytes(SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=KEY_BYTES,
        maxmem=SCRYPT_N * SCRYPT_R * 256,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, expected_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        n_value, r_value, p_value = int(n), int(r), int(p)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except (AttributeError, ValueError):
        return False
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=n_value, r=r_value, p=p_value, dklen=len(expected),
        maxmem=n_value * r_value * 256,
    )
    return hmac.compare_digest(derived, expected)


def burn_time() -> None:
    """Spend roughly one hash on a login for an address that has no account."""
    hash_password("x" * 12, salt=DUMMY_HASH_INPUT[:SALT_BYTES])


# --- session cookie ----------------------------------------------------------


def _sign(secret: str, payload: bytes) -> bytes:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()


def issue_session(principal: Principal, secret: str, *, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + SESSION_TTL_S)
    payload = f"{principal.user_id}:{principal.role}:{expires}".encode()
    body = urlsafe_b64encode(payload).rstrip(b"=")
    signature = urlsafe_b64encode(_sign(secret, body)).rstrip(b"=")
    return f"{body.decode()}.{signature.decode()}"


def read_session(token: str, secret: str, *, now: float | None = None) -> tuple[UUID, Role]:
    try:
        body, signature = token.split(".", 1)
    except (AttributeError, ValueError):
        raise AuthError("Sesi tidak sah") from None
    encoded = body.encode()
    expected = urlsafe_b64encode(_sign(secret, encoded)).rstrip(b"=").decode()
    # Constant-time: a byte-by-byte comparison here leaks the signature.
    if not hmac.compare_digest(signature, expected):
        raise AuthError("Sesi tidak sah")
    try:
        padded = encoded + b"=" * (-len(encoded) % 4)
        user_id, role, expires = urlsafe_b64decode(padded).decode().split(":")
        identifier = UUID(user_id)
        deadline = int(expires)
    except (ValueError, UnicodeDecodeError):
        raise AuthError("Sesi tidak sah") from None
    if role not in RANK:
        raise AuthError("Sesi tidak sah")
    if (now if now is not None else time.time()) >= deadline:
        raise AuthError("Sesi kedaluwarsa, silakan masuk lagi")
    return identifier, role  # type: ignore[return-value]


# --- accounts ----------------------------------------------------------------


def normalise_email(email: str) -> str:
    cleaned = email.strip().lower()
    if "@" not in cleaned[1:] or len(cleaned) > 320:
        raise AuthError("Alamat surel tidak sah")
    return cleaned


def create_user(connection: Connection, email: str, password: str, role: str) -> UUID:
    if role not in RANK:
        raise AuthError(f"Peran harus salah satu dari: {', '.join(ROLES)}")
    identifier = uuid4()
    connection.execute(
        text("""INSERT INTO app.user (user_id, email, password_hash, role)
                VALUES (:user_id, :email, :password_hash, :role)"""),
        {"user_id": identifier, "email": normalise_email(email),
         "password_hash": hash_password(password), "role": role},
    )
    return identifier


def authenticate(connection: Connection, email: str, password: str) -> Principal:
    """Return the principal, or raise the same error whichever half was wrong."""
    invalid = AuthError("Surel atau kata sandi salah")
    try:
        address = normalise_email(email)
    except AuthError:
        burn_time()
        raise invalid from None
    row = connection.execute(
        text("SELECT user_id, email, password_hash, role FROM app.user WHERE email = :email"),
        {"email": address},
    ).mappings().first()
    if row is None:
        burn_time()
        raise invalid
    if not verify_password(password, row["password_hash"]):
        raise invalid
    return Principal(user_id=row["user_id"], email=row["email"], role=row["role"])


# --- request-time gate -------------------------------------------------------


def session_secret(request: Request) -> str:
    secret = getattr(request.app.state, "session_secret", "")
    if not secret:
        # Refusing is the only safe answer: with no secret every cookie the
        # server signs is forgeable by anyone who reads this source.
        raise HTTPException(status_code=503, detail="SESSION_SECRET belum diisi di .env")
    return secret


def current_principal(
    request: Request,
    connection: Connection = Depends(get_reader_connection),
) -> Principal:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Silakan masuk terlebih dahulu")
    try:
        user_id, role = read_session(token, session_secret(request))
    except AuthError as error:
        raise HTTPException(status_code=401, detail=str(error)) from None
    row = connection.execute(
        text("SELECT user_id, email, role FROM app.user WHERE user_id = :user_id"),
        {"user_id": user_id},
    ).mappings().first()
    # The cookie carries a role, but the database is the authority: a demotion
    # or a deletion has to take effect before the cookie expires.
    if row is None:
        raise HTTPException(status_code=401, detail="Akun tidak ditemukan lagi")
    if row["role"] != role:
        raise HTTPException(status_code=401, detail="Peran berubah, silakan masuk lagi")
    return Principal(user_id=row["user_id"], email=row["email"], role=row["role"])


def require_role(minimum: Role):
    """Dependency factory: reject anyone ranked below `minimum`."""

    def dependency(principal: Principal = Depends(current_principal)) -> Principal:
        if RANK[principal.role] < RANK[minimum]:
            raise HTTPException(
                status_code=403,
                detail=f"Aksi ini butuh peran {minimum}; peran Anda {principal.role}",
            )
        return principal

    return dependency


def touch_last_login(connection: Connection, user_id: UUID) -> None:
    connection.execute(
        text("UPDATE app.user SET last_login_at = timezone('utc', now()) "
             "WHERE user_id = :user_id"),
        {"user_id": user_id},
    )


__all__ = [
    "COOKIE_NAME",
    "SESSION_TTL_S",
    "AuthError",
    "Principal",
    "Role",
    "authenticate",
    "create_user",
    "current_principal",
    "get_connection",
    "hash_password",
    "issue_session",
    "normalise_email",
    "read_session",
    "require_role",
    "touch_last_login",
    "verify_password",
]
