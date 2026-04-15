"""
Tezos Service - TzKT API integration for NFT fetching
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Set, Tuple

import requests

from backend.config import API_TIMEOUT, TEZOS_LIMIT


# ---------------------------------------------------------------------------
# Artist / creator resolution helpers
# ---------------------------------------------------------------------------

_TZ_PREFIXES = ("tz1", "tz2", "tz3", "KT1")


def _looks_like_tz_address(s: str) -> bool:
    """True if `s` matches the general shape of a Tezos address."""
    if not isinstance(s, str):
        return False
    s = s.strip()
    return len(s) >= 36 and s[:3] in _TZ_PREFIXES


def _first_string(meta: Dict, field: str) -> str:
    """Pull the first usable string from a metadata field that may be a
    string, a list of strings, a list of {name/address/alias} dicts, or
    a single dict. Returns '' when nothing usable is present.
    """
    val = meta.get(field)
    if val is None:
        return ''
    if isinstance(val, list):
        if not val:
            return ''
        first = val[0]
    else:
        first = val
    if isinstance(first, dict):
        for key in ('name', 'alias', 'address'):
            candidate = first.get(key)
            if candidate:
                return str(candidate).strip()
        return ''
    if isinstance(first, str):
        return first.strip()
    return str(first).strip() if first else ''


def _extract_creator_address(token: Dict) -> str:
    """Extract the creator's tz-address from token metadata.

    Both `authors` and `creators` are checked — which one holds the address
    vs. a display name varies by contract (fxhash leans on creators, some
    objkt contracts use authors). The first field that yields a valid
    tz-address wins. Returns '' when no address is findable.

    Display-name resolution happens downstream via objkt.com GraphQL; this
    function's only job is to extract the on-chain address, which is the
    authoritative identifier regardless of whether a name exists.
    """
    meta = token.get("metadata", {}) or {}
    for field in ("creators", "authors"):
        candidate = _first_string(meta, field)
        if candidate and _looks_like_tz_address(candidate):
            return candidate
    return ''


# ---------------------------------------------------------------------------
# objkt.com artist-name resolver
# ---------------------------------------------------------------------------

OBJKT_GRAPHQL_URL = "https://data.objkt.com/v3/graphql"

_OBJKT_HOLDER_QUERY = """
query Holders($addresses: [String!]!) {
    holder(where: {address: {_in: $addresses}}) {
        address
        alias
        tzdomain
    }
}
"""


_OBJKT_TOKEN_CREATORS_QUERY = """
query TokenCreators($contract: String!, $ids: [String!]!) {
    token(where: {fa_contract: {_eq: $contract}, token_id: {_in: $ids}}) {
        fa_contract
        token_id
        creators {
            creator_address
            holder {
                alias
                tzdomain
            }
        }
    }
}
"""


def resolve_objkt_token_creators(contract_to_ids: Dict[str, List[str]]) -> Dict[Tuple[str, str], Dict[str, str]]:
    """Given {fa_contract: [token_ids]}, fetch creators via objkt.

    objkt's `token` table is indexed natively for fxhash, Teia, HEN, objkt,
    8bidou and every other major FA2 platform — including contracts where
    TzKT's `/tokens/transfers` response doesn't surface `creators` in the
    token metadata (fxhash stores artists in a separate mapping contract,
    so metadata-only extraction misses them entirely).

    Returns {(fa_contract, token_id): {"address": <tz>, "name": <alias>}}.
    Either field can be empty. Missing entries mean objkt has no record.

    One GraphQL query per contract, with `_in` on token_id list. For a
    typical 100-item wallet the fxhash contract batch is a single call.
    """
    result: Dict[Tuple[str, str], Dict[str, str]] = {}
    if not contract_to_ids:
        return result

    for contract, ids in contract_to_ids.items():
        if not contract or not ids:
            continue
        # Chunk very large contracts (500+ tokens) into safer 200-per-query batches.
        for i in range(0, len(ids), 200):
            chunk = ids[i:i + 200]
            payload = {
                "query": _OBJKT_TOKEN_CREATORS_QUERY,
                "variables": {"contract": contract, "ids": chunk},
            }
            try:
                resp = requests.post(
                    OBJKT_GRAPHQL_URL,
                    json=payload,
                    timeout=API_TIMEOUT * 2,
                    headers={"Content-Type": "application/json"},
                )
                if resp.status_code != 200:
                    print(f"  objkt token lookup HTTP {resp.status_code} for {contract[:10]}...")
                    continue
                tokens = (resp.json().get("data") or {}).get("token") or []
            except Exception as e:
                print(f"  objkt token lookup failed for {contract[:10]}...: {e}")
                continue

            for t in tokens:
                fa = t.get("fa_contract") or ''
                tid = str(t.get("token_id") or '')
                creators = t.get("creators") or []
                if not creators:
                    continue
                # Take the first credited creator — collabs surface as multiple
                # entries but the primary slot is canonical.
                c = creators[0]
                addr = (c.get("creator_address") or '').strip()
                holder = c.get("holder") or {}
                name = (holder.get("alias") or '').strip()
                if not name:
                    name = (holder.get("tzdomain") or '').strip()
                result[(fa, tid)] = {"address": addr, "name": name}
    return result


def resolve_objkt_aliases(addresses: Set[str]) -> Dict[str, str]:
    """Batch-resolve Tezos creator addresses to display names via objkt.com.

    objkt is the de-facto canonical aggregator for Tezos NFT creator info —
    it pulls in tzprofiles claims, TzKT-style aliases, and platform-specific
    artist IDs (fxhash, teia, 8bidou). One GraphQL query per scan covers
    every unique creator address.

    Returns {address: display_name}. Addresses without any resolvable name
    are simply omitted; the caller is expected to fall back to the raw
    address for those.

    Free, no API key, but rate-limited by IP. If the request fails, we
    return {} and let the UI fall back on raw addresses.
    """
    if not addresses:
        return {}

    payload = {
        "query": _OBJKT_HOLDER_QUERY,
        "variables": {"addresses": sorted(addresses)},
    }
    try:
        resp = requests.post(
            OBJKT_GRAPHQL_URL,
            json=payload,
            timeout=API_TIMEOUT * 2,
            headers={"Content-Type": "application/json"},
        )
        if resp.status_code != 200:
            print(f"  objkt alias lookup returned HTTP {resp.status_code}")
            return {}
        data = resp.json()
        holders = (data.get("data") or {}).get("holder") or []
    except Exception as e:
        print(f"  objkt alias lookup failed: {e}")
        return {}

    result: Dict[str, str] = {}
    for h in holders:
        addr = (h.get("address") or "").strip()
        if not addr:
            continue
        # alias > tzdomain. Both may be set; alias wins for display.
        name = (h.get("alias") or "").strip()
        if not name:
            name = (h.get("tzdomain") or "").strip()
        if name:
            result[addr] = name
    return result


def _parse_tezos_storage_uri(uri: str) -> Optional[Tuple[str, str]]:
    """Parse `tezos-storage://<KT1>/token_metadata/<token_id>` into (contract, token_id).

    Returns None for anything else — including contract-level
    `tezos-storage://<KT1>/metadata/<key>` URIs, which our scanner doesn't synthesize.
    """
    if not uri or not uri.startswith('tezos-storage://'):
        return None
    body = uri[len('tezos-storage://'):]
    parts = body.split('/')
    # Expected: [contract, 'token_metadata', token_id]
    if len(parts) < 3 or parts[1] != 'token_metadata':
        return None
    contract, _, token_id = parts[0], parts[1], parts[2]
    if not contract.startswith('KT1') or not token_id:
        return None
    return contract, token_id


def _decode_tzip21_token_info(token_info: Dict) -> Optional[Dict]:
    """Decode a TZIP-21 `token_info` big-map value into the full metadata dict.

    Layout (per TZIP-16/21):
      - Each field in token_info is a hex-encoded bytes value.
      - Key `""` (empty string) is the canonical "metadata pointer" — its
        decoded bytes are typically a `ipfs://`/`https://`/`ar://` URI that
        points at the real JSON blob, or (less commonly) an inline JSON
        document when the contract packs everything directly on-chain.
      - Some contracts omit the `""` key and instead split the fields
        (`name`, `description`, etc.) across the map. We handle that too.

    Returns the parsed metadata dict, or None if we can't resolve it.
    """
    if not isinstance(token_info, dict):
        return None

    import json as _json

    def _hex_to_str(hexstr: str) -> Optional[str]:
        try:
            return bytes.fromhex(hexstr).decode('utf-8')
        except (ValueError, UnicodeDecodeError):
            return None

    # Canonical path: "" key → URI or inline JSON
    pointer_hex = token_info.get('')
    if isinstance(pointer_hex, str):
        decoded = _hex_to_str(pointer_hex)
        if decoded:
            decoded = decoded.strip()
            # Case A: decoded is a URI we can fetch.
            if decoded.startswith(('ipfs://', 'ar://', 'http://', 'https://')):
                return _fetch_uri_as_json(decoded)
            # Case B: decoded is inline JSON (some contracts pack the whole
            # metadata document into bytes directly).
            if decoded.startswith('{'):
                try:
                    return _json.loads(decoded)
                except _json.JSONDecodeError:
                    pass

    # Fallback: no "" key — decode each field individually and assemble a dict.
    # Rare but valid (TZIP-16 allows key-per-field layout).
    assembled = {}
    for k, v in token_info.items():
        if not k or not isinstance(v, str):
            continue
        decoded = _hex_to_str(v)
        if decoded is None:
            continue
        # Try JSON first (lists, dicts); fall back to raw string.
        try:
            assembled[k] = _json.loads(decoded)
        except _json.JSONDecodeError:
            assembled[k] = decoded
    return assembled or None


def _fetch_uri_as_json(uri: str) -> Optional[Dict]:
    """Fetch a URI (ipfs://, ar://, http(s)://) and return parsed JSON.

    Uses the project's IPFS gateway fallback chain so a dead gateway doesn't
    cause an on-chain metadata fetch to fail.
    """
    import json as _json
    from backend.services.fetch.http import fetch
    from backend.services.fetch.ipfs import try_ipfs_gateways

    if uri.startswith('ipfs://'):
        cid_path = uri[7:]

        def _get(gateway_url, timeout):
            resp = fetch(gateway_url, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
            return None

        try:
            return try_ipfs_gateways(cid_path, _get, timeout=20)
        except Exception:
            return None

    if uri.startswith('ar://'):
        uri = 'https://arweave.net/' + uri[5:]

    try:
        resp = fetch(uri, timeout=20)
        if resp.status_code == 200:
            return resp.json()
    except Exception:
        return None
    return None


def fetch_tezos_storage_metadata(uri: str) -> Optional[Dict]:
    """Resolve a `tezos-storage://` URI to its full metadata dict.

    This is the on-chain source of truth: the contract's `token_metadata`
    big-map is the authoritative FA2 metadata pointer, and what ends up in
    the returned dict is byte-identical to what TzKT / block explorers show.
    Parity with explorer output is the point — the local sidecar should
    never carry less data than the chain exposes.
    """
    parsed = _parse_tezos_storage_uri(uri)
    if not parsed:
        return None
    contract, token_id = parsed

    try:
        resp = requests.get(
            f"https://api.tzkt.io/v1/contracts/{contract}/bigmaps/token_metadata/keys/{token_id}",
            timeout=API_TIMEOUT,
        )
        if resp.status_code != 200:
            return None
        body = resp.json() or {}
    except requests.RequestException:
        return None

    value = body.get('value') or {}
    token_info = value.get('token_info') or {}
    return _decode_tzip21_token_info(token_info)


def _synthesize_xtz_token_uri(contract: str, token_id: str) -> str:
    """
    Canonical on-chain pointer for an FA2 token. Tezos contracts don't
    return a tokenUri string the way ERC-721 does; the pointer is
    formulaic — contract KT1 address + token_metadata bigmap + token_id.
    This mirrors the synthesis used by `backfill-xtz` so scan and
    backfill both produce the same URI for the same token.
    """
    if not contract or not token_id:
        return ''
    return f"tezos-storage://{contract}/token_metadata/{token_id}"


def _resolve_xtz_name(token: Dict) -> str:
    """
    Compute the best display name for a Tezos token.
    Falls back through metadata.name → symbol/collection + tokenId → Untitled #tokenId.
    """
    metadata = token.get("metadata", {}) or {}
    name = (metadata.get("name") or "").strip()
    if name:
        return name

    token_id = str(token.get("tokenId", ""))
    contract = token.get("contract", {}) or {}
    symbol = (metadata.get("symbol") or "").strip()
    alias = (contract.get("alias") or "").strip()

    if symbol and symbol.upper() not in ("OBJKT", "HEN", "TOKEN"):
        return f"{symbol} #{token_id}" if token_id else symbol
    if alias:
        return f"{alias} #{token_id}" if token_id else alias
    if token_id:
        return f"Untitled #{token_id}"
    return "Untitled"


def fetch_tezos_nfts_current(wallet_address: str) -> List[Dict]:
    """
    Fetch currently owned NFTs from Tezos wallet using TzKT API.
    """
    try:
        url = "https://api.tzkt.io/v1/tokens/balances"
        params = {"account": wallet_address, "balance.gt": 0, "token.standard": "fa2", "limit": TEZOS_LIMIT}

        response = requests.get(url, params=params, timeout=API_TIMEOUT * 3)
        response.raise_for_status()
        data = response.json()

        nfts = []
        for item in data:
            token = item.get("token", {})
            contract_addr = token.get("contract", {}).get("address", "")
            token_id = str(token.get("tokenId", ""))
            meta = token.get("metadata", {}) or {}
            description = (meta.get("description") or "")[:500]
            creator_addr = _extract_creator_address(token)
            # Layer-1 name hint: if metadata.authors[0] is already a string that
            # doesn't match the tz-address shape, surface it directly — no need
            # for objkt round-trip. Creators that need resolution get picked up
            # downstream via resolve_objkt_aliases using creator_address.
            meta_for_hint = token.get("metadata", {}) or {}
            author_hint = _first_string(meta_for_hint, "authors")
            if author_hint and _looks_like_tz_address(author_hint):
                author_hint = ''
            nft_info = {
                "contract_address": contract_addr,
                "token_id": token_id,
                "name": _resolve_xtz_name(token),
                "artist": author_hint,
                "creator_address": creator_addr,
                "image": meta.get("displayUri", "") or meta.get("thumbnailUri", ""),
                "animation_url": meta.get("artifactUri", ""),
                "external_url": meta.get("externalUri", ""),
                "description": description,
                "metadata_name": meta.get("name") or "",
                "metadata_description": description,
                "iteration_hash": meta.get("iterationHash") or "",
                "acquired_date": item.get("firstTime", ""),
                "network": "XTZ",
                "wallet_address": wallet_address,
                "token_uri": _synthesize_xtz_token_uri(contract_addr, token_id),
            }
            nfts.append(nft_info)

        return nfts
    except Exception as e:
        print(f"Error fetching Tezos NFTs: {str(e)}")
        return []


def fetch_tezos_nft_transfers(wallet_address: str) -> List[Dict]:
    """
    Fetch ALL NFT transfers to a Tezos wallet (including those later transferred out).
    """
    try:
        url = "https://api.tzkt.io/v1/tokens/transfers"
        params = {"to": wallet_address, "token.standard": "fa2", "limit": 1000}

        response = requests.get(url, params=params, timeout=API_TIMEOUT * 3)
        response.raise_for_status()
        data = response.json()

        nfts = []
        seen = set()
        for transfer in data:
            token = transfer.get("token", {})
            contract_addr = token.get("contract", {}).get("address", "")
            token_id = str(token.get("tokenId", ""))

            nft_key = f"{contract_addr}_{token_id}"
            if nft_key in seen:
                continue
            seen.add(nft_key)

            meta = token.get("metadata", {}) or {}
            description = (meta.get("description") or "")[:500]
            creator_addr = _extract_creator_address(token)
            # Layer-1 name hint: if metadata.authors[0] is already a string that
            # doesn't match the tz-address shape, surface it directly — no need
            # for objkt round-trip. Creators that need resolution get picked up
            # downstream via resolve_objkt_aliases using creator_address.
            meta_for_hint = token.get("metadata", {}) or {}
            author_hint = _first_string(meta_for_hint, "authors")
            if author_hint and _looks_like_tz_address(author_hint):
                author_hint = ''
            nft_info = {
                "contract_address": contract_addr,
                "token_id": token_id,
                "name": _resolve_xtz_name(token),
                "artist": author_hint,
                "creator_address": creator_addr,
                "image": meta.get("displayUri", "") or meta.get("thumbnailUri", ""),
                "animation_url": meta.get("artifactUri", ""),
                "external_url": meta.get("externalUri", ""),
                "description": description,
                "metadata_name": meta.get("name") or "",
                "metadata_description": description,
                "iteration_hash": meta.get("iterationHash") or "",
                "acquired_date": transfer.get("timestamp", ""),
                "network": "XTZ",
                "wallet_address": wallet_address,
                "transaction_id": transfer.get("transactionId"),
                "block_level": transfer.get("level"),
                "token_uri": _synthesize_xtz_token_uri(contract_addr, token_id),
            }
            nfts.append(nft_info)

        return nfts
    except Exception as e:
        print(f"Error fetching Tezos transfer history: {str(e)}")
        return []


def fetch_tezos_nfts(wallet_address: str, historical: bool = False) -> List[Dict]:
    """
    Fetch NFTs from Tezos wallet.
    """
    if historical:
        return fetch_tezos_nft_transfers(wallet_address)
    else:
        return fetch_tezos_nfts_current(wallet_address)
