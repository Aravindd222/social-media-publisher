from cryptography.fernet import Fernet
import pytest

from app.config import settings
from app.models.social_account import SocialAccount
from app.models.user import User
from app.scripts.encrypt_tokens import backfill_tokens
from app.services.crypto import (
    TokenEncryptionError,
    decrypt_token,
    encrypt_token,
    is_encrypted_token,
)


def test_encrypt_decrypt_roundtrip_and_none_handling():
    assert encrypt_token(None) is None
    assert decrypt_token(None) is None

    ct = encrypt_token("my-oauth-secret")
    assert ct is not None
    assert ct != "my-oauth-secret"
    assert is_encrypted_token(ct) is True
    assert is_encrypted_token("plain-text-token") is False
    assert decrypt_token(ct) == "my-oauth-secret"


def test_tampered_ciphertext_wrong_key_and_invalid_key_rejected(monkeypatch):
    ct = encrypt_token("secret-value")

    tampered = ct[:-4] + "XXXX"
    with pytest.raises(TokenEncryptionError):
        decrypt_token(tampered)

    other_key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", other_key)
    with pytest.raises(TokenEncryptionError):
        decrypt_token(ct)

    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    with pytest.raises(TokenEncryptionError):
        encrypt_token("abc")


def test_encrypt_tokens_backfill_dry_run_and_idempotency(db_session):
    user = User(email="backfill@example.com", password_hash="hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    acc = SocialAccount(
        user_id=user.id,
        platform="linkedin",
        platform_user_id="li-bf",
        access_token="plaintext-access",
        refresh_token="plaintext-refresh",
    )
    db_session.add(acc)
    db_session.commit()
    db_session.refresh(acc)

    # Dry-run counts but does not modify DB
    scanned, updated = backfill_tokens(dry_run=True)
    assert scanned == 1
    assert updated == 1
    db_session.refresh(acc)
    assert acc.access_token == "plaintext-access"

    # Real run encrypts both fields
    scanned, updated = backfill_tokens(dry_run=False)
    assert scanned == 1
    assert updated == 1
    db_session.refresh(acc)
    assert decrypt_token(acc.access_token) == "plaintext-access"
    assert decrypt_token(acc.refresh_token) == "plaintext-refresh"

    # Second run is idempotent (no double encryption)
    scanned2, updated2 = backfill_tokens(dry_run=False)
    assert scanned2 == 1
    assert updated2 == 0
    db_session.refresh(acc)
    assert decrypt_token(acc.access_token) == "plaintext-access"


def test_multifernet_key_rotation(db_session, monkeypatch):
    old_key = Fernet.generate_key().decode("utf-8")
    new_key = Fernet.generate_key().decode("utf-8")

    # Encrypt with old key only
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", old_key)
    ct_old = encrypt_token("rotate-me")
    assert decrypt_token(ct_old) == "rotate-me"

    # Configure MultiFernet: new_key (primary), old_key (secondary)
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", f"{new_key},{old_key}")
    assert decrypt_token(ct_old) == "rotate-me"

    # New encryptions use primary (new_key)
    ct_new = encrypt_token("fresh-secret")
    assert Fernet(new_key.encode("utf-8")).decrypt(ct_new.encode("utf-8")) == b"fresh-secret"

    # Rotate DB row from old_key -> new_key
    user = User(email="rotate@example.com", password_hash="hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    acc = SocialAccount(
        user_id=user.id,
        platform="linkedin",
        platform_user_id="li-rot",
        access_token=ct_old,
    )
    db_session.add(acc)
    db_session.commit()
    db_session.refresh(acc)

    scanned, updated = backfill_tokens(dry_run=False, rotate=True)
    assert scanned == 1
    assert updated == 1
    db_session.refresh(acc)
    assert Fernet(new_key.encode("utf-8")).decrypt(acc.access_token.encode("utf-8")) == b"rotate-me"

    # Rotating again is a no-op
    scanned2, updated2 = backfill_tokens(dry_run=False, rotate=True)
    assert scanned2 == 1
    assert updated2 == 0
