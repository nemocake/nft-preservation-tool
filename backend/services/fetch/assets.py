"""HTML/JS/CSS asset scanning and downloading.

Handles relative asset discovery in HTML and JS files, and downloading
them from IPFS directories or HTTP sources for offline playback.
"""

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from backend.config import IPFS_GATEWAYS, DOWNLOAD_TIMEOUT
from backend.services.backup_download import resolve_ipfs_cid
from backend.services.fetch.http import fetch, stream_download, head_probe, format_size
from backend.services.fetch.ipfs import find_working_gateway
from backend.services.fetch.metrics import timed, count

# Max concurrent asset downloads. IPFS gateways handle 5-10 concurrent
# requests fine; too high can hit rate limits. 5 is a safe default.
ASSET_DOWNLOAD_WORKERS = 5

# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

# Matches relative asset paths in HTML and JS:
#   - src/href attributes
#   - ES module static imports (`from "./x"`) and dynamic imports (`import("./x")`)
#   - CSS url()
#   - fetch("./x") — runtime JSON/asset loads (caught scan-missing before but
#     missed by the initial fetch pass; kept in sync now)
#   - new Audio("./x") and .src = "./x" — audio/image loaders in JS
# All patterns skip absolute URLs, data:, protocol-relative, and fragments.
_RELATIVE_ASSET_RE = re.compile(
    r'''(?:'''
    r'''(?:src|href)\s*=\s*["']((?:\.\/)?(?!https?://|data:|//|#)[^"'\s>]+)["']'''
    r'''|'''
    r'''(?:from|import)\s*\(\s*["'`]((?:\.\/)?(?!https?://|data:|//|#)[^"'`\s)]+)["'`]'''
    r'''|'''
    r'''from\s+["'`]((?:\.\/)?(?!https?://|data:|//|#)[^"'`\s]+)["'`]'''
    r'''|'''
    r'''url\(\s*["']?((?:\.\/)?(?!https?://|data:|//|#)[^"'\s)]+)["']?\s*\)'''
    r'''|'''
    r'''fetch\(\s*["'`]((?:\.\/)?(?!https?://|data:|//|#)[^"'`\s)]+)["'`]'''
    r'''|'''
    r'''new\s+Audio\s*\(\s*["'`]((?:\.\/)?(?!https?://|data:|//|#)[^"'`\s)]+)["'`]'''
    r'''|'''
    r'''\.src\s*=\s*["'`]((?:\.\/)?(?!https?://|data:|//|#)[^"'`\s>]+)["'`]'''
    r''')''',
    re.IGNORECASE,
)

# Matches asset-like filenames in JS files.
# IGNORECASE is deliberate — generative-art sketches frequently use
# uppercase extensions (`loadFont('JANCIENT.TTF')`, `.WAV`, `.PNG`). Without
# it those references slip past scanning entirely and leave 404s at runtime.
_JS_ASSET_RE = re.compile(
    r'[a-zA-Z0-9_.-]+\.(?:png|jpg|jpeg|gif|bmp|webp|avif|svg|ico|json|'
    r'woff2?|ttf|otf|eot|'
    r'mp3|wav|ogg|flac|aac|m4a|'
    r'mp4|webm|mov|m4v|'
    r'glb|gltf|obj|mtl|fbx|stl|3mf|'
    r'frag|vert|glsl|'
    r'hdr|exr|ktx|basis|'
    r'csv|xml|data|bin|wasm|txt)',
    re.IGNORECASE,
)

# False positives from minified JS — same IGNORECASE flag so `e.PNG` /
# `e.TTF` minified-lookup chains get filtered the same way `e.png` does.
_FALSE_POSITIVE_RE = re.compile(
    r'^(?:'
    r'[a-z]\.(?:obj|vert|json|gif|png|jpg|svg|ttf)'
    r'|this\.'
    r'|.*\.prototype\.'
    r'|.*\.default\.'
    r'|.*Mode\.'
    r'|.*\.style\.'
    r'|.*\.GL\.'
    r'|.*_pInst\.'
    r'|ret\.'
    r'|transaction\.'
    r'|\.\./)',
    re.IGNORECASE,
)

# CSS url() for fonts/images
_CSS_URL_RE = re.compile(
    r'''url\(\s*["']((?:\.\/)?(?!https?://|data:|//|#)[^"'\s)]+)["']\s*\)''',
    re.IGNORECASE,
)

# Root-relative paths: /static/file.js, /scripts/main.js (not //cdn.example.com)
_ROOT_RELATIVE_RE = re.compile(
    r'''(?:src|href)\s*=\s*["'](\/(?!\/)[^"'\s>]+)["']''',
    re.IGNORECASE,
)

# Paths to skip when downloading root-relative assets
_ROOT_SKIP_PATTERNS = ('google', 'analytics', 'favicon', 'apple-touch-icon', '.ico')


# ---------------------------------------------------------------------------
# JSON manifest scanner
# ---------------------------------------------------------------------------

# Extension set for manifest path detection — reuse the _JS_ASSET_RE
# extensions. A path is only queued from a manifest if it ends in one of these.
_MANIFEST_EXTS = (
    'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'avif', 'svg', 'ico',
    'woff', 'woff2', 'ttf', 'otf', 'eot',
    'mp3', 'wav', 'ogg', 'flac', 'aac', 'm4a',
    'mp4', 'webm', 'mov', 'm4v',
    'glb', 'gltf', 'obj', 'mtl', 'fbx', 'stl', '3mf',
    'frag', 'vert', 'glsl',
    'hdr', 'exr', 'ktx', 'basis',
    'csv', 'xml', 'data', 'bin', 'wasm', 'txt', 'json',
)


def _looks_like_asset_path(s):
    """Return True if s is a plausible relative asset path (ends in known ext)."""
    if not isinstance(s, str) or not s:
        return False
    if s.startswith(('http://', 'https://', 'data:', '//', '#', 'blob:', 'javascript:')):
        return False
    # Must contain at least one slash (tile manifests like "BC/foo.png") OR
    # just be a bare filename with extension; be lenient here
    dot = s.rfind('.')
    if dot < 0:
        return False
    ext = s[dot + 1:].lower().split('?')[0].split('#')[0]
    return ext in _MANIFEST_EXTS


def _extract_json_asset_paths(json_bytes):
    """Parse JSON and recursively walk it collecting asset-looking string values.

    Designed for manifest files like sprites.json which have entries
    like {"src": "BC/T_30x30_BC-LB_1.png", ...} but is schema-agnostic —
    it just looks at every string value in the tree.

    Returns a set of candidate relative paths. Caller is responsible for
    path-safety validation before joining to the backup folder.
    """
    import json as _json
    try:
        text = json_bytes.decode('utf-8', errors='replace') if isinstance(json_bytes, bytes) else json_bytes
        data = _json.loads(text)
    except Exception:
        return set()

    found = set()

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, str):
            if _looks_like_asset_path(node):
                found.add(node)

    walk(data)
    return found


# ---------------------------------------------------------------------------
# HTML art download
# ---------------------------------------------------------------------------

@timed('assets.download_html_art')
def download_html_art(url):
    """Download HTML artwork — accepts all HTML regardless of size.

    Unlike download_file(), this doesn't filter out small HTML as 'error pages'
    since software artworks can be tiny self-contained HTML files.
    Returns (content_bytes, content_type) or (None, None).
    """
    cid = resolve_ipfs_cid(url)
    if cid:
        for gateway in IPFS_GATEWAYS:
            try_url = f"{gateway}{cid}"
            try:
                resp = fetch(try_url, timeout=15)
                if resp.status_code == 200 and len(resp.content) > 50:
                    ct = resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
                    return resp.content, ct
            except Exception:
                pass
            time.sleep(0.2)
        return None, None

    # Regular URL
    try:
        resp = fetch(url, timeout=DOWNLOAD_TIMEOUT)
        if resp.status_code == 200 and len(resp.content) > 50:
            ct = resp.headers.get('Content-Type', '').split(';')[0].strip().lower()
            return resp.content, ct
    except Exception:
        pass
    return None, None


# ---------------------------------------------------------------------------
# IPFS asset download
# ---------------------------------------------------------------------------

def _download_single_ipfs_asset(base, clean, backup_path):
    """Download a single asset from IPFS, trying each gateway. Returns True on success."""
    local_path = os.path.join(backup_path, clean.replace('/', os.sep))
    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        return True

    os.makedirs(os.path.dirname(local_path), exist_ok=True)

    for gateway in IPFS_GATEWAYS:
        asset_url = f"{gateway}{base}/{clean}"
        nbytes = stream_download(asset_url, local_path, timeout=30, retries=1)
        if nbytes > 0:
            return True
        if nbytes == -1:
            continue

    return False


@timed('assets.download_ipfs_assets')
def download_ipfs_assets(html_content, base_cid, backup_path):
    """Download relative assets from an IPFS directory in parallel.

    Returns count of assets downloaded.
    """
    try:
        text = html_content.decode('utf-8', errors='replace')
    except Exception:
        return 0

    base = base_cid.split('?')[0].rstrip('/')

    raw_matches = _RELATIVE_ASSET_RE.findall(text)
    assets = list({next((g for g in m if g), '') for m in raw_matches} - {''})
    # Drop paths that still contain unresolved template variables
    # (e.g. fetch(`./data/${id}.json`)); those would 404 and waste IPFS requests.
    assets = [a for a in assets if '${' not in a and '{{' not in a]
    if not assets:
        return 0

    cleans = [rel.lstrip('./') for rel in assets]
    fetched = 0
    failures = []

    with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
        futures = {
            ex.submit(_download_single_ipfs_asset, base, clean, backup_path): clean
            for clean in cleans
        }
        for fut in as_completed(futures):
            clean = futures[fut]
            try:
                if fut.result():
                    fetched += 1
                    count('assets.ipfs_ok')
                else:
                    failures.append(clean)
                    count('assets.ipfs_fail')
            except Exception as e:
                failures.append(clean)
                count('assets.ipfs_error')
                print(f"    Error downloading {clean}: {e}")

    for clean in failures:
        print(f"    Could not fetch asset: {clean}")

    # Second pass: scan downloaded JS files for their own imports (ES modules)
    # This catches import chains like: HTML → stairs.js → audio.js → sounds/
    # Also re-scan any JSON we just downloaded so manifest entries (sprites.json,
    # atlases, model definitions) pull in their listed files.
    known = set(cleans)

    def _run_pass(new_paths, label):
        """Download a batch of relative paths, return how many succeeded."""
        nonlocal fetched
        if not new_paths:
            return 0
        gained = 0
        with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
            futures = {
                ex.submit(_download_single_ipfs_asset, base, c, backup_path): c
                for c in new_paths
            }
            for fut in as_completed(futures):
                try:
                    if fut.result():
                        gained += 1
                except Exception:
                    pass
        fetched += gained
        if gained:
            print(f"    {label}: {gained} additional asset(s)")
        return gained

    # Helper: resolve a relative ref against the directory of the file that declared it
    def _resolve_rel_to_file(parent_clean, rel):
        """Join rel path to parent_clean's directory, normalize, return POSIX-style clean path."""
        if not rel or '${' in rel or '{{' in rel:
            return None  # unresolved template variable
        rel_norm = rel.replace('\\', '/').lstrip('./')
        if '..' in rel_norm.split('/'):
            # Parent traversal — skip (also rejected by safe_join later anyway)
            return None
        parent_dir = os.path.dirname(parent_clean).replace('\\', '/')
        if parent_dir:
            joined = f"{parent_dir}/{rel_norm}"
        else:
            joined = rel_norm
        # Collapse any redundant slashes
        while '//' in joined:
            joined = joined.replace('//', '/')
        return joined

    if fetched > 0:
        # --- Pass A: JS module/fetch chains ---
        js_pass = set()
        for clean in list(known):
            local = os.path.join(backup_path, clean.replace('/', os.sep))
            if not os.path.isfile(local) or not clean.endswith('.js'):
                continue
            try:
                with open(local, 'r', encoding='utf-8', errors='replace') as f:
                    js_text = f.read()
                js_matches = _RELATIVE_ASSET_RE.findall(js_text)
                for m in js_matches:
                    rel = next((g for g in m if g), '')
                    if not rel:
                        continue
                    c = _resolve_rel_to_file(clean, rel)
                    if not c or c in known:
                        continue
                    local_check = os.path.join(backup_path, c.replace('/', os.sep))
                    if not os.path.isfile(local_check):
                        js_pass.add(c)
                        known.add(c)
            except Exception:
                pass
        _run_pass(js_pass, 'JS import pass')

        # --- Pass B: JSON manifest entries ---
        # Scan any .json files we now have for asset-looking string values.
        # Paths are resolved relative to each JSON's own directory so
        # `tiles/sprites.json` → {"src": "BC/foo.png"} maps to `tiles/BC/foo.png`.
        json_pass = set()
        for clean in list(known):
            if not clean.lower().endswith('.json'):
                continue
            local = os.path.join(backup_path, clean.replace('/', os.sep))
            if not os.path.isfile(local):
                continue
            try:
                with open(local, 'rb') as f:
                    paths = _extract_json_asset_paths(f.read())
            except Exception:
                continue
            for p in paths:
                c = _resolve_rel_to_file(clean, p)
                if not c or c in known:
                    continue
                local_check = os.path.join(backup_path, c.replace('/', os.sep))
                if not os.path.isfile(local_check):
                    json_pass.add(c)
                    known.add(c)
        _run_pass(json_pass, 'JSON manifest pass')

    return fetched


# ---------------------------------------------------------------------------
# Recursive IPFS directory crawl
# ---------------------------------------------------------------------------

# Files we already handle or don't need from IPFS directory listings
_IPFS_SKIP_FILES = {'.DS_Store', 'Thumbs.db', '.gitkeep'}
_IPFS_SKIP_EXTS = {'.html', '.htm'}  # artwork HTML is already downloaded separately

# File types we care about as sub-assets
_IPFS_ASSET_EXTS = {
    '.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.bmp', '.ico',
    '.js', '.css', '.json', '.xml', '.csv', '.txt', '.data', '.bin',
    '.wasm', '.glsl', '.frag', '.vert',
    '.mp3', '.wav', '.ogg', '.flac', '.aac',
    '.mp4', '.webm', '.mov',
    '.woff', '.woff2', '.ttf', '.otf', '.eot',
    '.obj', '.mtl', '.glb', '.gltf', '.fbx',
}


def _parse_ipfs_directory_listing(html_text, dir_path):
    """Parse an IPFS gateway directory listing page for file/dir entries.

    Handles multiple gateway formats:
    - ipfs.io style:        href="/ipfs/CID/path/to/entry"
    - nftstorage style:     href="/path/to/entry" (relative to CID root)
    - dweb.link cross-refs: href="//dweb.link/ipfs/CID?filename=entry"

    Returns list of (name, is_directory) tuples.
    """
    entries = []

    # Strategy: look for short relative hrefs like /dir_path/entry
    # This catches both /ipfs/CID/dir/entry and /dir/entry formats
    # dir_path might be "CID/images/full" or just "images/full"
    # We try matching against just the directory portion (without CID)

    # Extract the path portion after the CID (if present)
    parts = dir_path.split('/')
    # Try to find the non-CID portion — CIDs are typically 46+ chars starting with Qm or bafy
    dir_only = dir_path
    if parts and (parts[0].startswith('Qm') or parts[0].startswith('bafy')):
        dir_only = '/'.join(parts[1:]) if len(parts) > 1 else ''

    # Match hrefs that end with our dir path + /entry
    patterns = []
    if dir_only:
        patterns.append(re.compile(
            r'href="[^"]*/' + re.escape(dir_only) + r'/([^"?#]+)"'
        ))
    # Also match the full path including CID
    patterns.append(re.compile(
        r'href="[^"]*/' + re.escape(dir_path.rstrip('/')) + r'/([^"?#]+)"'
    ))

    for pattern in patterns:
        for match in pattern.findall(html_text):
            name = match.rstrip('/')
            if not name or name == '..' or name in _IPFS_SKIP_FILES:
                continue
            is_dir = match.endswith('/')
            entries.append((name, is_dir))

    # Deduplicate
    seen = set()
    unique = []
    for name, is_dir in entries:
        if name not in seen:
            seen.add(name)
            unique.append((name, is_dir))
    return unique


def _crawl_ipfs_directory(gateway, cid, dir_path, backup_path, on_progress=None, depth=0):
    """Recursively crawl an IPFS directory and download all asset files.

    gateway: e.g. "https://ipfs.io/ipfs/"
    cid: the root CID
    dir_path: relative path within the CID (e.g. "images/full/0")
    backup_path: local backup folder root
    depth: recursion depth (capped at 5 to prevent runaway crawls)

    Returns count of files downloaded.
    """
    if depth > 5:
        return 0

    url = f"{gateway}{cid}/{dir_path}/" if dir_path else f"{gateway}{cid}/"
    try:
        resp = fetch(url, timeout=20)
        if resp.status_code != 200:
            return 0
    except Exception:
        return 0

    ct = resp.headers.get('Content-Type', '').lower()
    # If the response isn't HTML (i.e., it's a file, not a dir listing), skip
    if 'html' not in ct:
        return 0

    entries = _parse_ipfs_directory_listing(resp.text, f"{cid}/{dir_path}" if dir_path else cid)
    if not entries:
        return 0

    fetched = 0
    file_tasks = []
    subdirs = []

    for name, is_dir in entries:
        rel = f"{dir_path}/{name}" if dir_path else name
        _, ext = os.path.splitext(name.lower())

        if is_dir or (not ext and name not in _IPFS_SKIP_FILES):
            # Likely a directory — try to recurse
            subdirs.append(rel)
        elif ext in _IPFS_SKIP_EXTS:
            continue
        elif ext in _IPFS_ASSET_EXTS or ext:
            # Downloadable file
            file_tasks.append((rel, name))

    # Download files in parallel
    if file_tasks:
        with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
            futures = {
                ex.submit(_download_single_ipfs_asset, cid, rel, backup_path): rel
                for rel, name in file_tasks
            }
            for fut in as_completed(futures):
                rel = futures[fut]
                try:
                    if fut.result():
                        fetched += 1
                        count('assets.ipfs_crawl_ok')
                except Exception:
                    count('assets.ipfs_crawl_error')

        if on_progress and fetched > 0:
            on_progress(f"  {dir_path or '/'}: {fetched} file(s)")

    # Recurse into subdirectories
    for subdir in subdirs:
        fetched += _crawl_ipfs_directory(gateway, cid, subdir, backup_path, on_progress, depth + 1)

    return fetched


# Matches quoted directory paths in JS (single, double, or backtick quotes):
#   "images/full/"           — trailing slash (explicit dir)
#   './final_poems/poem'     — path fragment used in concatenation (dir is final_poems)
#   `./img/image_${idx}.jpg` — template literal with directory prefix
_JS_DIR_PREFIX_RE = re.compile(
    r'''["'`](?:\./)?([a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*/)["'`]'''
)

# Concat patterns: './dir/fileprefix' + variable
_JS_DIR_CONCAT_RE = re.compile(
    r'''["'](?:\./)?([a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*/)[a-zA-Z0-9_-]*["']\s*[\+\,\)]'''
)

# Template literal patterns: `./dir/file_${var}.ext`
_JS_TEMPLATE_DIR_RE = re.compile(
    r'''`(?:\./)?([a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*/)[a-zA-Z0-9_-]*\$\{'''
)

# Directories that are obviously not asset dirs
_SKIP_DIR_PREFIXES = {'node_modules', 'cwise', '.git', 'test', 'tests', 'src', 'lib', 'dist'}


def _find_js_directory_prefixes(backup_path):
    """Scan JS files for quoted directory path strings.

    Detects two patterns:
    1. Explicit dir strings: "images/full/" or './assets/'
    2. Concat fragments: './final_poems/poem' + var  (extracts 'final_poems')

    Returns a set of directory paths like {'images/full', 'final_poems'}.
    """
    dirs = set()
    for root, _, files in os.walk(backup_path):
        for fname in files:
            if not fname.endswith('.js'):
                continue
            try:
                with open(os.path.join(root, fname), 'r', encoding='utf-8', errors='replace') as f:
                    text = f.read()
                # Pattern 1: explicit trailing slash
                for m in _JS_DIR_PREFIX_RE.findall(text):
                    clean = m.rstrip('/')
                    if clean and clean not in _SKIP_DIR_PREFIXES and '/' in clean:
                        dirs.add(clean)
                # Pattern 2: concat fragments like './final_poems/poem' + var
                for m in _JS_DIR_CONCAT_RE.findall(text):
                    clean = m.rstrip('/')
                    if clean and clean not in _SKIP_DIR_PREFIXES:
                        dirs.add(clean)
                # Pattern 3: template literals like `./img/image_${idx}.jpg`
                for m in _JS_TEMPLATE_DIR_RE.findall(text):
                    clean = m.rstrip('/')
                    if clean and clean not in _SKIP_DIR_PREFIXES:
                        dirs.add(clean)
            except Exception:
                pass
    return dirs


@timed('assets.crawl_ipfs_directory')
def crawl_ipfs_directory(base_cid, backup_path, on_progress=None):
    """Crawl IPFS subdirectories referenced in JS and download all asset files.

    Scans JS files for quoted directory path strings (e.g. "images/full/"),
    then recursively crawls those IPFS subdirectories to download all files.
    This catches assets that JS loads dynamically at runtime via path
    construction (e.g. NAZCA's images/ tree, shaders/ dirs, etc.).

    Returns total count of files downloaded.
    """
    cid = base_cid.split('?')[0].rstrip('/')

    # Find directory prefixes in JS files
    dir_prefixes = _find_js_directory_prefixes(backup_path)
    if not dir_prefixes:
        return 0

    gateway = find_working_gateway(cid)
    if not gateway:
        if on_progress:
            on_progress("  No working IPFS gateway found")
        return 0

    if on_progress:
        on_progress(f"  Found {len(dir_prefixes)} JS directory ref(s): {', '.join(sorted(dir_prefixes))}")

    total = 0
    for dir_path in sorted(dir_prefixes):
        # Check if this dir already fully exists locally
        local_dir = os.path.join(backup_path, dir_path.replace('/', os.sep))
        if os.path.isdir(local_dir):
            existing = sum(1 for _, _, files in os.walk(local_dir) for _ in files)
            if existing > 0:
                if on_progress:
                    on_progress(f"  {dir_path}: {existing} file(s) already local, crawling for new...")

        count = _crawl_ipfs_directory(gateway, cid, dir_path, backup_path, on_progress, depth=0)
        total += count

    if on_progress:
        if total > 0:
            on_progress(f"  IPFS crawl: {total} file(s) downloaded")
        else:
            on_progress(f"  IPFS crawl: no new files needed")

    return total


# ---------------------------------------------------------------------------
# HTTP asset download
# ---------------------------------------------------------------------------

def _download_single_http_asset(asset_url, local_path, on_progress=None):
    """Download a single asset from HTTP. Returns bytes written or 0."""
    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        return os.path.getsize(local_path)

    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    return stream_download(asset_url, local_path, timeout=120, retries=2, on_progress=on_progress)


@timed('assets.download_http_assets')
def download_http_assets(html_content, source_url, backup_path, on_progress=None):
    """Download relative assets from an HTTP-hosted source in parallel.

    Given the URL of the HTML file, resolves relative paths against the same base.
    Also scans downloaded JS files for runtime asset references.
    """
    try:
        text = html_content.decode('utf-8', errors='replace')
    except Exception:
        return 0

    base_url = source_url.rsplit('/', 1)[0] + '/'

    raw_matches = _RELATIVE_ASSET_RE.findall(text)
    assets = list({next((g for g in m if g), '') for m in raw_matches} - {''})
    if not assets:
        return 0

    # Parallel first pass — download all discovered relative assets
    fetched = 0
    tasks = []
    for rel_path in assets:
        clean = rel_path.lstrip('./')
        local_path = os.path.join(backup_path, clean.replace('/', os.sep))
        asset_url = base_url + clean
        tasks.append((clean, asset_url, local_path))

    with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
        futures = {
            ex.submit(_download_single_http_asset, url, path, on_progress): clean
            for clean, url, path in tasks
        }
        for fut in as_completed(futures):
            clean = futures[fut]
            try:
                nbytes = fut.result()
                if nbytes and nbytes > 0:
                    fetched += 1
                    if on_progress:
                        on_progress(f"  Downloaded {clean} ({format_size(nbytes)})")
                else:
                    if on_progress:
                        on_progress(f"  {clean}: failed after retries")
            except Exception as e:
                if on_progress:
                    on_progress(f"  {clean}: error ({e})")

    # Second pass: scan JS for runtime asset references
    # Sequential because it uses HEAD probes with consecutive-miss bailout —
    # the probing order matters, and the whole point is to stop early.
    js_candidates = collect_js_asset_candidates(backup_path)
    if js_candidates:
        if on_progress:
            on_progress(f"  Scanning JS: found {len(js_candidates)} candidate asset(s)")
        consecutive_misses = 0
        for asset_name in js_candidates:
            if consecutive_misses >= 3:
                if on_progress:
                    on_progress(f"  Skipping remaining candidates (3 consecutive misses)")
                break
            local_path = os.path.join(backup_path, asset_name.replace('/', os.sep))
            if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
                continue
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            asset_url = base_url + asset_name
            if not head_probe(asset_url):
                consecutive_misses += 1
                continue
            consecutive_misses = 0
            nbytes = stream_download(asset_url, local_path, timeout=120, retries=2, on_progress=on_progress)
            if nbytes > 0:
                fetched += 1
                if on_progress:
                    on_progress(f"  Downloaded {asset_name} ({format_size(nbytes)})")

    return fetched


# ---------------------------------------------------------------------------
# Root-relative asset download (/static/file.js → origin/static/file.js)
# ---------------------------------------------------------------------------

@timed('assets.download_root_relative_assets')
def download_root_relative_assets(html_content, source_url, backup_path, on_progress=None):
    """Download root-relative assets (/path/to/file.js) from the source origin.

    Resolves paths like /static/tyler.js against the source URL's origin,
    downloads them, then rewrites the HTML to use ./static/tyler.js.
    Returns count of assets downloaded.
    """
    from urllib.parse import urlparse

    try:
        text = html_content.decode('utf-8', errors='replace') if isinstance(html_content, bytes) else html_content
    except Exception:
        return 0

    parsed = urlparse(source_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if not origin or not parsed.scheme:
        return 0

    raw_paths = _ROOT_RELATIVE_RE.findall(text)
    if not raw_paths:
        return 0

    # Deduplicate and filter
    paths = []
    seen = set()
    for p in raw_paths:
        if p in seen:
            continue
        seen.add(p)
        lower = p.lower()
        if any(skip in lower for skip in _ROOT_SKIP_PATTERNS):
            continue
        paths.append(p)

    if not paths:
        return 0

    if on_progress:
        on_progress(f"  Found {len(paths)} root-relative asset(s)")

    fetched = 0
    path_map = {}  # root_path -> local_relative for HTML rewriting

    from backend.services.fetch.manifest import record_source

    with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
        def _download_one(root_path):
            clean = root_path.lstrip('/')
            local_path = os.path.join(backup_path, clean.replace('/', os.sep))
            asset_url = origin + root_path
            if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
                return root_path, clean, asset_url, True
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            nbytes = stream_download(asset_url, local_path, timeout=120, retries=2)
            return root_path, clean, asset_url, nbytes > 0

        futures = {ex.submit(_download_one, p): p for p in paths}
        for fut in as_completed(futures):
            try:
                root_path, clean, asset_url, ok = fut.result()
                if ok:
                    fetched += 1
                    path_map[root_path] = './' + clean
                    record_source(backup_path, clean, asset_url, 'dependency')
                    if on_progress:
                        on_progress(f"  {clean}")
                else:
                    if on_progress:
                        on_progress(f"  FAILED: {root_path}")
            except Exception as e:
                p = futures[fut]
                if on_progress:
                    on_progress(f"  ERROR: {p} ({e})")

    # Rewrite HTML to use relative paths
    if path_map:
        from backend.services.fetch.patch_log import record_patch
        html_path = os.path.join(backup_path, 'artwork.html')
        if os.path.isfile(html_path):
            with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
                before = f.read()

            after = before
            for root_path, local_rel in path_map.items():
                after = after.replace(root_path, local_rel)

            rewrites = '\n'.join(f'- `{k}` → `{v}`' for k, v in path_map.items())
            if record_patch(
                backup_path, 'artwork.html', 'root_relative_rewrite',
                f'Rewrote {len(path_map)} root-relative asset reference(s) '
                f'(`/…` → `./…`) so the backup renders correctly when '
                f'opened as a local `file://` URL with no server behind it.\n\n{rewrites}',
                before, after,
            ) and on_progress:
                on_progress(f"  Rewrote {len(path_map)} path(s) in artwork.html")

    return fetched


# ---------------------------------------------------------------------------
# JS/CSS asset scanning
# ---------------------------------------------------------------------------

def collect_js_asset_candidates(backup_path):
    """Scan all JS/CSS/MTL files in a backup folder for asset-like filenames.

    Returns a set of relative paths (e.g. 'shaders/post.frag', 'noise.png').
    Filters out false positives from minified JS.
    """
    candidates = set()

    for root, dirs, files in os.walk(backup_path):
        for fname in files:
            # CSS url() references
            if fname.endswith('.css'):
                css_path = os.path.join(root, fname)
                try:
                    with open(css_path, 'r', encoding='utf-8', errors='replace') as f:
                        text = f.read()
                    for m in _CSS_URL_RE.findall(text):
                        clean = m.lstrip('./')
                        if not os.path.isfile(os.path.join(backup_path, clean.replace('/', os.sep))):
                            candidates.add(m)
                except Exception:
                    pass
                continue

            # MTL texture references
            if fname.endswith('.mtl'):
                mtl_path = os.path.join(root, fname)
                mtl_dir = os.path.relpath(os.path.dirname(mtl_path), backup_path).replace('\\', '/')
                try:
                    with open(mtl_path, 'r', encoding='utf-8', errors='replace') as f:
                        for line in f:
                            parts = line.strip().split()
                            if len(parts) >= 2 and parts[0] in (
                                'map_Kd', 'map_Ks', 'map_Ka', 'map_bump',
                                'bump', 'map_d', 'disp', 'decal', 'map_Ns',
                            ):
                                tex_name = parts[-1]
                                if mtl_dir and mtl_dir != '.':
                                    tex_path = f'{mtl_dir}/{tex_name}'
                                else:
                                    tex_path = tex_name
                                if not os.path.isfile(os.path.join(backup_path, tex_path.replace('/', os.sep))):
                                    candidates.add(tex_path)
                except Exception:
                    pass
                continue

            if not fname.endswith('.js'):
                continue
            if '.min.' in fname:
                continue
            js_path = os.path.join(root, fname)
            try:
                with open(js_path, 'r', encoding='utf-8', errors='replace') as f:
                    text = f.read()
                # Bare filenames
                for m in _JS_ASSET_RE.findall(text):
                    if m == fname or _FALSE_POSITIVE_RE.match(m):
                        continue
                    if os.path.isfile(os.path.join(backup_path, m)):
                        continue
                    candidates.add(m)
                # Path-like references — matches "dir/file.ext" strings inside
                # JS. IGNORECASE mirrors _JS_ASSET_RE so uppercase extensions
                # (.TTF, .PNG, .WAV) are caught, not just lowercase.
                for m in re.findall(
                    r'''['"]([a-zA-Z0-9_.-]+/[a-zA-Z0-9_./-]+\.'''
                    r'''(?:frag|vert|glsl|png|jpg|jpeg|gif|bmp|svg|webp|avif|ico|'''
                    r'''json|mp3|wav|ogg|flac|aac|m4a|'''
                    r'''mp4|webm|mov|m4v|'''
                    r'''obj|mtl|glb|gltf|fbx|stl|3mf|'''
                    r'''woff2?|ttf|otf|eot|'''
                    r'''hdr|exr|ktx|basis|'''
                    r'''csv|xml|data|bin|wasm|txt))['"]''',
                    text,
                    re.IGNORECASE,
                ):
                    if _FALSE_POSITIVE_RE.match(m):
                        continue
                    if not os.path.isfile(os.path.join(backup_path, m.replace('/', os.sep))):
                        candidates.add(m)
            except Exception:
                pass
    return candidates


# ---------------------------------------------------------------------------
# IPFS JS runtime asset download
# ---------------------------------------------------------------------------

def _try_path_candidate_all_gateways(base, clean, local_path):
    """Try downloading a path-like candidate from all gateways."""
    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        return True
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    for gw in IPFS_GATEWAYS:
        url = f"{gw}{base}/{clean}"
        nb = stream_download(url, local_path, timeout=15, retries=1)
        if nb > 0:
            return True
        if nb == -1:
            continue
    return False


def _try_bare_candidate_first_gateway(base, asset_name, local_path, first_gw):
    """Try downloading a bare filename from the first gateway only."""
    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        return False  # already exists, don't count
    url = f"{first_gw}{base}/{asset_name}"
    nbytes = stream_download(url, local_path, timeout=10, retries=1)
    return nbytes > 0


@timed('assets.download_js_runtime_assets')
def download_js_runtime_assets(backup_path, ipfs_cid):
    """Scan JS files in backup folder for asset filenames and download from IPFS.

    Downloads path-like candidates (high confidence) and bare filenames in parallel.
    """
    base = ipfs_cid.split('?')[0].rstrip('/')
    candidates = collect_js_asset_candidates(backup_path)
    if not candidates:
        return 0

    gateway = find_working_gateway(ipfs_cid)
    if not gateway:
        return 0

    path_candidates = sorted([c for c in candidates if '/' in c])
    bare_candidates = sorted([c for c in candidates if '/' not in c])

    fetched = 0

    # Path-like candidates (parallel)
    if path_candidates:
        tasks = [
            (c.lstrip('./'), os.path.join(backup_path, c.lstrip('./').replace('/', os.sep)))
            for c in path_candidates
        ]
        with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
            futures = [
                ex.submit(_try_path_candidate_all_gateways, base, clean, local_path)
                for clean, local_path in tasks
            ]
            for fut in as_completed(futures):
                try:
                    if fut.result():
                        fetched += 1
                except Exception:
                    pass

    # Bare filenames — first gateway only (parallel)
    first_gw = IPFS_GATEWAYS[0] if IPFS_GATEWAYS else None
    if first_gw and bare_candidates:
        tasks = [
            (name, os.path.join(backup_path, name))
            for name in bare_candidates
        ]
        with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
            futures = [
                ex.submit(_try_bare_candidate_first_gateway, base, name, local_path, first_gw)
                for name, local_path in tasks
            ]
            for fut in as_completed(futures):
                try:
                    if fut.result():
                        fetched += 1
                except Exception:
                    pass

    return fetched


@timed('assets.download_manifest_assets')
def download_manifest_assets(backup_path, ipfs_cid, on_progress=None):
    """Scan all .json files in backup_path for asset-looking paths and fetch missing ones.

    Designed for manifest files like sprites.json that list dozens or hundreds of
    sibling assets ({"src": "BC/T_30x30.png"}). Runs after initial asset download
    and JS scanning so manifests that were pulled in by earlier passes get
    followed here.

    Paths are resolved relative to the manifest's own directory. Returns count
    of newly downloaded assets.
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    base = ipfs_cid.split('?')[0].rstrip('/')

    manifest_paths = []
    backup_abs = os.path.abspath(backup_path)
    for root, dirs, files in os.walk(backup_path):
        for fname in files:
            if not fname.lower().endswith('.json'):
                continue
            # Skip our own metadata/management files — they're not asset manifests
            if fname in ('metadata.json', 'token_uri.json', 'ipfs_manifest.json'):
                continue
            full = os.path.join(root, fname)
            rel_posix = os.path.relpath(full, backup_abs).replace(os.sep, '/')
            manifest_paths.append((full, rel_posix))

    if not manifest_paths:
        return 0

    to_fetch = []
    seen = set()
    for full, rel_posix in manifest_paths:
        try:
            with open(full, 'rb') as f:
                data = f.read()
        except Exception:
            continue
        paths = _extract_json_asset_paths(data)
        if not paths:
            continue

        parent_dir = os.path.dirname(rel_posix)
        for p in paths:
            if '${' in p or '{{' in p:
                continue
            p_norm = p.replace('\\', '/').lstrip('./')
            if '..' in p_norm.split('/'):
                continue
            joined = f"{parent_dir}/{p_norm}" if parent_dir else p_norm
            while '//' in joined:
                joined = joined.replace('//', '/')

            if joined in seen:
                continue
            seen.add(joined)

            local = os.path.join(backup_path, joined.replace('/', os.sep))
            if os.path.isfile(local) and os.path.getsize(local) > 0:
                continue
            to_fetch.append(joined)

    if not to_fetch:
        return 0

    log(f"  Found {len(to_fetch)} manifest-referenced asset(s) to fetch")
    fetched = 0
    with ThreadPoolExecutor(max_workers=ASSET_DOWNLOAD_WORKERS) as ex:
        futures = {
            ex.submit(_download_single_ipfs_asset, base, clean, backup_path): clean
            for clean in to_fetch
        }
        for fut in as_completed(futures):
            try:
                if fut.result():
                    fetched += 1
            except Exception:
                pass

    return fetched
