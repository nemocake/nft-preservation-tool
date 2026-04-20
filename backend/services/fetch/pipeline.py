"""Pipeline orchestration — download_missing_html and refetch_single.

These are the main entry points for batch and single-item backup fetching.
"""

import json
import os
import time
from datetime import datetime, timezone

from backend.config import BACKUPS_DIR, DOWNLOAD_RATE_LIMIT
from backend.services.database import get_db
from backend.services.backup_download import (
    resolve_url, make_folder_name, build_metadata_json,
    resolve_ipfs_cid,
)
from backend.services.fetch.http import fetch, format_size
from backend.services.fetch.assets import (
    download_html_art, download_ipfs_assets, crawl_ipfs_directory,
    download_http_assets, download_js_runtime_assets,
    download_root_relative_assets, download_manifest_assets,
)
from backend.services.fetch.localize import localize_single
from backend.services.fetch.injection import (
    inject_fxhash_seed, inject_url_params, inject_chromium_pow_fix,
    download_hash_fragment_assets,
)
from backend.services.fetch.bright_moments import fix_single as fix_bright_moments_single, is_bright_moments_inline
from backend.services.fetch.token_uri import fetch_and_save_token_uri
from backend.services.fetch.metrics import timed


# ---------------------------------------------------------------------------
# Phase 3: Download missing HTML for software items
# ---------------------------------------------------------------------------

@timed('pipeline.download_missing_html')
def download_missing_html(dry_run=False, limit=None):
    """Download HTML for software items that only have PNG or no backup."""
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    rows = conn.execute("""
        SELECT id, name, platform, chain, contract_address, token_id,
            metadata_animation_url, backup_path, backup_media_ext,
            backup_has_media, token_uri, metadata_image, iteration_hash
        FROM nfts
        WHERE medium = 'Software'
        AND (
            (backup_media_ext = '.png' AND backup_path IS NOT NULL AND backup_path != '')
            OR backup_has_media = 0
            OR backup_path IS NULL OR backup_path = ''
        )
        ORDER BY platform, name
    """).fetchall()

    if limit:
        rows = rows[:int(limit)]

    print(f"Download missing HTML: {len(rows)} software items to process\n")

    downloaded = 0
    skipped = 0
    failed = 0
    onchfs_skipped = 0

    for i, row in enumerate(rows):
        row = dict(row)

        # Determine best URL
        url = row.get('metadata_animation_url') or ''
        if not url and row.get('contract_address') and row.get('token_id'):
            if row.get('platform') in ('Art Blocks', 'Bright Moments'):
                url = f"https://generator.artblocks.io/1/{row['contract_address']}/{row['token_id']}"

        if not url:
            skipped += 1
            continue

        if 'onchfs' in url.lower():
            onchfs_skipped += 1
            continue

        if dry_run:
            print(f"  [{i+1}/{len(rows)}] Would download: {row['name'][:40]} | {url[:60]}")
            continue

        resolved, is_data = resolve_url(url)
        if not resolved:
            failed += 1
            print(f"  [{i+1}/{len(rows)}] SKIP (unresolvable): {row['name'][:40]}")
            continue

        if is_data:
            content = resolved[0]
            content_type = resolved[1]
        else:
            try:
                content, content_type = download_html_art(resolved)
            except Exception as e:
                failed += 1
                print(f"  [{i+1}/{len(rows)}] FAIL: {row['name'][:40]} - {e}")
                time.sleep(DOWNLOAD_RATE_LIMIT)
                continue

        if not content or len(content) < 100:
            failed += 1
            time.sleep(DOWNLOAD_RATE_LIMIT)
            continue

        backup_path = row.get('backup_path') or ''
        if not backup_path or not os.path.isdir(backup_path):
            folder_name = make_folder_name(row)
            backup_path = os.path.join(BACKUPS_DIR, folder_name)
            os.makedirs(backup_path, exist_ok=True)
            meta = build_metadata_json(row)
            with open(os.path.join(backup_path, 'metadata.json'), 'w', encoding='utf-8') as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)

        png_path = os.path.join(backup_path, 'artwork.png')
        thumb_path = os.path.join(backup_path, 'thumbnail.png')
        if os.path.isfile(png_path) and not os.path.isfile(thumb_path):
            os.rename(png_path, thumb_path)

        html_path = os.path.join(backup_path, 'artwork.html')
        with open(html_path, 'wb') as f:
            f.write(content)

        anim_cid = resolve_ipfs_cid(url)
        if anim_cid:
            asset_count = download_ipfs_assets(content, anim_cid, backup_path)
            if asset_count:
                print(f"    Fetched {asset_count} IPFS asset(s)")
            crawl_count = crawl_ipfs_directory(anim_cid, backup_path)
            if crawl_count:
                print(f"    IPFS crawl: {crawl_count} additional file(s)")
            manifest_count = download_manifest_assets(backup_path, anim_cid)
            if manifest_count:
                print(f"    Manifest pass: {manifest_count} additional file(s)")

        if not anim_cid and url.startswith('http'):
            root_count = download_root_relative_assets(content, url, backup_path)
            if root_count:
                print(f"    Fetched {root_count} root-relative asset(s)")

        if row.get('platform') in ('fxhash', 'fx(hash)'):
            ih = row.get('iteration_hash') or ''
            if ih:
                inject_fxhash_seed(backup_path, ih)

        conn.execute(
            """UPDATE nfts SET backup_media_ext='.html', backup_has_media=1,
                backup_path=?, updated_at=? WHERE id=?""",
            (backup_path, datetime.now(timezone.utc).isoformat(), row['id'])
        )
        try:
            from backend.services.backfill_metadata import reconcile_medium_for_item
            reconcile_medium_for_item(conn, row['id'], '.html')
        except Exception:
            pass

        loc_result = localize_single(backup_path)

        # Bright Moments inline IPFS fix (loadImage, dynamic import, wasmPaths)
        bm_fixed = False
        if row.get('platform') == 'Bright Moments':
            bm_result = fix_bright_moments_single(backup_path,
                on_progress=lambda msg: print(f"    {msg}"))
            bm_fixed = bm_result.get('fixed', False)
            if bm_fixed:
                for action in bm_result.get('actions', []):
                    print(f"    {action}")

        if loc_result['deps_found'] == 0 or loc_result['rewritten'] or bm_fixed:
            conn.execute(
                "UPDATE nfts SET backup_offline_ready=1, updated_at=? WHERE id=?",
                (datetime.now(timezone.utc).isoformat(), row['id'])
            )

        downloaded += 1
        if downloaded % 25 == 0:
            conn.commit()
            print(f"  Progress: {downloaded} downloaded")

        time.sleep(DOWNLOAD_RATE_LIMIT)

    conn.commit()
    conn.close()

    summary = {
        'downloaded': downloaded,
        'failed': failed,
        'skipped': skipped,
        'onchfs_skipped': onchfs_skipped,
    }
    print(f"\nDone: {summary}")
    return summary


# ---------------------------------------------------------------------------
# Phase 3b: Re-fetch backup for a single item
# ---------------------------------------------------------------------------

@timed('pipeline.refetch_single')
def refetch_single(item_id, on_progress=None, artwork_url_override=None,
                   thumbnail_url_override=None, audio_url_override=None):
    """Re-download backup media for a single NFT by ID.

    Tries all available URLs (token URI fields, DB fields, generators).
    Downloads artwork, thumbnail, audio, relative assets, injects seeds/params,
    and localizes dependencies.
    Returns dict with status and details.
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    conn = get_db()
    row = conn.execute("""
        SELECT id, name, platform, chain, contract_address, token_id,
            metadata_animation_url, backup_path, backup_media_ext,
            backup_has_media, token_uri, metadata_image, medium, iteration_hash
        FROM nfts WHERE id = ?
    """, (item_id,)).fetchone()

    if not row:
        conn.close()
        return {'ok': False, 'error': 'Item not found'}

    row = dict(row)
    result = {'id': item_id, 'name': row.get('name'), 'actions': []}
    log(f"Loaded: {row.get('name', '?')}")

    # Ensure backup folder exists
    backup_path = row.get('backup_path') or ''
    if not backup_path or not os.path.isdir(backup_path):
        folder_name = make_folder_name(row)
        backup_path = os.path.join(BACKUPS_DIR, folder_name)
        os.makedirs(backup_path, exist_ok=True)
        meta = build_metadata_json(row)
        with open(os.path.join(backup_path, 'metadata.json'), 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
        log("Created backup folder")
        result['actions'].append('Created backup folder')

    # Load token URI metadata
    token_uri_meta = _load_token_uri_meta(row, backup_path, log, result)

    # Build candidate URL list
    urls = _build_url_candidates(row, token_uri_meta, artwork_url_override, log)

    if not urls:
        log("No URLs available")
        conn.close()
        return {'ok': False, 'error': 'No URLs available to fetch from'}

    log(f"Found {len(urls)} URL(s) to try")

    # Try onchfs URLs first
    onchfs_result = _try_onchfs(urls, row, backup_path, item_id, conn, log, result)
    if onchfs_result:
        return onchfs_result

    # Try each non-onchfs URL
    fetched_content, fetched_source, fetched_ext = _try_download_urls(urls, log, result)

    if not fetched_content:
        log("All download attempts failed")
        conn.close()
        return {'ok': False, 'error': 'All download attempts failed', 'actions': result['actions']}

    # Post-download: save files, assets, inject, localize
    _save_artwork(row, backup_path, fetched_content, fetched_ext, log, result)
    _download_thumbnail(row, backup_path, thumbnail_url_override, fetched_ext, log, result)
    _download_audio(backup_path, audio_url_override, log, result)
    _download_relative_assets(urls, fetched_source, fetched_content, fetched_ext,
                              backup_path, log, result)
    offline_info = _inject_and_localize(row, backup_path, fetched_ext, urls, fetched_source,
                                        token_uri_meta, artwork_url_override, log, result)

    # Only mark offline_ready when the artifact is actually self-contained.
    # HTML that still has external deps we couldn't rewrite isn't offline-ready.
    # Non-HTML media (images, video) are inherently self-contained.
    offline_ready = 1 if (fetched_ext != '.html' or offline_info['self_contained']) else 0

    # Update DB
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """UPDATE nfts SET backup_media_ext=?, backup_has_media=1,
            backup_path=?, backup_offline_ready=?, updated_at=? WHERE id=?""",
        (fetched_ext, backup_path, offline_ready, now, item_id)
    )
    # Now that we know what actually landed on disk, reconcile the medium
    # column from the file extension. Catches mislabelled "Software" items
    # whose real artwork is a static PNG/video/etc.
    try:
        from backend.services.backfill_metadata import reconcile_medium_for_item
        reconcile_medium_for_item(conn, item_id, fetched_ext)
    except Exception:
        pass
    conn.commit()
    conn.close()

    log("Done!")
    result['ok'] = True
    result['new_ext'] = fetched_ext
    result['source'] = fetched_source
    return result


# ---------------------------------------------------------------------------
# refetch_single helpers — break the 396-line function into focused steps
# ---------------------------------------------------------------------------

def _load_token_uri_meta(row, backup_path, log, result):
    """Load token URI metadata from local cache or fetch remotely."""
    token_uri_meta = {}
    turi_local_path = os.path.join(backup_path, 'token_uri.json')
    if os.path.isfile(turi_local_path):
        log("Reading local token_uri.json...")
        try:
            with open(turi_local_path, 'r', encoding='utf-8') as f:
                token_uri_meta = json.load(f)
        except Exception:
            token_uri_meta = {}

    if not token_uri_meta:
        log("Fetching token URI metadata...")
        turi_result = fetch_and_save_token_uri(row=row, backup_path=backup_path, on_progress=log)
        if turi_result.get('ok'):
            result['actions'].extend(turi_result.get('actions', []))
            if os.path.isfile(turi_local_path):
                try:
                    with open(turi_local_path, 'r', encoding='utf-8') as f:
                        token_uri_meta = json.load(f)
                except Exception:
                    token_uri_meta = turi_result.get('metadata', {})
            else:
                token_uri_meta = turi_result.get('metadata', {})

    return token_uri_meta


def _build_url_candidates(row, token_uri_meta, artwork_url_override, log):
    """Build prioritized list of (label, url) tuples to try."""
    urls = []
    seen = set()

    def add(label, url):
        if url and url not in seen:
            urls.append((label, url))
            seen.add(url)

    if artwork_url_override:
        log("Using user-selected artwork URL")
        val = artwork_url_override
        # Convert inline SVG/HTML to data URI
        if isinstance(val, str) and val.lstrip().startswith('<'):
            import base64 as _b64
            mime = 'image/svg+xml' if '<svg' in val[:200].lower() else 'text/html'
            encoded = _b64.b64encode(val.encode('utf-8')).decode('ascii')
            val = f'data:{mime};base64,{encoded}'
        add('selected.artwork', val)
    else:
        # Token URI fields (on-chain SoT)
        for key in ('animation_url', 'artifactUri', 'generatorUri', 'generator_url',
                    'primary_asset_url', 'animation', 'live_generator_url', 'audio_url', 'svg_url'):
            val = token_uri_meta.get(key, '')
            if val:
                # Convert inline SVG/HTML to data URI so the fetcher can handle it
                if isinstance(val, str) and val.lstrip().startswith('<'):
                    import base64 as _b64
                    mime = 'image/svg+xml' if '<svg' in val[:200].lower() else 'text/html'
                    encoded = _b64.b64encode(val.encode('utf-8')).decode('ascii')
                    val = f'data:{mime};base64,{encoded}'
                add(f'token_uri.{key}', val)
                break

        # SuperRare-style media object: {uri, mimeType, dimensions, size}
        media = token_uri_meta.get('media')
        if isinstance(media, dict) and media.get('uri'):
            add('token_uri.media.uri', media['uri'])
        elif isinstance(media, list):
            for m in media:
                if isinstance(m, dict) and m.get('uri'):
                    add('token_uri.media.uri', m['uri'])
                    break

        for key in ('image', 'displayUri', 'image_url', 'preview_asset_url', 'thumbnailUri', 'image_still'):
            val = token_uri_meta.get(key, '')
            if val:
                # Convert inline SVG/HTML to data URI so the fetcher can handle it
                if isinstance(val, str) and val.lstrip().startswith('<'):
                    import base64 as _b64
                    mime = 'image/svg+xml' if '<svg' in val[:200].lower() else 'text/html'
                    encoded = _b64.b64encode(val.encode('utf-8')).decode('ascii')
                    val = f'data:{mime};base64,{encoded}'
                add(f'token_uri.{key}', val)
                break

        # DB fields (fallback)
        add('db.animation_url', row.get('metadata_animation_url') or '')
        add('db.image', row.get('metadata_image') or '')

        # Platform-specific generators
        if row.get('platform') in ('Art Blocks', 'Bright Moments'):
            if row.get('contract_address') and row.get('token_id'):
                gen = f"https://generator.artblocks.io/1/{row['contract_address']}/{row['token_id']}"
                add('generator', gen)

    return urls


def _try_onchfs(urls, row, backup_path, item_id, conn, log, result):
    """Try onchfs URLs. Returns result dict if successful, None to continue."""
    for source_label, url in urls:
        if 'onchfs' not in url.lower():
            continue
        if 'onchfs://' not in url and 'onchfs.fxhash' not in url:
            continue

        log("Detected onchfs URL, resolving from chain...")
        from backend.services.onchfs_resolver import resolve_onchfs
        chain = row.get('chain', 'ETH')
        if resolve_onchfs(url, backup_path, chain=chain, on_progress=log):
            result['actions'].append(f'Resolved {source_label} from on-chain')

            if row.get('platform') in ('fxhash', 'fx(hash)'):
                log("Checking fxhash seed...")
                ih = row.get('iteration_hash') or ''
                if ih:
                    inject_fxhash_seed(backup_path, ih)
                    log("Injected fxhash seed")
                    result['actions'].append('Injected fxhash seed')

                # Chromium Math.pow(58,11) overflow fix for older fxhash pieces
                if inject_chromium_pow_fix(backup_path):
                    log("Applied Chromium Math.pow fix")
                    result['actions'].append('Applied Chromium Math.pow fix')

            if '?' in url or '#' in url:
                log("Checking URL param/hash injection...")
                if inject_url_params(backup_path, url, on_progress=log):
                    result['actions'].append('Injected URL param/hash fallbacks')

            log("Localizing dependencies...")
            loc = localize_single(backup_path)
            if loc.get('rewritten'):
                log(f"Localized {loc['deps_found']} dependencies")
                result['actions'].append(f"Localized {loc['deps_found']} dependencies")

            # Also fetch thumbnail for onchfs items (HTML artwork has no visual preview otherwise)
            _download_thumbnail(row, backup_path, None, '.html', log, result)

            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """UPDATE nfts SET backup_media_ext='.html', backup_has_media=1,
                    backup_path=?, backup_offline_ready=1, updated_at=? WHERE id=?""",
                (backup_path, now, item_id)
            )
            try:
                from backend.services.backfill_metadata import reconcile_medium_for_item
                reconcile_medium_for_item(conn, item_id, '.html')
            except Exception:
                pass
            conn.commit()
            conn.close()
            result['ok'] = True
            result['new_ext'] = '.html'
            result['source'] = source_label
            log("Done!")
            return result
        else:
            log("On-chain resolution failed, trying next URL...")

    return None


def _try_download_urls(urls, log, result):
    """Try each non-onchfs URL. Returns (content, source_label, ext) or (None, None, None)."""
    for source_label, url in urls:
        if 'onchfs' in url.lower():
            continue
        log(f"Trying {source_label}...")
        resolved, is_data = resolve_url(url)
        if not resolved:
            log(f"  {source_label}: could not resolve")
            continue

        if is_data:
            content = resolved[0]
            ctype = resolved[1]
            log(f"  Decoded data URI ({len(content)} bytes)")
        else:
            try:
                log("  Downloading from gateway...")
                content, ctype = download_html_art(resolved)
            except Exception as e:
                msg = f'{source_label}: download failed ({e})'
                log(f"  {msg}")
                result['actions'].append(msg)
                continue

        if not content or len(content) < 50:
            log(f"  {source_label}: empty or too small")
            continue

        ext = _detect_extension(content, ctype)
        msg = f'{source_label}: downloaded ({len(content)} bytes, {ext})'
        log(msg)
        result['actions'].append(msg)
        return content, source_label, ext

    return None, None, None


def _detect_extension(content, ctype):
    """Determine file extension from content type and magic bytes."""
    ctype_lower = (ctype or '').lower()
    if 'html' in ctype_lower or content[:50].lower().find(b'<!doctype') >= 0 or content[:50].lower().find(b'<html') >= 0:
        return '.html'
    if 'svg' in ctype_lower:
        return '.svg'
    if 'gif' in ctype_lower:
        return '.gif'
    if 'png' in ctype_lower:
        return '.png'
    if 'jpeg' in ctype_lower or 'jpg' in ctype_lower:
        return '.jpg'
    if 'mp4' in ctype_lower or 'video' in ctype_lower:
        return '.mp4'
    if 'webp' in ctype_lower:
        return '.webp'
    return '.html'


_IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg')


def _save_artwork(row, backup_path, content, ext, log, result):
    """Save artwork file, renaming old artwork to thumbnail if it was an image."""
    old_ext = row.get('backup_media_ext') or ''
    old_artwork = os.path.join(backup_path, f'artwork{old_ext}')

    # Only rename old artwork to thumbnail if it was an image — renaming an HTML
    # or video file to .png produces a broken thumbnail. Non-image old artwork
    # gets overwritten below when we save the new artwork file.
    if old_ext and old_ext in _IMAGE_EXTS and os.path.isfile(old_artwork):
        thumb_path = os.path.join(backup_path, f'thumbnail{old_ext}')
        if not os.path.isfile(thumb_path):
            os.rename(old_artwork, thumb_path)
            log(f"Renamed old artwork{old_ext} to thumbnail{old_ext}")
            result['actions'].append(f'Renamed old artwork{old_ext} to thumbnail{old_ext}')

    artwork_path = os.path.join(backup_path, f'artwork{ext}')
    with open(artwork_path, 'wb') as f:
        f.write(content)
    log(f"Saved artwork{ext}")
    result['actions'].append(f'Saved artwork{ext}')


def _download_thumbnail(row, backup_path, thumbnail_url_override, fetched_ext, log, result):
    """Download thumbnail image if available."""
    thumb_url = thumbnail_url_override or ''
    if not thumb_url and fetched_ext not in ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'):
        thumb_url = row.get('metadata_image') or ''
    if not thumb_url:
        return

    log("Fetching thumbnail...")
    resolved_img, is_data_img = resolve_url(thumb_url)
    if not resolved_img:
        return

    try:
        if is_data_img:
            img_bytes, img_ctype = resolved_img
        else:
            img_bytes = None
            img_ctype = ''
            try:
                img_resp = fetch(resolved_img, timeout=30)
                img_bytes = img_resp.content if img_resp.status_code == 200 else None
                img_ctype = img_resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
            except Exception:
                pass  # original gateway failed (SSL, timeout, DNS, etc.)

            # IPFS gateway fallback: if the original URL failed but contains an IPFS CID,
            # try other gateways before giving up
            if not img_bytes:
                from backend.services.backup_download import resolve_ipfs_cid
                from backend.config import IPFS_GATEWAYS
                cid = resolve_ipfs_cid(thumb_url)
                if cid:
                    log(f"  Original gateway failed, trying {len(IPFS_GATEWAYS)} fallback(s)...")
                    for gw in IPFS_GATEWAYS:
                        try:
                            fallback_resp = fetch(f"{gw}{cid}", timeout=15)
                            if fallback_resp.status_code == 200 and len(fallback_resp.content) > 100:
                                img_bytes = fallback_resp.content
                                img_ctype = fallback_resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
                                log(f"  Fetched from {gw[:30]}...")
                                break
                        except Exception:
                            continue

        if not img_bytes:
            return

        img_ctype = (img_ctype or '').lower()

        # Skip non-image content — videos, audio, HTML are not thumbnails
        is_video = 'video' in img_ctype or 'mp4' in img_ctype or img_bytes[:8].find(b'ftyp') >= 0
        is_audio = 'audio' in img_ctype or 'mpeg' in img_ctype
        is_html = 'html' in img_ctype or img_bytes[:15].lower().startswith(b'<!doctype') or img_bytes[:15].lower().startswith(b'<html')
        if is_video or is_audio or is_html:
            log(f"Skipping non-image thumbnail ({img_ctype or 'unknown type'})")
            return

        # Size sanity check: HTTP fetches can return tiny error pages, but data URIs
        # and SVGs are trusted content and can legitimately be very small.
        is_svg = 'svg' in img_ctype or img_bytes[:5].lower().startswith(b'<svg')
        if not is_data_img and not is_svg and len(img_bytes) <= 100:
            log(f"Thumbnail too small ({len(img_bytes)} bytes)")
            return

        if 'gif' in img_ctype:
            thumb_ext = '.gif'
        elif 'jpeg' in img_ctype or 'jpg' in img_ctype:
            thumb_ext = '.jpg'
        elif 'webp' in img_ctype:
            thumb_ext = '.webp'
        elif is_svg:
            thumb_ext = '.svg'
        elif 'png' in img_ctype or img_bytes[:4] == b'\x89PNG':
            thumb_ext = '.png'
        else:
            # Last resort: check magic bytes before defaulting
            if img_bytes[:4] == b'\x89PNG':
                thumb_ext = '.png'
            elif img_bytes[:2] == b'\xff\xd8':
                thumb_ext = '.jpg'
            elif img_bytes[:4] == b'GIF8':
                thumb_ext = '.gif'
            else:
                thumb_ext = '.png'

        # Clean up any stale thumbnail files with different extensions
        # (e.g. a previous broken .png thumbnail we're now replacing with .svg)
        for old_thumb_ext in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'):
            if old_thumb_ext == thumb_ext:
                continue
            old_thumb_path = os.path.join(backup_path, f'thumbnail{old_thumb_ext}')
            if os.path.isfile(old_thumb_path):
                try:
                    os.remove(old_thumb_path)
                    log(f"Removed stale thumbnail{old_thumb_ext}")
                except OSError:
                    pass

        thumb_path = os.path.join(backup_path, f'thumbnail{thumb_ext}')
        with open(thumb_path, 'wb') as tf:
            tf.write(img_bytes)
        log(f"Saved thumbnail{thumb_ext} ({len(img_bytes)} bytes)")
        result['actions'].append(f'Saved thumbnail{thumb_ext}')
    except Exception as e:
        log(f"Thumbnail download failed: {e}")


def _download_audio(backup_path, audio_url_override, log, result):
    """Download audio file if specified."""
    if not audio_url_override:
        return

    log("Fetching audio...")
    resolved_audio, is_data_audio = resolve_url(audio_url_override)
    if not resolved_audio or is_data_audio:
        return

    try:
        audio_resp = fetch(resolved_audio, timeout=60, stream=True)
        if audio_resp.status_code == 200:
            audio_ctype = audio_resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
            if 'mpeg' in audio_ctype or 'mp3' in audio_ctype:
                audio_ext = '.mp3'
            elif 'wav' in audio_ctype:
                audio_ext = '.wav'
            elif 'ogg' in audio_ctype:
                audio_ext = '.ogg'
            elif 'flac' in audio_ctype:
                audio_ext = '.flac'
            else:
                audio_ext = '.mp3'
            audio_path = os.path.join(backup_path, f'audio{audio_ext}')
            with open(audio_path, 'wb') as af:
                for chunk in audio_resp.iter_content(chunk_size=256 * 1024):
                    af.write(chunk)
            log(f"Saved audio{audio_ext} ({os.path.getsize(audio_path)} bytes)")
            result['actions'].append(f'Saved audio{audio_ext}')
    except Exception as e:
        log(f"Audio download failed: {e}")


def _download_relative_assets(urls, fetched_source, fetched_content, fetched_ext,
                              backup_path, log, result):
    """Download relative assets (IPFS or HTTP) for HTML artwork."""
    if fetched_ext != '.html':
        return

    source_url = dict(urls).get(fetched_source, '')
    ipfs_cid = resolve_ipfs_cid(source_url)

    if ipfs_cid:
        log("Scanning HTML for IPFS assets...")
        asset_count = download_ipfs_assets(fetched_content, ipfs_cid, backup_path)
        if asset_count:
            log(f"Downloaded {asset_count} IPFS HTML asset(s)")
            result['actions'].append(f'Downloaded {asset_count} IPFS asset(s)')

        log("Scanning JS for runtime assets...")
        js_asset_count = download_js_runtime_assets(backup_path, ipfs_cid)
        if js_asset_count:
            log(f"Downloaded {js_asset_count} JS runtime asset(s)")
            result['actions'].append(f'Downloaded {js_asset_count} JS runtime asset(s)')
        else:
            log("No additional JS assets found")

        log("Crawling IPFS directory for additional assets...")
        crawl_count = crawl_ipfs_directory(ipfs_cid, backup_path, on_progress=log)
        if crawl_count:
            log(f"IPFS crawl: {crawl_count} additional file(s)")
            result['actions'].append(f'IPFS crawl: {crawl_count} additional file(s)')

        # Manifest-follow pass: scan any .json we now have (sprite sheets,
        # atlases, tile maps) for listed assets the earlier passes missed.
        log("Scanning JSON manifests for referenced assets...")
        manifest_count = download_manifest_assets(backup_path, ipfs_cid, on_progress=log)
        if manifest_count:
            log(f"Manifest pass: {manifest_count} additional file(s)")
            result['actions'].append(f'Manifest pass: {manifest_count} additional file(s)')
    elif source_url.startswith('http'):
        log("Scanning HTML for CDN assets...")
        resolved_source, _ = resolve_url(source_url)
        cdn_url = resolved_source if resolved_source else source_url
        asset_count = download_http_assets(fetched_content, cdn_url, backup_path, on_progress=log)
        if asset_count:
            log(f"Downloaded {asset_count} CDN asset(s)")
            result['actions'].append(f'Downloaded {asset_count} CDN asset(s)')
        else:
            log("No CDN assets found")

    # Root-relative assets (e.g. /static/file.js from artist-hosted sites)
    if source_url.startswith('http'):
        log("Scanning for root-relative assets...")
        root_count = download_root_relative_assets(
            fetched_content, source_url, backup_path, on_progress=log
        )
        if root_count:
            log(f"Downloaded {root_count} root-relative asset(s)")
            result['actions'].append(f'Downloaded {root_count} root-relative asset(s)')


def _inject_and_localize(row, backup_path, fetched_ext, urls, fetched_source,
                         token_uri_meta, artwork_url_override, log, result):
    """Inject fxhash seeds, URL params, and localize dependencies.

    Returns dict with `self_contained` — True only when the HTML artifact has
    no remaining external deps (either none were found or we rewrote them all,
    or a Bright Moments inline-IPFS pass succeeded).
    """
    if fetched_ext != '.html':
        return {'self_contained': True}

    # Inject fxhash seed
    if row.get('platform') in ('fxhash', 'fx(hash)'):
        log("Checking fxhash seed...")
        ih = row.get('iteration_hash') or ''
        if ih:
            inject_fxhash_seed(backup_path, ih)
            log("Injected fxhash seed")
            result['actions'].append('Injected fxhash seed')

        # Apply Chromium Math.pow(58,11) overflow fix
        if inject_chromium_pow_fix(backup_path):
            log("Applied Chromium Math.pow fix")
            result['actions'].append('Applied Chromium Math.pow fix')

    # Inject URL params
    source_url = artwork_url_override or dict(urls).get(fetched_source, '') if urls else ''
    if not source_url:
        source_url = token_uri_meta.get('animation_url', '') or row.get('metadata_animation_url', '')
    if source_url and ('?' in source_url or '#' in source_url):
        log("Checking for URL param/hash injection...")
        if inject_url_params(backup_path, source_url, on_progress=log):
            result['actions'].append('Injected URL param/hash fallbacks')

    # Localize dependencies
    log("Localizing dependencies...")
    loc = localize_single(backup_path)
    if loc.get('rewritten'):
        log(f"Localized {loc['deps_found']} dependencies")
        result['actions'].append(f"Localized {loc['deps_found']} dependencies")
    else:
        log("No external dependencies to localize")

    # Bright Moments inline IPFS fix (loadImage, dynamic import, wasmPaths)
    bm_fixed = False
    if row.get('platform') == 'Bright Moments':
        log("Checking for Bright Moments inline IPFS deps...")
        bm_result = fix_bright_moments_single(backup_path, on_progress=log)
        if bm_result.get('fixed'):
            bm_fixed = True
            result['actions'].extend(bm_result.get('actions', []))

    # Hash fragment IPFS asset pre-download (e.g. Folia pieces with #TOKENID-CID)
    if source_url and '#' in source_url:
        log("Checking for hash fragment IPFS assets...")
        hf_result = download_hash_fragment_assets(backup_path, source_url, on_progress=log)
        if hf_result.get('downloaded'):
            result['actions'].extend(hf_result.get('actions', []))

    # Same gating logic as download_missing_html:
    #   - no external deps found at all         → self-contained
    #   - localize_single rewrote everything it found → self-contained
    #   - Bright Moments inline fix succeeded   → self-contained
    self_contained = bool(
        loc.get('deps_found') == 0 or loc.get('rewritten') or bm_fixed
    )
    return {'self_contained': self_contained}

