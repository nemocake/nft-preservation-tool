"""Unified HTTP layer for the fetch pipeline.

Provides fetch(), stream_download(), head_probe(), and download_to_cache()
with Arweave TLS workaround (curl subprocess on Windows) and a consistent
User-Agent.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from io import BytesIO

import requests

from backend.services.fetch.metrics import timed, count

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'

# ---------------------------------------------------------------------------
# Arweave TLS workaround — Python's requests/urllib3 take 70-140s to connect
# to arweave.net on Windows due to TLS negotiation issues. curl works in <1s.
# On macOS/Linux, requests connects to arweave.net fine, so we skip the
# subprocess hop entirely unless the user explicitly opts in with
# FORCE_CURL_ARWEAVE=1 (useful for testing the curl path cross-platform).
# ---------------------------------------------------------------------------

_original_requests_get = requests.get
_original_requests_head = requests.head

_USE_CURL_FOR_ARWEAVE = (
    (sys.platform == 'win32' or os.environ.get('FORCE_CURL_ARWEAVE') == '1')
    and shutil.which('curl') is not None
)


def is_arweave(url):
    """Check if a URL points to Arweave."""
    return isinstance(url, str) and ('arweave.net/' in url or url.startswith('ar://'))


def curl_get(url, timeout=30, **kwargs):
    """Fetch a URL via curl, returning a requests.Response-compatible object."""
    tmp_header = None
    try:
        tmp_header = tempfile.NamedTemporaryFile(delete=False, suffix='.txt')
        tmp_header.close()

        result = subprocess.run(
            ['curl', '-s', '-L', '-m', str(timeout),
             '-D', tmp_header.name, url],
            capture_output=True, timeout=timeout + 10,
        )
        body = result.stdout

        status_code = 200
        headers = {}
        try:
            with open(tmp_header.name, 'r', encoding='utf-8', errors='replace') as f:
                header_text = f.read()
            blocks = re.split(r'\r?\n\r?\n', header_text.strip())
            last_block = blocks[-1] if blocks else ''
            for line in last_block.split('\n'):
                line = line.strip()
                if line.startswith('HTTP/'):
                    parts = line.split(' ', 2)
                    if len(parts) >= 2:
                        try:
                            status_code = int(parts[1])
                        except ValueError:
                            pass
                elif ':' in line:
                    k, v = line.split(':', 1)
                    headers[k.strip()] = v.strip()
        except Exception:
            pass

        resp = requests.models.Response()
        resp.status_code = status_code
        resp._content = body
        resp.headers.update(headers)
        resp.encoding = 'utf-8'
        resp.raw = BytesIO(body)
        return resp
    except Exception:
        resp = requests.models.Response()
        resp.status_code = 0
        resp._content = b''
        resp.raw = BytesIO(b'')
        return resp
    finally:
        if tmp_header and os.path.isfile(tmp_header.name):
            try:
                os.unlink(tmp_header.name)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Core HTTP functions
# ---------------------------------------------------------------------------

@timed('http.fetch')
def fetch(url, **kwargs):
    """Smart HTTP GET — routes Arweave through curl, everything else through requests.

    Drop-in replacement for requests.get().
    """
    if 'headers' not in kwargs:
        kwargs['headers'] = {'User-Agent': UA}
    elif 'User-Agent' not in kwargs['headers']:
        kwargs['headers']['User-Agent'] = UA

    if is_arweave(url) and _USE_CURL_FOR_ARWEAVE:
        count('http.arweave_fetch')
        return curl_get(url, timeout=kwargs.pop('timeout', 30), **kwargs)
    return _original_requests_get(url, **kwargs)


def head(url, **kwargs):
    """Smart HTTP HEAD — routes Arweave through curl on Windows for TLS perf."""
    if 'headers' not in kwargs:
        kwargs['headers'] = {'User-Agent': UA}

    if is_arweave(url) and _USE_CURL_FOR_ARWEAVE:
        return curl_get(url, timeout=kwargs.pop('timeout', 10), **kwargs)
    return _original_requests_head(url, **kwargs)


def head_probe(url, timeout=3):
    """Quick HEAD request to check if a URL exists. Returns True/False."""
    try:
        resp = head(url, timeout=timeout, allow_redirects=True)
        return resp.status_code == 200
    except Exception:
        return False


def format_size(nbytes):
    """Human-readable file size."""
    if nbytes < 1024:
        return f"{nbytes} B"
    if nbytes < 1024 * 1024:
        return f"{nbytes / 1024:.1f} KB"
    return f"{nbytes / (1024 * 1024):.1f} MB"


@timed('http.stream_download')
def stream_download(url, dest_path, timeout=60, retries=2, on_progress=None):
    """Stream-download a file with retry and progress reporting.

    Returns the number of bytes written, 0 on failure, or -1 on definitive
    404/403 (caller should not retry with other gateways).
    """
    for attempt in range(1, retries + 1):
        try:
            with fetch(url, timeout=timeout, stream=True) as resp:
                if resp.status_code in (404, 403, 410):
                    count('http.download_404')
                    return -1
                if resp.status_code != 200:
                    if on_progress:
                        on_progress(f"  HTTP {resp.status_code} (attempt {attempt}/{retries})")
                    continue

                total = int(resp.headers.get('Content-Length', 0))
                written = 0
                fname = os.path.basename(dest_path)

                with open(dest_path, 'wb') as f:
                    for chunk in resp.iter_content(chunk_size=256 * 1024):
                        f.write(chunk)
                        written += len(chunk)
                        if on_progress and total > 500_000:
                            pct = f" ({written * 100 // total}%)" if total else ""
                            on_progress(f"  {fname}: {format_size(written)}{pct}")

                if written > 0:
                    count('http.download_ok')
                    return written

        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            count('http.download_retry')
            if on_progress:
                on_progress(f"  {os.path.basename(dest_path)}: retry {attempt}/{retries} ({type(e).__name__})")
            time.sleep(1 * attempt)
        except Exception as e:
            count('http.download_error')
            if on_progress:
                on_progress(f"  {os.path.basename(dest_path)}: failed ({e})")
            break

    # Clean up partial file on failure
    if os.path.isfile(dest_path):
        try:
            os.remove(dest_path)
        except OSError:
            pass
    return 0


def download_to_cache(url, cache_dir, url_to_local_name_fn, cache_key_fn):
    """Download a JS/CSS file to the shared cache. Returns local path or None.

    url_to_local_name_fn(url) -> filename
    cache_key_fn(url) -> subdirectory name
    """
    os.makedirs(cache_dir, exist_ok=True)
    key = cache_key_fn(url)
    filename = url_to_local_name_fn(url)
    key_dir = os.path.join(cache_dir, key)
    os.makedirs(key_dir, exist_ok=True)
    cached_path = os.path.join(key_dir, filename)

    if os.path.isfile(cached_path) and os.path.getsize(cached_path) > 0:
        return cached_path

    try:
        resp = fetch(url, timeout=30)
        if resp.status_code == 200 and len(resp.content) > 100:
            with open(cached_path, 'wb') as f:
                f.write(resp.content)
            count('http.cache_hit_new')
            return cached_path
    except Exception as e:
        print(f"    Failed to download {url}: {e}")
    return None
