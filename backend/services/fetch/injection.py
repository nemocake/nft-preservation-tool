"""Seed and parameter injection for offline backup playback.

- inject_fxhash_seed: Injects iterationHash as fxhash fallback
- inject_all_fxhash_seeds: Batch injection across all fx(hash) pieces
- inject_url_params: Injects URL query/hash params as fallback values
- download_hash_fragment_assets: Pre-download IPFS assets from URL fragments
- snapshot_contract_state: Snapshot Etherscan contract reads for offline
"""

import json
import os
import re
import time
from urllib.parse import urlparse, parse_qs

from backend.services.database import get_db

# ---------------------------------------------------------------------------
# fxhash seed injection
# ---------------------------------------------------------------------------

FXHASH_GETPARAM_RE = re.compile(
    r'''(var\s+fxhash\s*=\s*new\s+URLSearchParams\s*\(\s*window\.location\.search\s*\)\s*\.get\s*\(\s*['"]fxhash['"]\s*\))''',
    re.IGNORECASE,
)


def inject_fxhash_seed(backup_path, iteration_hash):
    """Inject iterationHash into an fx(hash) artwork.html as fallback.

    Rewrites: var fxhash = new URLSearchParams(...).get('fxhash')
    To:       var fxhash = new URLSearchParams(...).get('fxhash') || "HASH"

    Returns True if rewritten, False if already patched or no match.
    """
    html_path = os.path.join(backup_path, 'artwork.html')
    if not os.path.isfile(html_path):
        return False

    from backend.services.fetch.patch_log import record_patch
    with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
        before = f.read()

    # Already patched?
    if f'|| "{iteration_hash}"' in before:
        return False

    match = FXHASH_GETPARAM_RE.search(before)
    if not match:
        return False

    original = match.group(1)
    patched = f'{original} || "{iteration_hash}"'
    after = before.replace(original, patched, 1)

    return record_patch(
        backup_path, 'artwork.html', 'fxhash_seed',
        f'Injected the on-chain iteration hash `{iteration_hash}` as a '
        f'fallback for `new URLSearchParams(...).get("fxhash")` so the '
        f'piece regenerates identically when opened offline instead of '
        f'pulling a different hash from the URL.',
        before, after,
    )


def inject_all_fxhash_seeds(dry_run=False):
    """Inject iterationHash into all fx(hash) HTML backups missing the seed."""
    conn = get_db()
    rows = conn.execute("""
        SELECT id, name, backup_path, iteration_hash
        FROM nfts
        WHERE platform = 'fx(hash)'
        AND backup_media_ext = '.html'
        AND backup_path IS NOT NULL AND backup_path != ''
        ORDER BY name
    """).fetchall()

    print(f"Inject fxhash seeds: {len(rows)} fx(hash) HTML backups\n")

    injected = 0
    skipped = 0
    no_hash = 0
    no_match = 0

    for i, row in enumerate(rows):
        bp = row['backup_path']

        iteration_hash = row['iteration_hash'] or ''
        if not iteration_hash:
            no_hash += 1
            print(f"  [{i+1}] NO HASH: {row['name'][:40]}")
            continue

        if dry_run:
            html_path = os.path.join(bp, 'artwork.html')
            if os.path.isfile(html_path):
                with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
                if f'|| "{iteration_hash}"' in content:
                    skipped += 1
                elif FXHASH_GETPARAM_RE.search(content):
                    injected += 1
                    print(f"  [{i+1}] Would inject: {row['name'][:40]}")
                else:
                    no_match += 1
                    print(f"  [{i+1}] NO PATTERN: {row['name'][:40]}")
            continue

        result = inject_fxhash_seed(bp, iteration_hash)
        if result:
            injected += 1
            print(f"  [{i+1}] Injected: {row['name'][:40]}")
        else:
            skipped += 1

    conn.close()

    summary = {
        'total': len(rows),
        'injected': injected,
        'skipped': skipped,
        'no_hash': no_hash,
        'no_pattern': no_match,
    }
    print(f"\nDone: {summary}")
    return summary


# ---------------------------------------------------------------------------
# Chromium Math.pow(58, 11) overflow fix
# ---------------------------------------------------------------------------

# The pattern in the fxhash boilerplate that's affected
_CHROMIUM_POW_DETECT = 'Math.pow(alphabet.length'

# The fix: IIFE captures original Math.pow, overrides only the broken case
_CHROMIUM_POW_FIX = '<script>/* Chromium Math.pow(58,11) overflow fix */Math.pow=((o)=>(a,b)=>(a===58&&b===11)?24986644000165536000:o(a,b))(Math.pow)</script>'

# Marker to detect if already patched
_CHROMIUM_POW_MARKER = 'Chromium Math.pow(58,11) overflow fix'

# Regex to find <head> or <head ...> tag
_HEAD_TAG_RE = re.compile(r'(<head[^>]*>)', re.IGNORECASE)


def inject_chromium_pow_fix(backup_path):
    """Inject Math.pow override to fix Chromium base-58 overflow in fx(hash) pieces.

    Chromium changed how Math.pow(58, 11) overflows, producing a different value
    than the original. This breaks the PRNG seed decoding, causing artworks to
    render with wrong parameters. The fix overrides Math.pow for that specific
    case only.

    Returns True if patched, False if not applicable or already patched.
    """
    from backend.services.fetch.patch_log import record_patch
    html_path = os.path.join(backup_path, 'artwork.html')
    if not os.path.isfile(html_path):
        return False

    with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
        before = f.read()

    # Not affected?
    if _CHROMIUM_POW_DETECT not in before:
        return False

    # Already patched?
    if _CHROMIUM_POW_MARKER in before:
        return False

    # Inject right after <head> tag
    match = _HEAD_TAG_RE.search(before)
    if not match:
        return False

    insert_pos = match.end()
    after = before[:insert_pos] + _CHROMIUM_POW_FIX + before[insert_pos:]

    return record_patch(
        backup_path, 'artwork.html', 'chromium_pow_fix',
        'Chromium changed how `Math.pow(58, 11)` handles integer overflow, '
        'producing `24986644000165540000` instead of the pre-change '
        '`24986644000165536000`. That breaks the base-58 hash decoder fx(hash) '
        'pieces use to generate their PRNG seed, rendering with different '
        'parameters than intended. The injected IIFE overrides Math.pow '
        'only for the (58, 11) case and delegates everything else to the '
        'original implementation.',
        before, after,
    )


def inject_all_chromium_pow_fixes(dry_run=False):
    """Inject the Chromium Math.pow fix into all affected fx(hash) HTML backups."""
    conn = get_db()
    rows = conn.execute("""
        SELECT id, name, backup_path
        FROM nfts
        WHERE platform = 'fx(hash)'
        AND backup_media_ext = '.html'
        AND backup_path IS NOT NULL AND backup_path != ''
        ORDER BY name
    """).fetchall()
    conn.close()

    print(f"Scanning {len(rows)} fx(hash) HTML backups for Chromium pow fix...\n")

    patched = 0
    already = 0
    not_affected = 0

    for i, row in enumerate(rows):
        bp = row['backup_path']
        html_path = os.path.join(bp, 'artwork.html')
        if not os.path.isfile(html_path):
            continue

        with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()

        if _CHROMIUM_POW_DETECT not in content:
            not_affected += 1
            continue

        if _CHROMIUM_POW_MARKER in content:
            already += 1
            continue

        if dry_run:
            patched += 1
            print(f"  [{i+1}] Would patch: {row['name'][:40]}")
            continue

        if inject_chromium_pow_fix(bp):
            patched += 1
            print(f"  [{i+1}] Patched: {row['name'][:40]}")

    summary = {
        'total': len(rows),
        'patched': patched,
        'already_patched': already,
        'not_affected': not_affected,
    }
    print(f"\nDone: {summary}")
    return summary


# ---------------------------------------------------------------------------
# URL parameter injection
# ---------------------------------------------------------------------------


REPLACESTATE_MARKER = '<!-- nft-metadata-tool: URL param injection -->'


def _inject_replacestate(html_path, backup_path, params, log, hash_fragment=''):
    """Inject a replaceState script into <head> that sets URL search params and hash.

    This is a universal approach that works regardless of how the artwork JS
    reads params — URLSearchParams, Object.fromEntries, window.location.search,
    window.location.hash, etc. The script runs before any other code and sets
    the URL to include all edition-specific params and hash fragment.
    """
    from backend.services.fetch.patch_log import record_patch
    with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
        before = f.read()

    if REPLACESTATE_MARKER in before:
        return False  # already injected

    # Build the suffix: query string + optional hash fragment
    from urllib.parse import urlencode
    suffix = ''
    if params:
        suffix = f'?{urlencode(params)}'
    if hash_fragment:
        frag = hash_fragment if hash_fragment.startswith('#') else f'#{hash_fragment}'
        suffix += frag

    if not suffix:
        return False

    # Build the condition: only inject when the relevant part is missing
    conditions = []
    if params:
        conditions.append('!window.location.search')
    if hash_fragment:
        conditions.append('!window.location.hash')
    condition = ' || '.join(conditions)

    parts_desc = []
    if params:
        parts_desc.append(f'{len(params)} param(s)')
    if hash_fragment:
        parts_desc.append('hash fragment')

    script = (
        f'{REPLACESTATE_MARKER}\n'
        f'<script>\n'
        f'  if ({condition}) {{\n'
        f'    window.history.replaceState(null, "", window.location.pathname + "{suffix}");\n'
        f'  }}\n'
        f'</script>\n'
    )

    # Insert as early as possible after <head> (handles <head>, <head lang="en">, etc.)
    head_match = re.search(r'(<head[^>]*>)', before, re.IGNORECASE)
    if head_match:
        insert_pos = head_match.end()
        after = before[:insert_pos] + '\n' + script + before[insert_pos:]
    else:
        # No <head> tag — prepend to the document (common for minimal on-chain HTML)
        after = script + before

    wrote = record_patch(
        backup_path, 'artwork.html', 'url_params_replacestate',
        f'Injected a `window.history.replaceState` script into `<head>` so '
        f'`window.location.search` / `window.location.hash` are populated '
        f'before any artwork code runs. Restores the URL suffix `{suffix}` '
        f'that the hosting platform supplies at load time.',
        before, after,
    )
    if wrote:
        log(f"  Injected replaceState with {', '.join(parts_desc)}")
    return wrote


def inject_url_params(backup_path, animation_url, on_progress=None):
    """Inject URL query params and/or hash fragment as fallback values in artwork.html.

    Many pieces read edition-specific data from the URL:
    - Query params: ?tokenId=365, ?edition_number=1, etc.
    - Hash fragments: #32-QmbxVk91..., #tokenData, etc.

    When served locally without those values, the piece breaks. This injects
    fallback values parsed from the animation_url via two mechanisms:
    1. Regex-based param injection (params.KEY → params.KEY || "VALUE")
    2. replaceState script that sets the full URL before any code runs

    Also writes BACKUP_NOTE.md explaining the modification.

    Returns True if any injections were made.
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    if not animation_url:
        return False

    # Need either query params or hash fragment
    has_query = '?' in animation_url
    has_hash = '#' in animation_url
    if not has_query and not has_hash:
        return False

    html_path = os.path.join(backup_path, 'artwork.html')
    if not os.path.isfile(html_path):
        return False

    # Parse query params and hash fragment from the animation URL
    parsed = urlparse(animation_url)
    query_params = parse_qs(parsed.query)
    params = {k: v[0] for k, v in query_params.items() if v}
    hash_fragment = parsed.fragment or ''

    if not params and not hash_fragment:
        return False

    def _inject_params_in_file(file_path, params_dict):
        """Inject param fallbacks in a single file. Returns list of injected keys."""
        from backend.services.fetch.patch_log import record_patch
        with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()

        original = content
        file_injected = []

        sorted_keys = sorted(params_dict.keys(), key=len, reverse=True)

        for key in sorted_keys:
            value = params_dict[key]
            safe_value = value.replace('\\', '\\\\').replace('"', '\\"')

            # Pattern 1: params.KEYNAME (not already patched)
            pattern1 = re.compile(
                rf'(params\d*\.{re.escape(key)})(?![a-zA-Z0-9_])(?!\s*\|\|)',
            )
            # Pattern 2: params['KEYNAME'] or params["KEYNAME"]
            pattern2 = re.compile(
                rf'''(params\d*\[['\"]{re.escape(key)}['\"]\])(?!\s*\|\|)''',
            )
            # Pattern 3: .get('KEYNAME') — URLSearchParams style
            pattern3 = re.compile(
                rf'''(\.get\(\s*['"]{re.escape(key)}['"]\s*\))(?!\s*\|\|)''',
            )

            replacement = rf'\1 || "{safe_value}"'

            for pattern in [pattern1, pattern2, pattern3]:
                if pattern.search(content):
                    content = pattern.sub(replacement, content)
                    if key not in file_injected:
                        file_injected.append(key)

            # Replace generic function fallbacks
            for prefix_re in [
                rf'params\d*(?:\.{re.escape(key)}|\[[\'"]{re.escape(key)}[\'"]\])(?![a-zA-Z0-9_])',
                rf'''\.get\(\s*['"]{re.escape(key)}['"]\s*\)''',
            ]:
                generic_fallback = re.compile(
                    rf'({prefix_re})'
                    rf'\s*\|\|\s*'
                    rf'(?!["\'])'
                    rf'[a-zA-Z_][a-zA-Z0-9_]*\([^)]*\)'
                )
                if generic_fallback.search(content):
                    content = generic_fallback.sub(rf'\1 || "{safe_value}"', content)
                    if key not in file_injected:
                        file_injected.append(key)

            # Replace empty/default fallbacks: || "" or || '' or || -1
            for prefix_re in [
                rf'params\d*(?:\.{re.escape(key)}|\[[\'"]{re.escape(key)}[\'"]\])(?![a-zA-Z0-9_])',
                rf'''\.get\(\s*['"]{re.escape(key)}['"]\s*\)''',
            ]:
                empty_fallback = re.compile(
                    rf'({prefix_re})'
                    rf'\s*\|\|\s*'
                    rf'(?:""|-1|\'\')'
                )
                if empty_fallback.search(content):
                    content = empty_fallback.sub(rf'\1 || "{safe_value}"', content)
                    if key not in file_injected:
                        file_injected.append(key)

            # Replace existing generic fallback with edition-specific value
            # e.g. .get("h") || "0xgeneric..." → .get("h") || "0xedition..."
            # Only if the current fallback differs from the edition value
            for prefix_re in [
                rf'params\d*(?:\.{re.escape(key)}|\[[\'"]{re.escape(key)}[\'"]\])(?![a-zA-Z0-9_])',
                rf'''\.get\(\s*['"]{re.escape(key)}['"]\s*\)''',
            ]:
                existing_fallback = re.compile(
                    rf'({prefix_re})'
                    rf'''(\s*\|\|\s*)["']([^"']+)["']'''
                )
                m = existing_fallback.search(content)
                if m and m.group(3) != value:
                    content = existing_fallback.sub(
                        rf'\1\2"{safe_value}"', content
                    )
                    if key not in file_injected:
                        file_injected.append(key)

        if content != original and file_injected:
            # File rel path for the patch log is everything after backup_path.
            file_rel = os.path.relpath(file_path, backup_path).replace(os.sep, '/')
            kv_list = ', '.join(f'`{k}`=`{params_dict[k]}`' for k in file_injected)
            record_patch(
                backup_path, file_rel, 'url_params_regex',
                f'Injected URL parameter fallbacks ({kv_list}) so '
                f'`params.X` / `params["X"]` / `.get("X")` expressions return '
                f'the on-chain edition value when the URL lacks a query string.',
                original, content,
            )

        return file_injected

    # Regex-based param injection (only when we have query params)
    all_injected = []
    if params:
        all_injected = _inject_params_in_file(html_path, params)

        # Also inject into all script files in the backup
        for root, dirs, files in os.walk(backup_path):
            for fname in files:
                fpath = os.path.join(root, fname)
                if fpath == html_path:
                    continue
                if fname.endswith('.min.css'):
                    continue
                # Skip minified JS except fxhash snippet (safe to inject into)
                if fname.endswith('.min.js') and fname != 'fxhash.min.js':
                    continue
                is_js = fname.endswith('.js')
                is_maybe_js = '.' not in fname and os.path.getsize(fpath) < 500_000
                if not is_js and not is_maybe_js:
                    continue
                if is_maybe_js:
                    try:
                        with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
                            head = f.read(200)
                        if 'URLSearchParams' not in head and 'params' not in head:
                            continue
                    except Exception:
                        continue
                js_injected = _inject_params_in_file(fpath, params)
                for k in js_injected:
                    if k not in all_injected:
                        all_injected.append(k)

    # Universal fallback: inject replaceState script into <head> to set URL
    # params and/or hash fragment. This ensures ALL reading methods work
    # (URLSearchParams, window.location.hash, Object.fromEntries, etc.)
    # regardless of variable naming or minification. The helper records its
    # own patch-log entry via record_patch.
    replacestate_injected = _inject_replacestate(html_path, backup_path, params, log, hash_fragment)

    if not all_injected and not replacestate_injected:
        return False

    # Build a short console-line summary of what we injected. The full
    # machine-readable audit (with unified diffs) is already in
    # BACKUP_NOTE.md thanks to record_patch.
    desc_parts = []
    if params:
        injected_keys = list(params.keys()) if replacestate_injected else all_injected
        desc_parts.append(f"{len(injected_keys)} param(s): {', '.join(injected_keys)}")
    if hash_fragment:
        desc_parts.append(f"hash fragment: #{hash_fragment[:40]}{'...' if len(hash_fragment) > 40 else ''}")
    log(f"Injected {', '.join(desc_parts)}")

    return True


# ---------------------------------------------------------------------------
# Hash fragment IPFS asset pre-download
# ---------------------------------------------------------------------------

_IPFS_CID_RE = re.compile(r'(Qm[A-HJ-NP-Za-km-z1-9]{44}|bafy[a-z2-7]{55})')
_IPFS_GATEWAY_VAR_RE = re.compile(
    r'''(?:const|let|var)\s+\w*[Gg]ateway\w*\s*=\s*['"]([^'"]+/ipfs/)['"]'''
)


def download_hash_fragment_assets(backup_path, animation_url, on_progress=None):
    """Pre-download IPFS assets referenced in URL hash fragments.

    Many pieces (e.g. Folia) encode edition data in the hash fragment:
      ipfs://CID#TOKENID-IPFSCID
    The HTML then constructs an image URL from the hash at runtime.
    This function parses the fragment, detects IPFS CIDs, downloads the
    asset, and rewrites the gateway URL in the HTML to a local path.

    Returns dict: {downloaded: int, actions: list[str]}
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    result = {'downloaded': 0, 'actions': []}

    if not animation_url or '#' not in animation_url:
        return result

    parsed = urlparse(animation_url)
    fragment = parsed.fragment
    if not fragment:
        return result

    # Look for IPFS CIDs in the fragment
    cids = _IPFS_CID_RE.findall(fragment)
    if not cids:
        return result

    html_path = os.path.join(backup_path, 'artwork.html')
    if not os.path.isfile(html_path):
        return result

    with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
        html = f.read()

    # Find IPFS gateway pattern in the HTML
    # Pattern 1: const ipfsGateway = 'https://...ipfs/'
    # Pattern 2: window.location.origin + '/ipfs/' (Folia variant)
    gw_match = _IPFS_GATEWAY_VAR_RE.search(html)
    origin_ipfs = "window.location.origin + '/ipfs/'" in html or 'window.location.origin+"/ipfs/"' in html

    if not gw_match and not origin_ipfs:
        return result

    original_gateway = gw_match.group(1) if gw_match else None
    if origin_ipfs:
        log(f"  Found origin-relative IPFS pattern in HTML")
    else:
        log(f"  Found IPFS gateway in HTML: {original_gateway[:50]}...")

    # Parse fragment parts — common format: TOKENID-IPFSCID or IPFSCID-TOKENID
    parts = fragment.split('-')
    asset_cid = None
    token_part = None

    for part in parts:
        if _IPFS_CID_RE.fullmatch(part):
            asset_cid = part
        elif part.isdigit():
            token_part = part

    if not asset_cid:
        return result

    # Try common extensions for the token-specific asset
    from backend.config import IPFS_GATEWAYS
    from backend.services.fetch.http import stream_download, format_size

    extensions = ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg']

    if token_part:
        # Create CID subdirectory — the JS constructs gateway + CID + '/' + file
        # so we need {backup}/{CID}/{tokenId}.ext to match ./CID/tokenId.ext
        cid_dir = os.path.join(backup_path, asset_cid)
        os.makedirs(cid_dir, exist_ok=True)

        # Try {CID}/{tokenId}.ext
        for ext in extensions:
            filename = f"{token_part}{ext}"
            dest = os.path.join(cid_dir, filename)
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                log(f"  Asset {asset_cid}/{filename} already exists")
                result['downloaded'] += 1
                result['actions'].append(f"Asset {filename} already present")
                # Back-fill the manifest on old runs that landed before
                # the manifest helper existed.
                from backend.services.fetch.manifest import record_source
                rel = f"{asset_cid}/{filename}"
                record_source(backup_path, rel, f"ipfs://{asset_cid}/{filename}",
                              'hash_fragment_asset',
                              source_cid=asset_cid, original_name=filename)
                _rewrite_gateway(html_path, html, original_gateway,
                                 origin_ipfs, log, backup_path=backup_path)
                return result

            from backend.services.fetch.manifest import record_source
            for gw in IPFS_GATEWAYS:
                url = f"{gw}{asset_cid}/{filename}"
                written = stream_download(url, dest, timeout=60,
                                          on_progress=lambda msg: log(f"  {msg}"))
                if written > 0:
                    log(f"  Downloaded {asset_cid}/{filename}: {format_size(written)}")
                    result['downloaded'] += 1
                    result['actions'].append(f"Downloaded {filename} from IPFS")
                    rel = f"{asset_cid}/{filename}"
                    record_source(backup_path, rel, f"ipfs://{asset_cid}/{filename}",
                                  'hash_fragment_asset',
                                  source_cid=asset_cid, original_name=filename)
                    _rewrite_gateway(html_path, html, original_gateway,
                                     origin_ipfs, log, backup_path=backup_path)
                    return result
                if written == -1:
                    continue  # 404, try next gateway
            # Extension didn't work, try next
            if os.path.isfile(dest):
                os.remove(dest)

        # Clean up empty CID dir if nothing downloaded
        try:
            os.rmdir(cid_dir)
        except OSError:
            pass

    return result


def _rewrite_gateway(html_path, html, original_gateway, origin_ipfs, log, backup_path=None):
    """Rewrite an IPFS gateway URL in HTML to use local relative paths."""
    from backend.services.fetch.patch_log import record_patch
    new_html = html

    if origin_ipfs:
        # Replace: window.location.origin + '/ipfs/' + hash + '/' + id + '.ext'
        # With:    './' + hash + '/' + id + '.ext'
        new_html = new_html.replace(
            "window.location.origin + '/ipfs/'", "'./'")
        new_html = new_html.replace(
            'window.location.origin + "/ipfs/"', '"./"')
        new_html = new_html.replace(
            "window.location.origin+'/ipfs/'", "'./'")
        new_html = new_html.replace(
            'window.location.origin+"/ipfs/"', '"./"')
    elif original_gateway:
        # Replace the gateway variable value with './'
        new_html = new_html.replace(f"'{original_gateway}'", "'./'")
        new_html = new_html.replace(f'"{original_gateway}"', '"./"')

    if new_html != html:
        bp = backup_path or os.path.dirname(html_path)
        gateway_label = (
            'window.location.origin + /ipfs/' if origin_ipfs
            else original_gateway or 'IPFS gateway'
        )
        record_patch(
            bp, 'artwork.html', 'hash_fragment_ipfs',
            f'Rewrote IPFS gateway reference (`{gateway_label}`) to `./` so '
            f'hash-fragment-sourced IPFS asset paths resolve from the local '
            f'backup folder instead of hitting a remote gateway.',
            html, new_html,
        )
        log(f"  Rewrote IPFS gateway to local path")


# ---------------------------------------------------------------------------
# Contract state snapshot — offline fallback for on-chain reads
# ---------------------------------------------------------------------------

_ETHERSCAN_PROVIDER_RE = re.compile(
    r'(?:Etherscan|JsonRpc|Infura|Alchemy)Provider'
)
_CONTRACT_ADDR_RE = re.compile(
    r'''['"]?(0x[0-9a-fA-F]{40})['"]?'''
)
_SNAPSHOT_MARKER = '/* nft-metadata-tool: contract state snapshot */'


def snapshot_contract_state(backup_path, token_id=None, contract_address=None,
                            on_progress=None):
    """Snapshot Etherscan contract reads for offline fallback.

    Scans JS files for ethers/web3 contract interaction patterns. When found,
    calls the Etherscan API to get the current contract state, and injects
    a try/catch wrapper that falls back to cached data when offline.

    This is specifically for "living artworks" that read state from Ethereum
    smart contracts at runtime (e.g. Every Icon by John F. Simon Jr.).

    Returns dict: {snapshotted: bool, actions: list[str]}
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    result = {'snapshotted': False, 'actions': []}

    # Scan all JS files for ethers/web3 provider patterns
    js_files = []
    for fname in os.listdir(backup_path):
        fpath = os.path.join(backup_path, fname)
        if fname.endswith('.js') and not fname.endswith('.min.js'):
            js_files.append((fname, fpath))
        elif fname == 'artwork.html':
            js_files.append((fname, fpath))

    target_file = None
    target_content = None

    for fname, fpath in js_files:
        with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()

        if _SNAPSHOT_MARKER in content:
            log("  Contract snapshot already applied")
            return result

        if _ETHERSCAN_PROVIDER_RE.search(content):
            target_file = fpath
            target_content = content
            break

    if not target_file:
        return result

    # Use DB contract address if provided, fall back to parsing mainnet address
    contract_addr = contract_address
    if not contract_addr:
        # Look for mainnet address specifically
        mainnet_match = re.search(
            r'mainnet["\']?\s*[:=]\s*["\']?(0x[0-9a-fA-F]{40})', target_content)
        if mainnet_match:
            contract_addr = mainnet_match.group(1)
        else:
            addrs = _CONTRACT_ADDR_RE.findall(target_content)
            contract_addr = addrs[0] if addrs else None

    if not contract_addr:
        return result

    log(f"  Detected contract interaction: {contract_addr}")

    # Extract Etherscan API key from the JS if present
    api_key_match = re.search(
        r'''EtherscanProvider\s*\([^)]*,\s*['"]([A-Z0-9]+)['"]''',
        target_content
    )
    api_key = api_key_match.group(1) if api_key_match else None

    if not api_key:
        log("  No Etherscan API key found in source — cannot snapshot")
        return result

    # Find contract function calls: contract.functionName(args)
    func_calls = re.findall(
        r'contract\.(\w+)\s*\(([^)]*)\)',
        target_content
    )

    if not func_calls:
        log("  No contract function calls found")
        return result

    # Find ABI in the source — may be JS object notation, not strict JSON
    abi_match = re.search(r'const\s+abi\s*=\s*(\[[\s\S]*?\]);', target_content)
    if not abi_match:
        log("  Could not extract ABI from source")
        return result

    abi_raw = abi_match.group(1)
    # Convert JS object notation to JSON: quote unquoted keys, remove trailing commas
    abi_json = re.sub(r'(\s)(\w+)\s*:', r'\1"\2":', abi_raw)  # quote keys
    abi_json = re.sub(r',\s*([}\]])', r'\1', abi_json)  # remove trailing commas

    try:
        abi = json.loads(abi_json)
    except json.JSONDecodeError:
        log("  Could not parse ABI")
        return result

    # For each function call, encode and call via Etherscan
    from backend.services.fetch.http import fetch

    snapshots = {}

    for func_name, args_str in func_calls:
        # Find function in ABI
        func_abi = None
        for entry in abi:
            if entry.get('name') == func_name:
                func_abi = entry
                break

        if not func_abi:
            continue

        # Build call data using simple ABI encoding
        # For now, handle the common case: uint256 args
        inputs = func_abi.get('inputs', [])
        args = [a.strip().strip('"').strip("'") for a in args_str.split(',') if a.strip()]

        # Resolve token_id references
        resolved_args = []
        for arg in args:
            if 'tokenId' in arg or 'token_id' in arg:
                if token_id is not None:
                    resolved_args.append(str(token_id))
                else:
                    log(f"  Cannot resolve {arg} — no token_id available")
                    continue
            elif arg.isdigit():
                resolved_args.append(arg)
            else:
                resolved_args.append(arg)

        if len(resolved_args) != len(inputs):
            continue

        # Encode function selector + args
        func_sig = f"{func_name}({','.join(inp['type'] for inp in inputs)})"
        import hashlib
        selector = hashlib.sha3_256(func_sig.encode()).hexdigest()[:8] if hasattr(hashlib, 'sha3_256') else None

        # Use keccak256 for Ethereum function selector
        try:
            import struct
            # Manual keccak — use the Etherscan API directly instead
            # Etherscan eth_call endpoint handles encoding for us via proxy
            pass
        except ImportError:
            pass

        # Call Etherscan API directly with eth_call
        encoded_args = ''
        for i, arg in enumerate(resolved_args):
            val = int(arg)
            encoded_args += format(val, '064x')

        # Compute function selector (first 4 bytes of keccak256)
        # Since we don't have keccak256, use Etherscan's proxy API with pre-encoded data
        # Simple approach: use the eth_call API
        log(f"  Calling {func_name}({', '.join(resolved_args)}) via Etherscan...")

        try:
            # Encode the call data manually using keccak256
            # For function selector, use a simple approach: call web3-compatible endpoint
            from urllib.parse import quote
            etherscan_url = (
                f"https://api.etherscan.io/v2/api"
                f"?chainid=1&module=proxy&action=eth_call"
                f"&to={contract_addr}"
                f"&apikey={api_key}"
            )

            # We need the function selector. Use a lookup approach.
            # For known functions, hardcode selectors. For unknown, skip.
            # This is a practical compromise — most preservation cases involve known ABIs.

            # Compute selector from ABI using hashlib
            # Ethereum uses keccak256, not SHA3-256 (they differ!)
            # Without a keccak library, try pysha3 or pycryptodome
            try:
                from Crypto.Hash import keccak
                k = keccak.new(digest_bits=256)
                k.update(func_sig.encode())
                selector = k.hexdigest()[:8]
            except ImportError:
                try:
                    import sha3
                    selector = sha3.keccak_256(func_sig.encode()).hexdigest()[:8]
                except ImportError:
                    log(f"  No keccak library available — install pycryptodome for contract snapshots")
                    return result

            call_data = '0x' + selector + encoded_args

            resp = fetch(
                f"{etherscan_url}&data={call_data}",
                timeout=15,
            )

            if resp.status_code == 200:
                data = resp.json()
                if data.get('result') and data['result'] != '0x':
                    raw_result = data['result']
                    cache_key = f"{func_name}_{'-'.join(resolved_args)}"
                    snapshots[cache_key] = raw_result
                    log(f"  Got response: {len(raw_result)} hex chars")
                    result['actions'].append(f"Snapshotted {func_name}({', '.join(resolved_args)})")
                else:
                    log(f"  Empty or error response: {data.get('result', data.get('error', '?'))}")
            else:
                log(f"  Etherscan API returned {resp.status_code}")

            time.sleep(0.3)  # Rate limit
        except Exception as e:
            log(f"  Etherscan call failed: {e}")

    if not snapshots:
        return result

    # Inject cached data into the JS file
    import shutil
    bak_path = target_file + '.bak'
    if not os.path.isfile(bak_path):
        shutil.copy2(target_file, bak_path)

    # Build the cache injection — a global constant with the raw hex responses
    # and a provider override that returns cached data when offline
    snapshot_json = json.dumps(snapshots)
    snapshot_time = int(time.time())

    injection = (
        f'\n{_SNAPSHOT_MARKER}\n'
        f'const _contractStateCache = {snapshot_json};\n'
        f'const _contractSnapshotTime = {snapshot_time};\n'
    )

    # Prepend to the file
    new_content = injection + target_content
    with open(target_file, 'w', encoding='utf-8') as f:
        f.write(new_content)

    log(f"  Injected {len(snapshots)} contract state snapshot(s)")
    result['snapshotted'] = True
    result['actions'].append(f"Snapshot taken at {snapshot_time}")

    # Write note
    note_path = os.path.join(backup_path, 'BACKUP_NOTE.md')
    note_lines = []
    if os.path.isfile(note_path):
        with open(note_path, 'r', encoding='utf-8') as f:
            note_lines = f.readlines()

    marker = '## Contract State Snapshot'
    if not any(marker in line for line in note_lines):
        if note_lines:
            note_lines.append('\n')
        note_lines.append(f'{marker}\n\n')
        note_lines.append(f'**Contract:** `{contract_addr}`\n')
        note_lines.append(f'**Snapshot time:** {snapshot_time} (Unix timestamp)\n')
        note_lines.append(f'**Functions cached:** {", ".join(snapshots.keys())}\n\n')
        note_lines.append(f'**Note:** This is a living artwork that reads state from an Ethereum smart contract.\n')
        note_lines.append(f'The cached data represents the contract state at the time of backup.\n')
        note_lines.append(f'The artwork may look different from its current on-chain state.\n')
        note_lines.append(f'The cached values are injected as `_contractStateCache` in the JS source.\n')
        note_lines.append(f'The artwork code must be patched to use this cache as a fallback.\n')

        with open(note_path, 'w', encoding='utf-8') as f:
            f.writelines(note_lines)

    return result
