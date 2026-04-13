"""
Backfill XTZ token metadata from TzKT API.

For each XTZ piece missing metadata, fetches:
  1. token_uri — decoded from on-chain token_metadata bigmap (TZIP-16 pointer)
  2. metadata_image — from displayUri field
  3. metadata_animation_url — from artifactUri field
  4. metadata_attributes — from attributes field

Usage: python backfill_xtz_metadata.py [--limit N] [--dry-run]
"""
import json
import asyncio
import aiohttp
import os
import sys
from datetime import datetime, timezone

if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

COLLECTION_PATH = os.path.join(os.path.dirname(__file__), "collection_metadata.json")
DELAY_SECONDS = 0.15  # TzKT is public but be polite


def load_collection():
    with open(COLLECTION_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_collection(data):
    with open(COLLECTION_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def needs_backfill(item):
    """Check if a XTZ piece is missing fields we could get from TzKT."""
    if item.get("chain") != "XTZ":
        return False
    if "error" in item:
        return False
    contract = item.get("contract_address", "")
    if not contract.startswith("KT"):
        return False
    missing_uri = not item.get("token_uri")
    missing_img = not item.get("metadata_image")
    missing_anim = not item.get("metadata_animation_url")
    return missing_uri or missing_img or missing_anim


async def fetch_token_metadata(session, contract, token_id):
    """Fetch token metadata from TzKT /v1/tokens endpoint."""
    url = f"https://api.tzkt.io/v1/tokens?contract={contract}&tokenId={token_id}&limit=1"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status == 200:
                data = await resp.json()
                if data:
                    return data[0], None
                return None, "Token not found"
            return None, f"HTTP {resp.status}"
    except Exception as e:
        return None, str(e)


async def fetch_onchain_uri(session, contract, token_id):
    """Fetch the on-chain metadata URI from the token_metadata bigmap (TZIP-16)."""
    url = f"https://api.tzkt.io/v1/contracts/{contract}/bigmaps/token_metadata/keys?key={token_id}&limit=1"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status == 200:
                data = await resp.json()
                if data:
                    value = data[0].get("value", {})
                    token_info = value.get("token_info", {})
                    # The empty-string key ("") contains the hex-encoded metadata URI
                    hex_uri = token_info.get("", "")
                    if hex_uri:
                        try:
                            return bytes.fromhex(hex_uri).decode("utf-8"), None
                        except Exception:
                            return None, "Failed to decode hex URI"
                return None, "No bigmap entry found"
            return None, f"HTTP {resp.status}"
    except Exception as e:
        return None, str(e)


async def main():
    limit = None
    dry_run = "--dry-run" in sys.argv
    for i, arg in enumerate(sys.argv):
        if arg == "--limit" and i + 1 < len(sys.argv):
            limit = int(sys.argv[i + 1])

    data = load_collection()
    to_backfill = [(i, item) for i, item in enumerate(data) if needs_backfill(item)]

    if limit:
        to_backfill = to_backfill[:limit]

    print(f"Found {len(to_backfill)} XTZ pieces needing backfill")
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

            # Step 1: Get on-chain metadata URI from bigmap
            onchain_uri, uri_err = await fetch_onchain_uri(session, contract, token_id)
            if onchain_uri:
                print(f"    token_uri: {onchain_uri[:100]}")
            elif uri_err:
                print(f"    bigmap err: {uri_err}")

            await asyncio.sleep(DELAY_SECONDS)

            # Step 2: Get full token metadata from TzKT
            token_data, meta_err = await fetch_token_metadata(session, contract, token_id)

            if meta_err:
                print(f"    TzKT error: {meta_err}")
                errors += 1
                await asyncio.sleep(DELAY_SECONDS)
                continue

            meta = token_data.get("metadata", {}) if token_data else {}

            if not dry_run:
                # Store token_uri from bigmap
                if not data[idx].get("token_uri") and onchain_uri:
                    data[idx]["token_uri"] = onchain_uri

                if meta:
                    # artifactUri = the actual artwork file
                    artifact = meta.get("artifactUri", "")
                    display = meta.get("displayUri", "")
                    thumbnail = meta.get("thumbnailUri", "")
                    image_field = meta.get("image", "")

                    # metadata_image: prefer displayUri, fall back to image
                    if not data[idx].get("metadata_image"):
                        img = display or image_field or thumbnail
                        if img:
                            data[idx]["metadata_image"] = img
                            print(f"    + image: {img[:80]}")

                    # metadata_animation_url: use artifactUri if it differs from display
                    if not data[idx].get("metadata_animation_url"):
                        if artifact and artifact != display:
                            data[idx]["metadata_animation_url"] = artifact
                            print(f"    + animation: {artifact[:80]}")
                        elif artifact and not display:
                            # artifact is the only URI, use as image too
                            if not data[idx].get("metadata_image"):
                                data[idx]["metadata_image"] = artifact
                                print(f"    + image (from artifact): {artifact[:80]}")

                    # metadata_name
                    if not data[idx].get("metadata_name") and meta.get("name"):
                        data[idx]["metadata_name"] = meta["name"]

                    # metadata_description
                    if not data[idx].get("metadata_description") and meta.get("description"):
                        data[idx]["metadata_description"] = meta["description"][:500]

                    # metadata_attributes
                    if not data[idx].get("metadata_attributes") and meta.get("attributes"):
                        data[idx]["metadata_attributes"] = meta["attributes"]

                    # metadata_external_url (from formats or other fields)
                    if not data[idx].get("metadata_external_url"):
                        ext = meta.get("externalUri", "") or meta.get("external_url", "")
                        if ext:
                            data[idx]["metadata_external_url"] = ext

                    # Store thumbnailUri separately if we have it
                    if thumbnail and not data[idx].get("metadata_thumbnail"):
                        data[idx]["metadata_thumbnail"] = thumbnail

                    # Standard info
                    if token_data:
                        if not data[idx].get("contract_type"):
                            data[idx]["contract_type"] = token_data.get("standard", "")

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
