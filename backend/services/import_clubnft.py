"""Scan ClubNFT backup folders and match to DB records."""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from backend.config import COLLECTION_DIR, BACKUP_DIRS
from backend.services.database import get_db, normalize_name, log_import


def parse_nft_html(path):
    """Parse ClubNFT _Your_NFTs.html to extract NFT names."""
    if not os.path.exists(path):
        return set()
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        html = f.read()
    names = re.findall(r'<td class="name"[^>]*>(.*?)</td>', html, re.DOTALL)
    return {n.strip() for n in names if n.strip()}


def _has_backup_marker(folder_path):
    """A folder counts as a backup if it has metadata.json OR token_uri.json
    (the tool-owned format produced by init-backups)."""
    return (
        os.path.exists(os.path.join(folder_path, 'metadata.json'))
        or os.path.exists(os.path.join(folder_path, 'token_uri.json'))
    )


def _load_folder_meta(folder_path):
    """Merge metadata from metadata.json (ClubNFT format) and token_uri.json
    (tool-owned format). metadata.json wins when both exist."""
    meta = {}
    uri_path = os.path.join(folder_path, 'token_uri.json')
    if os.path.exists(uri_path):
        try:
            with open(uri_path, 'r', encoding='utf-8', errors='replace') as f:
                uri_data = json.load(f)
            meta.update({
                'name': uri_data.get('name', ''),
                'description': uri_data.get('description', ''),
                'image': uri_data.get('image', ''),
                '_contract': uri_data.get('contract_address', ''),
                '_token_id': uri_data.get('token_id', ''),
                '_chain': uri_data.get('chain', ''),
            })
        except (json.JSONDecodeError, OSError):
            pass

    metadata_path = os.path.join(folder_path, 'metadata.json')
    if os.path.exists(metadata_path):
        try:
            with open(metadata_path, 'r', encoding='utf-8', errors='replace') as f:
                meta.update({k: v for k, v in json.load(f).items() if v not in (None, '')})
        except (json.JSONDecodeError, OSError):
            pass

    return meta


def read_folder(folder_name, folder_path):
    """Parse a single artwork folder from the organized Collection."""
    meta = _load_folder_meta(folder_path)

    name = meta.get('name') or folder_name
    artist = meta.get('created_by') or meta.get('artist') or ''
    collection = meta.get('collection_name', '')
    image_ref = meta.get('image') or meta.get('image_url') or ''
    description = str(meta.get('description', ''))[:300]

    has_media = False
    media_ext = ''
    for f in os.listdir(folder_path):
        if f.startswith('artwork'):
            has_media = True
            media_ext = Path(f).suffix
            break
        if f.startswith('animation') and not has_media:
            has_media = True
            media_ext = Path(f).suffix

    return {
        'folder': folder_name,
        'folder_path': folder_path,
        'name': name,
        'artist': artist,
        'collection_name': collection,
        'has_media': has_media,
        'media_ext': media_ext,
        'image_ref': image_ref,
        'description': description,
        'norm': normalize_name(name),
        '_contract': meta.get('_contract', ''),
        '_token_id': meta.get('_token_id', ''),
    }


def scan_collection_dir():
    """Scan the organized Collection directory."""
    items = []
    spam_items = []

    if not os.path.exists(COLLECTION_DIR):
        return items, spam_items

    for entry in os.scandir(COLLECTION_DIR):
        if not entry.is_dir():
            continue
        if entry.name.startswith('_'):
            if entry.name == '_Spam':
                for sub in os.scandir(entry.path):
                    if sub.is_dir():
                        item = read_folder(sub.name, sub.path)
                        item['is_spam'] = True
                        spam_items.append(item)
            continue

        if _has_backup_marker(entry.path):
            item = read_folder(entry.name, entry.path)
            item['collection_group'] = ''
            items.append(item)
        else:
            for sub in os.scandir(entry.path):
                if sub.is_dir() and _has_backup_marker(sub.path):
                    item = read_folder(sub.name, sub.path)
                    item['collection_group'] = entry.name
                    items.append(item)

    # Also scan BACKUP_DIRS (flat structure — each subfolder has a backup marker)
    for backup_dir in BACKUP_DIRS:
        if not os.path.exists(backup_dir) or backup_dir == COLLECTION_DIR:
            continue
        for entry in os.scandir(backup_dir):
            if not entry.is_dir():
                continue
            if _has_backup_marker(entry.path):
                item = read_folder(entry.name, entry.path)
                item['collection_group'] = ''
                items.append(item)

    return items, spam_items


def run():
    """Scan ClubNFT backups and match against DB records."""
    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    try:
        return _run_inner(conn, started)
    except Exception:
        conn.rollback()
        conn.close()
        raise


def _run_inner(conn, started):
    """Inner run with transaction safety."""
    # Clear previous backup data
    conn.execute("UPDATE nfts SET backup_folder=NULL, backup_path=NULL, backup_has_media=0, backup_media_ext=NULL, backup_image_ref=NULL, backup_collection_group=NULL, backup_match_score=0, backup_source=NULL")
    conn.execute("DELETE FROM unmatched_backups")

    # Load all DB records for matching
    db_rows = conn.execute("SELECT id, name_normalized, artist, contract_address, token_id FROM nfts").fetchall()
    db_lookup = {}
    db_contract_lookup = {}
    for row in db_rows:
        norm = row['name_normalized']
        if norm and len(norm) >= 2:
            if norm not in db_lookup:
                db_lookup[norm] = []
            db_lookup[norm].append(row)
        # Build contract+token_id lookup for exact matching
        contract = row['contract_address']
        token = row['token_id']
        if contract and token:
            db_contract_lookup[(contract.lower(), str(token))] = row['id']

    # Scan organized Collection
    print("Scanning organized Collection...")
    collection_items, spam_items = scan_collection_dir()
    print(f"  {len(collection_items)} items, {len(spam_items)} spam")

    matched = 0
    contract_matched = 0
    unmatched = 0
    matched_ids = set()

    # Filter junk entries (but keep items that have contract info even if name is short)
    valid_items = [ci for ci in collection_items
                   if (len(ci['name'].strip()) > 1 and ci['name'].strip() not in ('*', '-', '.'))
                   or (ci.get('_contract') and ci.get('_token_id'))]

    for ci in valid_items:
        # First try: contract+token_id exact match (highest priority)
        c_contract = (ci.get('_contract') or '').lower()
        c_token = ci.get('_token_id') or ''
        if c_contract and c_token:
            key = (c_contract, str(c_token))
            if key in db_contract_lookup:
                db_id = db_contract_lookup[key]
                if db_id not in matched_ids:
                    conn.execute(
                        """UPDATE nfts SET
                            backup_folder=?, backup_path=?, backup_has_media=?,
                            backup_media_ext=?, backup_image_ref=?,
                            backup_collection_group=?, backup_match_score=?,
                            backup_source='contract',                             updated_at=?
                           WHERE id=?""",
                        (ci['folder'], ci['folder_path'], 1 if ci['has_media'] else 0,
                         ci['media_ext'], ci.get('image_ref', ''),
                         ci.get('collection_group', ''), 100,
                         datetime.now(timezone.utc).isoformat(), db_id)
                    )
                    matched += 1
                    contract_matched += 1
                    matched_ids.add(db_id)
                    continue

        # Second try: name-based matching
        c_norm = ci['norm']
        if not c_norm or len(c_norm) < 2:
            unmatched += 1
            _insert_unmatched(conn, ci)
            continue

        best_id = None
        best_score = 0

        if c_norm in db_lookup:
            # Pick first unmatched entry with this name
            for candidate in db_lookup[c_norm]:
                if candidate['id'] not in matched_ids:
                    best_id = candidate['id']
                    best_score = 100
                    break

        if not best_id:
            # Substring matching
            for norm_key, rows in db_lookup.items():
                if len(norm_key) < 5 or len(c_norm) < 5:
                    continue
                if c_norm in norm_key or norm_key in c_norm:
                    ratio = min(len(c_norm), len(norm_key)) / max(len(c_norm), len(norm_key))
                    if ratio > 0.5:
                        for candidate in rows:
                            if candidate['id'] not in matched_ids:
                                if 80 > best_score:
                                    best_score = 80
                                    best_id = candidate['id']
                                break

        if best_id and best_score >= 80:
            conn.execute(
                """UPDATE nfts SET
                    backup_folder=?, backup_path=?, backup_has_media=?,
                    backup_media_ext=?, backup_image_ref=?,
                    backup_collection_group=?, backup_match_score=?,
                    backup_source='folder',                     updated_at=?
                   WHERE id=?""",
                (ci['folder'], ci['folder_path'], 1 if ci['has_media'] else 0,
                 ci['media_ext'], ci.get('image_ref', ''),
                 ci.get('collection_group', ''), best_score,
                 datetime.now(timezone.utc).isoformat(), best_id)
            )
            matched += 1
            matched_ids.add(best_id)
        else:
            unmatched += 1
            _insert_unmatched(conn, ci)

    # Parse HTML indexes for secondary matching
    print("Parsing HTML indexes...")
    html_names = set()
    for backup_dir in BACKUP_DIRS:
        html_path = os.path.join(backup_dir, '_Your_NFTs.html')
        html_names |= parse_nft_html(html_path)
    print(f"  {len(html_names)} unique names from HTML indexes")

    html_norm = {}
    for name in html_names:
        html_norm[normalize_name(name)] = name

    # Match HTML names to unmatched DB rows
    html_matched = 0
    unmatched_db = conn.execute(
        "SELECT id, name_normalized FROM nfts WHERE backup_source IS NULL"
    ).fetchall()

    for row in unmatched_db:
        n = row['name_normalized']
        if not n or len(n) < 2:
            continue

        html_match = None
        if n in html_norm:
            html_match = html_norm[n]
        else:
            for hn, orig in html_norm.items():
                if not hn or len(hn) < 4:
                    continue
                if len(n) >= 4 and (n in hn or hn in n):
                    ratio = min(len(n), len(hn)) / max(len(n), len(hn))
                    if ratio > 0.4:
                        html_match = orig
                        break

        if html_match:
            conn.execute(
                """UPDATE nfts SET
                    backup_source='html_index', backup_match_score=60,
                    updated_at=?
                   WHERE id=?""",
                (datetime.now(timezone.utc).isoformat(), row['id'])
            )
            html_matched += 1

    # Insert spam
    for si in spam_items:
        _insert_unmatched(conn, si, is_spam=True)

    conn.commit()
    total_matched = matched + html_matched
    notes = f"contract:{contract_matched} folder:{matched - contract_matched} html:{html_matched} unmatched:{unmatched} spam:{len(spam_items)}"
    log_import(conn, 'clubnft', started, len(valid_items) + len(html_names),
               0, total_matched, unmatched, notes)
    conn.close()

    return {
        'folder_matched': matched,
        'contract_matched': contract_matched,
        'html_matched': html_matched,
        'total_matched': total_matched,
        'unmatched': unmatched,
        'spam': len(spam_items),
    }


def _insert_unmatched(conn, ci, is_spam=False):
    """Insert an unmatched backup item."""
    conn.execute(
        """INSERT INTO unmatched_backups
           (folder_name, folder_path, name, artist, collection_name,
            has_media, media_ext, collection_group, is_spam, name_normalized)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (ci['folder'], ci.get('folder_path', ''), ci['name'], ci.get('artist', ''),
         ci.get('collection_name', ''), 1 if ci.get('has_media') else 0,
         ci.get('media_ext', ''), ci.get('collection_group', ''),
         1 if is_spam else 0, ci.get('norm', ''))
    )
