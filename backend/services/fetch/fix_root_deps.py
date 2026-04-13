"""Batch fix root-relative and unlocalized dependencies.

Scans needs_review and offline_ready=0 HTML backups for:
1. Root-relative paths (/static/file.js) — downloads from source origin
2. Unlocalized CDN scripts (https://cdn...) — re-runs localization
"""

import os
import re
from datetime import datetime, timezone

from backend.services.database import get_db
from backend.services.fetch.assets import download_root_relative_assets
from backend.services.fetch.localize import localize_single, SCRIPT_SRC_RE


def fix_root_deps(dry_run=False, limit=None):
    """Fix root-relative and unlocalized dependencies in HTML backups."""
    conn = get_db()

    # Phase 1: needs_review + offline_ready=0 HTML backups
    rows = conn.execute("""
        SELECT id, name, artist, platform, backup_path, backup_media_ext,
               backup_offline_ready, metadata_animation_url
        FROM nfts
        WHERE backup_media_ext = '.html'
        AND backup_path IS NOT NULL AND backup_path != ''
        AND (backup_review_status = 'needs_review' OR backup_offline_ready = 0)
        ORDER BY platform, name
    """).fetchall()

    # Phase 2: offline_ready=1 but still has CDN refs in HTML
    ready_rows = conn.execute("""
        SELECT id, name, artist, platform, backup_path, backup_media_ext,
               backup_offline_ready, metadata_animation_url
        FROM nfts
        WHERE backup_media_ext = '.html'
        AND backup_path IS NOT NULL AND backup_path != ''
        AND backup_offline_ready = 1
        ORDER BY platform, name
    """).fetchall()

    all_rows = list(rows)

    # Check ready_rows for lingering CDN refs
    cdn_reloc = []
    for row in ready_rows:
        html_path = os.path.join(row['backup_path'], 'artwork.html')
        if not os.path.isfile(html_path):
            continue
        try:
            with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
        except Exception:
            continue
        if SCRIPT_SRC_RE.search(content):
            cdn_reloc.append(row)

    if limit:
        all_rows = all_rows[:int(limit)]

    total = len(all_rows) + len(cdn_reloc)
    print(f"Fix root deps: {len(all_rows)} needs_review/offline=0, {len(cdn_reloc)} with lingering CDN refs")
    print(f"Total to process: {total}\n")

    if dry_run:
        _dry_run_report(all_rows, cdn_reloc)
        conn.close()
        return

    root_fixed = 0
    relocalized = 0
    failed = 0

    # Process needs_review / offline=0 pieces
    for i, row in enumerate(all_rows):
        bp = row['backup_path']
        html_path = os.path.join(bp, 'artwork.html')
        if not os.path.isfile(html_path):
            continue

        try:
            with open(html_path, 'rb') as f:
                html_bytes = f.read()
        except Exception:
            failed += 1
            continue

        source_url = row['metadata_animation_url'] or ''
        name = row['name'] or '?'

        # Try root-relative download
        if source_url.startswith('http'):
            count = download_root_relative_assets(html_bytes, source_url, bp)
            if count:
                root_fixed += 1
                print(f"  [{i+1}/{len(all_rows)}] Root-rel: {name[:40]} ({count} assets)")

        # Re-run localization
        loc = localize_single(bp)
        if loc.get('rewritten'):
            relocalized += 1
            print(f"  [{i+1}/{len(all_rows)}] Localized: {name[:40]} ({loc['deps_downloaded']} deps)")
        elif loc['deps_found'] == 0 and not loc['deps_failed']:
            # Self-contained or already fully localized
            pass

        # Update offline_ready if no deps or all localized
        if loc['deps_found'] == 0 or loc['rewritten']:
            conn.execute(
                "UPDATE nfts SET backup_offline_ready=1, updated_at=? WHERE id=?",
                (datetime.now(timezone.utc).isoformat(), row['id'])
            )

        if (i + 1) % 25 == 0:
            conn.commit()

    # Process lingering CDN refs
    for i, row in enumerate(cdn_reloc):
        bp = row['backup_path']
        name = row['name'] or '?'
        loc = localize_single(bp)
        if loc.get('rewritten'):
            relocalized += 1
            print(f"  [CDN {i+1}/{len(cdn_reloc)}] Re-localized: {name[:40]} ({loc['deps_downloaded']} deps)")
        elif loc['deps_failed'] > 0:
            conn.execute(
                "UPDATE nfts SET backup_offline_ready=0, updated_at=? WHERE id=?",
                (datetime.now(timezone.utc).isoformat(), row['id'])
            )
            failed += 1
            print(f"  [CDN {i+1}/{len(cdn_reloc)}] FAILED: {name[:40]} ({loc['deps_failed']} deps failed)")

        if (i + 1) % 25 == 0:
            conn.commit()

    conn.commit()
    conn.close()

    print(f"\nDone:")
    print(f"  Root-relative fixed: {root_fixed}")
    print(f"  Re-localized: {relocalized}")
    print(f"  Failed: {failed}")


def _dry_run_report(all_rows, cdn_reloc):
    """Print what would be processed without making changes."""
    from backend.services.fetch.assets import _ROOT_RELATIVE_RE

    print("=== NEEDS REVIEW / OFFLINE=0 ===")
    for row in all_rows[:30]:
        html_path = os.path.join(row['backup_path'], 'artwork.html')
        if not os.path.isfile(html_path):
            continue
        try:
            with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
        except Exception:
            continue

        root_paths = _ROOT_RELATIVE_RE.findall(content)
        cdn_urls = SCRIPT_SRC_RE.findall(content)

        issues = []
        if root_paths:
            issues.append(f"{len(root_paths)} root-rel")
        if cdn_urls:
            issues.append(f"{len(cdn_urls)} CDN")

        if issues:
            print(f"  [{row['id']}] {row['name'][:35]} ({row['platform']}) — {', '.join(issues)}")
            if root_paths:
                for p in root_paths[:3]:
                    print(f"      /{p.lstrip('/')}")
            if cdn_urls:
                for u in cdn_urls[:2]:
                    print(f"      {u[:70]}")

    if cdn_reloc:
        print(f"\n=== LINGERING CDN REFS (offline_ready=1) === ({len(cdn_reloc)})")
        for row in cdn_reloc[:15]:
            print(f"  [{row['id']}] {row['name'][:35]} ({row['platform']})")
