"""Password hashing, TOTP, tokens and encryption of secrets at rest."""

import base64
import hashlib
import hmac
import secrets
import time

import pyotp
import segno
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

_hasher = PasswordHasher()
# Verified when an e-mail is unknown, so that a wrong address takes as long as a wrong
# password and does not reveal which accounts exist.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

MIN_PASSWORD_LENGTH = 12
TOTP_ISSUER = "OpenBüro"
RECOVERY_CODE_COUNT = 10


class SecretKeyMissingError(RuntimeError):
    pass


# --- Passwords ---------------------------------------------------------------------------


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def password_problem(password: str) -> str | None:
    """Why a new password is not acceptable, or None. Length beats composition rules."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"the password must be at least {MIN_PASSWORD_LENGTH} characters long"
    if len(set(password)) < 5:
        return "the password is too repetitive"
    return None


# --- Tokens --------------------------------------------------------------------------------


def new_token() -> str:
    return secrets.token_urlsafe(32)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def new_recovery_codes() -> list[str]:
    """Ten codes like 'k7q2-m9xd-4tpw' (60 bits each), shown once."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return [
        "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))
        for _ in range(RECOVERY_CODE_COUNT)
    ]


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


# --- Encryption of secrets at rest ----------------------------------------------------------


class SecretBox:
    """Encrypts small secrets (TOTP seeds) with a key derived from OPENBURO_SECRET_KEY."""

    def __init__(self, secret_key: str) -> None:
        if len(secret_key) < 32:
            raise SecretKeyMissingError(
                "OPENBURO_SECRET_KEY must be set to a random value of at least 32 characters"
            )
        digest = hashlib.sha256(b"openburo/secretbox/v1:" + secret_key.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str | None:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken:
            return None


# --- TOTP ----------------------------------------------------------------------------------


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, account: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=account, issuer_name=TOTP_ISSUER)


def totp_qr_svg(uri: str) -> str:
    """An inline SVG QR code: no external service ever sees the secret."""
    return str(segno.make(uri, error="m").svg_inline(scale=5))


def totp_match(secret: str, code: str, last_counter: int | None) -> int | None:
    """The time step the code belongs to (±1 step of clock drift), or None.

    A step at or before ``last_counter`` is refused: each code works only once.
    """
    code = "".join(ch for ch in code if ch.isdigit())
    if len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    now = int(time.time()) // totp.interval
    for counter in (now - 1, now, now + 1):
        if last_counter is not None and counter <= last_counter:
            continue
        if same(totp.generate_otp(counter), code):
            return counter
    return None
