"""Fetch and save token URI metadata as JSON.

Resolves token_uri from DB, fetches the JSON (handling data: URIs, IPFS,
and Arweave), and saves as token_uri.json in the backup folder.
"""

import base64
import json
import os
from urllib.parse import unquote

from backend.services.database import get_db
from backend.services.fetch.http import fetch
from backend.services.fetch.ipfs import resolve_token_uri_url, try_ipfs_gateways, IPFS_GATEWAYS
from backend.services.fetch.metrics import timed


@timed('token_uri.fetch')
def fetch_and_save_token_uri(item_id=None, row=None, backup_path=None, on_progress=None):
    """Fetch raw token URI JSON and save as token_uri.json in the backup folder.

    Can be called standalone with item_id, or as part of refetch with row+backup_path.
    Returns dict with ok, actions, and the parsed JSON (if successful).
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    conn = None
    if row is None:
        conn = get_db()
        row = conn.execute(
            "SELECT id, token_uri, backup_path FROM nfts WHERE id = ?",
            (item_id,)
        ).fetchone()
        if not row:
            if conn:
                conn.close()
            return {'ok': False, 'error': 'Item not found'}
        row = dict(row)

    token_uri = row.get('token_uri') or ''
    if not backup_path:
        backup_path = row.get('backup_path') or ''

    if not token_uri:
        log("No token_uri in DB")
        return {'ok': False, 'error': 'No token_uri'}

    if not backup_path or not os.path.isdir(backup_path):
        log("No backup folder")
        return {'ok': False, 'error': 'No backup folder'}

    # Handle data: URIs (base64 encoded JSON)
    if token_uri.startswith('data:'):
        log("Decoding data: URI token metadata...")
        try:
            if ';base64,' in token_uri:
                b64 = token_uri.split(';base64,')[1]
                raw = base64.b64decode(b64)
                metadata = json.loads(raw)
            elif ',' in token_uri:
                raw = unquote(token_uri.split(',', 1)[1])
                metadata = json.loads(raw)
            else:
                return {'ok': False, 'error': 'Cannot parse data: URI'}

            dest = os.path.join(backup_path, 'token_uri.json')
            with open(dest, 'w', encoding='utf-8') as f:
                json.dump(metadata, f, indent=2, ensure_ascii=False)
            log(f"Saved token_uri.json (data: URI, {len(raw)} bytes)")
            return {'ok': True, 'actions': ['Decoded data: URI'], 'metadata': metadata}
        except Exception as e:
            log(f"Failed to decode data: URI: {e}")
            return {'ok': False, 'error': str(e)}

    # Resolve to HTTP URL
    url, is_data = resolve_token_uri_url(token_uri)
    if not url:
        log(f"Cannot resolve token_uri: {token_uri[:60]}")
        return {'ok': False, 'error': 'Unresolvable URI format'}

    log("Fetching token URI...")

    # Try fetching (with IPFS gateway fallback)
    metadata = None
    is_ipfs = token_uri.startswith('ipfs://')

    if is_ipfs:
        cid_path = token_uri[7:]

        def _fetch_json(gateway_url, timeout):
            resp = fetch(gateway_url, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
            return None

        metadata = try_ipfs_gateways(cid_path, _fetch_json, timeout=20)
    else:
        try:
            resp = fetch(url, timeout=20)
            if resp.status_code == 200:
                metadata = resp.json()
        except Exception:
            pass

    if metadata is None:
        log("Failed to fetch token URI from all sources")
        return {'ok': False, 'error': 'All fetch attempts failed'}

    # Save as token_uri.json
    dest = os.path.join(backup_path, 'token_uri.json')
    with open(dest, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)
    log(f"Saved token_uri.json ({os.path.getsize(dest)} bytes)")

    if conn:
        conn.close()

    return {'ok': True, 'actions': ['Saved token_uri.json'], 'metadata': metadata}
