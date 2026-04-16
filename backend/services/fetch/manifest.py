"""Re-pin manifest for backup folders.

`record_source` is the hook every download call site wires into after it
writes a file into a backup folder. It upserts an entry in
`<backup>/ipfs_manifest.json` so collectors can later verify that their
local copy still matches the on-chain content by running:

    ipfs add --only-hash --cid-version=0 <pristine_path>

and comparing the output against `source_cid`.

Scope note — this manifest gives you FILE-level CID verification. Some
pieces are deployed to IPFS as a folder of files rather than a single
file; reproducing the folder's top-level CID exactly would require
keeping every filename and structural detail identical to the source
directory (no helper files, no renames, pristine-only content). The
manifest records each file's individual CID, but reproducing the
wrapper folder CID is out of scope for this version. See MANIFEST_NOTE
below — we surface the same explanation in the UI and README.
"""

import json
import os
import re
from datetime import datetime, timezone

MANIFEST_FILENAME = "ipfs_manifest.json"

MANIFEST_NOTE = (
    "This manifest records the source URL and on-chain CID of each file "
    "the preservation tool saved into this backup folder. Files that came "
    "from IPFS can be re-pinned locally and their resulting CID will match "
    "`source_cid` exactly — use `ipfs add --only-hash --cid-version=0` "
    "against `pristine_path` (which is the .bak snapshot for any file we "
    "patched, otherwise the file itself).\n"
    "\n"
    "Limitation: some NFTs are deployed as a FOLDER on IPFS (common for "
    "HTML art with separate JS/CSS/fonts). Each individual file inside "
    "still reproduces its own CID, but reproducing the wrapper folder's "
    "CID would require keeping the exact same filenames, structure, and "
    "no extra helper files — and this tool adds a few (token_uri.json, "
    "BACKUP_NOTE.md, ipfs_manifest.json) plus may rename the main "
    "artwork. A future release may add an optional pristine-folder mirror "
    "to make folder-level re-pinning a one-step operation."
)


_IPFS_CID_RE = re.compile(r'(Qm[A-HJ-NP-Za-km-z1-9]{44}|bafy[a-z2-7]{55,})')


def _extract_cid_from_url(url: str) -> tuple:
    """Pull the CID out of any IPFS-flavored URL.

    Handles:
      - ipfs://CID/path
      - https://<any-gateway>/ipfs/CID/path
      - tezos-storage://KT1.../token_metadata/<id>  → no CID (TZIP-21 pointer
        resolves through TzKT and returns the CID indirectly; we record the
        token_uri.json's actual IPFS CID via a separate record_source call)

    Returns (source_cid_or_None, original_name_or_None) — original_name is
    the trailing path segment if any, useful later for directory-CID work.
    """
    if not isinstance(url, str) or not url:
        return None, None
    m = _IPFS_CID_RE.search(url)
    cid = m.group(1) if m else None
    original_name = None
    if cid:
        tail = url.split(cid, 1)[1]
        tail = tail.split('?', 1)[0].split('#', 1)[0].strip('/')
        if tail:
            original_name = tail.split('/')[-1] or None
    return cid, original_name


def _load_manifest(backup_path: str) -> dict:
    path = os.path.join(backup_path, MANIFEST_FILENAME)
    if not os.path.isfile(path):
        return {
            'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'note': MANIFEST_NOTE,
            'files': [],
        }
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("bad shape")
        data.setdefault('files', [])
        data.setdefault('note', MANIFEST_NOTE)
        return data
    except (OSError, ValueError, json.JSONDecodeError):
        return {
            'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'note': MANIFEST_NOTE,
            'files': [],
        }


def _save_manifest(backup_path: str, manifest: dict) -> None:
    path = os.path.join(backup_path, MANIFEST_FILENAME)
    manifest['generated_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    manifest['note'] = MANIFEST_NOTE
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
    except OSError:
        pass  # non-fatal — manifest is an audit nicety, not a blocker


def record_source(backup_path: str, file_rel: str, source_url: str,
                  role: str, size_bytes: int = None,
                  original_name: str = None, source_cid: str = None) -> None:
    """Upsert an entry in <backup_path>/ipfs_manifest.json for a file we
    just saved into the backup folder.

    Args:
        backup_path:  absolute backup folder path
        file_rel:     the file's path relative to backup_path (forward-slash
                      form OK on all OSes)
        source_url:   where the bytes came from (ipfs://, https://, data:,
                      tezos-storage://). Used as-is for human context and
                      mined for a CID.
        role:         one of 'artwork', 'metadata', 'thumbnail', 'dependency',
                      'patch_fetch_asset'. Free-form; the UI just echoes it.
        size_bytes:   file size on disk. Recomputed from the file if None.
        original_name: filename in the source URL's path, if any — retained
                      so a later pristine-folder pass knows how to rename back.
        source_cid:   explicit override. Callers that already know the CID
                      (e.g. resolved it through a TzKT pointer) can pass it
                      directly. Otherwise extracted from source_url.
    """
    if not backup_path or not file_rel:
        return

    os_rel = file_rel.replace('/', os.sep).replace('\\', os.sep)
    local_path = os.path.join(backup_path, os_rel)
    if size_bytes is None:
        try:
            size_bytes = os.path.getsize(local_path)
        except OSError:
            size_bytes = 0

    # Prefer the caller's cid + name; fall back to mining the URL.
    mined_cid, mined_name = _extract_cid_from_url(source_url or '')
    if not source_cid:
        source_cid = mined_cid
    if not original_name:
        original_name = mined_name

    # Pristine path — if we later patched this file, record_patch created
    # a .bak snapshot. Collectors should re-pin that for CID verification.
    bak_rel = file_rel + '.bak'
    has_bak = os.path.isfile(os.path.join(backup_path, bak_rel.replace('/', os.sep)))
    pristine_path = bak_rel if has_bak else file_rel
    pristine_pinnable = bool(source_cid)

    entry = {
        'path': file_rel,
        'role': role,
        'source_url': source_url or '',
        'source_cid': source_cid,
        'original_name': original_name,
        'size_bytes': size_bytes,
        'pristine_path': pristine_path,
        'pristine_pinnable': pristine_pinnable,
    }

    manifest = _load_manifest(backup_path)
    # Upsert by path — a second record_source on the same file replaces
    # the prior entry (useful when a file is re-downloaded via Re-fetch).
    files = [f for f in manifest['files'] if f.get('path') != file_rel]
    files.append(entry)
    files.sort(key=lambda f: (f.get('role', 'zzz'), f.get('path', '')))
    manifest['files'] = files
    _save_manifest(backup_path, manifest)


def refresh_pristine_paths(backup_path: str) -> None:
    """Walk existing manifest entries and refresh pristine_path based on
    current disk state. Called by record_patch when it creates a new .bak,
    so manifest entries point at the .bak automatically after a patch."""
    manifest_path = os.path.join(backup_path, MANIFEST_FILENAME)
    if not os.path.isfile(manifest_path):
        return
    manifest = _load_manifest(backup_path)
    changed = False
    for entry in manifest.get('files', []):
        file_rel = entry.get('path')
        if not file_rel:
            continue
        bak_rel = file_rel + '.bak'
        has_bak = os.path.isfile(os.path.join(backup_path, bak_rel.replace('/', os.sep)))
        want = bak_rel if has_bak else file_rel
        if entry.get('pristine_path') != want:
            entry['pristine_path'] = want
            changed = True
    if changed:
        _save_manifest(backup_path, manifest)
