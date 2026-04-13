"""IPFS gateway fallback and CID resolution.

Single gateway loop replacing 5 duplicated patterns across the old pipeline.
"""

import time
from urllib.parse import urlparse

from backend.config import IPFS_GATEWAYS
from backend.services.backup_download import resolve_ipfs_cid  # re-export
from backend.services.fetch.http import fetch, head_probe
from backend.services.fetch.metrics import timed, count

# Re-export for callers
__all__ = [
    'IPFS_GATEWAYS', 'resolve_ipfs_cid',
    'try_ipfs_gateways', 'find_working_gateway',
    'resolve_token_uri_url',
]


@timed('ipfs.gateway_fallback')
def try_ipfs_gateways(cid, download_fn, timeout=15, rate_limit=0.2):
    """Try each IPFS gateway with a caller-provided download function.

    download_fn(url, timeout) -> result or None
    Returns first non-None result, or None if all gateways fail.
    """
    clean_cid = cid.split('?')[0] if '?' in cid else cid

    for gateway in IPFS_GATEWAYS:
        try_url = f"{gateway}{clean_cid}"
        try:
            result = download_fn(try_url, timeout)
            if result is not None:
                domain = urlparse(gateway).netloc
                count(f'ipfs.gateway.ok.{domain}')
                return result
        except Exception:
            pass

        domain = urlparse(gateway).netloc
        count(f'ipfs.gateway.fail.{domain}')
        if rate_limit > 0:
            time.sleep(rate_limit)

    count('ipfs.all_gateways_failed')
    return None


def find_working_gateway(base_cid):
    """Find the first IPFS gateway that responds for this CID via HEAD probe.

    Returns gateway URL string or fallback to first gateway.
    """
    base = base_cid.split('?')[0].rstrip('/')
    for gateway in IPFS_GATEWAYS:
        if head_probe(f"{gateway}{base}"):
            return gateway
    return IPFS_GATEWAYS[0] if IPFS_GATEWAYS else None


def resolve_token_uri_url(uri):
    """Convert a token URI to an HTTP-fetchable URL.

    Handles ipfs://, ar://, data: schemes.
    Returns (url, is_data_uri) tuple.
    """
    if not uri:
        return None, False

    if uri.startswith('data:'):
        return uri, True

    if uri.startswith('ipfs://'):
        cid = uri[7:]
        return f"{IPFS_GATEWAYS[0]}{cid}", False

    if uri.startswith('ar://'):
        return f"https://arweave.net/{uri[5:]}", False

    # Already HTTP
    if uri.startswith('http'):
        return uri, False

    return None, False
