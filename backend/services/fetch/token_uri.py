"""Fetch and save token URI metadata as JSON.

Resolves a token_uri from DB to its full metadata dict (the on-chain source
of truth) across every scheme we encounter in the wild, then saves it as
`token_uri.json` in the backup folder. The resolver is split into a pure
function so both the scan-time `init_backup_folders` path and the
tester-time "Re-fetch" path share identical fetch logic.
"""

import base64
import json
import os
from typing import Optional
from urllib.parse import unquote

from backend.services.database import get_db
from backend.services.fetch.http import fetch
from backend.services.fetch.ipfs import resolve_token_uri_url, try_ipfs_gateways, IPFS_GATEWAYS
from backend.services.fetch.metrics import timed


def resolve_token_uri_to_metadata(token_uri: str, timeout: int = 20) -> Optional[dict]:
    """Resolve any token_uri scheme to its full metadata dict.

    The canonical path for each scheme:
      - tezos-storage://<KT1>/token_metadata/<id> → TzKT big-map, hex-decoded,
        TZIP-21 pointer followed to IPFS (or parsed if inline JSON).
      - data:…;base64,… and data:…,<urlencoded> → decoded inline.
      - ipfs://… → IPFS gateway fallback chain (5 gateways).
      - ar://… → arweave.net gateway.
      - http(s)://… → direct fetch.

    Returns the parsed JSON dict on success, or None if every resolution
    path failed. Caller decides how to handle the None (skeleton fallback,
    error surfacing, retry, etc.) — this function never raises.
    """
    if not token_uri:
        return None

    # tezos-storage:// — TzKT big-map lookup, TZIP-21 chain.
    if token_uri.startswith('tezos-storage://'):
        try:
            from backend.services.tezos import fetch_tezos_storage_metadata
            return fetch_tezos_storage_metadata(token_uri)
        except Exception:
            return None

    # data: URI — inline bytes, base64 or urlencoded.
    if token_uri.startswith('data:'):
        try:
            if ';base64,' in token_uri:
                b64 = token_uri.split(';base64,')[1]
                raw = base64.b64decode(b64)
                return json.loads(raw)
            if ',' in token_uri:
                raw = unquote(token_uri.split(',', 1)[1])
                return json.loads(raw)
        except Exception:
            return None
        return None

    # ipfs:// — content-addressed, gateway fallback chain.
    if token_uri.startswith('ipfs://'):
        cid_path = token_uri[7:]

        def _get(gateway_url, t):
            resp = fetch(gateway_url, timeout=t)
            if resp.status_code == 200:
                return resp.json()
            return None

        try:
            return try_ipfs_gateways(cid_path, _get, timeout=timeout)
        except Exception:
            return None

    # ar:// — Arweave gateway (arweave.net is the canonical public node).
    if token_uri.startswith('ar://'):
        url = 'https://arweave.net/' + token_uri[5:]
        try:
            resp = fetch(url, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            return None
        return None

    # http(s):// — centralized, but still what the contract says to use.
    if token_uri.startswith('http://') or token_uri.startswith('https://'):
        try:
            resp = fetch(token_uri, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            return None
        return None

    return None


@timed('token_uri.fetch')
def fetch_and_save_token_uri(item_id=None, row=None, backup_path=None, on_progress=None):
    """Fetch the on-chain metadata and save as token_uri.json.

    Thin wrapper over `resolve_token_uri_to_metadata`. Called standalone
    with item_id (Backup Tester Re-fetch button) or with a prebuilt row +
    backup_path (download-backups pipeline). Returns a result dict the
    caller can surface in the UI.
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

    # Describe the fetch path for the UI log.
    scheme = (
        'tezos-storage'
        if token_uri.startswith('tezos-storage://')
        else token_uri.split('://', 1)[0] if '://' in token_uri
        else token_uri.split(':', 1)[0] if ':' in token_uri
        else 'unknown'
    )
    log(f"Resolving {scheme} token URI...")

    metadata = resolve_token_uri_to_metadata(token_uri)
    if metadata is None:
        log(f"Failed to resolve token URI ({scheme})")
        return {'ok': False, 'error': 'Resolution failed'}

    dest = os.path.join(backup_path, 'token_uri.json')
    with open(dest, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)
    log(f"Saved token_uri.json ({os.path.getsize(dest)} bytes, on-chain via {scheme})")

    # Manifest: record where token_uri.json came from. For tezos-storage
    # URIs the source_cid was resolved through TzKT's big-map — we don't
    # know the final content CID without re-hashing, so we leave
    # source_cid as the token URI itself (pinnable=False). For direct
    # ipfs:// token URIs, record_source mines the CID from the URL.
    try:
        from backend.services.fetch.manifest import record_source
        record_source(backup_path, 'token_uri.json', token_uri, 'metadata')
    except Exception:
        pass

    if conn:
        conn.close()

    return {
        'ok': True,
        'actions': [f'Saved token_uri.json ({scheme})'],
        'metadata': metadata,
    }
