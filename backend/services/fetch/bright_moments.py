"""Fix Bright Moments needs_review entries for offline playback.

Handles two categories:
  A) Fisher-Yates image selection pieces (10 pieces) — downloads the
     deterministically selected image and rewrites loadImage() to local path.
  B) INFINITE by Ivona Tau (1 piece) — downloads ONNX Runtime, p5.js, WASM
     binaries, and model files, then rewrites all import/wasmPaths URLs.
"""

import os
import re
import shutil
from datetime import datetime, timezone

from backend.config import IPFS_GATEWAYS
from backend.services.database import get_db
from backend.services.fetch.http import fetch, stream_download, format_size


# ---------------------------------------------------------------------------
# Fisher-Yates (matches the JS implementation exactly)
# ---------------------------------------------------------------------------

def fisher_yates_shuffle(seed, array):
    """Deterministic Fisher-Yates shuffle matching the Bright Moments JS."""
    arr = list(array)
    current = len(arr)
    while current != 0:
        rand_idx = (seed + current) % current
        current -= 1
        arr[current], arr[rand_idx] = arr[rand_idx], arr[current]
    return arr


def select_image(token_id, seed, total_images=100, zero_indexed=False):
    """Compute which image a given token selects."""
    if zero_indexed:
        indices = list(range(total_images))  # [0, 1, ..., 99]
    else:
        indices = list(range(1, total_images + 1))  # [1, 2, ..., 100]
    shuffled = fisher_yates_shuffle(seed, indices)
    return shuffled[token_id % total_images]


# ---------------------------------------------------------------------------
# HTML parsing helpers
# ---------------------------------------------------------------------------

_SEED_RE = re.compile(r'const\s+seed\s*=\s*(\d+)')
_TOKEN_ID_RE = re.compile(r'"tokenId"\s*:\s*"(\d+)"')
_INLINE_CID_RE = re.compile(
    r'loadImage\s*\(\s*`https://pinata\.brightmoments\.io/ipfs/(Qm[A-Za-z0-9]+)/'
)
_VAR_CID_RE = re.compile(r'let\s+CID\s*=\s*"(Qm[A-Za-z0-9]+)"')
_EXT_RE = re.compile(r'\$\{selectedImage\}\.(png|jpg|jpeg)')
_ZERO_INDEXED_RE = re.compile(r'Array\.from\(\s*\{[^}]*\}\s*,\s*\(\s*_\s*,\s*i\s*\)\s*=>\s*i\s*\)')


def parse_category_a(html):
    """Extract Fisher-Yates parameters from a Category A artwork.html.

    Returns dict with: seed, token_id, cid, ext, zero_indexed, has_var_cid
    """
    seed_m = _SEED_RE.search(html)
    tid_m = _TOKEN_ID_RE.search(html)
    ext_m = _EXT_RE.search(html)

    if not seed_m or not tid_m or not ext_m:
        return None

    # CID: inline in loadImage URL, or stored in a variable
    cid_m = _INLINE_CID_RE.search(html)
    has_var_cid = False
    if not cid_m:
        cid_m = _VAR_CID_RE.search(html)
        has_var_cid = True
    if not cid_m:
        return None

    zero_indexed = bool(_ZERO_INDEXED_RE.search(html))

    return {
        'seed': int(seed_m.group(1)),
        'token_id': int(tid_m.group(1)),
        'cid': cid_m.group(1),
        'ext': ext_m.group(1),
        'zero_indexed': zero_indexed,
        'has_var_cid': has_var_cid,
    }


# ---------------------------------------------------------------------------
# IPFS download with gateway fallback
# ---------------------------------------------------------------------------

def download_ipfs_file(cid, filename, dest_path, label='', backup_path=None, file_rel=None, role='dependency'):
    """Download a file from IPFS with gateway fallback. Returns bytes written or 0.

    If `backup_path` + `file_rel` are provided, a manifest entry is recorded
    on successful download so collectors can later verify the file's CID.
    `role` defaults to 'dependency' which is right for p5/ort/wasm/model
    downloads; the Fisher-Yates image caller overrides it to 'artwork_asset'.
    """
    source_url = f"ipfs://{cid}/{filename}" if filename else f"ipfs://{cid}"
    for gw in IPFS_GATEWAYS:
        url = f"{gw}{cid}/{filename}" if filename else f"{gw}{cid}"
        written = stream_download(url, dest_path, timeout=60,
                                  on_progress=lambda msg: print(f"  {label}{msg}"))
        if written > 0:
            print(f"  {label}Downloaded {filename or cid}: {format_size(written)} via {gw.split('/')[2]}")
            if backup_path and file_rel:
                try:
                    from backend.services.fetch.manifest import record_source
                    record_source(backup_path, file_rel, source_url, role,
                                  source_cid=cid, original_name=filename or None)
                except Exception:
                    pass  # manifest is a nicety, don't fail the download
            return written
        if written == -1:
            continue  # 404, try next gateway
    print(f"  {label}FAILED to download {cid}/{filename} from all gateways")
    return 0


# ---------------------------------------------------------------------------
# Detect whether an HTML file is a Bright Moments inline-IPFS piece
# ---------------------------------------------------------------------------

_PINATA_BM_RE = re.compile(r'pinata\.brightmoments\.io/ipfs/')


def is_bright_moments_inline(html):
    """Return True if the HTML has Bright Moments IPFS URLs in inline JS.

    These are invisible to the standard localize.py scanner because they
    live inside template literals / dynamic import() calls, not <script src>.
    """
    return bool(_PINATA_BM_RE.search(html))


# ---------------------------------------------------------------------------
# Single-item fix (called from pipeline for any Bright Moments piece)
# ---------------------------------------------------------------------------

def fix_single(backup_path, on_progress=None):
    """Fix a single Bright Moments backup for offline playback.

    Detects whether it's a Category A (Fisher-Yates image) or Category B
    (ONNX/ML) piece and applies the appropriate fix. No DB access — the
    caller is responsible for updating review status.

    Returns dict: {fixed: bool, actions: list[str]}
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    html_path = os.path.join(backup_path, 'artwork.html')
    if not os.path.isfile(html_path):
        return {'fixed': False, 'actions': []}

    with open(html_path, 'r', encoding='utf-8') as f:
        html = f.read()

    if not is_bright_moments_inline(html):
        return {'fixed': False, 'actions': []}

    actions = []

    # --- Category B: ONNX/ML piece (dynamic import + wasmPaths) ---
    if 'ort.InferenceSession' in html or 'ort.env.wasm' in html:
        log("Bright Moments ML piece detected — downloading ONNX deps")
        return _fix_single_infinite(backup_path, html, html_path, log)

    # --- Category A: Fisher-Yates image selection ---
    params = parse_category_a(html)
    if not params:
        log("Bright Moments IPFS detected but could not parse parameters")
        return {'fixed': False, 'actions': []}

    selected = select_image(params['token_id'], params['seed'],
                            zero_indexed=params['zero_indexed'])
    filename = f"{selected}.{params['ext']}"

    log(f"Bright Moments Fisher-Yates: image {filename} (seed={params['seed']})")
    actions.append(f"Computed Fisher-Yates selection: {filename}")

    # Download the image
    dest = os.path.join(backup_path, filename)
    if os.path.isfile(dest) and os.path.getsize(dest) > 0:
        log(f"  Image {filename} already exists")
    else:
        written = download_ipfs_file(params['cid'], filename, dest,
                                     backup_path=backup_path, file_rel=filename,
                                     role='artwork_asset')
        if written <= 0:
            log(f"  FAILED to download {filename}")
            return {'fixed': False, 'actions': actions}
        actions.append(f"Downloaded {filename} from IPFS")

    # Rewrite HTML
    from backend.services.fetch.patch_log import record_patch
    new_html = html
    if params['has_var_cid']:
        new_html = re.sub(
            r'`https://pinata\.brightmoments\.io/ipfs/\$\{CID\}/\$\{selectedImage\}\.\w+`',
            f'`./${{selectedImage}}.{params["ext"]}`',
            new_html,
        )
    else:
        ipfs_base = f"https://pinata.brightmoments.io/ipfs/{params['cid']}/"
        new_html = new_html.replace(ipfs_base, './')

    if new_html == html:
        log("  WARNING: HTML unchanged after rewrite")
        return {'fixed': False, 'actions': actions}

    record_patch(
        backup_path, 'artwork.html', 'bright_moments_inline_ipfs',
        'Rewrote the Bright Moments Fisher-Yates `loadImage()` IPFS URL '
        'to a local `./` path so the selected image resolves from this '
        'backup folder instead of the pinata gateway.',
        html, new_html,
    )
    log("  Rewrote loadImage() URL to local path")
    actions.append("Rewrote loadImage() IPFS URL to local path")

    return {'fixed': True, 'actions': actions}


def _fix_single_infinite(backup_path, html, html_path, log):
    """Fix a single ONNX/ML Bright Moments piece."""
    actions = []

    # Download JS libs
    for name, cid in [('ort.min.js', _INFINITE_DEPS['ort.min.js']),
                       ('p5.min.js', _INFINITE_DEPS['p5.min.js'])]:
        dest = os.path.join(backup_path, name)
        if not (os.path.isfile(dest) and os.path.getsize(dest) > 0):
            written = download_ipfs_file(cid, name, dest,
                                         backup_path=backup_path, file_rel=name)
            if written > 0:
                actions.append(f"Downloaded {name}")
            else:
                log(f"  FAILED to download {name}")

    # Download WASM files
    wasm_dir = os.path.join(backup_path, 'wasm')
    os.makedirs(wasm_dir, exist_ok=True)
    for wasm_file in _WASM_FILES:
        wasm_dest = os.path.join(wasm_dir, wasm_file)
        if not (os.path.isfile(wasm_dest) and os.path.getsize(wasm_dest) > 0):
            download_ipfs_file(_INFINITE_DEPS['wasm_dir'], wasm_file, wasm_dest,
                               backup_path=backup_path, file_rel=f'wasm/{wasm_file}')

    # Download ONNX models
    for model_file in _MODEL_FILES:
        model_dest = os.path.join(backup_path, model_file)
        if not (os.path.isfile(model_dest) and os.path.getsize(model_dest) > 0):
            written = download_ipfs_file(_INFINITE_DEPS['models'], model_file, model_dest,
                                         backup_path=backup_path, file_rel=model_file)
            if written > 0:
                actions.append(f"Downloaded {model_file}")

    # Rewrite HTML
    from backend.services.fetch.patch_log import record_patch
    new_html = html
    ort_cid = _INFINITE_DEPS['ort.min.js']
    p5_cid = _INFINITE_DEPS['p5.min.js']
    wasm_cid = _INFINITE_DEPS['wasm_dir']
    models_cid = _INFINITE_DEPS['models']

    new_html = new_html.replace(
        f'import("https://pinata.brightmoments.io/ipfs/{ort_cid}/ort.min.js")',
        'import("./ort.min.js")',
    )
    new_html = new_html.replace(
        f'import("https://pinata.brightmoments.io/ipfs/{p5_cid}/p5.min.js")',
        'import("./p5.min.js")',
    )
    new_html = new_html.replace(
        f'ort.env.wasm.wasmPaths="https://pinata.brightmoments.io/ipfs/{wasm_cid}/"',
        'ort.env.wasm.wasmPaths="./wasm/"',
    )
    for model_file in _MODEL_FILES:
        new_html = new_html.replace(
            f'https://pinata.brightmoments.io/ipfs/{models_cid}/{model_file}',
            f'./{model_file}',
        )

    if new_html == html:
        log("  WARNING: HTML unchanged after rewrite")
        return {'fixed': False, 'actions': actions}

    record_patch(
        backup_path, 'artwork.html', 'bright_moments_inline_ipfs',
        'Rewrote Bright Moments ONNX-runtime / p5 / WASM / ONNX-model '
        'IPFS URLs to local paths so the ML-driven piece loads its '
        'dependencies from this backup folder instead of the pinata gateway.',
        html, new_html,
    )
    log("  Rewrote ONNX/WASM/model URLs to local paths")
    actions.append("Rewrote all IPFS import/wasmPaths/model URLs to local")

    return {'fixed': True, 'actions': actions}


# ---------------------------------------------------------------------------
# Category A: Fix Fisher-Yates image pieces (batch CLI)
# ---------------------------------------------------------------------------

def fix_bright_moments_images(dry_run=False):
    """Fix Category A Bright Moments pieces (Fisher-Yates image selection)."""
    conn = get_db()
    rows = conn.execute("""
        SELECT id, name, artist, backup_folder, backup_path
        FROM nfts
        WHERE backup_review_status = 'needs_review'
          AND platform = 'Bright Moments'
          AND backup_media_ext = '.html'
        ORDER BY id
    """).fetchall()

    # Exclude INFINITE (ID 211) — handled separately
    rows = [r for r in rows if r['id'] != 211]

    print(f"\n{'='*60}")
    print(f"Bright Moments Category A: {len(rows)} pieces")
    print(f"{'='*60}")

    fixed = 0
    failed = 0

    for row in rows:
        nft_id = row['id']
        name = row['name']
        backup_path = row['backup_path']
        html_path = os.path.join(backup_path, 'artwork.html')

        print(f"\n[{nft_id}] {name}")
        print(f"  Folder: {backup_path}")

        if not os.path.isfile(html_path):
            print(f"  SKIP: artwork.html not found")
            failed += 1
            continue

        with open(html_path, 'r', encoding='utf-8') as f:
            html = f.read()

        params = parse_category_a(html)
        if not params:
            print(f"  SKIP: could not parse Fisher-Yates parameters")
            failed += 1
            continue

        selected = select_image(params['token_id'], params['seed'],
                                zero_indexed=params['zero_indexed'])
        filename = f"{selected}.{params['ext']}"

        print(f"  Seed: {params['seed']}, TokenId: {params['token_id']}, "
              f"Indexing: {'0' if params['zero_indexed'] else '1'}-based")
        print(f"  CID: {params['cid']}")
        print(f"  Selected image: {filename}")

        dest = os.path.join(backup_path, filename)

        if dry_run:
            print(f"  DRY RUN: would download {filename} and rewrite HTML")
            continue

        # Download the image
        if os.path.isfile(dest) and os.path.getsize(dest) > 0:
            print(f"  Image already exists: {format_size(os.path.getsize(dest))}")
        else:
            written = download_ipfs_file(params['cid'], filename, dest,
                                         label=f"[{nft_id}] ",
                                         backup_path=backup_path, file_rel=filename,
                                         role='artwork_asset')
            if written <= 0:
                print(f"  FAILED: could not download image")
                failed += 1
                continue

        # Back up original HTML
        bak_path = html_path + '.bak'
        if not os.path.isfile(bak_path):
            shutil.copy2(html_path, bak_path)
            print(f"  Created .bak")

        # Rewrite HTML — replace IPFS URL with local path
        new_html = html
        if params['has_var_cid']:
            # Pattern: `https://pinata.brightmoments.io/ipfs/${CID}/${selectedImage}.ext`
            # Replace with: `./${selectedImage}.ext`
            new_html = re.sub(
                r'`https://pinata\.brightmoments\.io/ipfs/\$\{CID\}/\$\{selectedImage\}\.\w+`',
                f'`./${{selectedImage}}.{params["ext"]}`',
                new_html,
            )
        else:
            # Pattern: `https://pinata.brightmoments.io/ipfs/Qm.../${selectedImage}.ext`
            # Replace IPFS base URL with ./
            ipfs_base = f"https://pinata.brightmoments.io/ipfs/{params['cid']}/"
            new_html = new_html.replace(ipfs_base, './')

        if new_html == html:
            print(f"  WARNING: HTML unchanged after rewrite attempt")
            failed += 1
            continue

        with open(html_path, 'w', encoding='utf-8') as f:
            f.write(new_html)
        print(f"  Rewrote artwork.html (IPFS URL → local)")

        # Update DB
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("""
            UPDATE nfts SET
                backup_review_status = 'ok',
                backup_review_note = ?,
                backup_reviewed_at = ?,
                backup_offline_ready = 1
            WHERE id = ?
        """, (
            f"Fixed: downloaded {filename} from IPFS, rewrote loadImage() to local path",
            now, nft_id,
        ))
        conn.commit()
        print(f"  DB updated: review_status → ok")
        fixed += 1

    print(f"\n{'='*60}")
    print(f"Category A complete: {fixed} fixed, {failed} failed, {len(rows) - fixed - failed} skipped")
    print(f"{'='*60}")
    return {'fixed': fixed, 'failed': failed, 'total': len(rows)}


# ---------------------------------------------------------------------------
# Category B: Fix INFINITE by Ivona Tau (ONNX ML piece)
# ---------------------------------------------------------------------------

# Full CIDs for INFINITE's 5 dependencies
_INFINITE_DEPS = {
    'ort.min.js': 'Qme4ecY56Lo6aooP3vpZR2Pv6HrEGApqurkqfWGZPknBXJ',
    'p5.min.js': 'QmSkuz26ut6v4SUMG8PFvHPfNoHwUaVz6JFuBzqZ54RcNB',
    'wasm_dir': 'QmbCoDK981VBunhucbW2kbkiqN2wg7GWZDDztq4nnrqrTi',
    'models': 'QmbGmTZpw1byJzYKvtt9WnJtyXFX8ZCa6EwLzfhXDEDrKP',
}

_WASM_FILES = [
    'ort-wasm.wasm',
    'ort-wasm-simd.wasm',
    'ort-wasm-threaded.wasm',
    'ort-wasm-simd-threaded.wasm',
]

_MODEL_FILES = [
    'mobilestylegan_ffhq_v2-map.onnx',
    'mobilestylegan_ffhq_v2-synth.onnx',
]


def fix_bright_moments_infinite(dry_run=False):
    """Fix INFINITE | 無限 #7 by Ivona Tau (ONNX ML piece)."""
    conn = get_db()
    row = conn.execute("""
        SELECT id, name, artist, backup_folder, backup_path
        FROM nfts WHERE id = 211
    """).fetchone()

    if not row:
        print("INFINITE (ID 211) not found in DB")
        return {'fixed': 0, 'failed': 1}

    backup_path = row['backup_path']
    html_path = os.path.join(backup_path, 'artwork.html')

    print(f"\n{'='*60}")
    print(f"Bright Moments Category B: INFINITE | 無限 #7")
    print(f"{'='*60}")
    print(f"  Folder: {backup_path}")

    if not os.path.isfile(html_path):
        print(f"  SKIP: artwork.html not found")
        return {'fixed': 0, 'failed': 1}

    if dry_run:
        print(f"  DRY RUN: would download 5 IPFS deps and rewrite HTML")
        print(f"    - ort.min.js")
        print(f"    - p5.min.js")
        print(f"    - 4 WASM files → wasm/")
        print(f"    - 2 ONNX models")
        return {'fixed': 0, 'failed': 0}

    # --- Download dependencies ---

    # 1. ort.min.js
    ort_dest = os.path.join(backup_path, 'ort.min.js')
    if not (os.path.isfile(ort_dest) and os.path.getsize(ort_dest) > 0):
        download_ipfs_file(_INFINITE_DEPS['ort.min.js'], 'ort.min.js', ort_dest,
                           label='ORT ', backup_path=backup_path, file_rel='ort.min.js')
    else:
        print(f"  ort.min.js already exists: {format_size(os.path.getsize(ort_dest))}")

    # 2. p5.min.js
    p5_dest = os.path.join(backup_path, 'p5.min.js')
    if not (os.path.isfile(p5_dest) and os.path.getsize(p5_dest) > 0):
        download_ipfs_file(_INFINITE_DEPS['p5.min.js'], 'p5.min.js', p5_dest,
                           label='P5 ', backup_path=backup_path, file_rel='p5.min.js')
    else:
        print(f"  p5.min.js already exists: {format_size(os.path.getsize(p5_dest))}")

    # 3. WASM files
    wasm_dir = os.path.join(backup_path, 'wasm')
    os.makedirs(wasm_dir, exist_ok=True)
    for wasm_file in _WASM_FILES:
        wasm_dest = os.path.join(wasm_dir, wasm_file)
        if os.path.isfile(wasm_dest) and os.path.getsize(wasm_dest) > 0:
            print(f"  wasm/{wasm_file} already exists: {format_size(os.path.getsize(wasm_dest))}")
            continue
        written = download_ipfs_file(_INFINITE_DEPS['wasm_dir'], wasm_file, wasm_dest,
                                     label='WASM ', backup_path=backup_path,
                                     file_rel=f'wasm/{wasm_file}')
        if written <= 0:
            print(f"  WARNING: {wasm_file} not found (may not be needed by this runtime)")

    # 4. ONNX models
    for model_file in _MODEL_FILES:
        model_dest = os.path.join(backup_path, model_file)
        if os.path.isfile(model_dest) and os.path.getsize(model_dest) > 0:
            print(f"  {model_file} already exists: {format_size(os.path.getsize(model_dest))}")
            continue
        download_ipfs_file(_INFINITE_DEPS['models'], model_file, model_dest,
                           label='MODEL ', backup_path=backup_path, file_rel=model_file)

    # --- Rewrite HTML ---
    with open(html_path, 'r', encoding='utf-8') as f:
        html = f.read()

    # Back up original
    bak_path = html_path + '.bak'
    if not os.path.isfile(bak_path):
        shutil.copy2(html_path, bak_path)
        print(f"  Created .bak")

    new_html = html

    # Replace import() URLs
    ort_cid = _INFINITE_DEPS['ort.min.js']
    p5_cid = _INFINITE_DEPS['p5.min.js']
    new_html = new_html.replace(
        f'import("https://pinata.brightmoments.io/ipfs/{ort_cid}/ort.min.js")',
        'import("./ort.min.js")',
    )
    new_html = new_html.replace(
        f'import("https://pinata.brightmoments.io/ipfs/{p5_cid}/p5.min.js")',
        'import("./p5.min.js")',
    )

    # Replace wasmPaths
    wasm_cid = _INFINITE_DEPS['wasm_dir']
    new_html = new_html.replace(
        f'ort.env.wasm.wasmPaths="https://pinata.brightmoments.io/ipfs/{wasm_cid}/"',
        'ort.env.wasm.wasmPaths="./wasm/"',
    )

    # Replace model URLs
    models_cid = _INFINITE_DEPS['models']
    for model_file in _MODEL_FILES:
        new_html = new_html.replace(
            f'https://pinata.brightmoments.io/ipfs/{models_cid}/{model_file}',
            f'./{model_file}',
        )

    if new_html == html:
        print(f"  WARNING: HTML unchanged after rewrite attempt")
        return {'fixed': 0, 'failed': 1}

    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(new_html)
    print(f"  Rewrote artwork.html (5 IPFS URLs → local)")

    # Update DB
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("""
        UPDATE nfts SET
            backup_review_status = 'ok',
            backup_review_note = ?,
            backup_reviewed_at = ?,
            backup_offline_ready = 1
        WHERE id = 211
    """, (
        "Fixed: downloaded ort.min.js, p5.min.js, WASM binaries, 2 ONNX models from IPFS, rewrote all URLs to local",
        now,
    ))
    conn.commit()
    print(f"  DB updated: review_status → ok")

    return {'fixed': 1, 'failed': 0}


# ---------------------------------------------------------------------------
# Combined entry point
# ---------------------------------------------------------------------------

def fix_all(dry_run=False):
    """Fix all needs_review Bright Moments entries."""
    result_a = fix_bright_moments_images(dry_run=dry_run)
    result_b = fix_bright_moments_infinite(dry_run=dry_run)
    total_fixed = result_a['fixed'] + result_b['fixed']
    total_failed = result_a['failed'] + result_b['failed']
    print(f"\n{'='*60}")
    print(f"ALL DONE: {total_fixed} fixed, {total_failed} failed")
    print(f"{'='*60}")
    return {'fixed': total_fixed, 'failed': total_failed}
