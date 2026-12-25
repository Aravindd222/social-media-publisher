"""Idempotent backfill script to encrypt plaintext SocialAccount tokens."""

import argparse
import logging

from app.database import SessionLocal
from app.models.social_account import SocialAccount
from app.services.crypto import encrypt_token, get_fernet, is_encrypted_token

logger = logging.getLogger(__name__)


def backfill_tokens(dry_run: bool = False) -> tuple[int, int]:
    """Encrypt any plaintext access_token/refresh_token rows. Returns (scanned, updated)."""
    get_fernet()  # Validate encryption key upfront
    db = SessionLocal()
    scanned = 0
    updated = 0
    try:
        accounts = db.query(SocialAccount).all()
        for account in accounts:
            scanned += 1
            changed = False
            if account.access_token and not is_encrypted_token(account.access_token):
                if not dry_run:
                    account.access_token = encrypt_token(account.access_token)
                changed = True
            if account.refresh_token and not is_encrypted_token(account.refresh_token):
                if not dry_run:
                    account.refresh_token = encrypt_token(account.refresh_token)
                changed = True
            if changed:
                updated += 1
                logger.info("Encrypted tokens for social_account id=%s platform=%s", account.id, account.platform)
        if not dry_run and updated > 0:
            db.commit()
        return scanned, updated
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Encrypt plaintext SocialAccount tokens")
    parser.add_argument("--dry-run", action="store_true", help="Count rows needing encryption without committing")
    args = parser.parse_args()

    scanned, updated = backfill_tokens(dry_run=args.dry_run)
    mode = "DRY-RUN" if args.dry_run else "COMMITTED"
    logger.info("[%s] scanned=%d updated=%d", mode, scanned, updated)


if __name__ == "__main__":
    main()
