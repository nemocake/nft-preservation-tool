"""
Tezos Service - TzKT API integration for NFT fetching
"""
import requests
from typing import Dict, List

from backend.config import API_TIMEOUT, TEZOS_LIMIT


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
            nft_info = {
                "contract_address": contract_addr,
                "token_id": token_id,
                "name": _resolve_xtz_name(token),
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
            nft_info = {
                "contract_address": contract_addr,
                "token_id": token_id,
                "name": _resolve_xtz_name(token),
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
