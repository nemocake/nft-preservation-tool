"""Consolidate all backup sources into a single backups/ directory."""

import json
import os
import shutil
from datetime import datetime, timezone

from backend.config import DOWNLOAD_DIR
from backend.services.backup_download import make_folder_name
from backend.services.database import get_db, log_import


def run():
    """Copy matched Collection folders into backups/ with consistent naming."""
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    # Get all items with backup_path outside our backups/ dir
    rows = conn.execute("""
        SELECT id, name, artist, chain, contract_address, token_id,
               backup_path, backup_source, collection_name,
               metadata_name, metadata_description, metadata_image,
               metadata_animation_url, metadata_external_url, metadata_attributes
        FROM nfts
        WHERE backup_path IS NOT NULL
        AND backup_path <> ''
        AND backup_path NOT LIKE ?
    """, (f'%{os.path.basename(DOWNLOAD_DIR)}%',)).fetchall()

    print(f"Consolidating {len(rows)} folders into {DOWNLOAD_DIR}")
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    copied = 0
    skipped = 0
    failed = 0

    for i, row in enumerate(rows):
        item = dict(row)
        src_path = item['backup_path']
        folder_name = make_folder_name(item)
        dest_path = os.path.join(DOWNLOAD_DIR, folder_name)

        if os.path.exists(dest_path):
            # Check if destination already has artwork
            has_artwork = any(f.startswith('artwork') for f in os.listdir(dest_path))
            if has_artwork:
                # Already consolidated — just update DB path
                conn.execute(
                    "UPDATE nfts SET backup_path=?, updated_at=datetime('now') WHERE id=?",
                    (dest_path, item['id'])
                )
                skipped += 1
                continue

        try:
            if not os.path.isdir(src_path):
                print(f"  [{i+1}/{len(rows)}] Source missing: {item['name']} ({src_path})")
                failed += 1
                continue

            # Copy the entire folder
            if os.path.exists(dest_path):
                # Destination exists but no artwork — copy files into it
                for f in os.listdir(src_path):
                    src_file = os.path.join(src_path, f)
                    dest_file = os.path.join(dest_path, f)
                    if os.path.isfile(src_file) and not os.path.exists(dest_file):
                        shutil.copy2(src_file, dest_file)
            else:
                shutil.copytree(src_path, dest_path)

            # Update DB to point to the new in-project path
            conn.execute(
                "UPDATE nfts SET backup_path=?, updated_at=datetime('now') WHERE id=?",
                (dest_path, item['id'])
            )
            copied += 1
            if (i + 1) % 25 == 0:
                conn.commit()
                print(f"  [{i+1}/{len(rows)}] Copied {copied} so far...")

        except OSError as e:
            failed += 1
            print(f"  [{i+1}/{len(rows)}] Error: {item['name']} - {e}")
            if 'No space left' in str(e):
                print("  FATAL: Disk full, aborting")
                break

    conn.commit()
    print(f"\nCopied: {copied}, Skipped: {skipped}, Failed: {failed}")

    # Now create placeholder folders for HTML-only matches (no actual files)
    html_rows = conn.execute("""
        SELECT id, name, artist, chain, contract_address, token_id,
               collection_name, metadata_name, metadata_description,
               metadata_image, metadata_animation_url, metadata_external_url,
               metadata_attributes, description
        FROM nfts
        WHERE backup_source = 'html_index'
    """).fetchall()

    placeholders = 0
    for row in html_rows:
        item = dict(row)
        folder_name = make_folder_name(item)
        dest_path = os.path.join(DOWNLOAD_DIR, folder_name)

        if os.path.exists(dest_path):
            continue

        os.makedirs(dest_path, exist_ok=True)

        # Build metadata.json from DB fields
        attrs = []
        if item.get('metadata_attributes'):
            try:
                attrs = json.loads(item['metadata_attributes'])
            except (json.JSONDecodeError, TypeError):
                pass

        meta = {
            'name': item.get('metadata_name') or item.get('name') or '',
            'description': item.get('metadata_description') or item.get('description') or '',
            'image': item.get('metadata_image') or '',
            'animation_url': item.get('metadata_animation_url') or '',
            'external_url': item.get('metadata_external_url') or '',
            'created_by': item.get('artist') or '',
            'artist': item.get('artist') or '',
            'collection_name': item.get('collection_name') or '',
            'attributes': attrs,
            '_source': 'nft-metadata-tool-placeholder',
            '_downloaded_at': datetime.now(timezone.utc).isoformat(),
            '_chain': item.get('chain') or '',
            '_contract': item.get('contract_address') or '',
            '_token_id': item.get('token_id') or '',
            '_needs_media': True,
        }

        meta_path = os.path.join(dest_path, 'metadata.json')
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)

        placeholders += 1

    print(f"Created {placeholders} placeholder folders (HTML-only, need media)")

    # Log and close
    log_import(conn, 'consolidate', started, len(rows) + len(html_rows),
               copied, 0, failed, f"skipped:{skipped} placeholders:{placeholders}")
    conn.close()

    return {
        'copied': copied,
        'skipped': skipped,
        'failed': failed,
        'placeholders': placeholders,
    }
