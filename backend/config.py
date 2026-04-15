import os
from dotenv import load_dotenv

# Load .env from project root
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env'))

# ─── General ─────────────────────────────────────────────────────────────────

API_TIMEOUT = 10
IMAGE_TIMEOUT = 5
ETH_PAGE_SIZE = 100
TEZOS_LIMIT = 100
GRID_COLUMNS = 4
RATE_LIMIT_DELAY = 0.1

# ─── IPFS / Arweave Gateways ─────────────────────────────────────────────────

IPFS_GATEWAYS = [
    "https://nftstorage.link/ipfs/",
    "https://cloudflare-ipfs.com/ipfs/",
    "https://ipfs.io/ipfs/",
    "https://gateway.pinata.cloud/ipfs/",
    "https://dweb.link/ipfs/",
]
IPFS_GATEWAY = IPFS_GATEWAYS[0]
ARWEAVE_GATEWAY = "https://arweave.net/"

# ─── API Keys ────────────────────────────────────────────────────────────────

ALCHEMY_API_KEY = os.getenv('ALCHEMY_API_KEY', '')

# ─── Wallet Addresses ────────────────────────────────────────────────────────

def _parse_wallets(env_key: str) -> set:
    """Parse comma-separated wallet addresses from env var."""
    raw = os.getenv(env_key, '')
    return {a.strip() for a in raw.split(',') if a.strip()}

WALLET_ETH = _parse_wallets('WALLET_ETH')
WALLET_XTZ = _parse_wallets('WALLET_XTZ')

# Vault/storage wallets (optional, for custody scoring)
VAULT_ETH = _parse_wallets('VAULT_ETH')
VAULT_XTZ = _parse_wallets('VAULT_XTZ')

# Custody classification. HOT = day-to-day wallets (WALLET_*), VAULT = cold
# storage (VAULT_*). Scoring tiers: Vault > Hot > External > Burned > Unknown.
# The `wallets` table's `is_vault` flag overrides these at runtime — these two
# sets are just the env-derived seed; the authoritative view is built from the
# DB + env merge in /api/db/config/wallet-classes.
HOT_WALLETS = WALLET_ETH | WALLET_XTZ
VAULT_WALLETS = VAULT_ETH | VAULT_XTZ

# Back-compat union still referenced by older code paths (e.g. legacy
# custody checks, stats "in_vault" counter that counts any configured address).
MAIN_VAULTS = HOT_WALLETS | VAULT_WALLETS

# ─── Paths ────────────────────────────────────────────────────────────────────

DB_PATH = os.path.join(os.path.dirname(__file__), 'data', 'collection.db')
BACKUPS_DIR = os.getenv('BACKUP_DIR', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backups'))
BACKUP_DIRS = [BACKUPS_DIR]

# Organized Collection directory (optional override). Defaults to BACKUPS_DIR so
# scan-backups treats the flat backup tree as the collection root. Set
# COLLECTION_DIR in the environment to point at a pre-organized ClubNFT export.
COLLECTION_DIR = os.getenv('COLLECTION_DIR', BACKUPS_DIR)

# ─── Backup Download ─────────────────────────────────────────────────────────

DOWNLOAD_DIR = BACKUPS_DIR
DOWNLOAD_TIMEOUT = 30
DOWNLOAD_RATE_LIMIT = 0.5
MAX_FILE_SIZE = 100 * 1024 * 1024  # 100MB

# ─── Dependency Localization ──────────────────────────────────────────────────

DEP_CACHE_DIR = os.path.join(BACKUPS_DIR, '_dep_cache')
SKIP_DEPENDENCY_DOMAINS = ['plausible.io', 'google-analytics.com', 'googletagmanager.com']

# ─── Candidate Block Buffer ──────────────────────────────────────────────────

CANDIDATE_BLOCK_BUFFER = 100
