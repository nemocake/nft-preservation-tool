"""Backfill missing token_uri and metadata URLs via Alchemy (ETH) and TzKT (XTZ)."""

import time
from datetime import datetime, timezone

import requests

from backend.config import API_TIMEOUT
from backend.services.database import get_db, log_import


def _update_empty_fields(conn, row_id, existing, new_data):
    """Update only fields that are currently empty/NULL in the DB."""
    updates = {}
    for field, value in new_data.items():
        if value and not existing.get(field):
            updates[field] = value

    # Also update name if it's "Unnamed" and metadata_name has a real value
    if existing.get('name') in ('Unnamed', '', None) and new_data.get('metadata_name'):
        updates['name'] = new_data['metadata_name']

    if not updates:
        return False

    updates['updated_at'] = datetime.now(timezone.utc).isoformat()
    set_clause = ', '.join(f'{k}=?' for k in updates.keys())
    conn.execute(
        f"UPDATE nfts SET {set_clause} WHERE id=?",
        list(updates.values()) + [row_id]
    )
    return True


def backfill_eth(api_key, limit=None, force=False):
    """Backfill ETH items via Alchemy getNFTMetadata.

    Args:
        api_key: Alchemy API key.
        limit: Max items to process.
        force: If True, process items that already have token_uri.
    """
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    if force:
        query = """SELECT id, contract_address, token_id, name,
                    token_uri, metadata_image, metadata_animation_url,
                    metadata_external_url, metadata_name, metadata_description
                   FROM nfts WHERE chain='ETH' AND contract_address IS NOT NULL
                   AND contract_address != '' AND token_id IS NOT NULL"""
    else:
        query = """SELECT id, contract_address, token_id, name,
                    token_uri, metadata_image, metadata_animation_url,
                    metadata_external_url, metadata_name, metadata_description
                   FROM nfts WHERE chain='ETH' AND contract_address IS NOT NULL
                   AND contract_address != '' AND token_id IS NOT NULL
                   AND (token_uri IS NULL OR token_uri = ''
                        OR metadata_image IS NULL OR metadata_image = '')"""

    if limit:
        query += f" LIMIT {int(limit)}"

    rows = conn.execute(query).fetchall()
    processed = 0
    updated = 0
    failed = 0
    skipped = 0

    print(f"ETH backfill: {len(rows)} items to process")

    for row in rows:
        processed += 1
        try:
            url = f"https://eth-mainnet.g.alchemy.com/nft/v3/{api_key}/getNFTMetadata"
            params = {
                "contractAddress": row['contract_address'],
                "tokenId": row['token_id'],
                "refreshCache": "false"
            }

            resp = requests.get(url, params=params, timeout=API_TIMEOUT)
            if resp.status_code != 200:
                failed += 1
                print(f"  [{processed}/{len(rows)}] HTTP {resp.status_code}: {row['name']}")
                time.sleep(0.2)
                continue

            data = resp.json()
            raw = data.get('raw', {})
            raw_meta = raw.get('metadata', {})
            image_data = data.get('image', {})

            new_data = {
                'token_uri': raw.get('tokenUri') or '',
                'metadata_image': raw_meta.get('image') or image_data.get('originalUrl') or image_data.get('cachedUrl') or '',
                'metadata_animation_url': raw_meta.get('animation_url') or '',
                'metadata_external_url': raw_meta.get('external_url') or '',
                'metadata_name': raw_meta.get('name') or data.get('name') or '',
                'metadata_description': raw_meta.get('description') or data.get('description') or '',
                'iteration_hash': raw_meta.get('iterationHash') or '',
            }

            existing = dict(row)
            if _update_empty_fields(conn, row['id'], existing, new_data):
                updated += 1
                print(f"  [{processed}/{len(rows)}] Updated: {row['name']}")
            else:
                skipped += 1
                print(f"  [{processed}/{len(rows)}] No new data: {row['name']}")

        except Exception as e:
            failed += 1
            print(f"  [{processed}/{len(rows)}] Error: {row['name']} - {e}")

        time.sleep(0.2)

        if processed % 25 == 0:
            conn.commit()

    conn.commit()
    log_import(conn, 'backfill_eth', started, processed, 0, updated, failed,
               f"skipped:{skipped}")
    conn.close()

    return {'processed': processed, 'updated': updated, 'failed': failed, 'skipped': skipped}


def backfill_xtz(limit=None, force=False):
    """Backfill XTZ items via TzKT token metadata.

    Args:
        limit: Max items to process.
        force: If True, process items that already have token_uri.
    """
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    if force:
        query = """SELECT id, contract_address, token_id, name,
                    token_uri, metadata_image, metadata_animation_url,
                    metadata_external_url, metadata_name, metadata_description
                   FROM nfts WHERE chain='XTZ' AND contract_address IS NOT NULL
                   AND contract_address != '' AND token_id IS NOT NULL"""
    else:
        query = """SELECT id, contract_address, token_id, name,
                    token_uri, metadata_image, metadata_animation_url,
                    metadata_external_url, metadata_name, metadata_description
                   FROM nfts WHERE chain='XTZ' AND contract_address IS NOT NULL
                   AND contract_address != '' AND token_id IS NOT NULL
                   AND (token_uri IS NULL OR token_uri = ''
                        OR metadata_image IS NULL OR metadata_image = '')"""

    if limit:
        query += f" LIMIT {int(limit)}"

    rows = conn.execute(query).fetchall()
    processed = 0
    updated = 0
    failed = 0
    skipped = 0

    print(f"XTZ backfill: {len(rows)} items to process")

    for row in rows:
        processed += 1
        try:
            url = "https://api.tzkt.io/v1/tokens"
            params = {
                "contract": row['contract_address'],
                "tokenId": row['token_id'],
                "limit": 1
            }

            resp = requests.get(url, params=params, timeout=API_TIMEOUT)
            if resp.status_code != 200:
                failed += 1
                print(f"  [{processed}/{len(rows)}] HTTP {resp.status_code}: {row['name']}")
                time.sleep(0.15)
                continue

            tokens = resp.json()
            if not tokens:
                failed += 1
                print(f"  [{processed}/{len(rows)}] No token found: {row['name']}")
                time.sleep(0.15)
                continue

            token = tokens[0]
            meta = token.get('metadata', {}) or {}

            # Build token_uri reference for fa2 tokens
            contract = row['contract_address']
            tid = row['token_id']
            token_uri = f"tezos-storage://{contract}/token_metadata/{tid}"

            new_data = {
                'token_uri': token_uri,
                'metadata_image': meta.get('displayUri') or meta.get('thumbnailUri') or '',
                'metadata_animation_url': meta.get('artifactUri') or '',
                'metadata_external_url': meta.get('externalUri') or '',
                'metadata_name': meta.get('name') or '',
                'metadata_description': (meta.get('description') or '')[:500],
                'iteration_hash': meta.get('iterationHash') or '',
            }

            existing = dict(row)
            if _update_empty_fields(conn, row['id'], existing, new_data):
                updated += 1
                print(f"  [{processed}/{len(rows)}] Updated: {row['name']}")
            else:
                skipped += 1
                print(f"  [{processed}/{len(rows)}] No new data: {row['name']}")

        except Exception as e:
            failed += 1
            print(f"  [{processed}/{len(rows)}] Error: {row['name']} - {e}")

        time.sleep(0.15)

        if processed % 25 == 0:
            conn.commit()

    conn.commit()
    log_import(conn, 'backfill_xtz', started, processed, 0, updated, failed,
               f"skipped:{skipped}")
    conn.close()

    return {'processed': processed, 'updated': updated, 'failed': failed, 'skipped': skipped}


# ─── Auto-classify platform and medium ──────────────────────────────────────

_XTZ_CONTRACTS = {
    'KT1RJ6PbjHpwc3M5rw5s2Nbmefwbuwbdxton': 'HEN/Teia',
    'KT1KEa8z6vWXDJrVqtMrAeDVzsvxat3kHaCE': 'fxhash',
    'KT1HZVd9Cjc2CMe3sQvXgbxhpJkdena21pih': 'Rarible',
    'KT1U6EHmNxJTkvaWJ4ThczG4FSDaHC21ssvi': 'fxhash',
    'KT1EfsNuqwLAWDd3o4pvfUx1CAh5GMdTrRvr': 'fxhash v2',
    'KT1GBZmSxmnKJXGMdMLbugPfLyUPmuLSMwKS': 'Versum',
    'KT1AFA2mwNUMNd4SsujE1YYp29vd8BZejyKW': 'Typed',
    'KT1T4fpxergEXWnhVdLLHqgZSq5YEvU4wAwT': 'Objkt',
    'KT1MsdyBSAMQwzvDH4jt2mxUKJvBSWZuPoRJ': '8bidou',
}


def _detect_platform(token_uri, contract, chain):
    if not token_uri:
        return ''
    if chain == 'XTZ':
        return _XTZ_CONTRACTS.get(contract, '')
    ul = token_uri.lower()
    if 'artblocks' in ul: return 'Art Blocks'
    if 'fxhash' in ul or 'onchfs' in ul: return 'fxhash'
    if 'bitmark' in ul or 'feralfile' in ul: return 'Feral File'
    if 'highlight.xyz' in ul: return 'Highlight'
    if 'manifold' in ul: return 'Manifold'
    if 'foundation' in ul: return 'Foundation'
    if 'superrare' in ul: return 'SuperRare'
    if 'zora' in ul: return 'Zora'
    if 'braindrops' in ul: return 'BrainDrops'
    if 'gmstudio' in ul: return 'GM Studio'
    if 'passage' in ul: return 'Passage'
    if 'deca' in ul: return 'DECA'
    if 'verse' in ul: return 'Verse'
    return ''


def _detect_medium(anim_url, img_url):
    if anim_url:
        al = anim_url.lower()
        if al.endswith('.html') or 'text/html' in al or 'onchfs' in al or '/live/' in al or 'generator' in al:
            return 'Software'
        if any(al.endswith(ext) for ext in ['.mp4', '.webm', '.mov', '.gif']):
            return 'Video'
        if 'ipfs' in al or 'arweave' in al:
            return 'Software'
    if img_url:
        return 'Image'
    return ''


# Ground-truth medium from what the fetch pipeline actually wrote to disk.
# Overrides the URL-based heuristic above — which mislabels static images
# as "Software" when metadata.animation_url happens to be an IPFS PNG
# (e.g. HEN/Teia pixel-art pieces like Travess Smalley's Pixel Rugs).
#
# Kept intentionally conservative: only extensions whose medium is
# unambiguous from the file alone. Leave '' for anything that could
# legitimately be either a static image or a runtime artifact (e.g.
# SVG can be a program, GIF can be an image or an animation).
_BACKUP_EXT_TO_MEDIUM = {
    '.png': 'Image',
    '.jpg': 'Image',
    '.jpeg': 'Image',
    '.webp': 'Image',
    '.bmp': 'Image',
    '.avif': 'Image',
    '.tiff': 'Image',
    '.tif': 'Image',
    '.mp4': 'Video',
    '.webm': 'Video',
    '.mov': 'Video',
    '.m4v': 'Video',
    '.html': 'Software',
    '.htm': 'Software',
}


def medium_from_backup_ext(ext):
    """Map a downloaded artwork file extension to a medium value.

    Returns '' when the extension doesn't unambiguously indicate a medium
    so the caller can fall back to URL-based heuristics or leave the
    existing value alone.
    """
    if not ext:
        return ''
    return _BACKUP_EXT_TO_MEDIUM.get(str(ext).lower().strip(), '')


def reconcile_medium_for_item(conn, item_id, backup_media_ext):
    """Set `medium` for a single row based on what landed on disk.

    No-op when the extension doesn't map to anything definitive. Always
    overwrites — if the real artwork is a PNG, the medium is Image, even
    if a prior classify pass guessed Software from metadata hints.
    """
    medium = medium_from_backup_ext(backup_media_ext)
    if not medium:
        return False
    conn.execute(
        "UPDATE nfts SET medium=?, updated_at=datetime('now') WHERE id=?",
        (medium, item_id),
    )
    return True


def classify_collection():
    """Auto-detect platform and medium for all items.

    Medium source of truth (in order of reliability):
    1. backup_media_ext — what the fetcher actually wrote to disk. Only
       used when the extension unambiguously maps to a medium.
    2. _detect_medium() — URL-based heuristic. Fallback for items with
       no backup yet or ambiguous extensions (e.g. SVG, GIF).
    """
    conn = get_db()
    rows = conn.execute(
        'SELECT id, token_uri, contract_address, chain, '
        'metadata_image, metadata_animation_url, backup_media_ext '
        'FROM nfts'
    ).fetchall()

    platform_set = 0
    medium_set = 0
    for r in rows:
        d = dict(r)
        updates = {}
        platform = _detect_platform(d.get('token_uri'), d.get('contract_address'), d.get('chain'))
        # Prefer ground-truth extension; fall back to URL heuristic.
        medium = medium_from_backup_ext(d.get('backup_media_ext'))
        if not medium:
            medium = _detect_medium(d.get('metadata_animation_url'), d.get('metadata_image'))
        if platform:
            updates['platform'] = platform
        if medium:
            updates['medium'] = medium
        if updates:
            set_clause = ', '.join(f'{k}=?' for k in updates)
            conn.execute(
                f"UPDATE nfts SET {set_clause}, updated_at=datetime('now') WHERE id=?",
                list(updates.values()) + [d['id']]
            )
            if 'platform' in updates:
                platform_set += 1
            if 'medium' in updates:
                medium_set += 1

    conn.commit()
    conn.close()
    print(f"  Platform classified: {platform_set}/{len(rows)}")
    print(f"  Medium classified: {medium_set}/{len(rows)}")
    return {'platform_set': platform_set, 'medium_set': medium_set, 'total': len(rows)}
