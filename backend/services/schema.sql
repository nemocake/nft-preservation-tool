-- NFT Collection schema

CREATE TABLE IF NOT EXISTS nfts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    -- Canonical identifier
    contract_address TEXT,
    token_id TEXT,
    chain TEXT,

    -- Core identity
    name TEXT NOT NULL,
    artist TEXT,
    -- creator_address: raw tz1/KT1/0x creator wallet — authoritative on-chain,
    -- always populated when findable, even when we can't resolve a name.
    creator_address TEXT,
    platform TEXT,
    collection_name TEXT,
    description TEXT,
    medium TEXT,
    file_type TEXT,
    edition_type TEXT,
    edition_number TEXT,

    -- Acquisition
    acq_date TEXT,
    acq_price_crypto TEXT,
    acq_price_usd REAL,
    inflow_tx TEXT,
    acquisition_tx TEXT,
    crypto TEXT,

    -- On-chain metadata
    token_uri TEXT,
    metadata_image TEXT,
    metadata_animation_url TEXT,
    metadata_external_url TEXT,
    metadata_name TEXT,
    metadata_description TEXT,
    metadata_attributes TEXT,
    owner_of TEXT,
    contract_type TEXT,
    block_number TEXT,
    mint_date TEXT,
    symbol TEXT,
    collection_logo TEXT,

    -- Backup status
    backup_folder TEXT,
    backup_path TEXT,
    backup_has_media INTEGER DEFAULT 0,
    backup_media_ext TEXT,
    backup_image_ref TEXT,
    backup_collection_group TEXT,
    backup_match_score INTEGER DEFAULT 0,
    backup_source TEXT,
    backup_offline_ready INTEGER DEFAULT 0,
    backup_review_status TEXT,
    backup_review_note TEXT,
    backup_reviewed_at TEXT,
    backup_ipfs_issue TEXT,

    -- Ownership
    -- owner_address: current holder (may change as tokens are transferred)
    -- acquired_by_wallet: which of our wallets received this token (stable)
    owner_address TEXT,
    acquired_by_wallet TEXT,

    -- Preservation
    preservation_score REAL,
    preservation_breakdown TEXT,

    -- Matching
    name_normalized TEXT,
    iteration_hash TEXT,

    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now')),

    UNIQUE(contract_address, token_id, chain)
);

CREATE INDEX IF NOT EXISTS idx_nfts_name_norm ON nfts(name_normalized);
CREATE INDEX IF NOT EXISTS idx_nfts_artist ON nfts(artist);
CREATE INDEX IF NOT EXISTS idx_nfts_chain ON nfts(chain);
CREATE INDEX IF NOT EXISTS idx_nfts_platform ON nfts(platform);
CREATE INDEX IF NOT EXISTS idx_nfts_preservation ON nfts(preservation_score);
CREATE INDEX IF NOT EXISTS idx_nfts_backup ON nfts(backup_has_media);
CREATE INDEX IF NOT EXISTS idx_nfts_owner ON nfts(owner_address);

-- Backup folders that didn't match any collection item
CREATE TABLE IF NOT EXISTS unmatched_backups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_name TEXT,
    folder_path TEXT,
    name TEXT,
    artist TEXT,
    collection_name TEXT,
    has_media INTEGER DEFAULT 0,
    media_ext TEXT,
    collection_group TEXT,
    is_spam INTEGER DEFAULT 0,
    name_normalized TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_unmatched_name ON unmatched_backups(name_normalized);

-- User wallets
CREATE TABLE IF NOT EXISTS wallets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    address TEXT NOT NULL UNIQUE,
    chain TEXT NOT NULL,
    label TEXT DEFAULT '',
    is_vault INTEGER DEFAULT 0,
    added_at TEXT DEFAULT (datetime('now'))
);

-- Import run history
CREATE TABLE IF NOT EXISTS import_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    items_processed INTEGER DEFAULT 0,
    items_added INTEGER DEFAULT 0,
    items_updated INTEGER DEFAULT 0,
    items_failed INTEGER DEFAULT 0,
    notes TEXT
);
