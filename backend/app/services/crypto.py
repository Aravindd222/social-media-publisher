from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


class TokenEncryptionError(Exception):
    """Raised when token encryption/decryption or key configuration fails."""


def get_fernet() -> Fernet:
    key = settings.TOKEN_ENCRYPTION_KEY
    if not key:
        raise TokenEncryptionError("TOKEN_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise TokenEncryptionError("Invalid TOKEN_ENCRYPTION_KEY format") from exc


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


def is_encrypted_token(value: str | None) -> bool:
    if not value:
        return True
    try:
        get_fernet().decrypt(value.encode("utf-8"))
        return True
    except InvalidToken:
        return False
