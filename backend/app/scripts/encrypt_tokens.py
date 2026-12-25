"""Idempotent backfill and key-rotation script for SocialAccount tokens."""

import argparse
import logging

from app.database import SessionLocal
from app.models.social_account import SocialAccount
from app.services.crypto import (
    encrypt_token,
    get_fernet,
    is_encrypted_token,
    is_encrypted_with_primary,
    rotate_token,
)

logger = logging.getLogger(__name__)


def backfill_tokens(dry_run: bool = False, rotate: bool = False) -> tuple[int, int]:
    """Encrypt plaintext tokens and optionally rotate tokens onto the primary key.

    Returns (scanned, updated).
    """
    get_fernet()  # Validate encryption key(s) upfront
    db = SessionLocal()
    scanned = 0
    updated = 0
    try:
        accounts = db.query(SocialAccount).all()
        for account in accounts:
            scanned += 1
            changed = False

            for field in ("access_token", "refresh_token"):
                val = getattr(account, field)
                if not val:
                    continue
                if not is_encrypted_token(val):
                    if not dry_run:
                        setattr(account, field, encrypt_token(val))
                    changed = True
                elif rotate and not is_encrypted_with_primary(val):
                    if not dry_run:
                        setattr(account, field, rotate_token(val))
                    changed = True

            if changed:
                updated += 1
                logger.info(
                    "Processed tokens for social_account id=%s platform=%s",
                    account.id,
                    account.platform,
                )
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
    parser = argparse.ArgumentParser(description="Encrypt or rotate SocialAccount tokens")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count rows needing encryption/rotation without committing",
    )
    parser.add_argument(
        "--rotate",
        action="store_true",
        help="Re-encrypt tokens encrypted with an older key onto the primary key",
    )
    args = parser.parse_args()

    scanned, updated = backfill_tokens(dry_run=args.dry_run, rotate=args.rotate)
    mode = "DRY-RUN" if args.dry_run else "COMMITTED"
    logger.info("[%s] scanned=%d updated=%d", mode, scanned, updated)


if __name__ == "__main__":
    main()
