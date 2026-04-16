"""Preservation Score v2 - 5-factor scoring system.

Factors:
  1. Storage Durability  (40 pts) - Where content lives (on-chain > Arweave > IPFS > HTTPS)
  2. Local Backup        (25 pts) - Do we have actual files from ClubNFT?
  3. Metadata Completeness (18 pts) - How filled out is the record?
  4. Media Accessibility  (15 pts) - Can we reach the content? (optional, cached)
  5. Custody             (5 pts)  - Is the NFT in our vault? (direct control)
"""

import json

from backend.config import HOT_WALLETS, VAULT_WALLETS
from backend.services.preservation import (
    classify_url, URI_SOURCE_SCORES, METADATA_SCORES, MEDIA_SCORES,
    _score_lookup, _best_media, _classify_all_urls, score_redundancy,
)


def load_wallet_classes(conn=None):
    """Build {hot, vault} address sets from .env seed + DB `wallets.is_vault`.

    DB flag wins when both name the same address — user's explicit
    classification overrides the env default. All addresses normalized to
    lowercase for case-insensitive matching (ETH checksums, XTZ variants).
    """
    hot = {a.lower() for a in HOT_WALLETS}
    vault = {a.lower() for a in VAULT_WALLETS}
    own_conn = conn is None
    if own_conn:
        from backend.services.database import get_db
        conn = get_db()
    try:
        try:
            rows = conn.execute("SELECT address, is_vault FROM wallets").fetchall()
        except Exception:
            rows = []
        for r in rows:
            addr = (r['address'] or '').strip().lower()
            if not addr:
                continue
            if r['is_vault']:
                vault.add(addr)
                hot.discard(addr)
            else:
                hot.add(addr)
                vault.discard(addr)
    finally:
        if own_conn:
            conn.close()
    return {'hot': hot, 'vault': vault}


def _uri_durability_tier(uri_type):
    """Map storage type to a durability tier (0-4)."""
    tiers = {
        'onchain': 4,      # Immutable, on-chain forever
        'arweave': 3,      # Permanent storage, decentralized
        'ipfs': 2,         # Content-addressed, but needs pinning
        'https': 1,        # Centralized, can disappear anytime
        'missing': 0,      # No URI at all
    }
    return tiers.get(uri_type, 0)


# Weakest-link multiplier: caps total durability score based on token_uri type.
# Even if media is on Arweave, a centralized token_uri means the metadata pointer
# could break, making the whole chain fragile.
WEAKEST_LINK_CAP = {
    4: 1.0,    # onchain token_uri: no penalty
    3: 0.95,   # arweave token_uri: near-full credit
    2: 0.85,   # ipfs token_uri: slight penalty (needs pinning)
    1: 0.55,   # https token_uri: heavy penalty (centralized = fragile)
    0: 0.30,   # missing token_uri: severe penalty
}


def score_durability(item):
    """Score storage durability (40 pts) with weakest-link penalty.

    The token_uri is the root of the metadata chain. If it's on a centralized
    server (HTTPS), the media scores get capped — the chain is only as strong
    as its weakest link.
    """
    token_uri = item.get('token_uri') or ''
    uri_type, uri_native = classify_url(token_uri)
    meta_type, meta_native = uri_type, uri_native
    media_type, media_native, media_url = _best_media(item)
    url_details = _classify_all_urls(item)

    s_uri = _score_lookup(URI_SOURCE_SCORES, uri_type, uri_native)       # /20
    s_meta = _score_lookup(METADATA_SCORES, meta_type, meta_native)      # /15
    s_media = _score_lookup(MEDIA_SCORES, media_type, media_native)      # /30
    s_redundancy = score_redundancy(url_details, uri_type, media_type)    # /10

    # Scale from /75 to /40
    raw = s_uri + s_meta + s_media + s_redundancy
    scaled = round(raw / 75 * 40, 1)

    # Apply weakest-link penalty based on token_uri type
    uri_tier = _uri_durability_tier(uri_type)
    cap = WEAKEST_LINK_CAP[uri_tier]
    capped = round(scaled * cap, 1)

    return {
        'score': capped,
        'raw': raw,
        'scaled_before_cap': scaled,
        'uri_type': uri_type,
        'uri_tier': uri_tier,
        'weakest_link_cap': cap,
        'media_type': media_type,
        'detail': {
            'uri_source': s_uri,
            'metadata': s_meta,
            'media': s_media,
            'redundancy': s_redundancy,
        }
    }


def score_backup(item):
    """Score local backup status (25 pts)."""
    if item.get('backup_has_media'):
        return {'score': 25, 'status': 'has_media'}
    elif item.get('backup_folder'):
        return {'score': 10, 'status': 'metadata_only'}
    elif item.get('backup_source') == 'html_index':
        return {'score': 5, 'status': 'html_index'}
    else:
        return {'score': 0, 'status': 'none'}


def score_completeness(item):
    """Score metadata completeness (14 pts).

    Scores ONLY fields that come from the NFT's canonical on-chain metadata
    or directly derivable from chain identity (contract, token_id, chain).
    Fields populated by our own processes — acq_date / acq_price from the
    transfer-scan price lookup, edition_number which most contracts don't
    expose reliably — are deliberately excluded so the score reflects the
    piece's on-chain self-description, not what we happen to have indexed.
    """
    checks = [
        ('name', 1, item.get('name')),
        ('artist', 2, item.get('artist')),
        ('platform', 1, item.get('platform')),
        ('description', 2, item.get('description') or item.get('metadata_description')),
        ('contract', 2, item.get('contract_address')),
        ('token_id', 1, item.get('token_id')),
        ('chain', 1, item.get('chain')),
        ('medium', 1, item.get('medium') or item.get('file_type')),
        ('render_url', 2, item.get('metadata_image') or item.get('metadata_animation_url')),
        ('token_uri', 1, item.get('token_uri')),
    ]

    total = 0
    filled = []
    missing = []
    for field, pts, val in checks:
        if val:
            total += pts
            filled.append(field)
        else:
            missing.append(field)

    return {'score': total, 'filled': filled, 'missing': missing}


_BURN_ADDRESSES = {
    '0x0000000000000000000000000000000000000000',
    '0x000000000000000000000000000000000000dead',
}


def _classify_address(addr, classes):
    """Return 'vault' / 'hot' / None for a single address."""
    if not addr:
        return None
    a = addr.strip().lower()
    if not a:
        return None
    if a in classes.get('vault', set()):
        return 'vault'
    if a in classes.get('hot', set()):
        return 'hot'
    return None


def _classify_owner_field(owner_str, classes):
    """Classify a comma-separated owner/acquired field.

    Vault beats hot beats external — we take the strongest signal across
    all addresses in the field. XTZ editions can list many holders.
    """
    if not owner_str:
        return None
    best = None
    for raw in owner_str.split(','):
        tier = _classify_address(raw, classes)
        if tier == 'vault':
            return 'vault'
        if tier == 'hot':
            best = 'hot'
    return best


def score_custody(item, classes=None):
    """Score custody status (5 pts), tiered Vault > Hot > External > Burned.

    Vault (5): in a configured cold-storage wallet — direct control.
    Hot (3): in a configured hot wallet — control, but higher exposure.
    External (2): held somewhere else by a human.
    Burned (1): sent to a burn address.
    Unknown (0): no signal at all.

    Falls back to `acquired_by_wallet` when `owner_address` is empty — we
    still know which of our wallets received the token even if current
    ownership isn't populated (e.g. XTZ paths that don't track current holder).
    """
    if classes is None:
        classes = load_wallet_classes()

    owner = (item.get('owner_address') or '').strip()
    acquired = (item.get('acquired_by_wallet') or '').strip()
    source_field = owner or acquired

    if not source_field:
        return {'score': 0, 'status': 'unknown'}

    # Burn detection runs first — a burned token can't be in any wallet we own.
    for raw in source_field.split(','):
        if raw.strip().lower() in _BURN_ADDRESSES:
            return {'score': 1, 'status': 'burned'}

    tier = _classify_owner_field(source_field, classes)
    if tier == 'vault':
        return {'score': 5, 'status': 'in_vault'}
    if tier == 'hot':
        return {'score': 3, 'status': 'in_hot'}

    return {'score': 2, 'status': 'external'}


def score_item(item, classes=None):
    """Compute full preservation score for a single item.

    Returns dict with total score and breakdown.
    Media accessibility is not computed here (requires network calls).
    Pass `classes` (from load_wallet_classes) to avoid re-loading it per item
    in batch paths like recompute_all.
    """
    durability = score_durability(item)
    backup = score_backup(item)
    completeness = score_completeness(item)
    custody = score_custody(item, classes=classes)

    # Media accessibility: local backup = 15, has URLs = 10, nothing = 0
    accessibility = 0
    if item.get('backup_has_media'):
        accessibility = 15  # Local backup guarantees full accessibility
    elif item.get('metadata_image') or item.get('metadata_animation_url'):
        accessibility = 10  # Has reachable URLs (not verified)

    # Raw total is /99 (40 + 25 + 14 + 15 + 5), scale to /100
    raw_total = durability['score'] + backup['score'] + completeness['score'] + accessibility + custody['score']
    total = round(raw_total / 99 * 100, 1)

    breakdown = {
        'durability': durability,
        'backup': backup,
        'completeness': completeness,
        'accessibility': accessibility,
        'custody': custody,
        'total': total,
    }

    return {
        'preservation_score': total,
        'preservation_breakdown': json.dumps(breakdown),
    }


def score_and_save_item(item_id, conn=None):
    """Score a single item by id and save to DB. Returns (score, breakdown) or None."""
    from backend.services.database import get_db, row_to_dict
    own_conn = conn is None
    if own_conn:
        conn = get_db()
    try:
        row = conn.execute("SELECT * FROM nfts WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return None
        item = row_to_dict(row)
        classes = load_wallet_classes(conn)
        result = score_item(item, classes=classes)
        conn.execute(
            "UPDATE nfts SET preservation_score=?, preservation_breakdown=?, updated_at=datetime('now') WHERE id=?",
            (result['preservation_score'], result['preservation_breakdown'], item_id)
        )
        conn.commit()
        return result
    finally:
        if own_conn:
            conn.close()


def recompute_all(conn):
    """Recompute preservation scores for all items in DB."""
    from backend.services.database import rows_to_dicts

    classes = load_wallet_classes(conn)
    rows = conn.execute("SELECT * FROM nfts").fetchall()
    items = rows_to_dicts(rows)
    updated = 0

    for item in items:
        result = score_item(item, classes=classes)
        conn.execute(
            "UPDATE nfts SET preservation_score=?, preservation_breakdown=?, updated_at=datetime('now') WHERE id=?",
            (result['preservation_score'], result['preservation_breakdown'], item['id'])
        )
        updated += 1

    conn.commit()
    return updated
