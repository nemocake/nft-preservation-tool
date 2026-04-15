"""
Price Service - Fetch acquisition prices via Alchemy, Etherscan, and TzKT
"""
import requests
import re
from datetime import datetime, timezone
from typing import Tuple, Optional

# WETH contract address (mainnet)
WETH_CONTRACT = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
# ERC-20 Transfer event signature
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4d27e4be48"


_eth_price_cache: dict = {}  # unix_ts -> usd price


def fetch_eth_price_at_timestamp(timestamp_or_unix) -> float:
    """Get ETH/USD price at a given time using DeFi Llama (free, no key needed)."""
    try:
        if isinstance(timestamp_or_unix, (int, float)):
            unix_ts = int(timestamp_or_unix)
        else:
            dt = datetime.fromisoformat(str(timestamp_or_unix).replace("Z", "+00:00"))
            unix_ts = int(dt.timestamp())

        # Cache by hour to reduce API calls
        cache_key = unix_ts // 3600
        if cache_key in _eth_price_cache:
            return _eth_price_cache[cache_key]

        url = f"https://coins.llama.fi/prices/historical/{unix_ts}/coingecko:ethereum"
        r = requests.get(url, timeout=10)
        if r.status_code == 200:
            data = r.json()
            price = data.get("coins", {}).get("coingecko:ethereum", {}).get("price", 0)
            _eth_price_cache[cache_key] = price
            return price
    except Exception:
        pass
    return 0


def fetch_alchemy_tx_value(tx_hash: str, api_key: str, wallet_address: str = "") -> Tuple[str, str]:
    """
    Fetch ETH or WETH payment amount from a transaction using Alchemy RPC.

    1. eth_getTransaction → check native ETH value
    2. If value == 0 → eth_getTransactionReceipt → parse logs for WETH transfers
    3. Get block timestamp → historical ETH/USD price

    Returns:
        Tuple of (crypto_amount, usd_amount) e.g., ("0.15 ETH", "$273.50")
    """
    if not tx_hash or not api_key:
        return ("N/A", "N/A")

    rpc_url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"

    try:
        # Step 1: Get transaction details
        tx_resp = requests.post(rpc_url, json={
            "jsonrpc": "2.0", "id": 1,
            "method": "eth_getTransactionByHash",
            "params": [tx_hash]
        }, timeout=10)
        tx_data = tx_resp.json().get("result")
        if not tx_data:
            return ("N/A", "N/A")

        # Parse native ETH value (in wei)
        value_wei = int(tx_data.get("value", "0x0"), 16)
        block_hex = tx_data.get("blockNumber", "0x0")
        block_num = int(block_hex, 16)

        eth_amount = 0.0
        currency = "ETH"

        if value_wei > 0:
            eth_amount = value_wei / 1e18
        else:
            # Step 2: Check transaction receipt for WETH transfers
            receipt_resp = requests.post(rpc_url, json={
                "jsonrpc": "2.0", "id": 2,
                "method": "eth_getTransactionReceipt",
                "params": [tx_hash]
            }, timeout=10)
            receipt = receipt_resp.json().get("result")
            if receipt and receipt.get("logs"):
                wallet_lower = wallet_address.lower() if wallet_address else ""
                wallet_topic = "0x" + wallet_lower[2:].zfill(64) if wallet_lower else ""

                for log in receipt["logs"]:
                    # Check if this is a WETH Transfer event
                    contract = log.get("address", "").lower()
                    topics = log.get("topics", [])

                    if (contract == WETH_CONTRACT and
                            len(topics) >= 3 and
                            topics[0] == TRANSFER_TOPIC):
                        # topics[1] = from, topics[2] = to
                        from_addr = topics[1]
                        # Check if the wallet sent WETH (from = wallet)
                        if wallet_topic and from_addr == wallet_topic:
                            weth_wei = int(log.get("data", "0x0"), 16)
                            weth_amount = weth_wei / 1e18
                            if weth_amount > eth_amount:
                                eth_amount = weth_amount
                                currency = "WETH"

        if eth_amount < 0.0001:
            return ("N/A", "N/A")

        # Step 3: Get block timestamp for USD conversion
        block_resp = requests.post(rpc_url, json={
            "jsonrpc": "2.0", "id": 3,
            "method": "eth_getBlockByNumber",
            "params": [block_hex, False]
        }, timeout=10)
        block_data = block_resp.json().get("result", {})
        block_ts = int(block_data.get("timestamp", "0x0"), 16)

        # Get historical ETH price
        eth_price_usd = fetch_eth_price_at_timestamp(block_ts)
        if eth_price_usd > 0:
            usd_total = eth_amount * eth_price_usd
            usd_str = f"${usd_total:,.2f}"
        else:
            usd_str = "N/A"

        return (f"{eth_amount:.4f} {currency}", usd_str)

    except Exception:
        return ("N/A", "N/A")


def fetch_etherscan_tx_value(tx_hash: str, wallet_address: str = "") -> Tuple[str, str]:
    """
    Fetch the ETH or WETH value and USD equivalent from an Etherscan transaction page.

    Args:
        tx_hash: Transaction hash
        wallet_address: Wallet address to match for WETH transfers (optional)

    Returns:
        Tuple of (crypto_amount, usd_amount) e.g., ("1.5 WETH", "$2,796.57") or ("N/A", "N/A")
    """
    if not tx_hash:
        return ("N/A", "N/A")

    try:
        url = f"https://etherscan.io/tx/{tx_hash}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        response = requests.get(url, headers=headers, timeout=10)

        if response.status_code != 200:
            return ("N/A", "N/A")

        html = response.text

        # Clean HTML - remove tags that might break number parsing
        html_clean = html.replace('&nbsp;', ' ').replace('&#x27;', "'")
        html_clean = re.sub(r'<[^>]+>', '', html_clean)

        # Extract ETH price at time of transaction for USD calculation
        eth_price = 0.0
        eth_price_match = re.search(r'Ether Price.*?\$([0-9,]+\.?[0-9]*)', html_clean, re.IGNORECASE | re.DOTALL)
        if eth_price_match:
            eth_price = float(eth_price_match.group(1).replace(',', ''))

        # Helper function to calculate USD value
        def calc_usd(amount: float) -> str:
            if eth_price > 0 and amount > 0:
                usd_value = amount * eth_price
                return f"${usd_value:,.2f}"
            return "N/A"

        # Pattern 1: Look for ETH value with proper decimal capture
        value_match = re.search(r'Value:.*?([0-9]+\.[0-9]+|[0-9]+)\s*(?:Ether|ETH)', html_clean, re.IGNORECASE | re.DOTALL)
        if value_match:
            value = value_match.group(1)
            try:
                val_float = float(value)
                if val_float > 0:
                    return (f"{val_float} ETH", calc_usd(val_float))
            except ValueError:
                pass

        # Pattern 2: Look for data-bs-title with full decimal
        value_match = re.search(r'(?:data-bs-title|title)=["\']([0-9]+\.[0-9]+|[0-9]+)\s*(?:Ether|ETH)["\']', html_clean, re.IGNORECASE)
        if value_match:
            value = value_match.group(1)
            try:
                val_float = float(value)
                if val_float >= 0.0001:
                    return (f"{val_float} ETH", calc_usd(val_float))
            except ValueError:
                pass

        # Pattern 3: Look for span elements with ETH value
        value_match = re.search(r'>([0-9]+\.[0-9]+|[0-9]+)\s*(?:Ether|ETH)<', html_clean, re.IGNORECASE)
        if value_match:
            value = value_match.group(1)
            try:
                val_float = float(value)
                if val_float >= 0.0001:
                    return (f"{val_float} ETH", calc_usd(val_float))
            except ValueError:
                pass

        # Pattern 4: Look for WETH transfers using "For X.XX" pattern
        weth_amounts = []
        for match in re.finditer(r'For\s+([0-9]+\.[0-9]+)', html_clean):
            amount = match.group(1)
            after_text = html_clean[match.end():match.end()+200]
            if 'WETH' in after_text or 'Wrapped Ether' in after_text:
                try:
                    val_float = float(amount)
                    if val_float >= 0.001:
                        weth_amounts.append(val_float)
                except ValueError:
                    pass

        if weth_amounts:
            max_amount = max(set(weth_amounts))
            return (f"{max_amount} WETH", calc_usd(max_amount))

        # Pattern 5: Fallback - look in Net Transfers section for wallet outgoing
        if wallet_address:
            wallet_short = wallet_address.lower()[:10]
            net_idx = html_clean.find('Net Transfers')
            if net_idx > 0:
                net_section = html_clean[net_idx:net_idx+5000]
                pattern = rf'{wallet_short}.*?For\s+([0-9]+\.[0-9]+)'
                for match in re.finditer(pattern, net_section, re.IGNORECASE | re.DOTALL):
                    amount = match.group(1)
                    after_text = net_section[match.end():match.end()+150]
                    if 'WETH' in after_text or 'Wrapped' in after_text:
                        try:
                            val_float = float(amount)
                            if val_float >= 0.001:
                                return (f"{val_float} WETH", calc_usd(val_float))
                        except ValueError:
                            pass

        return ("N/A", "N/A")

    except Exception:
        return ("N/A", "N/A")


def fetch_tzkt_tx_value(block_level: int, wallet_address: str, timestamp: str = "") -> Tuple[str, str, Optional[str]]:
    """
    Fetch the XTZ value and USD equivalent for an NFT purchase at a specific block.

    Args:
        block_level: TzKT block level where the transfer occurred
        wallet_address: Wallet address that received the NFT (buyer)
        timestamp: Transaction timestamp for USD price lookup

    Returns:
        Tuple of (crypto_amount, usd_amount, op_hash) e.g., ("500.0000 XTZ", "$750.00", "oo7abc...")
        or ("N/A", "N/A", None)
    """
    if not block_level:
        return ("N/A", "N/A", None)

    try:
        url = f"https://api.tzkt.io/v1/operations/transactions"
        params = {
            "level": block_level,
            "sender": wallet_address,
            "status": "applied",
            "limit": 20
        }

        response = requests.get(url, params=params, timeout=10)

        if response.status_code != 200:
            return ("N/A", "N/A", None)

        transactions = response.json()

        max_amount_mutez = 0
        best_tx = None

        for tx in transactions:
            amount = tx.get("amount", 0)
            if amount > max_amount_mutez:
                max_amount_mutez = amount
                best_tx = tx

        # Secondary: sales routed through a marketplace proxy contract show
        # the proxy as `sender`, but the user's wallet as `initiator`. Only
        # widen the net to `initiator.eq=wallet` — NEVER to arbitrary txs at
        # the block level. An airdrop / gift / claim has no acquisition tx
        # at all, and falling back to "any marketplace tx at this block"
        # attributed a stranger's purchase to every airdropped piece in
        # the same batch (observed: 24 NFTs all pointing at one unrelated
        # fulfill_ask from another wallet).
        if max_amount_mutez == 0:
            params2 = {
                "level": block_level,
                "initiator": wallet_address,
                "status": "applied",
                "amount.gt": 0,
                "limit": 20,
            }
            response2 = requests.get(url, params=params2, timeout=10)
            if response2.status_code == 200:
                for tx in response2.json():
                    amount = tx.get("amount", 0)
                    if amount > max_amount_mutez:
                        max_amount_mutez = amount
                        best_tx = tx

        if not best_tx or max_amount_mutez == 0:
            return ("N/A", "N/A", None)

        xtz_amount = max_amount_mutez / 1_000_000
        op_hash = best_tx.get("hash", "")
        tx_timestamp = best_tx.get("timestamp", "") or timestamp

        if xtz_amount < 0.0001:
            return ("N/A", "N/A", op_hash)

        # Fetch XTZ price at time of transaction for USD calculation
        usd_value = "N/A"
        if tx_timestamp:
            try:
                quote_url = f"https://api.tzkt.io/v1/quotes?timestamp={tx_timestamp}&limit=1"
                quote_response = requests.get(quote_url, timeout=10)
                if quote_response.status_code == 200:
                    quotes = quote_response.json()
                    if quotes and len(quotes) > 0:
                        xtz_price_usd = quotes[0].get("usd", 0)
                        if xtz_price_usd > 0:
                            usd_total = xtz_amount * xtz_price_usd
                            usd_value = f"${usd_total:,.2f}"
            except Exception:
                pass

        return (f"{xtz_amount:.4f} XTZ", usd_value, op_hash)

    except Exception:
        return ("N/A", "N/A", None)
