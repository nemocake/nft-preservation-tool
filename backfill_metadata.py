"""
Backfill missing ETH metadata by calling tokenURI on-chain via Alchemy RPC,
then fetching the metadata JSON to extract image/animation URLs.

Usage: python backfill_metadata.py <ALCHEMY_KEY> [--limit N] [--dry-run]
"""
import json
import asyncio
import aiohttp
import os
import sys
import base64
from datetime import datetime, timezone

csv_field = __import__('csv').field_size_limit
csv_field(sys.maxsize)

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

COLLECTION_PATH = os.path.join(os.path.dirname(__file__), "collection_metadata.json")
DELAY_SECONDS = 0.2  # Alchemy free tier: 330 CU/s, eth_call = 26 CU


def load_collection():
    with open(COLLECTION_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_collection(data):
    with open(COLLECTION_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def needs_backfill(item):
    """Check if an ETH piece is missing fields we could get from tokenURI."""
    if item.get("chain") != "ETH":
        return False
    if "error" in item:
        return False
    contract = item.get("contract_address", "")
    if not contract.startswith("0x"):
        return False
    # Skip items with non-numeric token IDs (bad data)
    token_id = item.get("token_id", "")
    try:
        int(token_id)
    except (ValueError, TypeError):
        return False
    missing_uri = not item.get("token_uri")
    missing_img = not item.get("metadata_image")
    return missing_uri or missing_img


def encode_token_uri_call(token_id):
    """Encode the tokenURI(uint256) call data."""
    # Function selector for tokenURI(uint256) = 0xc87b56dd
    selector = "c87b56dd"
    # Pad token_id to 32 bytes
    token_int = int(token_id)
    padded = format(token_int, '064x')
    return "0x" + selector + padded


def decode_string_result(hex_result):
    """Decode an ABI-encoded string return value."""
    if not hex_result or hex_result == "0x":
        return None
    # Remove 0x prefix
    data = hex_result[2:]
    if len(data) < 128:
        return None
    # First 32 bytes = offset to string data
    # Next 32 bytes = string length
    # Remaining = string data
    try:
        offset = int(data[0:64], 16) * 2  # offset in hex chars
        length = int(data[offset:offset+64], 16)
        string_data = data[offset+64:offset+64+length*2]
        return bytes.fromhex(string_data).decode('utf-8')
    except Exception:
        return None


def resolve_ipfs_url(url):
    """Convert ipfs:// URLs to an HTTP gateway URL for fetching."""
    if not url:
        return url
    if url.startswith("ipfs://"):
        return "https://ipfs.io/ipfs/" + url[7:]
    if url.startswith("ar://"):
        return "https://arweave.net/" + url[5:]
    return url


async def call_token_uri(session, alchemy_url, contract, token_id):
    """Call tokenURI(tokenId) on-chain via Alchemy RPC, with ERC1155 uri() fallback."""
    # Try ERC721 tokenURI first, then ERC1155 uri
    selectors = [
        ("tokenURI", "c87b56dd"),
        ("uri", "0e89341c"),
    ]
    last_err = None
    for func_name, selector in selectors:
        token_int = int(token_id)
        padded = format(token_int, '064x')
        call_data = "0x" + selector + padded
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_call",
            "params": [
                {"to": contract, "data": call_data},
                "latest"
            ]
        }
        try:
            async with session.post(alchemy_url, json=payload) as resp:
                result = await resp.json()
                if "error" in result:
                    last_err = result["error"].get("message", "RPC error")
                    continue
                hex_result = result.get("result")
                uri = decode_string_result(hex_result)
                if uri:
                    return uri, None
        except Exception as e:
            last_err = str(e)
    return None, last_err or "No URI found"


async def fetch_metadata_json(session, uri):
    """Fetch the metadata JSON from a tokenURI."""
    if not uri:
        return {}

    # Handle data URIs (base64-encoded JSON)
    if uri.startswith("data:application/json;base64,"):
        try:
            encoded = uri.split(",", 1)[1]
            decoded = base64.b64decode(encoded).decode("utf-8")
            return json.loads(decoded)
        except Exception:
            return {}

    if uri.startswith("data:application/json,"):
        try:
            json_str = uri.split(",", 1)[1]
            return json.loads(json_str)
        except Exception:
            return {}

    # Non-JSON data URIs (e.g., text/plain for Autoglyphs)
    if uri.startswith("data:"):
        return {}

    # Resolve IPFS/Arweave to HTTP gateway
    fetch_url = resolve_ipfs_url(uri)

    try:
        async with session.get(fetch_url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status == 200:
                text = await resp.text()
                return json.loads(text)
            return {}
    except Exception:
        return {}


async def main():
    # Parse args
    if len(sys.argv) < 2:
        print("Usage: python backfill_metadata.py <ALCHEMY_KEY> [--limit N] [--dry-run]")
        sys.exit(1)

    alchemy_key = sys.argv[1]
    alchemy_url = f"https://eth-mainnet.g.alchemy.com/v2/{alchemy_key}"

    limit = None
    dry_run = "--dry-run" in sys.argv
    for i, arg in enumerate(sys.argv):
        if arg == "--limit" and i + 1 < len(sys.argv):
            limit = int(sys.argv[i + 1])

    data = load_collection()
    to_backfill = [(i, item) for i, item in enumerate(data) if needs_backfill(item)]

    if limit:
        to_backfill = to_backfill[:limit]

    print(f"Found {len(to_backfill)} ETH pieces needing backfill")
    if dry_run:
        print("DRY RUN - no changes will be saved")

    if not to_backfill:
        print("Nothing to do!")
        return

    updated = 0
    errors = 0

    async with aiohttp.ClientSession() as session:
        for batch_num, (idx, item) in enumerate(to_backfill):
            contract = item["contract_address"]
            token_id = item["token_id"]
            name = item.get("name", "?")

            print(f"[{batch_num + 1}/{len(to_backfill)}] {name[:60]}")

            # Step 1: Call tokenURI on-chain
            uri, err = await call_token_uri(session, alchemy_url, contract, token_id)

            if err:
                print(f"    RPC error: {err}")
                errors += 1
                await asyncio.sleep(DELAY_SECONDS)
                continue

            if not uri:
                print(f"    No tokenURI returned")
                errors += 1
                await asyncio.sleep(DELAY_SECONDS)
                continue

            print(f"    tokenURI: {uri[:100]}")

            # Step 2: Fetch metadata JSON from the URI
            meta = await fetch_metadata_json(session, uri)

            if not dry_run:
                # Store token_uri
                if not data[idx].get("token_uri"):
                    data[idx]["token_uri"] = uri

                # Backfill from metadata
                if meta:
                    if not data[idx].get("metadata_image") and meta.get("image"):
                        data[idx]["metadata_image"] = meta["image"]
                        print(f"    + image: {meta['image'][:80]}")
                    if not data[idx].get("metadata_animation_url") and meta.get("animation_url"):
                        data[idx]["metadata_animation_url"] = meta["animation_url"]
                        print(f"    + animation: {meta['animation_url'][:80]}")
                    if not data[idx].get("metadata_name") and meta.get("name"):
                        data[idx]["metadata_name"] = meta["name"]
                    if not data[idx].get("metadata_description") and meta.get("description"):
                        data[idx]["metadata_description"] = meta.get("description", "")[:500]
                    if not data[idx].get("metadata_external_url") and meta.get("external_url"):
                        data[idx]["metadata_external_url"] = meta["external_url"]
                    if not data[idx].get("metadata_attributes") and meta.get("attributes"):
                        data[idx]["metadata_attributes"] = meta["attributes"]

                data[idx]["backfilled_at"] = datetime.now(timezone.utc).isoformat()

            updated += 1

            # Save progress every 25
            if not dry_run and (batch_num + 1) % 25 == 0:
                save_collection(data)
                print(f"    Progress saved ({batch_num + 1}/{len(to_backfill)})")

            await asyncio.sleep(DELAY_SECONDS)

    if not dry_run:
        save_collection(data)

    print(f"\nDone! Updated {updated}/{len(to_backfill)} pieces ({errors} errors)")


if __name__ == "__main__":
    asyncio.run(main())
