"""Download missing NFT backups into ClubNFT-compatible folder format."""

import base64
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from backend.config import (
    IPFS_GATEWAYS, ARWEAVE_GATEWAY, DOWNLOAD_DIR,
    DOWNLOAD_TIMEOUT, DOWNLOAD_RATE_LIMIT, MAX_FILE_SIZE,
)
from backend.services.database import get_db, log_import


MIME_TO_EXT = {
    'image/png': '.png',
    'image/jpeg': '.jpg',
    'image/gif': '.gif',
    'image/webp': '.webp',
    'image/svg+xml': '.svg',
    'image/bmp': '.bmp',
    'image/tiff': '.tiff',
    'video/mp4': '.mp4',
    'video/webm': '.webm',
    'video/quicktime': '.mov',
    'audio/mpeg': '.mp3',
    'audio/wav': '.wav',
    'audio/ogg': '.ogg',
    'text/html': '.html',
    'application/pdf': '.pdf',
    'model/gltf-binary': '.glb',
    'model/gltf+json': '.gltf',
    'application/octet-stream': '.bin',
}


def resolve_ipfs_cid(url):
    """Extract IPFS CID + path from various URL formats."""
    if url.startswith('ipfs://'):
        return url[7:]
    if url.startswith('/ipfs/'):
        return url[6:]
    for gw in IPFS_GATEWAYS:
        if url.startswith(gw):
            return url[len(gw):]
    # Check for common IPFS gateway patterns
    for pattern in ['/ipfs/', 'ipfs.io/ipfs/', 'pinata.cloud/ipfs/', 'nftstorage.link/ipfs/']:
        idx = url.find(pattern)
        if idx >= 0:
            return url[idx + len('/ipfs/'):] if pattern == '/ipfs/' else url[idx + len(pattern):]
    return None


def resolve_url(url):
    """Convert protocol URL to downloadable HTTP URL.

    Returns (url_or_bytes, is_data_uri).
    For data: URIs, returns (decoded_bytes, True).
    For non-downloadable schemes, returns (None, False).
    """
    if not url:
        return None, False

    if url.startswith('data:'):
        try:
            header, data = url.split(',', 1)
            mime = header.split(':')[1].split(';')[0] if ':' in header else 'application/octet-stream'
            if ';base64' in header:
                content = base64.b64decode(data)
            else:
                # URL-encoded data URI (e.g. data:text/html,%3Cbody%3E...)
                from urllib.parse import unquote
                content = unquote(data).encode('utf-8')
            return (content, mime), True
        except Exception:
            return None, False

    if url.startswith('tezos-storage://'):
        return None, False

    if url.startswith('ipfs://'):
        cid = url[7:]
        return f"{IPFS_GATEWAYS[0]}{cid}", False

    if url.startswith('ar://'):
        tx_id = url[5:]
        return f"{ARWEAVE_GATEWAY}{tx_id}", False

    # Check for IPFS CID in regular URLs (for gateway fallback later)
    if url.startswith('http'):
        return url, False

    # Relative Feral File CDN paths (e.g. "previews/uuid/.../file.jpg")
    if url.startswith('previews/'):
        return f"https://cdn.feralfileassets.com/{url}", False

    return None, False


def download_file(url):
    """Download a file, with IPFS gateway fallback.

    Returns (content_bytes, content_type) or (None, None) on failure.
    """
    # Check if this is an IPFS URL that needs gateway fallback
    cid = resolve_ipfs_cid(url)

    if cid:
        # Try each IPFS gateway
        for i, gateway in enumerate(IPFS_GATEWAYS):
            try_url = f"{gateway}{cid}"
            result = _try_download(try_url, timeout=10)
            if result[0] is not None:
                return result
            time.sleep(0.2)
        return None, None

    # Regular URL — single attempt
    return _try_download(url, timeout=DOWNLOAD_TIMEOUT)


def _try_download(url, timeout=30):
    """Attempt to download from a single URL."""
    try:
        resp = requests.get(url, timeout=timeout, stream=True)
        if resp.status_code != 200:
            return None, None

        content_type = resp.headers.get('Content-Type', '').split(';')[0].strip().lower()

        # Check content-length before downloading full body
        cl = resp.headers.get('Content-Length')
        if cl and int(cl) > MAX_FILE_SIZE:
            resp.close()
            return None, None

        # Stream download with size limit
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            total += len(chunk)
            if total > MAX_FILE_SIZE:
                resp.close()
                return None, None
            chunks.append(chunk)

        content = b''.join(chunks)

        # Detect HTML error pages
        if content_type in ('text/html', 'text/plain', ''):
            head = content[:200].lower()
            if b'<!doctype' in head or b'<html' in head or b'error' in head or b'not found' in head:
                # Might be an error page unless we expect HTML (generative art)
                if content_type == 'text/html' and len(content) > 1000:
                    # Likely actual HTML artwork
                    return content, content_type
                return None, None

        return content, content_type

    except requests.RequestException:
        return None, None


def guess_extension(content_type, url=''):
    """Determine file extension from content-type or URL."""
    if content_type and content_type in MIME_TO_EXT:
        return MIME_TO_EXT[content_type]

    # Try from URL path
    if url:
        path = url.split('?')[0].split('#')[0]
        ext = Path(path).suffix.lower()
        if ext and len(ext) <= 5 and ext in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg',
                                               '.mp4', '.webm', '.mov', '.mp3', '.wav', '.html',
                                               '.glb', '.gltf', '.pdf'):
            return ext

    return '.bin'


def build_metadata_json(row, fetched_metadata=None):
    """Build a metadata.json compatible with ClubNFT folder format."""
    if fetched_metadata and isinstance(fetched_metadata, dict):
        meta = dict(fetched_metadata)
    else:
        attrs = []
        if row.get('metadata_attributes'):
            try:
                attrs = json.loads(row['metadata_attributes'])
            except (json.JSONDecodeError, TypeError):
                pass

        meta = {
            'name': row.get('metadata_name') or row.get('name') or '',
            'description': row.get('metadata_description') or row.get('description') or '',
            'image': row.get('metadata_image') or '',
            'animation_url': row.get('metadata_animation_url') or '',
            'external_url': row.get('metadata_external_url') or '',
            'attributes': attrs,
        }

    # Ensure fields the scanner expects
    meta.setdefault('name', row.get('name') or '')
    meta.setdefault('created_by', row.get('artist') or '')
    if not meta.get('created_by') and not meta.get('artist'):
        meta['artist'] = row.get('artist') or ''
    meta.setdefault('collection_name', row.get('collection_name') or '')
    meta.setdefault('image', row.get('metadata_image') or '')
    meta.setdefault('image_url', row.get('metadata_image') or '')
    meta.setdefault('description', row.get('description') or '')

    # Tool-generated marker
    meta['_source'] = 'nft-metadata-tool'
    meta['_downloaded_at'] = datetime.now(timezone.utc).isoformat()
    meta['_chain'] = row.get('chain') or ''
    meta['_contract'] = row.get('contract_address') or ''
    meta['_token_id'] = row.get('token_id') or ''

    return meta


def init_backup_folders(conn=None, on_progress=None, verbose=True):
    """Create backup folders with token_uri.json sidecars for every NFT row
    that has a token_uri.

    Args:
        conn: optional existing DB connection to reuse (scan pipeline passes
              its own connection so we don't open-and-close per item).
        on_progress: optional callback(current, total, message) for live UI
              feedback — used by scan_all_wallets_with_db to update the
              shared progress dict.
        verbose: when False, suppresses per-line console output (scan path
              is noisy enough already).

    Returns {'created': N, 'skipped': M}.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_db()

    try:
        rows = conn.execute(
            "SELECT * FROM nfts WHERE token_uri IS NOT NULL AND token_uri != ''"
        ).fetchall()
        items = [dict(r) for r in rows]
        total = len(items)
        if verbose:
            print(f"Initializing backup folders for {total} items...")

        from concurrent.futures import ThreadPoolExecutor, as_completed
        from backend.services.fetch.token_uri import resolve_token_uri_to_metadata

        def _build_skeleton(item):
            """DB-column skeleton used only when every on-chain path failed."""
            token_uri_val = item.get('token_uri') or ''
            skel = {
                'token_uri': token_uri_val,
                'contract_address': item.get('contract_address', ''),
                'token_id': item.get('token_id', ''),
                'chain': item.get('chain', ''),
            }
            for key, db_key in [
                ('name', 'metadata_name'), ('name', 'name'),
                ('description', 'metadata_description'), ('description', 'description'),
                ('image', 'metadata_image'),
                ('animation_url', 'metadata_animation_url'),
                ('external_url', 'metadata_external_url'),
            ]:
                if key not in skel or not skel.get(key):
                    val = item.get(db_key)
                    if val:
                        skel[key] = val
            if item.get('metadata_attributes'):
                try:
                    skel['attributes'] = json.loads(item['metadata_attributes'])
                except (json.JSONDecodeError, TypeError):
                    pass
            return skel

        # Three-phase layout: stamp pre-existing sidecars first (fast), then
        # parallel-fetch the real on-chain JSON for the rest (network-bound),
        # then serial-write + DB-update (fast). Keeping writes serial means
        # we don't need per-thread sqlite connections or cross-thread file
        # lock coordination.

        created = 0
        skipped = 0
        fetched = 0   # successful on-chain fetches (subset of created)
        skel_fallbacks = 0  # items written as skeleton after fetch failure

        to_fetch = []  # (item, folder_name, folder_path, uri_path)
        for item in items:
            folder_name = make_folder_name(item)
            folder_path = os.path.join(DOWNLOAD_DIR, folder_name)
            uri_path = os.path.join(folder_path, 'token_uri.json')
            if os.path.exists(uri_path):
                skipped += 1
                # Still stamp backup_folder/backup_path on the DB row so
                # queries can locate the existing sidecar.
                conn.execute(
                    "UPDATE nfts SET backup_folder=?, backup_path=?, updated_at=datetime('now') WHERE id=?",
                    (folder_name, folder_path, item['id'])
                )
            else:
                to_fetch.append((item, folder_name, folder_path, uri_path))

        # Parallel on-chain resolution — 3 workers is the same concurrency as
        # _enrich_eth_prices and keeps us comfortably under IPFS gateway /
        # Alchemy / TzKT rate limits. Each fetch honors its scheme's native
        # retry/fallback chain (five IPFS gateways, etc.).
        fetch_total = len(to_fetch)
        if on_progress:
            on_progress(skipped, total,
                        f'Initializing backup folders ({skipped}/{total}, fetching on-chain metadata...)')

        results = {}  # item id → (metadata_dict_or_none)
        if to_fetch:
            def _resolve(entry):
                item, *_ = entry
                token_uri_val = item.get('token_uri') or ''
                try:
                    return item['id'], resolve_token_uri_to_metadata(token_uri_val)
                except Exception:
                    return item['id'], None

            completed_fetches = 0
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = {pool.submit(_resolve, entry): entry for entry in to_fetch}
                for fut in as_completed(futures):
                    item_id, metadata = fut.result()
                    results[item_id] = metadata
                    completed_fetches += 1
                    if on_progress and (completed_fetches % 5 == 0 or completed_fetches == fetch_total):
                        on_progress(
                            skipped + completed_fetches, total,
                            f'Fetching on-chain metadata ({completed_fetches}/{fetch_total})'
                        )

        # Serial write phase — order doesn't matter here, but keeping the
        # loop sequential lets us share the single DB connection safely.
        for entry in to_fetch:
            item, folder_name, folder_path, uri_path = entry
            metadata = results.get(item['id'])
            if metadata is None:
                metadata = _build_skeleton(item)
                skel_fallbacks += 1
            else:
                fetched += 1

            os.makedirs(folder_path, exist_ok=True)
            with open(uri_path, 'w', encoding='utf-8') as f:
                json.dump(metadata, f, indent=2, ensure_ascii=False)
            created += 1

            conn.execute(
                "UPDATE nfts SET backup_folder=?, backup_path=?, updated_at=datetime('now') WHERE id=?",
                (folder_name, folder_path, item['id'])
            )

        if on_progress:
            on_progress(total, total,
                        f'Initialized {created} new, {skipped} existing '
                        f'({fetched} on-chain, {skel_fallbacks} fallback)')

        conn.commit()

        if verbose:
            print(f"  Created: {created} ({fetched} on-chain, {skel_fallbacks} skeleton fallback)")
            print(f"  Skipped: {skipped} (already exist)")
        return {
            'created': created,
            'skipped': skipped,
            'fetched': fetched,
            'skeleton_fallbacks': skel_fallbacks,
        }
    finally:
        if own_conn:
            conn.close()


def make_folder_name(row):
    """Generate a unique, filesystem-safe folder name."""
    chain = row.get('chain') or 'UNK'
    contract = row.get('contract_address') or 'nocontract'
    token_id = str(row.get('token_id') or row.get('id') or '0')

    # Shorten contract to first 8 chars after 0x (or full if short)
    if contract.startswith('0x') and len(contract) > 10:
        contract_short = contract[:10]
    elif contract.startswith('KT') and len(contract) > 10:
        contract_short = contract[:10]
    else:
        contract_short = contract[:12]

    # Sanitize token_id for filesystem — use hash suffix if too long to avoid collisions
    safe_tid = token_id.replace('/', '_').replace('\\', '_')
    if len(safe_tid) > 20:
        import hashlib
        tid_hash = hashlib.md5(token_id.encode()).hexdigest()[:8]
        safe_tid = safe_tid[:12] + '_' + tid_hash
    else:
        safe_tid = safe_tid[:20]

    return f"{chain}_{contract_short}_{safe_tid}"


def download_one(row, base_dir):
    """Download backup for a single NFT.

    Returns dict with: id, name, status, error
    """
    item_id = row['id']
    name = row.get('name') or 'Unnamed'
    folder_name = make_folder_name(row)
    folder_path = os.path.join(base_dir, folder_name)

    meta_path = os.path.join(folder_path, 'metadata.json')

    # Check for existing artwork
    has_artwork = False
    if os.path.isdir(folder_path):
        for f in os.listdir(folder_path):
            if f.startswith('artwork'):
                has_artwork = True
                break

    # Skip if fully backed up already
    if os.path.exists(meta_path) and has_artwork:
        return {'id': item_id, 'name': name, 'status': 'skipped', 'error': None, 'folder': folder_name}

    os.makedirs(folder_path, exist_ok=True)

    # 1. Fetch/build metadata.json
    fetched_meta = None
    token_uri = row.get('token_uri') or ''
    if token_uri and not token_uri.startswith('tezos-storage://') and not token_uri.startswith('data:'):
        resolved, is_data = resolve_url(token_uri)
        if resolved and not is_data:
            try:
                resp = requests.get(resolved, timeout=10)
                if resp.status_code == 200:
                    fetched_meta = resp.json()
            except Exception:
                pass

    meta = build_metadata_json(row, fetched_meta)
    with open(meta_path, 'w', encoding='utf-8') as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

    # 2. Download artwork — save BOTH image and animation when available
    artwork_downloaded = False

    def _save_media(url, prefix):
        """Download a URL and save as {prefix}.{ext}. Returns True on success."""
        from backend.services.fetch.manifest import record_source
        resolved, is_data = resolve_url(url)
        if not resolved:
            return False
        if is_data:
            content, mime = resolved
            ext = guess_extension(mime, '')
            out_rel = f'{prefix}{ext}'
            with open(os.path.join(folder_path, out_rel), 'wb') as f:
                f.write(content)
            record_source(folder_path, out_rel, url,
                          'thumbnail' if prefix == 'thumbnail' else 'artwork')
            return True
        content, content_type = download_file(url)
        if content:
            ext = guess_extension(content_type, url)
            out_rel = f'{prefix}{ext}'
            with open(os.path.join(folder_path, out_rel), 'wb') as f:
                f.write(content)
            record_source(folder_path, out_rel, url,
                          'thumbnail' if prefix == 'thumbnail' else 'artwork')
            return True
        return False

    # Download image as artwork (primary display file)
    image_url = row.get('metadata_image') or ''
    anim_url = row.get('metadata_animation_url') or ''

    if image_url:
        artwork_downloaded = _save_media(image_url, 'artwork')

    # Download animation separately if it exists and differs from image
    if anim_url and anim_url != image_url:
        _save_media(anim_url, 'animation')

    # If no image worked, try animation as artwork fallback
    if not artwork_downloaded and anim_url:
        artwork_downloaded = _save_media(anim_url, 'artwork')

    if artwork_downloaded:
        return {'id': item_id, 'name': name, 'status': 'downloaded', 'error': None, 'folder': folder_name}
    else:
        return {'id': item_id, 'name': name, 'status': 'partial', 'error': 'Metadata saved, artwork download failed', 'folder': folder_name}


def run(limit=None, force=False, dry_run=False, missing_media=False):
    """Download missing backups for all unprotected NFTs.

    Args:
        limit: Max items to process.
        force: If True, re-download even if folder exists.
        dry_run: If True, just report what would be downloaded.
        missing_media: If True, target items that have folders but no artwork file.
    """
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    if missing_media:
        # Target items that have a folder on disk (init-backups or a prior
        # partial run) but no artwork file. This narrows recovery to the
        # "metadata saved, media failed" bucket rather than everything.
        query = """SELECT * FROM nfts
                   WHERE backup_has_media = 0
                   AND backup_path IS NOT NULL AND backup_path != ''
                   AND (metadata_image IS NOT NULL AND metadata_image != ''
                        OR metadata_animation_url IS NOT NULL AND metadata_animation_url != '')"""
    else:
        query = """SELECT * FROM nfts
                   WHERE backup_has_media = 0
                   AND (metadata_image IS NOT NULL AND metadata_image != ''
                        OR metadata_animation_url IS NOT NULL AND metadata_animation_url != '')"""

    if limit:
        query += f" LIMIT {int(limit)}"

    rows = conn.execute(query).fetchall()
    conn.close()

    items = [dict(row) for row in rows]
    print(f"Backup download: {len(items)} items to process")

    if dry_run:
        for i, item in enumerate(items):
            folder = make_folder_name(item)
            urls = []
            if item.get('metadata_animation_url'):
                urls.append('anim')
            if item.get('metadata_image'):
                urls.append('img')
            print(f"  [{i+1}/{len(items)}] Would download: {item['name']} -> {folder} ({', '.join(urls)})")
        return {'processed': len(items), 'downloaded': 0, 'skipped': 0, 'failed': 0, 'partial': 0, 'dry_run': True}

    # Ensure download directory exists
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    downloaded = 0
    skipped = 0
    failed = 0
    partial = 0

    for i, item in enumerate(items):
        try:
            result = download_one(item, DOWNLOAD_DIR)
            status = result['status']

            if status == 'downloaded':
                downloaded += 1
                print(f"  [{i+1}/{len(items)}] Downloaded: {item['name']} -> {result['folder']}")
            elif status == 'skipped':
                skipped += 1
                print(f"  [{i+1}/{len(items)}] Skipped: {item['name']} (already exists)")
            elif status == 'partial':
                partial += 1
                print(f"  [{i+1}/{len(items)}] Partial: {item['name']} ({result['error']})")
            else:
                failed += 1
                print(f"  [{i+1}/{len(items)}] Failed: {item['name']} ({result.get('error', 'unknown')})")

        except OSError as e:
            print(f"\n  FATAL: Filesystem error - {e}")
            print("  Aborting download (disk full or permission issue)")
            break
        except Exception as e:
            failed += 1
            print(f"  [{i+1}/{len(items)}] Error: {item['name']} - {e}")

        time.sleep(DOWNLOAD_RATE_LIMIT)

        if (i + 1) % 25 == 0:
            print(f"  -- Checkpoint: {downloaded} downloaded, {failed} failed, {partial} partial --")

    # Log results
    conn = get_db()
    log_import(conn, 'backup_download', started, len(items), downloaded, 0, failed,
               f"partial:{partial} skipped:{skipped}")
    conn.close()

    # Auto-run scan-backups to recognize new folders
    if downloaded > 0 or partial > 0:
        print("\nScanning new backups...")
        from backend.services.import_clubnft import run as scan_run
        scan_result = scan_run()
        print(f"  Matched: {scan_result['total_matched']} (folder:{scan_result['folder_matched']}, html:{scan_result['html_matched']})")

        print("Recomputing preservation scores...")
        from backend.services.preservation_v2 import recompute_all
        conn = get_db()
        updated = recompute_all(conn)
        conn.close()
        print(f"  Updated: {updated} items")

    return {
        'processed': len(items),
        'downloaded': downloaded,
        'skipped': skipped,
        'failed': failed,
        'partial': partial,
    }
