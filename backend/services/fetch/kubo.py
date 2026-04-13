"""Kubo (IPFS) rescue tool — fetch content directly from the IPFS network.

Optional tool for retrieving IPFS-hosted content that public gateways
can no longer serve. Requires Kubo installed and daemon running.

Install Kubo: https://docs.ipfs.tech/install/
After install:  ipfs init && ipfs daemon
"""

import os
import shutil
import subprocess
import time

from backend.services.backup_download import resolve_ipfs_cid
from backend.services.database import get_db, row_to_dict


# ---------------------------------------------------------------------------
# Kubo status check
# ---------------------------------------------------------------------------

def check_kubo():
    """Check if Kubo/IPFS is installed and the daemon is running.

    Returns dict with: installed, daemon_running, version, peers, message
    """
    result = {
        'installed': False,
        'daemon_running': False,
        'version': None,
        'peers': 0,
        'message': '',
    }

    # Check binary exists
    ipfs_bin = shutil.which('ipfs')
    if not ipfs_bin:
        result['message'] = (
            "Kubo (IPFS) is not installed.\n\n"
            "This tool requires a local IPFS node to retrieve content that\n"
            "public gateways can no longer serve.\n\n"
            "Install Kubo: https://docs.ipfs.tech/install/\n"
            "After install:  ipfs init && ipfs daemon"
        )
        return result

    # Get version
    try:
        proc = subprocess.run(
            ['ipfs', 'version'],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0:
            result['installed'] = True
            result['version'] = proc.stdout.strip()
    except Exception:
        result['message'] = "Kubo binary found but failed to get version."
        return result

    # Check if daemon is running
    try:
        proc = subprocess.run(
            ['ipfs', 'swarm', 'peers'],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0:
            peers = [p for p in proc.stdout.strip().split('\n') if p]
            result['daemon_running'] = True
            result['peers'] = len(peers)
            result['message'] = f"{result['version']} — daemon running ({len(peers)} peers)"
        else:
            result['message'] = (
                f"{result['version']} — daemon not running.\n"
                "Start it with:  ipfs daemon"
            )
    except subprocess.TimeoutExpired:
        result['message'] = (
            f"{result['version']} — daemon not responding (timeout).\n"
            "Start it with:  ipfs daemon"
        )
    except Exception as e:
        result['message'] = f"{result['version']} — error checking daemon: {e}"

    return result


def _require_kubo():
    """Check Kubo is ready, print message and return False if not."""
    status = check_kubo()
    if not status['installed'] or not status['daemon_running']:
        print(status['message'])
        return False
    print(f"  {status['message']}")
    return True


# ---------------------------------------------------------------------------
# Core fetch functions
# ---------------------------------------------------------------------------

def kubo_cat(cid, timeout=120):
    """Fetch CID content to memory via Kubo.

    Returns bytes or None.
    """
    clean_cid = cid.split('?')[0].rstrip('/')
    try:
        proc = subprocess.run(
            ['ipfs', 'cat', clean_cid],
            capture_output=True, timeout=timeout + 10,
        )
        if proc.returncode == 0 and len(proc.stdout) > 0:
            return proc.stdout
    except subprocess.TimeoutExpired:
        print(f"  Timeout after {timeout}s fetching {clean_cid[:30]}...")
    except Exception as e:
        print(f"  Error: {e}")
    return None


def kubo_get(cid, output_path, timeout=120):
    """Fetch a CID (file or directory) to a local path via Kubo.

    Returns dict: { ok, bytes, elapsed, message }
    """
    clean_cid = cid.split('?')[0].rstrip('/')
    start = time.time()

    try:
        proc = subprocess.run(
            ['ipfs', 'get', clean_cid, '-o', output_path],
            capture_output=True, text=True, timeout=timeout + 10,
        )
        elapsed = time.time() - start

        if proc.returncode == 0 and os.path.exists(output_path):
            if os.path.isfile(output_path):
                size = os.path.getsize(output_path)
            else:
                size = sum(
                    os.path.getsize(os.path.join(r, f))
                    for r, _, files in os.walk(output_path) for f in files
                )
            return {
                'ok': True, 'bytes': size, 'elapsed': elapsed,
                'message': f"Fetched {_fmt_size(size)} in {elapsed:.1f}s",
            }
        else:
            return {
                'ok': False, 'bytes': 0, 'elapsed': elapsed,
                'message': proc.stderr.strip() or 'Unknown error',
            }
    except subprocess.TimeoutExpired:
        return {
            'ok': False, 'bytes': 0, 'elapsed': time.time() - start,
            'message': f'Timeout after {timeout}s',
        }
    except Exception as e:
        return {
            'ok': False, 'bytes': 0, 'elapsed': time.time() - start,
            'message': str(e),
        }


# ---------------------------------------------------------------------------
# Format detection (matches pipeline.py thumbnail logic)
# ---------------------------------------------------------------------------

def _detect_ext(data):
    """Detect image format from content bytes. Returns extension like '.png'."""
    if data[:4] == b'\x89PNG':
        return '.png'
    if data[:2] == b'\xff\xd8':
        return '.jpg'
    if data[:4] == b'GIF8':
        return '.gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if b'<svg' in data[:500]:
        return '.svg'
    return '.png'


def _fmt_size(n):
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


# ---------------------------------------------------------------------------
# Rescue commands
# ---------------------------------------------------------------------------

def cmd_kubo_check():
    """Print Kubo installation and daemon status."""
    status = check_kubo()
    print(status['message'])


def cmd_kubo_fetch(cid, output_path=None):
    """Fetch a raw CID to a file."""
    if not _require_kubo():
        return

    if not output_path:
        # Default: save to current dir using CID as filename
        output_path = cid.split('?')[0].split('/')[-1]

    print(f"  Fetching {cid[:40]}...")
    result = kubo_get(cid, output_path)
    print(f"  {result['message']}")
    if result['ok']:
        print(f"  Saved to: {output_path}")


def cmd_kubo_rescue(item_id, media_type='thumb'):
    """Rescue missing media for a specific item by ID."""
    if not _require_kubo():
        return

    conn = get_db()
    try:
        row = conn.execute("""
            SELECT id, name, artist, backup_path, metadata_image,
                   metadata_animation_url, medium, platform
            FROM nfts WHERE id = ?
        """, (item_id,)).fetchone()
    finally:
        conn.close()

    if not row:
        print(f"  Item {item_id} not found")
        return

    item = row_to_dict(row)
    print(f"  {item['name']} — {item['artist']} ({item['platform']})")

    backup_path = item.get('backup_path')
    if not backup_path or not os.path.isdir(backup_path):
        print(f"  No backup folder found at: {backup_path}")
        return

    # Determine which URL to fetch
    if media_type == 'thumb':
        url = item.get('metadata_image') or ''
    elif media_type == 'art':
        url = item.get('metadata_animation_url') or ''
    else:
        print(f"  Unknown type: {media_type}. Use 'thumb' or 'art'.")
        return

    if not url:
        print(f"  No {media_type} URL in metadata")
        return

    cid = resolve_ipfs_cid(url)
    if not cid:
        print(f"  URL is not IPFS: {url[:60]}")
        return

    print(f"  CID: {cid[:50]}")
    print(f"  Fetching via Kubo...")

    data = kubo_cat(cid, timeout=120)
    if not data:
        print("  Failed — content not found on IPFS network")
        return

    print(f"  Retrieved {_fmt_size(len(data))}")

    if media_type == 'thumb':
        ext = _detect_ext(data)
        # Clean up stale thumbnails
        for old_ext in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'):
            old_path = os.path.join(backup_path, f'thumbnail{old_ext}')
            if os.path.isfile(old_path):
                os.remove(old_path)
        save_path = os.path.join(backup_path, f'thumbnail{ext}')
        with open(save_path, 'wb') as f:
            f.write(data)
        print(f"  Saved: thumbnail{ext} ({_fmt_size(len(data))})")

    elif media_type == 'art':
        # Detect if HTML or binary
        if b'<!DOCTYPE' in data[:200] or b'<html' in data[:200]:
            ext = '.html'
        else:
            ext = _detect_ext(data)
        save_path = os.path.join(backup_path, f'artwork{ext}')
        with open(save_path, 'wb') as f:
            f.write(data)
        print(f"  Saved: artwork{ext} ({_fmt_size(len(data))})")


def cmd_kubo_rescue_all(limit=None):
    """Scan for items with IPFS thumbnail URLs but no thumbnail on disk."""
    if not _require_kubo():
        return

    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT id, name, artist, backup_path, metadata_image, platform
            FROM nfts
            WHERE metadata_image LIKE 'ipfs://%'
            AND backup_path IS NOT NULL AND backup_path != ''
            ORDER BY id
        """).fetchall()
    finally:
        conn.close()

    # Filter to items missing thumbnail on disk
    missing = []
    for row in rows:
        item = row_to_dict(row)
        bp = item.get('backup_path', '')
        if not bp or not os.path.isdir(bp):
            continue
        has_thumb = any(
            os.path.isfile(os.path.join(bp, f'thumbnail{ext}'))
            for ext in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg')
        )
        if not has_thumb:
            missing.append(item)

    print(f"  Found {len(missing)} item(s) with IPFS thumbnail URL but no thumbnail on disk")
    if not missing:
        return

    if limit:
        missing = missing[:limit]
        print(f"  Processing first {limit}")

    succeeded = 0
    failed = 0

    for i, item in enumerate(missing):
        cid = resolve_ipfs_cid(item['metadata_image'])
        if not cid:
            continue

        print(f"\n  [{i+1}/{len(missing)}] {item['name'][:40]} — {cid[:30]}...")
        data = kubo_cat(cid, timeout=120)

        if data and len(data) > 100:
            ext = _detect_ext(data)
            save_path = os.path.join(item['backup_path'], f'thumbnail{ext}')
            with open(save_path, 'wb') as f:
                f.write(data)
            print(f"    Saved thumbnail{ext} ({_fmt_size(len(data))})")
            succeeded += 1
        else:
            print(f"    Failed — not found on network")
            failed += 1

    print(f"\n  Done: {succeeded} rescued, {failed} failed, {len(missing)} total")
