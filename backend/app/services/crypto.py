from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import settings


class TokenEncryptionError(Exception):
    """Raised when token encryption/decryption or key configuration fails."""


def _parse_fernet_keys() -> list[Fernet]:
    raw = settings.TOKEN_ENCRYPTION_KEY
    if not raw or not raw.strip():
        raise TokenEncryptionError("TOKEN_ENCRYPTION_KEY is not configured")

    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        raise TokenEncryptionError("TOKEN_ENCRYPTION_KEY is not configured")

    fernets: list[Fernet] = []
    for k in keys:
        try:
            fernets.append(Fernet(k.encode("utf-8")))
        except Exception as exc:
            raise TokenEncryptionError("Invalid TOKEN_ENCRYPTION_KEY format") from exc
    return fernets


def get_fernet() -> MultiFernet:
    return MultiFernet(_parse_fernet_keys())


def encrypt_token(plaintext: str | None) -> str | None:
    if plaintext is None:
        return None
    fernet = get_fernet()
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_token(ciphertext: str | None) -> str | None:
    if ciphertext is None:
        return None
    fernet = get_fernet()
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise TokenEncryptionError("Failed to decrypt stored token") from exc


def rotate_token(ciphertext: str | None) -> str | None:
    if ciphertext is None:
        return None
    fernet = get_fernet()
    try:
        return fernet.rotate(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise TokenEncryptionError("Failed to rotate stored token") from exc


def is_encrypted_with_primary(value: str | None) -> bool:
    if not value:
        return True
    primary = _parse_fernet_keys()[0]
    try:
        primary.decrypt(value.encode("utf-8"))
        return True
    except InvalidToken:
        return False


def is_encrypted_token(value: str | None) -> bool:
    if not value:
        return True
    try:
        get_fernet().decrypt(value.encode("utf-8"))
        return True
    except InvalidToken:
        return False
