"""Dependency localization — download JS/CSS deps and rewrite HTML to use local paths.

Extracts external script/CSS URLs from artwork.html, downloads them to a
shared cache, copies to the backup folder, and rewrites the HTML to use
relative paths for fully offline playback.
"""

import os
import re
import shutil
from datetime import datetime, timezone
from urllib.parse import urlparse

from backend.config import DEP_CACHE_DIR, SKIP_DEPENDENCY_DOMAINS
from backend.services.database import get_db
from backend.services.fetch.http import download_to_cache, format_size
from backend.services.fetch.metrics import timed

# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

SCRIPT_SRC_RE = re.compile(
    r'''<script[^>]+src\s*=\s*["']\s*(https?://[^"'>]+?)\s*["']''',
    re.IGNORECASE,
)

LINK_HREF_RE = re.compile(
    r'''<link[^>]+href\s*=\s*["'](https?://[^"'\s>]+\.css[^"']*)["']''',
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def is_skip_domain(url):
    """Return True if URL is analytics/tracking that shouldn't be localized."""
    host = urlparse(url).hostname or ''
    return any(d in host for d in SKIP_DEPENDENCY_DOMAINS)


def url_to_local_name(url):
    """Convert a CDN URL to a local filename, avoiding collisions."""
    parsed = urlparse(url)
    path = parsed.path.rstrip('/')
    filename = os.path.basename(path)
    if not filename:
        filename = 'dep.js'
    return filename


def cache_key(url):
    """Return a cache subdirectory name for a URL."""
    parsed = urlparse(url)
    path = parsed.path.strip('/')
    parts = path.split('/')
    # ajax/libs/p5.js/1.0.0/p5.min.js -> p5.js_1.0.0
    if 'ajax/libs' in path and len(parts) >= 4:
        idx = parts.index('libs')
        lib = parts[idx + 1] if idx + 1 < len(parts) else 'unknown'
        ver = parts[idx + 2] if idx + 2 < len(parts) else '0'
        return f"{lib}_{ver}"
    # jsdelivr: npm/p5@1.4.0/lib/p5.min.js
    if 'npm/' in path:
        for p in parts:
            if '@' in p:
                return p.replace('@', '_')
    # fallback: hostname + first path segment
    return f"{parsed.hostname}_{parts[0] if parts else 'dep'}"


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------


def analyze_html(html_path):
    """Extract external script/CSS URLs from an HTML file."""
    try:
        with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except (OSError, UnicodeDecodeError):
        return []

    urls = []
    for match in SCRIPT_SRC_RE.finditer(content):
        url = match.group(1)
        if not is_skip_domain(url):
            urls.append(url)
    for match in LINK_HREF_RE.finditer(content):
        url = match.group(1)
        if not is_skip_domain(url):
            urls.append(url)
    return urls


@timed('localize.single')
def localize_single(backup_path, dry_run=False):
    """Localize dependencies for a single backup folder.

    Returns dict with keys: deps_found, deps_downloaded, deps_failed, rewritten
    """
    html_path = os.path.join(backup_path, 'artwork.html')
    if not os.path.isfile(html_path):
        return {'deps_found': 0, 'deps_downloaded': 0, 'deps_failed': 0, 'rewritten': False}

    ext_urls = analyze_html(html_path)
    if not ext_urls:
        return {'deps_found': 0, 'deps_downloaded': 0, 'deps_failed': 0, 'rewritten': False}

    result = {'deps_found': len(ext_urls), 'deps_downloaded': 0, 'deps_failed': 0, 'rewritten': False}

    if dry_run:
        return result

    # Download each dependency
    from backend.services.fetch.manifest import record_source
    url_to_local = {}
    all_ok = True
    for url in ext_urls:
        local_name = url_to_local_name(url)
        dest = os.path.join(backup_path, local_name)

        # Already localized?
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            url_to_local[url] = local_name
            result['deps_downloaded'] += 1
            # Ensure the manifest still has this dep even if the file was
            # downloaded by a previous run before the manifest existed.
            record_source(backup_path, local_name, url, 'dependency')
            continue

        cached = download_to_cache(url, DEP_CACHE_DIR, url_to_local_name, cache_key)
        if cached:
            shutil.copy2(cached, dest)
            url_to_local[url] = local_name
            result['deps_downloaded'] += 1
            record_source(backup_path, local_name, url, 'dependency')
        else:
            result['deps_failed'] += 1
            all_ok = False

    # Only rewrite HTML if ALL deps were downloaded. Route the final
    # mutation through record_patch so the pristine snapshot + unified
    # diff land in BACKUP_NOTE.md alongside everything else.
    if all_ok and url_to_local:
        from backend.services.fetch.patch_log import record_patch
        with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
            before = f.read()

        after = before
        for url, local_name in url_to_local.items():
            after = after.replace(url, './' + local_name)

        rewrites = '\n'.join(f'- `{url}` → `./{name}`' for url, name in url_to_local.items())
        result['rewritten'] = record_patch(
            backup_path, 'artwork.html', 'localize_deps',
            f'Localized {len(url_to_local)} CDN dependency URL(s) so the '
            f'piece runs without a network connection. Each dep was '
            f'downloaded into this backup folder and the HTML was '
            f'rewritten to reference the local copy.\n\n{rewrites}',
            before, after,
        )

    return result


def localize_dependencies(dry_run=False, limit=None):
    """Download JS/CSS dependencies for HTML backups and rewrite to local paths."""
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    rows = conn.execute("""
        SELECT id, name, backup_path, backup_media_ext, backup_offline_ready
        FROM nfts
        WHERE backup_media_ext = '.html'
        AND backup_path IS NOT NULL AND backup_path != ''
        AND backup_offline_ready = 0
        ORDER BY name
    """).fetchall()

    if limit:
        rows = rows[:int(limit)]

    print(f"Localizing dependencies: {len(rows)} HTML backups to check\n")

    total_self_contained = 0
    total_localized = 0
    total_failed = 0
    total_deps = 0

    for i, row in enumerate(rows):
        backup_path = row['backup_path']
        if not backup_path or not os.path.isdir(backup_path):
            continue

        result = localize_single(backup_path, dry_run=dry_run)
        total_deps += result['deps_found']

        if result['deps_found'] == 0:
            total_self_contained += 1
            if not dry_run:
                conn.execute(
                    "UPDATE nfts SET backup_offline_ready=1, updated_at=? WHERE id=?",
                    (datetime.now(timezone.utc).isoformat(), row['id'])
                )
        elif result['rewritten']:
            total_localized += 1
            if not dry_run:
                conn.execute(
                    "UPDATE nfts SET backup_offline_ready=1, updated_at=? WHERE id=?",
                    (datetime.now(timezone.utc).isoformat(), row['id'])
                )
            print(f"  [{i+1}/{len(rows)}] Localized: {row['name'][:40]} ({result['deps_downloaded']} deps)")
        elif result['deps_failed'] > 0:
            total_failed += 1
            print(f"  [{i+1}/{len(rows)}] FAILED: {row['name'][:40]} ({result['deps_failed']}/{result['deps_found']} deps failed)")
        elif dry_run and result['deps_found'] > 0:
            print(f"  [{i+1}/{len(rows)}] Would localize: {row['name'][:40]} ({result['deps_found']} deps)")

        if (i + 1) % 50 == 0 and not dry_run:
            conn.commit()
            print(f"  Progress: {i+1}/{len(rows)}")

    if not dry_run:
        conn.commit()
    conn.close()

    summary = {
        'checked': len(rows),
        'self_contained': total_self_contained,
        'localized': total_localized,
        'failed': total_failed,
        'total_deps_found': total_deps,
    }
    print(f"\nDone: {summary}")
    return summary
