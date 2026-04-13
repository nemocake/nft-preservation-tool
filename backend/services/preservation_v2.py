"""Preservation Score v2 - 5-factor scoring system.

Factors:
  1. Storage Durability  (40 pts) - Where content lives (on-chain > Arweave > IPFS > HTTPS)
  2. Local Backup        (25 pts) - Do we have actual files from ClubNFT?
  3. Metadata Completeness (18 pts) - How filled out is the record?
  4. Media Accessibility  (15 pts) - Can we reach the content? (optional, cached)
  5. Custody             (5 pts)  - Is the NFT in our vault? (direct control)
"""

import json

from backend.config import MAIN_VAULTS
from backend.services.preservation import (
    classify_url, URI_SOURCE_SCORES, METADATA_SCORES, MEDIA_SCORES,
    _score_lookup, _best_media, _classify_all_urls, score_redundancy,
)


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
    """Score metadata completeness (18 pts)."""
    checks = [
        ('name', 1, item.get('name')),
        ('artist', 2, item.get('artist')),
        ('platform', 1, item.get('platform')),
        ('description', 2, item.get('description') or item.get('metadata_description')),
        ('contract', 2, item.get('contract_address')),
        ('token_id', 1, item.get('token_id')),
        ('chain', 1, item.get('chain')),
        ('medium', 1, item.get('medium') or item.get('file_type')),
        ('edition', 1, item.get('edition_number') or item.get('edition_type')),
        ('acq_date', 1, item.get('acq_date')),
        ('acq_price', 2, item.get('acq_price_usd') not in (None, '') or item.get('acq_price_crypto') not in (None, '')),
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


def _is_in_vault(owner_str):
    """Check if any of our main vaults appear in the owner address(es)."""
    if not owner_str:
        return False
    lower = owner_str.lower()
    return any(v.lower() in lower for v in MAIN_VAULTS)


def score_custody(item):
    """Score custody status (5 pts).

    In-vault items have direct control — we can act to protect them.
    Items elsewhere are at risk of loss if the holder doesn't preserve.
    Owner field may contain comma-separated addresses (XTZ editions).
    """
    owner = item.get('owner_address') or ''
    if not owner:
        return {'score': 0, 'status': 'unknown'}

    if _is_in_vault(owner):
        return {'score': 5, 'status': 'in_vault'}

    if owner == '0x0000000000000000000000000000000000000000':
        return {'score': 1, 'status': 'burned'}

    return {'score': 2, 'status': 'external'}


def score_item(item):
    """Compute full preservation score for a single item.

    Returns dict with total score and breakdown.
    Media accessibility is not computed here (requires network calls).
    """
    durability = score_durability(item)
    backup = score_backup(item)
    completeness = score_completeness(item)
    custody = score_custody(item)

    # Media accessibility: local backup = 15, has URLs = 10, nothing = 0
    accessibility = 0
    if item.get('backup_has_media'):
        accessibility = 15  # Local backup guarantees full accessibility
    elif item.get('metadata_image') or item.get('metadata_animation_url'):
        accessibility = 10  # Has reachable URLs (not verified)

    # Raw total is /103 (40 + 25 + 18 + 15 + 5), scale to /100
    raw_total = durability['score'] + backup['score'] + completeness['score'] + accessibility + custody['score']
    total = round(raw_total / 103 * 100, 1)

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
        result = score_item(item)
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

    rows = conn.execute("SELECT * FROM nfts").fetchall()
    items = rows_to_dicts(rows)
    updated = 0

    for item in items:
        result = score_item(item)
        conn.execute(
            "UPDATE nfts SET preservation_score=?, preservation_breakdown=?, updated_at=datetime('now') WHERE id=?",
            (result['preservation_score'], result['preservation_breakdown'], item['id'])
        )
        updated += 1

    conn.commit()
    return updated
