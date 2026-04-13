"""
Wallet Scan — Import NFTs from configured wallet addresses into the collection DB.

Uses historical transfer mode to capture tx_hash/block_level for price enrichment.
After upserting NFTs, fetches acquisition prices via Etherscan (ETH) and TzKT (XTZ).
"""
import time
from backend.config import ALCHEMY_API_KEY, WALLET_ETH, WALLET_XTZ, VAULT_ETH, VAULT_XTZ
from backend.services.database import get_db
from backend.services.ethereum import fetch_ethereum_nfts
from backend.services.tezos import fetch_tezos_nfts
from backend.services.price_service import fetch_alchemy_tx_value, fetch_tzkt_tx_value


def _upsert_nft(conn, nft: dict, chain: str) -> bool:
    """Insert or update a single NFT in the database. Returns True if added."""
    contract = nft.get('contract_address', '')
    token_id = str(nft.get('token_id', ''))
    if not contract or not token_id:
        return False

    existing = conn.execute(
        "SELECT id, acq_price_crypto FROM nfts WHERE contract_address=? AND token_id=? AND chain=?",
        (contract, token_id, chain)
    ).fetchone()

    name = nft.get('name', '') or nft.get('title', '') or 'Unnamed'
    artist = nft.get('artist', '') or nft.get('creator', '') or ''
    image = nft.get('image', '') or nft.get('image_url', '') or ''
    animation_url = nft.get('animation_url', '')
    file_type = nft.get('file_type', 'Other')
    collection_name = nft.get('collection_name', '') or nft.get('collection', '')
    platform = nft.get('platform', '')
    token_uri = nft.get('token_uri', '')
    description = nft.get('description', '')
    acq_date = nft.get('acquired_date', '') or nft.get('acquired_at', '') or nft.get('acq_date', '')
    acq_price_crypto = nft.get('acq_price_crypto', '')
    acq_price_usd = nft.get('acq_price_usd', None)
    inflow_tx = nft.get('inflow_tx', '') or nft.get('tx_hash', '')
    crypto = nft.get('crypto', '')
    # wallet_address is the scanning wallet (it received the transfer).
    # Historical transfer scans don't tell us current ownership — the token
    # may have been transferred out. Record it as acquired_by_wallet, and
    # only set owner_address when the caller explicitly provides one.
    scanning_wallet = nft.get('wallet_address', '')
    explicit_owner = nft.get('owner_address', '')

    if existing:
        conn.execute("""
            UPDATE nfts SET
                name = CASE
                    WHEN ? != '' AND ? != 'Unnamed' THEN ?
                    WHEN name IS NULL OR name = '' OR name = 'Unnamed' THEN COALESCE(NULLIF(?, ''), name)
                    ELSE name
                END,
                artist = COALESCE(NULLIF(?, ''), artist),
                metadata_image = COALESCE(NULLIF(?, ''), metadata_image),
                metadata_animation_url = COALESCE(NULLIF(?, ''), metadata_animation_url),
                file_type = COALESCE(NULLIF(?, ''), file_type),
                collection_name = COALESCE(NULLIF(?, ''), collection_name),
                platform = COALESCE(NULLIF(?, ''), platform),
                token_uri = COALESCE(NULLIF(?, ''), token_uri),
                description = COALESCE(NULLIF(?, ''), description),
                acq_date = CASE WHEN ? != '' AND (acq_date IS NULL OR acq_date = '' OR ? < acq_date) THEN ? ELSE acq_date END,
                inflow_tx = CASE WHEN ? != '' AND (acq_date IS NULL OR acq_date = '' OR ? < acq_date) THEN ? ELSE COALESCE(inflow_tx, ?) END,
                acq_price_crypto = COALESCE(NULLIF(?, ''), acq_price_crypto),
                acq_price_usd = COALESCE(?, acq_price_usd),
                crypto = COALESCE(NULLIF(?, ''), crypto),
                owner_address = COALESCE(NULLIF(?, ''), owner_address),
                acquired_by_wallet = COALESCE(NULLIF(?, ''), acquired_by_wallet),
                updated_at = datetime('now')
            WHERE id = ?
        """, (name, name, name, name,
              artist, image, animation_url, file_type,
              collection_name, platform, token_uri, description,
              acq_date, acq_date, acq_date,
              acq_date, acq_date, inflow_tx, inflow_tx,
              acq_price_crypto, acq_price_usd,
              crypto, explicit_owner,
              scanning_wallet,
              existing['id']))
        return False
    else:
        conn.execute("""
            INSERT INTO nfts (
                contract_address, token_id, chain, name, artist,
                metadata_image, metadata_animation_url, file_type,
                collection_name, platform, token_uri, description,
                acq_date, acq_price_crypto, acq_price_usd, inflow_tx,
                crypto, owner_address, acquired_by_wallet,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      datetime('now'), datetime('now'))
        """, (contract, token_id, chain, name, artist,
              image, animation_url, file_type, collection_name,
              platform, token_uri, description, acq_date,
              acq_price_crypto, acq_price_usd, inflow_tx,
              crypto, explicit_owner, scanning_wallet))
        return True


def _enrich_eth_prices(conn, nfts: list, wallet_address: str):
    """Fetch acquisition prices for ETH NFTs via Alchemy RPC."""
    from backend.config import ALCHEMY_API_KEY
    enriched = 0
    for nft in nfts:
        tx_hash = nft.get('tx_hash', '')
        if not tx_hash:
            continue

        contract = nft.get('contract_address', '')
        token_id = str(nft.get('token_id', ''))

        # Skip if already has pricing
        existing = conn.execute(
            "SELECT acq_price_crypto FROM nfts WHERE contract_address=? AND token_id=? AND chain='ETH'",
            (contract, token_id)
        ).fetchone()
        if existing and existing['acq_price_crypto'] and existing['acq_price_crypto'] != 'N/A':
            continue

        try:
            crypto_amount, usd_amount = fetch_alchemy_tx_value(tx_hash, ALCHEMY_API_KEY, wallet_address)
            if crypto_amount and crypto_amount not in ('N/A', '0', '0 ETH'):
                conn.execute("""
                    UPDATE nfts SET
                        acq_price_crypto = ?,
                        acq_price_usd = ?,
                        acquisition_tx = ?,
                        crypto = 'ETH',
                        updated_at = datetime('now')
                    WHERE contract_address = ? AND token_id = ? AND chain = 'ETH'
                """, (crypto_amount, usd_amount, tx_hash, contract, token_id))
                enriched += 1
                print(f"    {crypto_amount} ({usd_amount}) — {nft.get('name', 'Unnamed')[:40]}")
        except Exception as e:
            print(f"    Price fetch failed for {contract}:{token_id}: {e}")

        time.sleep(0.2)  # Alchemy rate limit is generous

    conn.commit()
    return enriched


def _enrich_xtz_prices(conn, nfts: list, wallet_address: str):
    """Fetch acquisition prices for XTZ NFTs that don't have them yet."""
    enriched = 0
    for nft in nfts:
        block_level = nft.get('block_level')
        if not block_level:
            continue

        contract = nft.get('contract_address', '')
        token_id = str(nft.get('token_id', ''))

        # Skip if already has pricing
        existing = conn.execute(
            "SELECT acq_price_crypto FROM nfts WHERE contract_address=? AND token_id=? AND chain='XTZ'",
            (contract, token_id)
        ).fetchone()
        if existing and existing['acq_price_crypto']:
            continue

        try:
            crypto_amount, usd_amount, op_hash = fetch_tzkt_tx_value(
                block_level, wallet_address, nft.get('acquired_date', '')
            )
            if crypto_amount and crypto_amount not in ('N/A', '0', '0 XTZ'):
                conn.execute("""
                    UPDATE nfts SET
                        acq_price_crypto = ?,
                        acq_price_usd = ?,
                        acquisition_tx = ?,
                        crypto = 'XTZ',
                        updated_at = datetime('now')
                    WHERE contract_address = ? AND token_id = ? AND chain = 'XTZ'
                """, (crypto_amount, usd_amount, op_hash or '', contract, token_id))
                enriched += 1
                print(f"    ${usd_amount} — {nft.get('name', 'Unnamed')[:40]}")
        except Exception as e:
            print(f"    Price fetch failed for {contract}:{token_id}: {e}")

        time.sleep(0.3)  # Rate limit TzKT

    conn.commit()
    return enriched


def scan_eth_wallet(address: str, api_key: str, skip_prices: bool = False) -> dict:
    """Scan a single ETH wallet and upsert NFTs with pricing."""
    print(f"  Scanning ETH wallet: {address[:8]}...{address[-4:]}")

    # Use historical mode to get tx_hash for pricing
    nfts = fetch_ethereum_nfts(address, api_key, historical=True)
    print(f"    Found {len(nfts)} transfers")

    conn = get_db()
    added = 0
    updated = 0
    for nft in nfts:
        nft['wallet_address'] = address
        if _upsert_nft(conn, nft, 'ETH'):
            added += 1
        else:
            updated += 1
    conn.commit()

    # Enrich prices
    price_count = 0
    if not skip_prices and nfts:
        print(f"    Fetching acquisition prices...")
        price_count = _enrich_eth_prices(conn, nfts, address)

    conn.close()
    return {'found': len(nfts), 'added': added, 'updated': updated, 'priced': price_count}


def scan_xtz_wallet(address: str, skip_prices: bool = False) -> dict:
    """Scan a single XTZ wallet and upsert NFTs with pricing."""
    print(f"  Scanning XTZ wallet: {address[:8]}...{address[-4:]}")

    # Use historical mode to get block_level for pricing
    nfts = fetch_tezos_nfts(address, historical=True)
    print(f"    Found {len(nfts)} transfers")

    conn = get_db()
    added = 0
    updated = 0
    for nft in nfts:
        nft['wallet_address'] = address
        if _upsert_nft(conn, nft, 'XTZ'):
            added += 1
        else:
            updated += 1
    conn.commit()

    # Enrich prices
    price_count = 0
    if not skip_prices and nfts:
        print(f"    Fetching acquisition prices...")
        price_count = _enrich_xtz_prices(conn, nfts, address)

    conn.close()
    return {'found': len(nfts), 'added': added, 'updated': updated, 'priced': price_count}


def scan_all_wallets(skip_prices: bool = False):
    """Scan all configured wallets and import NFTs with pricing."""
    all_wallets = WALLET_ETH | VAULT_ETH
    all_xtz_wallets = WALLET_XTZ | VAULT_XTZ

    if not all_wallets and not all_xtz_wallets:
        print("No wallets configured. Run 'python manage.py setup' first or add WALLET_ETH/WALLET_XTZ to .env")
        return

    total_added = 0
    total_updated = 0
    total_found = 0
    total_priced = 0

    if all_wallets:
        if not ALCHEMY_API_KEY:
            print("Warning: ALCHEMY_API_KEY not set — skipping ETH wallets")
        else:
            for address in all_wallets:
                result = scan_eth_wallet(address, ALCHEMY_API_KEY, skip_prices=skip_prices)
                total_found += result['found']
                total_added += result['added']
                total_updated += result['updated']
                total_priced += result['priced']

    if all_xtz_wallets:
        for address in all_xtz_wallets:
            result = scan_xtz_wallet(address, skip_prices=skip_prices)
            total_found += result['found']
            total_added += result['added']
            total_updated += result['updated']
            total_priced += result['priced']

    print(f"\nWallet scan complete:")
    print(f"  Found: {total_found}")
    print(f"  Added: {total_added}")
    print(f"  Updated: {total_updated}")
    if not skip_prices:
        print(f"  Priced: {total_priced}")


def scan_all_wallets_with_db(skip_prices: bool = False):
    """Scan wallets from both .env and DB wallets table."""
    conn = get_db()
    try:
        db_wallets = conn.execute("SELECT address, chain, is_vault FROM wallets").fetchall()
    except Exception:
        db_wallets = []
    finally:
        conn.close()

    eth_addrs = set(WALLET_ETH) | set(VAULT_ETH)
    xtz_addrs = set(WALLET_XTZ) | set(VAULT_XTZ)

    for w in db_wallets:
        if w['chain'] == 'ETH':
            eth_addrs.add(w['address'])
        elif w['chain'] == 'XTZ':
            xtz_addrs.add(w['address'])

    if not eth_addrs and not xtz_addrs:
        print("No wallets configured.")
        return

    total_added = 0
    total_updated = 0
    total_found = 0
    total_priced = 0

    if eth_addrs and ALCHEMY_API_KEY:
        for address in eth_addrs:
            result = scan_eth_wallet(address, ALCHEMY_API_KEY, skip_prices=skip_prices)
            total_found += result['found']
            total_added += result['added']
            total_updated += result['updated']
            total_priced += result['priced']

    for address in xtz_addrs:
        result = scan_xtz_wallet(address, skip_prices=skip_prices)
        total_found += result['found']
        total_added += result['added']
        total_updated += result['updated']
        total_priced += result['priced']

    print(f"\nWallet scan complete:")
    print(f"  Found: {total_found}")
    print(f"  Added: {total_added}")
    print(f"  Updated: {total_updated}")
    if not skip_prices:
        print(f"  Priced: {total_priced}")
