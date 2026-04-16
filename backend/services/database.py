"""SQLite database layer for the unified NFT collection."""

import glob
import os
import re
import shutil
import sqlite3
from datetime import datetime, timezone

from backend.config import DB_PATH


def get_db():
    """Get a database connection with row factory."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _snapshot_db_if_stale():
    """Daily safety snapshot of the DB alongside the live file.

    Runs once per calendar day (first `init_db` call of the day). ALTER
    TABLE ADD COLUMN is near-impossible to corrupt with, but a snapshot
    is cheap insurance — and if a future migration ever needs a data
    transformation, the pre-migration copy is right there for rollback.

    Keeps the last 5 daily snapshots, prunes older. All snapshots live
    next to the DB file so they inherit its gitignore rule.
    """
    if not os.path.isfile(DB_PATH):
        return
    today = datetime.now().strftime('%Y%m%d')
    snap = f"{DB_PATH}.bak-{today}"
    if not os.path.exists(snap):
        try:
            shutil.copy2(DB_PATH, snap)
        except Exception:
            # Non-fatal — continue with the migration even if snapshot fails.
            pass
    # Prune to the 5 most recent snapshots.
    try:
        existing = sorted(glob.glob(f"{DB_PATH}.bak-*"), reverse=True)
        for old in existing[5:]:
            try:
                os.remove(old)
            except OSError:
                pass
    except Exception:
        pass


def init_db():
    """Initialize database schema."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    # Snapshot BEFORE any schema statements run so a failed migration can
    # be rolled back from the daily `.bak-YYYYMMDD` copy.
    _snapshot_db_if_stale()
    schema_path = os.path.join(os.path.dirname(__file__), 'schema.sql')
    with open(schema_path, 'r') as f:
        schema = f.read()
    conn = get_db()
    conn.executescript(schema)
    # Schema migrations — add columns if they don't exist
    for col, typedef in [
        ('backup_offline_ready', 'INTEGER DEFAULT 0'),
        ('iteration_hash', 'TEXT'),
        ('backup_review_status', 'TEXT'),
        ('backup_review_note', 'TEXT'),
        ('backup_reviewed_at', 'TEXT'),
        ('backup_ipfs_issue', 'TEXT'),
        ('inflow_tx', 'TEXT'),
        ('acquisition_tx', 'TEXT'),
        # Wallet that received this token. Distinct from `owner_address` which
        # tracks current ownership — a token can be acquired by one of our
        # wallets and later transferred out, in which case owner_address should
        # reflect the new holder (not our scanning wallet).
        ('acquired_by_wallet', 'TEXT'),
        # Raw creator/artist wallet address (tz1/KT1 for XTZ, 0x... for ETH).
        # Populated from on-chain metadata. Stays populated even when we can't
        # resolve a display name — the UI falls back to showing a shortened
        # form of this so the column is never blank when we have any signal.
        ('creator_address', 'TEXT'),
    ]:
        try:
            conn.execute(f"ALTER TABLE nfts ADD COLUMN {col} {typedef}")
        except sqlite3.OperationalError:
            pass  # column already exists

    # Migrate acq_tx_link → inflow_tx if old column exists
    try:
        conn.execute("UPDATE nfts SET inflow_tx = acq_tx_link WHERE inflow_tx IS NULL AND acq_tx_link IS NOT NULL")
    except sqlite3.OperationalError:
        pass

    # Promote metadata_name → name for any items still stuck as "Unnamed"
    try:
        conn.execute(
            "UPDATE nfts SET name = metadata_name WHERE (name = 'Unnamed' OR name = '') AND metadata_name IS NOT NULL AND metadata_name != ''"
        )
    except sqlite3.OperationalError:
        pass

    # Seed `.env` wallets into the `wallets` table so the user can manage
    # everything from the Wallet Profile UI. Idempotent via UNIQUE(address):
    # existing rows are left alone, so a user who toggled hot↔vault via the
    # UI won't have their choice reverted by the env seed on next startup.
    # Prefix-aware chain override: if the user accidentally pasted an XTZ
    # address into WALLET_ETH (or vice versa), the address shape wins over
    # the env var it came from — first-wins ordering used to silently
    # stick the wallet on the wrong chain.
    try:
        from backend.config import WALLET_ETH, WALLET_XTZ, VAULT_ETH, VAULT_XTZ
        seed = [
            *((a, 'ETH', 0) for a in WALLET_ETH),
            *((a, 'XTZ', 0) for a in WALLET_XTZ),
            *((a, 'ETH', 1) for a in VAULT_ETH),
            *((a, 'XTZ', 1) for a in VAULT_XTZ),
        ]
        for addr, chain, is_vault in seed:
            if not addr:
                continue
            # Re-route addresses whose shape contradicts the env var they
            # came from. tz1/tz2/tz3/KT1 → XTZ, 0x…(42) → ETH.
            a = addr.strip()
            if a.startswith(('tz1', 'tz2', 'tz3', 'KT1')):
                chain = 'XTZ'
            elif a.startswith('0x') and len(a) == 42:
                chain = 'ETH'
            conn.execute(
                "INSERT OR IGNORE INTO wallets (address, chain, label, is_vault) VALUES (?, ?, '', ?)",
                (addr, chain, is_vault)
            )
    except Exception:
        pass  # Non-fatal — user can still add wallets via the UI.

    # One-shot ownership migration: pre-fix wallet_scan wrote the scanning
    # wallet into owner_address, which conflated "received by us" with
    # "currently held by us" and inflated custody scoring. The new model
    # records the scanning wallet in acquired_by_wallet and leaves
    # owner_address for true current-ownership signals. Fix in place:
    #   - copy stale owner_address into acquired_by_wallet where missing
    #   - clear owner_address entries that match a configured wallet
    # Idempotent: after one pass the WHERE clauses match no rows.
    try:
        from backend.config import WALLET_ETH, WALLET_XTZ, VAULT_ETH, VAULT_XTZ
        configured = WALLET_ETH | WALLET_XTZ | VAULT_ETH | VAULT_XTZ
        if configured:
            # Case-insensitive matching — ETH addresses are checksummed, XTZ are lowercase-ish.
            placeholders = ",".join("?" for _ in configured)
            params = [a.lower() for a in configured]
            conn.execute(
                f"""UPDATE nfts
                    SET acquired_by_wallet = owner_address
                    WHERE (acquired_by_wallet IS NULL OR acquired_by_wallet = '')
                      AND owner_address IS NOT NULL AND owner_address != ''
                      AND LOWER(owner_address) IN ({placeholders})""",
                params,
            )
            conn.execute(
                f"""UPDATE nfts
                    SET owner_address = NULL
                    WHERE owner_address IS NOT NULL
                      AND LOWER(owner_address) IN ({placeholders})""",
                params,
            )
    except sqlite3.OperationalError:
        pass

    conn.commit()
    conn.close()


def normalize_name(text):
    """Normalize text for fuzzy matching."""
    if not text:
        return ""
    text = text.lower().strip()
    text = re.sub(r'[^\w\s#]', '', text)
    text = re.sub(r'\s+', ' ', text)
    return text


def row_to_dict(row):
    """Convert a sqlite3.Row to a plain dict."""
    if row is None:
        return None
    return dict(row)


def rows_to_dicts(rows):
    """Convert a list of sqlite3.Row to list of dicts."""
    return [dict(r) for r in rows]


def log_import(conn, source, started_at, items_processed=0, items_added=0,
               items_updated=0, items_failed=0, notes=""):
    """Log an import run."""
    conn.execute(
        """INSERT INTO import_log
           (source, started_at, completed_at, items_processed, items_added,
            items_updated, items_failed, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (source, started_at, datetime.now(timezone.utc).isoformat(),
         items_processed, items_added, items_updated, items_failed, notes)
    )
    conn.commit()
