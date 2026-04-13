"""
Candidate Transaction Service - Finds outgoing transfers that may correspond to N/A priced NFTs.
Searches wallet's outgoing ETH/WETH/stablecoin transfers around the same timeframe as NFT inflows.
"""
import requests
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

from backend.config import API_TIMEOUT, CANDIDATE_BLOCK_BUFFER

# Module-level cache for block estimation reference
_block_ref_cache = {"block": None, "timestamp": None, "fetched_at": None}

# Module-level cache for ETH/USD prices by date string
_eth_price_cache = {}

def estimate_block_from_timestamp(target_iso: str, api_key: str) -> Optional[int]:
    """
    Convert ISO timestamp to ETH block number using binary search via Alchemy.
    Falls back to rough estimation if binary search fails.
    """
    try:
        target_dt = datetime.fromisoformat(target_iso.replace("Z", "+00:00"))
        target_ts = int(target_dt.timestamp())
    except Exception:
        return None

    url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"

    def get_block_ts(block_num):
        resp = requests.post(url, json={
            "jsonrpc": "2.0", "id": 1,
            "method": "eth_getBlockByNumber",
            "params": [hex(block_num), False]
        }, timeout=API_TIMEOUT)
        result = resp.json().get("result")
        if result:
            return int(result["timestamp"], 16)
        return None

    try:
        # Get latest block as upper bound
        resp = requests.post(url, json={
            "jsonrpc": "2.0", "id": 1,
            "method": "eth_getBlockByNumber",
            "params": ["latest", False]
        }, timeout=API_TIMEOUT)
        latest = resp.json().get("result", {})
        hi = int(latest["number"], 16)
        lo = 1

        # Binary search (max 20 iterations)
        for _ in range(20):
            if hi - lo < 100:
                break
            mid = (lo + hi) // 2
            mid_ts = get_block_ts(mid)
            if mid_ts is None:
                break
            if mid_ts < target_ts:
                lo = mid
            else:
                hi = mid
            time.sleep(0.05)

        return lo
    except Exception as e:
        print(f"Block estimation error: {e}")
        return None


def fetch_outgoing_transfers(
    wallet_address: str,
    api_key: str,
    from_block: int,
    to_block: int
) -> List[Dict]:
    """
    Fetch outgoing ETH and ERC-20 transfers from a wallet within a block range.
    Uses Alchemy getAssetTransfers with fromAddress filter.
    Filters out dust amounts (<0.0001 ETH/WETH, <0.01 stables).
    """
    url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"
    transfers = []
    page_key = None

    from_hex = hex(from_block)
    to_hex = hex(to_block)

    while True:
        params = {
            "fromAddress": wallet_address,
            "category": ["external", "erc20"],
            "fromBlock": from_hex,
            "toBlock": to_hex,
            "withMetadata": True,
            "excludeZeroValue": True,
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

        try:
            resp = requests.post(url, json=payload, timeout=API_TIMEOUT * 3)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            print(f"Error fetching outgoing transfers: {e}")
            break

        result = data.get("result", {})
        raw_transfers = result.get("transfers", [])

        for t in raw_transfers:
            value = t.get("value") or 0
            asset = (t.get("asset") or "").upper()
            contract = (t.get("rawContract", {}).get("address") or "").lower()

            # Determine token type
            stablecoins = {"USDC", "USDT", "DAI"}
            eth_like = {"ETH", "WETH"}

            if asset in eth_like or asset == "":
                if value < 0.0001:
                    continue
                token = asset if asset else "ETH"
            elif asset in stablecoins:
                if value < 0.01:
                    continue
                token = asset
            else:
                # Skip unknown tokens
                continue

            metadata = t.get("metadata", {})
            block_ts = metadata.get("blockTimestamp", "")
            block_num_hex = t.get("blockNum", "0x0")
            try:
                block_num = int(block_num_hex, 16) if isinstance(block_num_hex, str) else int(block_num_hex)
            except (ValueError, TypeError):
                block_num = 0

            transfers.append({
                "tx_hash": t.get("hash", ""),
                "amount": value,
                "token": token,
                "token_contract": contract,
                "timestamp": block_ts,
                "to_address": (t.get("to") or "").lower(),
                "block_num": block_num
            })

        page_key = result.get("pageKey")
        if not page_key:
            break

        time.sleep(0.1)

    return transfers


def fetch_eth_usd_price(timestamp_iso: str) -> Optional[float]:
    """
    Fetch ETH/USD price for a given date using CoinGecko free API.
    Caches by date string. 2s delay between API calls.
    """
    global _eth_price_cache

    try:
        dt = datetime.fromisoformat(timestamp_iso.replace("Z", "+00:00"))
        date_str = dt.strftime("%d-%m-%Y")
    except Exception:
        return None

    if date_str in _eth_price_cache:
        return _eth_price_cache[date_str]

    try:
        url = f"https://api.coingecko.com/api/v3/coins/ethereum/history?date={date_str}"
        resp = requests.get(url, timeout=API_TIMEOUT * 2)
        resp.raise_for_status()
        data = resp.json()
        price = data.get("market_data", {}).get("current_price", {}).get("usd")
        if price:
            _eth_price_cache[date_str] = price
        time.sleep(2)
        return price
    except Exception as e:
        print(f"Error fetching ETH price for {date_str}: {e}")
        return None


def find_candidates(
    nfts: List[Dict],
    wallet_address: str,
    api_key: str,
    time_window_hours: int = 24
) -> Dict:
    """
    Main orchestrator. Finds candidate outgoing transfers for NFTs with N/A prices.

    1. Filters to N/A-priced ETH NFTs
    2. Finds global min/max timestamps, expands by time_window
    3. Converts to block range, fetches outgoing transfers once
    4. Matches per-NFT by time proximity
    5. Computes USD values

    Returns: {"candidates": {"contractAddr_tokenId": [...]}, "scan_info": {...}}
    """
    # Filter to N/A ETH NFTs
    na_nfts = []
    for nft in nfts:
        if nft.get("network") != "ETH":
            continue
        price = nft.get("acquisition_price", "")
        if not price or price == "N/A" or price == "0" or price == "0 ETH":
            na_nfts.append(nft)

    if not na_nfts:
        return {"candidates": {}, "scan_info": {"na_count": 0, "transfers_found": 0}}

    # Find global min/max timestamps across all N/A NFTs
    timestamps = []
    for nft in na_nfts:
        acquired = nft.get("acquired_date", "")
        if acquired:
            try:
                dt = datetime.fromisoformat(acquired.replace("Z", "+00:00"))
                timestamps.append(dt)
            except Exception:
                pass

    if not timestamps:
        return {"candidates": {}, "scan_info": {"na_count": len(na_nfts), "transfers_found": 0, "error": "No valid timestamps"}}

    min_ts = min(timestamps) - timedelta(hours=time_window_hours)
    max_ts = max(timestamps) + timedelta(hours=time_window_hours)

    # Convert to block range
    from_block = estimate_block_from_timestamp(min_ts.isoformat(), api_key)
    to_block = estimate_block_from_timestamp(max_ts.isoformat(), api_key)

    if from_block is None or to_block is None:
        return {"candidates": {}, "scan_info": {"na_count": len(na_nfts), "transfers_found": 0, "error": "Block estimation failed"}}

    # Add buffer (500 blocks ~= 100 minutes)
    from_block = max(0, from_block - 500)
    to_block = to_block + 500

    # Fetch outgoing transfers once for the entire range
    transfers = fetch_outgoing_transfers(wallet_address, api_key, from_block, to_block)

    # Fetch ETH/USD prices for unique dates
    date_set = set()
    for t in transfers:
        if t["timestamp"]:
            try:
                dt = datetime.fromisoformat(t["timestamp"].replace("Z", "+00:00"))
                date_set.add(dt.strftime("%Y-%m-%d"))
            except Exception:
                pass

    eth_prices = {}
    max_price_lookups = 10
    for date_key in list(date_set)[:max_price_lookups]:
        price = fetch_eth_usd_price(f"{date_key}T00:00:00Z")
        if price:
            eth_prices[date_key] = price

    # Match per-NFT by time proximity
    candidates = {}
    stablecoins = {"USDC", "USDT", "DAI"}
    window_seconds = time_window_hours * 3600

    for nft in na_nfts:
        acquired = nft.get("acquired_date", "")
        if not acquired:
            continue

        try:
            nft_dt = datetime.fromisoformat(acquired.replace("Z", "+00:00"))
        except Exception:
            continue

        nft_key = f"{nft.get('contract_address', '')}_{nft.get('token_id', '')}"
        nft_candidates = []

        for t in transfers:
            if not t["timestamp"]:
                continue
            try:
                t_dt = datetime.fromisoformat(t["timestamp"].replace("Z", "+00:00"))
            except Exception:
                continue

            diff_seconds = (t_dt - nft_dt).total_seconds()

            if abs(diff_seconds) <= window_seconds:
                # Compute USD value
                usd_value = None
                if t["token"] in stablecoins:
                    usd_value = round(t["amount"], 2)
                else:
                    # ETH or WETH
                    try:
                        date_key = t_dt.strftime("%Y-%m-%d")
                        eth_price = eth_prices.get(date_key)
                        if eth_price:
                            usd_value = round(t["amount"] * eth_price, 2)
                    except Exception:
                        pass

                nft_candidates.append({
                    "tx_hash": t["tx_hash"],
                    "amount": t["amount"],
                    "token": t["token"],
                    "usd_value": usd_value,
                    "timestamp": t["timestamp"],
                    "time_diff_seconds": int(diff_seconds),
                    "to_address": t["to_address"],
                    "block_num": t["block_num"]
                })

        # Sort by absolute time difference
        nft_candidates.sort(key=lambda c: abs(c["time_diff_seconds"]))
        candidates[nft_key] = nft_candidates

    return {
        "candidates": candidates,
        "scan_info": {
            "na_count": len(na_nfts),
            "transfers_found": len(transfers),
            "block_range": [from_block, to_block],
            "time_range": [min_ts.isoformat(), max_ts.isoformat()],
            "unique_dates_priced": len(eth_prices)
        }
    }
