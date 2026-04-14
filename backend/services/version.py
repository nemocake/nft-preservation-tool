"""Version / update-availability detection.

Compares the user's local git commit against the repo's `main` branch on
GitHub. Result is cached in `backend/data/version_cache.json` for 6 hours
to stay well under GitHub's 60 req/hr unauthenticated rate limit.

Never modifies anything — this module is read-only toward the user's
working tree. Updating is the user's explicit choice via
`python manage.py update` or a manual `git pull`.
"""

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from typing import Optional

import requests


GITHUB_REPO = 'nemocake/nft-preservation-tool'
GITHUB_API = f'https://api.github.com/repos/{GITHUB_REPO}'
REPO_URL = f'https://github.com/{GITHUB_REPO}'
DEFAULT_BRANCH = 'main'

CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 hours
NETWORK_TIMEOUT = 6

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CACHE_PATH = os.path.join(_REPO_ROOT, 'backend', 'data', 'version_cache.json')


# ---------------------------------------------------------------------------
# Local commit detection
# ---------------------------------------------------------------------------

def _run_git(args: list, cwd: str = _REPO_ROOT) -> Optional[str]:
    """Run a git command and return stripped stdout, or None on failure."""
    try:
        out = subprocess.check_output(
            ['git'] + args,
            cwd=cwd,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return out.decode('utf-8', errors='replace').strip()
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None


def get_local_commit() -> Optional[dict]:
    """Return {sha, date} for the current HEAD, or None if not in a git repo.

    Prefers the `git` CLI; falls back to parsing `.git/HEAD` + refs so the
    lookup still works on machines with git not on PATH. Returns None for
    ZIP-downloaded installs where `.git/` doesn't exist.
    """
    sha = _run_git(['rev-parse', 'HEAD'])
    if sha:
        date = _run_git(['log', '-1', '--format=%cI', 'HEAD']) or ''
        return {'sha': sha, 'date': date}

    # Fallback — no git CLI. Parse .git/HEAD manually.
    git_dir = os.path.join(_REPO_ROOT, '.git')
    head_path = os.path.join(git_dir, 'HEAD')
    if not os.path.isfile(head_path):
        return None
    try:
        with open(head_path, 'r', encoding='utf-8') as f:
            head = f.read().strip()
        if head.startswith('ref: '):
            ref_path = os.path.join(git_dir, head[5:])
            if os.path.isfile(ref_path):
                with open(ref_path, 'r', encoding='utf-8') as f:
                    sha = f.read().strip()
            else:
                # Packed refs — skip; not worth reimplementing
                return None
        else:
            sha = head
        if sha and len(sha) >= 7:
            return {'sha': sha, 'date': ''}
    except OSError:
        pass
    return None


# ---------------------------------------------------------------------------
# Remote info via GitHub compare API
# ---------------------------------------------------------------------------

def fetch_remote_info(local_sha: str) -> dict:
    """Compare the local commit against origin/main on GitHub.

    Uses the `compare/{base}...{head}` endpoint which returns a single
    response with `ahead_by`, `behind_by`, and the target branch's tip
    commit — everything we need in one call.

    On network / rate-limit / not-found errors, raises with an `error`
    string the caller can surface verbatim. The caller wraps this and
    returns a structured error response to the UI.
    """
    url = f'{GITHUB_API}/compare/{local_sha}...{DEFAULT_BRANCH}'
    try:
        resp = requests.get(
            url,
            headers={'Accept': 'application/vnd.github+json'},
            timeout=NETWORK_TIMEOUT,
        )
    except requests.RequestException:
        raise RuntimeError('network')

    if resp.status_code == 403:
        raise RuntimeError('rate_limited')
    if resp.status_code == 404:
        # Either the repo moved or the local_sha isn't known upstream (e.g.
        # user is on a dev branch). Treat as "no update info available".
        raise RuntimeError('not_comparable')
    if resp.status_code >= 400:
        raise RuntimeError('network')

    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError('network')

    # GitHub returns behind_by = how many commits `head` has that base doesn't.
    # Since base=local, head=main: behind_by = how many new commits are on main
    # that we don't have locally. Exactly what we want.
    behind_by = int(data.get('behind_by') or 0)
    # `merge_base_commit.sha` is the common ancestor; `commits[-1]` is the tip.
    # Easier: pull the target ref directly via the commit endpoint.
    target_sha = data.get('commits', [{}])[-1].get('sha') if data.get('commits') else local_sha
    target_date = ''
    if data.get('commits'):
        target_date = data['commits'][-1].get('commit', {}).get('author', {}).get('date', '')
    if not target_sha:
        target_sha = local_sha
    return {'sha': target_sha, 'date': target_date, 'behind_by': behind_by}


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _load_cache() -> Optional[dict]:
    if not os.path.isfile(_CACHE_PATH):
        return None
    try:
        with open(_CACHE_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # Require fields we care about
        if 'checked_at_ts' not in data:
            return None
        return data
    except (OSError, ValueError):
        return None


def _save_cache(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass


def _cache_is_fresh(cache: dict) -> bool:
    ts = cache.get('checked_at_ts') or 0
    return (time.time() - ts) < CACHE_TTL_SECONDS


# ---------------------------------------------------------------------------
# Public orchestrator
# ---------------------------------------------------------------------------

def check_for_update(force: bool = False) -> dict:
    """Return the current update-status payload.

    Serves fresh cache (< 6h old) unless `force=True`. Cached misses and
    explicit forces hit GitHub. Errors are returned in the payload so the
    caller (endpoint / CLI) doesn't have to try/except.
    """
    local = get_local_commit()
    if not local:
        return {
            'local': None,
            'remote': None,
            'behind_by': 0,
            'update_available': False,
            'checked_at': datetime.now(timezone.utc).isoformat(),
            'error': 'not_a_git_repo',
            'is_git_repo': False,
            'repo_url': REPO_URL,
        }

    if not force:
        cache = _load_cache()
        if cache and _cache_is_fresh(cache) and cache.get('local', {}).get('sha') == local['sha']:
            # Cache hit — return as-is. If local sha changed since cache
            # was written, fall through and re-check (they pulled manually
            # since last check).
            return cache

    payload = {
        'local': local,
        'remote': None,
        'behind_by': 0,
        'update_available': False,
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'checked_at_ts': time.time(),
        'error': None,
        'is_git_repo': True,
        'repo_url': REPO_URL,
    }

    try:
        remote = fetch_remote_info(local['sha'])
        payload['remote'] = remote
        payload['behind_by'] = remote['behind_by']
        payload['update_available'] = remote['behind_by'] > 0
        # Only cache successful checks — error responses (private repo,
        # rate-limited, offline) should retry fresh on the next request
        # so state changes (e.g. repo flipped to public) are picked up
        # without waiting for a 6-hour cache expiry.
        _save_cache(payload)
    except RuntimeError as e:
        payload['error'] = str(e)
        # Preserve the last-known remote if we have a cache, so a transient
        # network blip doesn't hide the "update available" signal.
        cache = _load_cache()
        if cache and cache.get('remote'):
            payload['remote'] = cache['remote']
            payload['behind_by'] = cache.get('behind_by') or 0
            payload['update_available'] = cache.get('update_available') or False
        # Don't persist error state — retry fresh next call.

    return payload
