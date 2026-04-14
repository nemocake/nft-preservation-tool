"""
Wallet Scan — Import NFTs from configured wallet addresses into the collection DB.

Uses historical transfer mode to capture tx_hash/block_level for price enrichment.
After upserting NFTs, fetches acquisition prices via Etherscan (ETH) and TzKT (XTZ).
"""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from backend.config import ALCHEMY_API_KEY, WALLET_ETH, WALLET_XTZ, VAULT_ETH, VAULT_XTZ
from backend.services.database import get_db
from backend.services.ethereum import fetch_ethereum_nfts
from backend.services.tezos import fetch_tezos_nfts
from backend.services.price_service import fetch_alchemy_tx_value, fetch_tzkt_tx_value


# ---------------------------------------------------------------------------
# Scan progress tracking
#
# Single module-level dict the scan flow updates at every phase boundary.
# Exposed to the frontend via /api/db/wallets/scan/status so the sidebar can
# render live progress — "Fetching ETH transfers...", "Pricing (42/132)...",
# etc. — instead of the coarse "Found N items" text.
#
# Single-writer, single-reader design: the tool runs one scan at a time
# (scan_all_wallets_with_db kicks off from a single Flask background thread)
# and any number of pollers read.
# ---------------------------------------------------------------------------

_scan_progress = {
    'active': False,
    'phase': '',        # Stable key, e.g. 'pricing_eth' — frontend can branch on it
    'message': '',      # Human-readable current activity
    'current': 0,       # Progress counter (may stay 0 when total is unknown)
    'total': 0,         # Denominator when known
    'items_added': 0,   # Running total of new rows
    'started_at': None, # ISO timestamp of scan start
    'finished_at': None,
}


def _set_progress(phase: str, message: str = '', current: int = 0, total: int = 0):
    """Update the shared scan progress state."""
    _scan_progress['phase'] = phase
    _scan_progress['message'] = message
    _scan_progress['current'] = current
    _scan_progress['total'] = total


def get_scan_progress() -> dict:
    """Snapshot of current scan state. Safe to read from any thread."""
    return dict(_scan_progress)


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
    creator_address = nft.get('creator_address', '') or ''
    image = nft.get('image', '') or nft.get('image_url', '') or ''
    animation_url = nft.get('animation_url', '')
    file_type = nft.get('file_type', 'Other')
    collection_name = nft.get('collection_name', '') or nft.get('collection', '')
    platform = nft.get('platform', '')
    token_uri = nft.get('token_uri', '')
    description = nft.get('description', '')
    external_url = nft.get('external_url', '')
    metadata_name = nft.get('metadata_name', '')
    metadata_description = nft.get('metadata_description', '')
    iteration_hash = nft.get('iteration_hash', '')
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
                creator_address = COALESCE(NULLIF(?, ''), creator_address),
                metadata_image = COALESCE(NULLIF(?, ''), metadata_image),
                metadata_animation_url = COALESCE(NULLIF(?, ''), metadata_animation_url),
                metadata_external_url = COALESCE(NULLIF(?, ''), metadata_external_url),
                metadata_name = COALESCE(NULLIF(?, ''), metadata_name),
                metadata_description = COALESCE(NULLIF(?, ''), metadata_description),
                iteration_hash = COALESCE(NULLIF(?, ''), iteration_hash),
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
              artist, creator_address, image, animation_url,
              external_url, metadata_name, metadata_description, iteration_hash,
              file_type,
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
                contract_address, token_id, chain, name, artist, creator_address,
                metadata_image, metadata_animation_url,
                metadata_external_url, metadata_name, metadata_description,
                iteration_hash,
                file_type,
                collection_name, platform, token_uri, description,
                acq_date, acq_price_crypto, acq_price_usd, inflow_tx,
                crypto, owner_address, acquired_by_wallet,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      datetime('now'), datetime('now'))
        """, (contract, token_id, chain, name, artist, creator_address,
              image, animation_url,
              external_url, metadata_name, metadata_description,
              iteration_hash,
              file_type,
              collection_name, platform, token_uri, description,
              acq_date, acq_price_crypto, acq_price_usd, inflow_tx,
              crypto, explicit_owner, scanning_wallet))
        return True


def _enrich_eth_prices(conn, nfts: list, wallet_address: str):
    """Fetch acquisition prices for ETH NFTs via Alchemy RPC.

    Parallelised — network I/O is the bottleneck, not Alchemy's rate limit.
    Three workers is comfortably under Alchemy free-tier capacity
    (~17 req/s for eth_getTransactionByHash) and cuts wall time by 2-3x
    versus the old serial `time.sleep(0.2)` loop.
    """
    from backend.config import ALCHEMY_API_KEY

    # First pass: filter items that need pricing.
    to_price = []
    for nft in nfts:
        tx_hash = nft.get('tx_hash', '')
        if not tx_hash:
            continue
        contract = nft.get('contract_address', '')
        token_id = str(nft.get('token_id', ''))
        existing = conn.execute(
            "SELECT acq_price_crypto FROM nfts WHERE contract_address=? AND token_id=? AND chain='ETH'",
            (contract, token_id)
        ).fetchone()
        if existing and existing['acq_price_crypto'] and existing['acq_price_crypto'] != 'N/A':
            continue
        to_price.append(nft)

    total = len(to_price)
    if not total:
        return 0

    def _fetch_one(nft):
        try:
            crypto, usd = fetch_alchemy_tx_value(nft['tx_hash'], ALCHEMY_API_KEY, wallet_address)
            return nft, crypto, usd, None
        except Exception as e:
            return nft, None, None, str(e)

    enriched = 0
    completed = 0
    _set_progress('pricing_eth', f'Fetching ETH prices (0/{total})', 0, total)

    # Network fetches run in parallel; DB writes stay on the main thread so
    # we don't need to open per-thread sqlite connections.
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_fetch_one, nft) for nft in to_price]
        for fut in as_completed(futures):
            nft, crypto, usd, err = fut.result()
            completed += 1
            _set_progress('pricing_eth', f'Fetching ETH prices ({completed}/{total})', completed, total)
            if err:
                print(f"    Price fetch failed for {nft.get('name', 'Unnamed')[:40]}: {err}")
                continue
            if not crypto or crypto in ('N/A', '0', '0 ETH'):
                continue
            conn.execute("""
                UPDATE nfts SET
                    acq_price_crypto = ?,
                    acq_price_usd = ?,
                    acquisition_tx = ?,
                    crypto = 'ETH',
                    updated_at = datetime('now')
                WHERE contract_address = ? AND token_id = ? AND chain = 'ETH'
            """, (crypto, usd, nft['tx_hash'],
                  nft.get('contract_address', ''), str(nft.get('token_id', ''))))
            enriched += 1
            print(f"    {crypto} ({usd}) — {nft.get('name', 'Unnamed')[:40]}")

    conn.commit()
    return enriched


def _enrich_xtz_prices(conn, nfts: list, wallet_address: str):
    """Fetch acquisition prices for XTZ NFTs that don't have them yet.

    Parallelised with 3 workers; same shape as the ETH enrichment above.
    """
    to_price = []
    for nft in nfts:
        block_level = nft.get('block_level')
        if not block_level:
            continue
        contract = nft.get('contract_address', '')
        token_id = str(nft.get('token_id', ''))
        existing = conn.execute(
            "SELECT acq_price_crypto FROM nfts WHERE contract_address=? AND token_id=? AND chain='XTZ'",
            (contract, token_id)
        ).fetchone()
        if existing and existing['acq_price_crypto']:
            continue
        to_price.append(nft)

    total = len(to_price)
    if not total:
        return 0

    def _fetch_one(nft):
        try:
            crypto, usd, op_hash = fetch_tzkt_tx_value(
                nft['block_level'], wallet_address, nft.get('acquired_date', '')
            )
            return nft, crypto, usd, op_hash, None
        except Exception as e:
            return nft, None, None, None, str(e)

    enriched = 0
    completed = 0
    _set_progress('pricing_xtz', f'Fetching XTZ prices (0/{total})', 0, total)

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_fetch_one, nft) for nft in to_price]
        for fut in as_completed(futures):
            nft, crypto, usd, op_hash, err = fut.result()
            completed += 1
            _set_progress('pricing_xtz', f'Fetching XTZ prices ({completed}/{total})', completed, total)
            if err:
                print(f"    Price fetch failed for {nft.get('name', 'Unnamed')[:40]}: {err}")
                continue
            if not crypto or crypto in ('N/A', '0', '0 XTZ'):
                continue
            conn.execute("""
                UPDATE nfts SET
                    acq_price_crypto = ?,
                    acq_price_usd = ?,
                    acquisition_tx = ?,
                    crypto = 'XTZ',
                    updated_at = datetime('now')
                WHERE contract_address = ? AND token_id = ? AND chain = 'XTZ'
            """, (crypto, usd, op_hash or '',
                  nft.get('contract_address', ''), str(nft.get('token_id', ''))))
            enriched += 1
            print(f"    ${usd} — {nft.get('name', 'Unnamed')[:40]}")

    conn.commit()
    return enriched


def scan_eth_wallet(address: str, api_key: str, skip_prices: bool = False) -> dict:
    """Scan a single ETH wallet and upsert NFTs with pricing."""
    short = f"{address[:8]}...{address[-4:]}"
    print(f"  Scanning ETH wallet: {short}")
    _set_progress('fetching_eth', f'Fetching ETH transfers for {short}')

    # Use historical mode to get tx_hash for pricing
    nfts = fetch_ethereum_nfts(address, api_key, historical=True)
    print(f"    Found {len(nfts)} transfers")

    conn = get_db()
    added = 0
    updated = 0
    _set_progress('upserting_eth', f'Saving {len(nfts)} ETH items', 0, len(nfts))
    for idx, nft in enumerate(nfts, 1):
        nft['wallet_address'] = address
        if _upsert_nft(conn, nft, 'ETH'):
            added += 1
        else:
            updated += 1
        if idx % 25 == 0:
            _set_progress('upserting_eth', f'Saving ETH items ({idx}/{len(nfts)})', idx, len(nfts))
    _scan_progress['items_added'] += added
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
    short = f"{address[:8]}...{address[-4:]}"
    print(f"  Scanning XTZ wallet: {short}")
    _set_progress('fetching_xtz', f'Fetching XTZ transfers for {short}')

    # Use historical mode to get block_level for pricing
    nfts = fetch_tezos_nfts(address, historical=True)
    print(f"    Found {len(nfts)} transfers")

    # Token-level objkt.com lookup for items whose TzKT metadata didn't
    # surface a creator (fxhash is the big case — it stores artist links in
    # a separate mapping contract, so `token.metadata.creators` is empty
    # for every fxhash piece even though objkt indexes the data fine).
    # One GraphQL query per fa_contract, batched by token_id.
    missing_creator_tokens: Dict[str, List[str]] = {}
    for n in nfts:
        if n.get('creator_address'):
            continue
        fa = n.get('contract_address')
        tid = str(n.get('token_id') or '')
        if fa and tid:
            missing_creator_tokens.setdefault(fa, []).append(tid)

    if missing_creator_tokens:
        total_missing = sum(len(v) for v in missing_creator_tokens.values())
        _set_progress(
            'resolving_artists',
            f'Looking up {total_missing} creator(s) via objkt.com token index',
            0, total_missing,
        )
        from backend.services.tezos import resolve_objkt_token_creators
        token_creators = resolve_objkt_token_creators(missing_creator_tokens)
        filled_addr = 0
        filled_name = 0
        for n in nfts:
            key = (n.get('contract_address', ''), str(n.get('token_id') or ''))
            entry = token_creators.get(key)
            if not entry:
                continue
            if not n.get('creator_address') and entry.get('address'):
                n['creator_address'] = entry['address']
                filled_addr += 1
            if not n.get('artist') and entry.get('name'):
                n['artist'] = entry['name']
                filled_name += 1
        _set_progress(
            'resolving_artists',
            f'objkt token lookup: +{filled_addr} address(es), +{filled_name} name(s)',
            total_missing, total_missing,
        )

    # Holder-level name lookup for any items that have a creator_address
    # (from metadata or from the token query above) but still no name.
    unresolved = {
        n.get('creator_address') for n in nfts
        if n.get('creator_address') and not n.get('artist')
    }
    if unresolved:
        _set_progress(
            'resolving_artists',
            f'Resolving {len(unresolved)} artist name(s) via objkt holders',
            0, len(unresolved),
        )
        from backend.services.tezos import resolve_objkt_aliases
        alias_map = resolve_objkt_aliases(unresolved)
        for n in nfts:
            addr = n.get('creator_address')
            if addr and not n.get('artist'):
                resolved = alias_map.get(addr, '')
                if resolved:
                    n['artist'] = resolved
        _set_progress(
            'resolving_artists',
            f'Holder lookup resolved {len(alias_map)}/{len(unresolved)} name(s)',
            len(unresolved), len(unresolved),
        )

    conn = get_db()
    added = 0
    updated = 0
    _set_progress('upserting_xtz', f'Saving {len(nfts)} XTZ items', 0, len(nfts))
    for idx, nft in enumerate(nfts, 1):
        nft['wallet_address'] = address
        if _upsert_nft(conn, nft, 'XTZ'):
            added += 1
        else:
            updated += 1
        if idx % 25 == 0:
            _set_progress('upserting_xtz', f'Saving XTZ items ({idx}/{len(nfts)})', idx, len(nfts))
    _scan_progress['items_added'] += added
    conn.commit()

    # Enrich prices
    price_count = 0
    if not skip_prices and nfts:
        print(f"    Fetching acquisition prices...")
        price_count = _enrich_xtz_prices(conn, nfts, address)

    conn.close()
    return {'found': len(nfts), 'added': added, 'updated': updated, 'priced': price_count}


def _run_post_scan_steps():
    """Shared wrap-up: auto-classify platform/medium, then initialize backup
    folders with token_uri.json sidecars. Called at the tail of both
    scan_all_wallets and scan_all_wallets_with_db so every scan path leaves
    the DB ready for the Backup Tester."""
    try:
        from backend.services.backfill_metadata import classify_collection
        _set_progress('classifying', 'Classifying platform / medium...')
        print("\nClassifying platform / medium...")
        classify_collection()
    except Exception as e:
        print(f"  Classify step failed: {e}")

    try:
        from backend.services.backup_download import init_backup_folders
        _set_progress('init_folders', 'Initializing backup folders...')
        print("Initializing backup folders...")
        conn = get_db()
        try:
            init_backup_folders(
                conn=conn,
                verbose=False,
                on_progress=lambda cur, tot, msg: _set_progress('init_folders', msg, cur, tot),
            )
        finally:
            conn.close()
    except Exception as e:
        print(f"  Folder init failed: {e}")


def scan_all_wallets(skip_prices: bool = False):
    """Scan all configured wallets and import NFTs with pricing."""
    all_wallets = WALLET_ETH | VAULT_ETH
    all_xtz_wallets = WALLET_XTZ | VAULT_XTZ

    if not all_wallets and not all_xtz_wallets:
        print("No wallets configured. Run 'python manage.py setup' first or add WALLET_ETH/WALLET_XTZ to .env")
        return

    _scan_progress.update({
        'active': True,
        'items_added': 0,
        'started_at': datetime.now(timezone.utc).isoformat(),
        'finished_at': None,
    })
    _set_progress('starting', 'Starting scan...')

    total_added = 0
    total_updated = 0
    total_found = 0
    total_priced = 0

    try:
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

        _run_post_scan_steps()
    finally:
        _scan_progress['finished_at'] = datetime.now(timezone.utc).isoformat()
        _scan_progress['active'] = False
        _set_progress('done', f'Done. {total_added} new, {total_updated} updated.')

    print(f"\nWallet scan complete:")
    print(f"  Found: {total_found}")
    print(f"  Added: {total_added}")
    print(f"  Updated: {total_updated}")
    if not skip_prices:
        print(f"  Priced: {total_priced}")


def scan_all_wallets_with_db(skip_prices: bool = False, alchemy_key: str = None):
    """Scan wallets from both .env and DB wallets table.

    Args:
        skip_prices: when True, skip the per-item acquisition-price lookup.
        alchemy_key: explicit Alchemy key from the caller (typically the UI
            profile). Falls back to the ALCHEMY_API_KEY env var. If both
            are missing AND there are ETH wallets to scan, the ETH branch
            is skipped with a clearly reported warning (previously silent).

    Post-scan steps (classify + init backup folders) run automatically so the
    DB is Backup-Tester-ready the moment this returns. Progress is exposed
    via the `_scan_progress` dict for the /api/db/wallets/scan/status endpoint.
    """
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

    effective_key = (alchemy_key or '').strip() or ALCHEMY_API_KEY

    _scan_progress.update({
        'active': True,
        'items_added': 0,
        'started_at': datetime.now(timezone.utc).isoformat(),
        'finished_at': None,
    })
    _set_progress('starting', 'Starting scan...')

    total_added = 0
    total_updated = 0
    total_found = 0
    total_priced = 0

    try:
        if eth_addrs:
            if not effective_key:
                # Loud warning — was previously silent, which is how we ended
                # up shipping ETH wallets that returned zero items.
                msg = f'Skipping {len(eth_addrs)} ETH wallet(s): no Alchemy API key provided'
                _set_progress('warning_no_alchemy_key', msg)
                print(f"\nWarning: {msg}. Add one in Wallet Profile (or set ALCHEMY_API_KEY in .env).")
            else:
                for address in eth_addrs:
                    result = scan_eth_wallet(address, effective_key, skip_prices=skip_prices)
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

        _run_post_scan_steps()
    finally:
        _scan_progress['finished_at'] = datetime.now(timezone.utc).isoformat()
        _scan_progress['active'] = False
        _set_progress('done', f'Done. {total_added} new, {total_updated} updated.')

    print(f"\nWallet scan complete:")
    print(f"  Found: {total_found}")
    print(f"  Added: {total_added}")
    print(f"  Updated: {total_updated}")
    if not skip_prices:
        print(f"  Priced: {total_priced}")
