"""
Ethereum Service - Alchemy API integration for NFT fetching
"""
import requests
import time
from typing import Dict, List, Optional

from backend.config import API_TIMEOUT, ETH_PAGE_SIZE, RATE_LIMIT_DELAY
from backend.services.validators import is_valid_acquisition_date


def detect_file_type(image_url: str, animation_url: str) -> str:
    """
    Detect file type from image and animation URLs.
    """
    if animation_url:
        ext = animation_url.lower().split('.')[-1].split('?')[0]
        if ext in ['mp4', 'webm', 'mov', 'avi', 'gif']:
            return "Video"
        elif ext in ['glb', 'gltf']:
            return "3D Model"
    if image_url:
        ext = image_url.lower().split('.')[-1].split('?')[0]
        if ext in ['jpg', 'jpeg', 'png', 'gif', 'webp', 'svg']:
            return "Image"
    return "Other"


def fetch_nft_metadata(contract_address: str, token_id: str, api_key: str) -> Dict:
    """
    Fetch metadata for a single NFT using Alchemy's getNFTMetadata endpoint.
    """
    try:
        url = f"https://eth-mainnet.g.alchemy.com/nft/v3/{api_key}/getNFTMetadata"
        params = {
            "contractAddress": contract_address,
            "tokenId": token_id,
            "refreshCache": "false"
        }

        response = requests.get(url, params=params, timeout=API_TIMEOUT)
        response.raise_for_status()
        data = response.json()

        name = data.get("name") or data.get("contract", {}).get("name") or "Unnamed"
        image_data = data.get("image", {})
        cached_url = image_data.get("cachedUrl") or image_data.get("thumbnailUrl") or ""
        original_url = image_data.get("originalUrl") or image_data.get("pngUrl") or ""
        image = cached_url or original_url

        # Extract animation URL from raw metadata
        animation_url = data.get("raw", {}).get("metadata", {}).get("animation_url", "")

        # Detect file type based on URLs
        file_type = detect_file_type(image, animation_url)

        return {
            "name": name,
            "image": image,
            "image_url": original_url,
            "cached_image_url": cached_url,
            "animation_url": animation_url,
            "file_type": file_type
        }
    except Exception:
        return {"name": "Unnamed", "image": "", "image_url": "", "cached_image_url": "", "animation_url": "", "file_type": "Other"}


def fetch_nft_transfer_timestamp(wallet_address: str, contract_address: str, token_id: str, api_key: str) -> Optional[str]:
    """
    Fetch the transfer timestamp for a specific NFT using getAssetTransfers.
    Used as fallback when getNFTsForOwner doesn't return valid acquiredAt data.
    """
    try:
        url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"

        # Convert token_id to hex format for the API
        token_id_hex = hex(int(token_id)) if token_id.isdigit() else token_id

        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "alchemy_getAssetTransfers",
            "params": [{
                "toAddress": wallet_address,
                "contractAddresses": [contract_address],
                "category": ["erc721", "erc1155"],
                "fromBlock": "0x0",
                "toBlock": "latest",
                "withMetadata": True,
                "maxCount": "0x64"
            }]
        }

        response = requests.post(url, json=payload, timeout=API_TIMEOUT * 2)
        response.raise_for_status()
        data = response.json()

        if data.get("result") and data["result"].get("transfers"):
            for transfer in data["result"]["transfers"]:
                transfer_token = transfer.get("tokenId", "")
                if transfer_token:
                    try:
                        transfer_token_int = int(transfer_token, 16) if transfer_token.startswith("0x") else int(transfer_token)
                        if str(transfer_token_int) == str(token_id):
                            return transfer.get("metadata", {}).get("blockTimestamp", "")
                    except:
                        pass

        return None
    except Exception:
        return None


def fetch_ethereum_nfts_current(wallet_address: str, api_key: str) -> List[Dict]:
    """
    Fetch currently owned NFTs from Ethereum wallet using Alchemy API.
    """
    try:
        url = f"https://eth-mainnet.g.alchemy.com/nft/v3/{api_key}/getNFTsForOwner"
        nfts = []
        nfts_needing_dates = []
        page_key = None

        while True:
            params = {
                "owner": wallet_address,
                "withMetadata": "true",
                "pageSize": ETH_PAGE_SIZE,
                "orderBy": "transferTime"
            }

            if page_key:
                params["pageKey"] = page_key

            response = requests.get(url, params=params, timeout=API_TIMEOUT * 3)
            response.raise_for_status()
            data = response.json()

            if data.get("ownedNfts"):
                for nft in data["ownedNfts"]:
                    acquired_date = nft.get("acquiredAt", {}).get("blockTimestamp", "")
                    contract_addr = nft.get("contract", {}).get("address", "")
                    token_id = nft.get("tokenId", "")

                    image_data = nft.get("image", {})
                    cached_img = image_data.get("cachedUrl", "") or image_data.get("thumbnailUrl", "") if isinstance(image_data, dict) else ""
                    original_img = image_data.get("originalUrl", "") or image_data.get("pngUrl", "") if isinstance(image_data, dict) else (image_data if isinstance(image_data, str) else "")

                    nft_info = {
                        "contract_address": contract_addr,
                        "token_id": token_id,
                        "name": nft.get("name") or nft.get("contract", {}).get("name", "Unnamed"),
                        "image": cached_img or original_img,
                        "cached_image_url": cached_img,
                        "image_url": original_img,
                        "acquired_date": acquired_date,
                        "network": "ETH",
                        "wallet_address": wallet_address
                    }
                    nfts.append(nft_info)

                    if not is_valid_acquisition_date(acquired_date):
                        nfts_needing_dates.append(len(nfts) - 1)

            page_key = data.get("pageKey")
            if not page_key:
                break

            time.sleep(RATE_LIMIT_DELAY)

        # Fetch missing dates from transfer history
        if nfts_needing_dates:
            for idx in nfts_needing_dates:
                nft = nfts[idx]
                timestamp = fetch_nft_transfer_timestamp(
                    wallet_address,
                    nft["contract_address"],
                    nft["token_id"],
                    api_key
                )
                if timestamp:
                    nfts[idx]["acquired_date"] = timestamp
                time.sleep(RATE_LIMIT_DELAY)

        return nfts
    except Exception as e:
        print(f"Error fetching Ethereum NFTs: {str(e)}")
        return []


def fetch_ethereum_nft_transfers(wallet_address: str, api_key: str, from_block: str = "0x0", to_block: str = "latest") -> List[Dict]:
    """
    Fetch ALL NFT transfers to a wallet (including those later transferred out).
    """
    try:
        url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"
        nfts = []
        seen = set()
        page_key = None

        while True:
            params = {
                "toAddress": wallet_address,
                "category": ["erc721", "erc1155"],
                "fromBlock": from_block,
                "toBlock": to_block,
                "withMetadata": True,
                "maxCount": "0x3e8"
            }

            if page_key:
                params["pageKey"] = page_key

            payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "alchemy_getAssetTransfers",
                "params": [params]
            }

            response = requests.post(url, json=payload, timeout=API_TIMEOUT * 3)
            response.raise_for_status()
            data = response.json()

            if data.get("result") and data["result"].get("transfers"):
                for transfer in data["result"]["transfers"]:
                    contract = transfer.get("rawContract", {}).get("address", "")

                    # Collect all token IDs from this transfer.
                    # ERC-721: single `tokenId` field.
                    # ERC-1155: `erc1155Metadata` is a list of {tokenId, value}.
                    token_ids_raw = []
                    tid = transfer.get("tokenId", "")
                    if tid:
                        token_ids_raw.append(tid)
                    for meta in (transfer.get("erc1155Metadata") or []):
                        mtid = meta.get("tokenId", "")
                        if mtid:
                            token_ids_raw.append(mtid)

                    if not token_ids_raw:
                        continue

                    metadata = transfer.get("metadata", {})
                    block_timestamp = metadata.get("blockTimestamp", "")

                    for token_id_raw in token_ids_raw:
                        try:
                            if isinstance(token_id_raw, str) and token_id_raw.startswith("0x"):
                                token_id = str(int(token_id_raw, 16))
                            else:
                                token_id = str(token_id_raw)
                        except (ValueError, TypeError, AttributeError):
                            token_id = str(token_id_raw)

                        if not token_id or token_id == "None":
                            continue

                        nft_key = f"{contract}_{token_id}"
                        if nft_key in seen:
                            continue
                        seen.add(nft_key)

                        nft_info = {
                            "contract_address": contract,
                            "token_id": token_id,
                            "name": "",  # populated by enrich step below
                            "image": "",
                            "acquired_date": block_timestamp,
                            "network": "ETH",
                            "wallet_address": wallet_address,
                            "tx_hash": transfer.get("hash", ""),
                            "transfer_value": transfer.get("value") or "0",
                            "block_num": int(transfer.get("blockNum", "0x0"), 16) if transfer.get("blockNum") else None,
                        }
                        nfts.append(nft_info)

            page_key = data.get("result", {}).get("pageKey")
            if not page_key:
                break

            time.sleep(RATE_LIMIT_DELAY)

        # Enrich with per-token metadata (name, image, token_uri, description)
        if nfts:
            print(f"  Enriching {len(nfts)} ETH NFTs with metadata...")
            enrich_nfts_with_metadata_batch(nfts, api_key)

        return nfts
    except Exception as e:
        print(f"Error fetching Ethereum transfer history: {str(e)}")
        return []


def enrich_nfts_with_metadata_batch(nfts: List[Dict], api_key: str, batch_size: int = 100) -> None:
    """
    Mutate `nfts` in-place, populating name/image/token_uri/description/collection_name
    via Alchemy's getNFTMetadataBatch endpoint (up to 100 tokens per request).
    """
    url = f"https://eth-mainnet.g.alchemy.com/nft/v3/{api_key}/getNFTMetadataBatch"

    # Index NFTs by (contract, tokenId) for fast merge
    nft_index = {}
    for nft in nfts:
        key = (nft.get("contract_address", "").lower(), str(nft.get("token_id", "")))
        nft_index[key] = nft

    unique_tokens = [
        {"contractAddress": nft.get("contract_address", ""), "tokenId": str(nft.get("token_id", ""))}
        for nft in nfts
    ]

    for i in range(0, len(unique_tokens), batch_size):
        chunk = unique_tokens[i:i + batch_size]
        try:
            resp = requests.post(
                url,
                json={"tokens": chunk, "refreshCache": False},
                timeout=API_TIMEOUT * 3,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            print(f"    Batch metadata fetch failed (batch {i}-{i+batch_size}): {e}")
            time.sleep(RATE_LIMIT_DELAY)
            continue

        for entry in data.get("nfts", []):
            # Alchemy occasionally returns `null` for `contract` or `raw` on
            # unparseable entries (weird proxies, reverted constructors, etc).
            # Normalize every nested dict up front — `.get("x", {})` returns
            # the default only when the key is missing; when the value is
            # literally `None`, the `or {}` is what saves us. One bad entry
            # used to throw and abort the entire 184-NFT enrich batch.
            try:
                contract_obj = entry.get("contract") or {}
                contract = (contract_obj.get("address") or "").lower()
                token_id = str(entry.get("tokenId") or "")
                key = (contract, token_id)
                nft = nft_index.get(key)
                if not nft:
                    continue

                raw_obj = entry.get("raw") or {}
                raw_meta = raw_obj.get("metadata") or {}
                if not isinstance(raw_meta, dict):
                    raw_meta = {}

                name = (
                    entry.get("name")
                    or raw_meta.get("name")
                    or contract_obj.get("name")
                    or ""
                )
                description = entry.get("description") or raw_meta.get("description") or ""
                image_data = entry.get("image") or {}
                if not isinstance(image_data, dict):
                    image_data = {}
                cached_url = image_data.get("cachedUrl") or image_data.get("thumbnailUrl") or ""
                original_url = image_data.get("originalUrl") or image_data.get("pngUrl") or ""
                image = cached_url or original_url
                animation_url = raw_meta.get("animation_url", "") or ""
                # Prefer the contract-returned tokenURI string (`raw.tokenUri`)
                # over Alchemy's gateway rewrite (`tokenUri`). The raw field
                # is what `tokenURI(tokenId)` returns on-chain — the
                # verifiable source of truth — while the top-level `tokenUri`
                # is an Alchemy-hosted gateway URL that could be cached,
                # rewritten, or go away entirely.
                token_uri = (
                    raw_obj.get("tokenUri")
                    or entry.get("tokenUri")
                    or ""
                )
                collection_obj = entry.get("collection") or {}
                opensea_obj = contract_obj.get("openSeaMetadata") or {}
                collection_name = (
                    collection_obj.get("name")
                    or contract_obj.get("name")
                    or opensea_obj.get("collectionName")
                    or ""
                )
            except Exception as entry_err:
                # Don't let one malformed entry kill the whole batch — log
                # and move on. Previously this caught in the outer handler
                # and discarded every enriched field for every NFT.
                print(f"    Skipping malformed Alchemy entry: {entry_err}")
                continue

            nft["name"] = name or nft.get("name") or ""
            nft["description"] = description
            nft["image"] = image
            nft["image_url"] = original_url
            nft["cached_image_url"] = cached_url
            nft["animation_url"] = animation_url
            nft["token_uri"] = token_uri
            nft["collection_name"] = collection_name
            nft["file_type"] = detect_file_type(image, animation_url)
            # Extras pulled from raw metadata so Scan initializes enough fields
            # for the Backup Tester to re-fetch without a backfill pass first.
            nft["external_url"] = raw_meta.get("external_url", "") or ""
            nft["metadata_name"] = raw_meta.get("name") or name or ""
            nft["metadata_description"] = (raw_meta.get("description") or description or "")[:500]
            nft["iteration_hash"] = (
                raw_meta.get("iterationHash")
                or raw_meta.get("iteration_hash")
                or ""
            )
            # Creator address — the authoritative 0x wallet. Used as-is in the
            # UI when we can't resolve a name, and always saved regardless.
            # Primary source: the contract's deployer (often the artist for
            # 1-of-1 and small-edition drops). Fallback: raw metadata fields.
            contract_obj = entry.get("contract", {}) or {}
            creator_addr = (
                contract_obj.get("contractDeployer")
                or raw_meta.get("creator")
                or raw_meta.get("created_by")
                or ""
            )
            if isinstance(creator_addr, str):
                creator_addr = creator_addr.strip()
                if not (creator_addr.startswith("0x") and len(creator_addr) == 42):
                    creator_addr = ""
            else:
                creator_addr = ""
            nft["creator_address"] = creator_addr

            # Artist — human name if the contract includes one. Raw 0x addresses
            # are blanked here so we don't ship them as "names"; the creator_addr
            # column above carries the address for the UI fallback.
            artist = (
                raw_meta.get("created_by")
                or raw_meta.get("createdBy")
                or raw_meta.get("artist")
                or raw_meta.get("creator")
                or ""
            )
            if isinstance(artist, str):
                artist = artist.strip()
                if artist.startswith("0x") and len(artist) == 42:
                    artist = ""
            else:
                artist = ""
            nft["artist"] = artist

        time.sleep(RATE_LIMIT_DELAY)


def fetch_ethereum_nfts(wallet_address: str, api_key: str, historical: bool = False) -> List[Dict]:
    """
    Fetch NFTs from Ethereum wallet.
    """
    if historical:
        return fetch_ethereum_nft_transfers(wallet_address, api_key)
    else:
        return fetch_ethereum_nfts_current(wallet_address, api_key)
