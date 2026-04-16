"""Database-backed collection API routes."""

import csv
import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Blueprint, jsonify, request, send_file, send_from_directory

from backend.services.database import get_db, row_to_dict, rows_to_dicts

db_bp = Blueprint('db', __name__)


@db_bp.route('/collection')
def get_collection():
    """Get paginated, filterable collection."""
    conn = get_db()
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 50, type=int)
        search = request.args.get('search', '').strip()
        chain = request.args.get('chain', '').strip()
        platform = request.args.get('platform', '').strip()
        medium = request.args.get('medium', '').strip()
        has_backup = request.args.get('has_backup', '').strip()
        category = request.args.get('category', '').strip()
        custody = request.args.get('custody', '').strip()
        sort = request.args.get('sort', 'name')
        order = request.args.get('order', 'asc')

        conditions = []
        params = []

        if search:
            conditions.append("(name LIKE ? OR artist LIKE ? OR platform LIKE ? OR description LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like, like])
        if chain:
            conditions.append("chain = ?")
            params.append(chain)
        if platform:
            conditions.append("platform = ?")
            params.append(platform)
        if medium:
            conditions.append("(medium = ? OR file_type = ?)")
            params.extend([medium, medium])
        if has_backup == 'true':
            conditions.append("backup_has_media = 1")
        elif has_backup == 'false':
            conditions.append("backup_has_media = 0")
        if category:
            conditions.append("medium = ?")
            params.append(category)
        if custody == 'in_vault':
            from backend.config import MAIN_VAULTS
            if MAIN_VAULTS:
                vault_cond = " OR ".join(f"LOWER(owner_address) LIKE '%{v.lower()}%'" for v in MAIN_VAULTS)
                conditions.append(f"({vault_cond})")
        elif custody == 'out_vault':
            from backend.config import MAIN_VAULTS
            if MAIN_VAULTS:
                vault_cond = " AND ".join(f"LOWER(owner_address) NOT LIKE '%{v.lower()}%'" for v in MAIN_VAULTS)
                conditions.append(f"(owner_address IS NULL OR owner_address = '' OR ({vault_cond}))")

        where = ""
        if conditions:
            where = "WHERE " + " AND ".join(conditions)

        # Validate sort column
        allowed_sorts = {
            'name', 'artist', 'platform', 'acq_date',
            'preservation_score', 'chain',
        }
        if sort not in allowed_sorts:
            sort = 'name'
        if order not in ('asc', 'desc'):
            order = 'asc'

        # Handle NULLs in sort - push nulls to end
        sort_clause = f"ORDER BY {sort} IS NULL, {sort} {order}"

        # Count total
        count_row = conn.execute(f"SELECT COUNT(*) as cnt FROM nfts {where}", params).fetchone()
        total = count_row['cnt']

        # Fetch page
        offset = (page - 1) * per_page
        rows = conn.execute(
            f"SELECT * FROM nfts {where} {sort_clause} LIMIT ? OFFSET ?",
            params + [per_page, offset]
        ).fetchall()
    finally:
        conn.close()

    return jsonify({
        'items': rows_to_dicts(rows),
        'total': total,
        'page': page,
        'per_page': per_page,
        'pages': (total + per_page - 1) // per_page,
    })


@db_bp.route('/collection/<int:item_id>')
def get_item(item_id):
    """Get single item detail."""
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM nfts WHERE id = ?", (item_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(row_to_dict(row))


@db_bp.route('/collection/<int:item_id>/media')
def get_media(item_id):
    """Serve local backup media file."""
    from backend.config import COLLECTION_DIR, BACKUP_DIRS

    conn = get_db()
    try:
        row = conn.execute("SELECT backup_path, backup_media_ext FROM nfts WHERE id = ?", (item_id,)).fetchone()
    finally:
        conn.close()

    if not row or not row['backup_path']:
        return jsonify({'error': 'No backup media'}), 404

    folder = os.path.realpath(row['backup_path'])

    # Validate path against allowed directories
    allowed_dirs = [os.path.realpath(COLLECTION_DIR)] + [os.path.realpath(d) for d in BACKUP_DIRS]
    if not any(folder.startswith(d) for d in allowed_dirs):
        return jsonify({'error': 'Access denied'}), 403

    if not os.path.isdir(folder):
        return jsonify({'error': 'Backup folder not found'}), 404

    # Find artwork file
    for f in os.listdir(folder):
        if f.startswith('artwork'):
            return send_from_directory(folder, f)

    return jsonify({'error': 'Media file not found in folder'}), 404


@db_bp.route('/collection/<int:item_id>/open-folder', methods=['POST'])
def open_folder(item_id):
    """Open backup folder in OS file explorer (Windows / macOS / Linux)."""
    import subprocess
    import sys
    from backend.config import COLLECTION_DIR, BACKUP_DIRS

    conn = get_db()
    try:
        row = conn.execute("SELECT backup_path FROM nfts WHERE id = ?", (item_id,)).fetchone()
    finally:
        conn.close()

    if not row or not row['backup_path']:
        return jsonify({'error': 'No backup path'}), 404

    folder = os.path.realpath(row['backup_path'])

    allowed_dirs = [os.path.realpath(COLLECTION_DIR)] + [os.path.realpath(d) for d in BACKUP_DIRS]
    if not any(folder.startswith(d) for d in allowed_dirs):
        return jsonify({'error': 'Access denied'}), 403

    if not os.path.isdir(folder):
        return jsonify({'error': 'Folder not found'}), 404

    # Dispatch to the native file manager for each platform.
    if sys.platform == 'win32':
        cmd = ['explorer', folder]
    elif sys.platform == 'darwin':
        cmd = ['open', folder]
    else:
        cmd = ['xdg-open', folder]

    try:
        subprocess.Popen(cmd)
    except FileNotFoundError:
        return jsonify({'error': f'File manager not available ({cmd[0]})'}), 500

    return jsonify({'ok': True, 'path': folder})


@db_bp.route('/stats')
def get_stats():
    """Dashboard stats and gap counts."""
    conn = get_db()
    try:
        total = conn.execute("SELECT COUNT(*) as cnt FROM nfts").fetchone()['cnt']
        backed_up = conn.execute("SELECT COUNT(*) as cnt FROM nfts WHERE backup_has_media = 1").fetchone()['cnt']
        has_media = conn.execute("SELECT COUNT(*) as cnt FROM nfts WHERE backup_has_media = 1").fetchone()['cnt']
        avg_score = conn.execute("SELECT AVG(preservation_score) as avg FROM nfts WHERE preservation_score IS NOT NULL").fetchone()['avg']
        # Count items in configured wallets
        from backend.config import MAIN_VAULTS
        vault_conditions = " OR ".join(f"LOWER(owner_address) LIKE '%{v.lower()}%'" for v in MAIN_VAULTS) if MAIN_VAULTS else "0"
        in_vault = conn.execute(f"SELECT COUNT(*) as cnt FROM nfts WHERE {vault_conditions}").fetchone()['cnt']
        unmatched = conn.execute("SELECT COUNT(*) as cnt FROM unmatched_backups WHERE is_spam = 0").fetchone()['cnt']
        spam = conn.execute("SELECT COUNT(*) as cnt FROM unmatched_backups WHERE is_spam = 1").fetchone()['cnt']

        # Chain breakdown
        chains = rows_to_dicts(conn.execute(
            "SELECT chain, COUNT(*) as cnt FROM nfts WHERE chain IS NOT NULL GROUP BY chain ORDER BY cnt DESC"
        ).fetchall())

        # Platform breakdown (top 20)
        platforms = rows_to_dicts(conn.execute(
            "SELECT platform, COUNT(*) as cnt FROM nfts WHERE platform != '' GROUP BY platform ORDER BY cnt DESC LIMIT 20"
        ).fetchall())

        # Score distribution
        score_dist = rows_to_dicts(conn.execute("""
            SELECT
                CASE
                    WHEN preservation_score >= 75 THEN 'high'
                    WHEN preservation_score >= 40 THEN 'medium'
                    WHEN preservation_score > 0 THEN 'low'
                    ELSE 'unscored'
                END as tier,
                COUNT(*) as cnt
            FROM nfts GROUP BY tier
        """).fetchall())
        enriched = conn.execute("SELECT COUNT(*) as cnt FROM nfts WHERE token_uri IS NOT NULL AND token_uri != ''").fetchone()['cnt']
    finally:
        conn.close()

    return jsonify({
        'total': total,
        'backed_up': backed_up,
        'has_media': has_media,
        'enriched': enriched,
        'needs_enrichment': total - enriched,
        'missing_backup': total - backed_up,
        'in_vault': in_vault,
        'avg_preservation': round(avg_score, 1) if avg_score else 0,
        'unmatched_backups': unmatched,
        'spam': spam,
        'chains': chains,
        'platforms': platforms,
        'score_distribution': score_dist,
    })


@db_bp.route('/artists')
def get_artists():
    """Artist list with counts."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT artist, COUNT(*) as cnt FROM nfts WHERE artist != '' GROUP BY artist ORDER BY cnt DESC"
        ).fetchall()
    finally:
        conn.close()
    return jsonify(rows_to_dicts(rows))


@db_bp.route('/config/vaults')
def get_configured_vaults():
    """Return all wallet/vault addresses (from DB + .env).

    Legacy shape — flat list of every configured address. Retained for
    back-compat with any caller that doesn't care about hot/vault split.
    Prefer /config/wallet-classes for custody-aware UI.
    """
    from backend.config import MAIN_VAULTS
    conn = get_db()
    try:
        db_wallets = conn.execute("SELECT address FROM wallets").fetchall()
    except Exception:
        db_wallets = []
    finally:
        conn.close()
    all_addrs = set(MAIN_VAULTS)
    for w in db_wallets:
        all_addrs.add(w['address'])
    return jsonify(list(all_addrs))


@db_bp.route('/config/wallet-classes')
def get_wallet_classes():
    """Return {hot: [...], vault: [...]} lowercase-normalized.

    Source of truth for the frontend Owner column's tier badges (Vault / Hot /
    External / —) and the wallet-profile toggle pill. Merges env-seed
    (WALLET_* = hot, VAULT_* = vault) with DB `wallets.is_vault` — DB flag wins.
    """
    from backend.services.preservation_v2 import load_wallet_classes
    classes = load_wallet_classes()
    return jsonify({
        'hot': sorted(classes['hot']),
        'vault': sorted(classes['vault']),
    })


@db_bp.route('/wallets')
def get_wallets():
    """List all configured wallets."""
    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM wallets ORDER BY chain, added_at").fetchall()
    except Exception:
        rows = []
    finally:
        conn.close()
    return jsonify(rows_to_dicts(rows))


@db_bp.route('/wallets', methods=['POST'])
def add_wallet():
    """Add a wallet address."""
    data = request.get_json() or {}
    address = data.get('address', '').strip()
    chain = data.get('chain', 'ETH').upper()
    label = data.get('label', '').strip()
    is_vault = 1 if data.get('is_vault') else 0

    if not address:
        return jsonify({'error': 'Address required'}), 400
    if chain not in ('ETH', 'XTZ'):
        return jsonify({'error': 'Chain must be ETH or XTZ'}), 400

    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO wallets (address, chain, label, is_vault) VALUES (?, ?, ?, ?)",
            (address, chain, label, is_vault)
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True})


@db_bp.route('/wallets/<int:wallet_id>', methods=['DELETE'])
def remove_wallet(wallet_id):
    """Remove a wallet."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM wallets WHERE id = ?", (wallet_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True})


@db_bp.route('/wallets/<int:wallet_id>', methods=['PUT', 'PATCH'])
def update_wallet(wallet_id):
    """Update wallet fields. Accepts partial {is_vault, label} body.

    Flipping is_vault changes custody scoring for every NFT acquired by or
    currently held in this wallet. The caller (UI) should prompt the user
    to recompute-scores after a classification change — this endpoint does
    not run that recompute itself (could be slow on large collections).
    """
    data = request.get_json(silent=True) or {}
    fields = []
    params = []
    if 'is_vault' in data:
        fields.append("is_vault = ?")
        params.append(1 if data.get('is_vault') else 0)
    if 'label' in data:
        fields.append("label = ?")
        params.append((data.get('label') or '').strip())
    if not fields:
        return jsonify({'ok': True, 'changed': False})
    params.append(wallet_id)
    conn = get_db()
    try:
        conn.execute(f"UPDATE wallets SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True, 'changed': True})


@db_bp.route('/wallets/scan', methods=['POST'])
def scan_wallets():
    """Scan all wallets (DB + .env) and import NFTs.

    Accepts an optional JSON body { api_key: "..." } so the UI's
    Alchemy key (stored in browser localStorage) can be threaded through
    to the backend scan. Falls back to the ALCHEMY_API_KEY env var.

    Belt-and-braces persistence: if the caller supplies a key and `.env`
    doesn't already have one, we write it through to `.env` so the next
    scan / backfill run has it even if the browser's localStorage is
    cleared. Users reported scans completing with zero ETH results
    because they'd pasted a key in the sidebar without triggering the
    input's blur handler — so the scan ran with the key in-memory but
    nothing ever hit disk. Persisting inside the scan POST closes that
    gap without requiring correct input focus etiquette.
    """
    import threading
    from backend.services.wallet_scan import scan_all_wallets_with_db
    from backend.services.config_writer import upsert_env_var, read_env_var

    body = request.get_json(silent=True) or {}
    api_key = (body.get('api_key') or '').strip() or None

    if api_key:
        try:
            existing = read_env_var('ALCHEMY_API_KEY') or ''
            if existing != api_key:
                upsert_env_var('ALCHEMY_API_KEY', api_key)
        except OSError:
            # Non-fatal — scan can still run with the in-memory key.
            pass

    def _run():
        scan_all_wallets_with_db(alchemy_key=api_key)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return jsonify({'ok': True, 'status': 'started'})


@db_bp.route('/wallets/scan/status')
def scan_wallets_status():
    """Live progress for the most recent Scan All Wallets run.

    Returns the shared _scan_progress dict — phase key, human-readable
    message, current/total counters, items_added, timestamps, active flag.
    Frontend polls this to render a phase breakdown in the sidebar.
    """
    from backend.services.wallet_scan import get_scan_progress
    return jsonify(get_scan_progress())


@db_bp.route('/version')
def get_version():
    """Return update-availability info for the About modal.

    Cached 6 hours server-side to stay under GitHub's rate limit. Pass
    ?force=1 to bypass the cache (e.g. the About modal's "Refresh" action).
    """
    from backend.services.version import check_for_update
    force = request.args.get('force') == '1'
    return jsonify(check_for_update(force=force))


@db_bp.route('/config/alchemy-key', methods=['GET', 'POST'])
def alchemy_key_config():
    """Persist the Alchemy API key to the project's .env file.

    GET returns { has_key: bool } — we never ship the key back to the
    frontend, only confirm whether one is stored. POST body is
    { api_key: "..." }; an empty string deletes (writes empty value).
    """
    from backend.services.config_writer import upsert_env_var, read_env_var

    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        key = (body.get('api_key') or '').strip()
        if not key:
            return jsonify({'error': 'api_key required'}), 400
        try:
            upsert_env_var('ALCHEMY_API_KEY', key)
        except OSError as e:
            return jsonify({'error': f'Could not write .env: {e}'}), 500
        return jsonify({'ok': True, 'has_key': True})

    return jsonify({'has_key': bool(read_env_var('ALCHEMY_API_KEY'))})


@db_bp.route('/platforms')
def get_platforms():
    """Platform list with counts."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT platform, COUNT(*) as cnt FROM nfts WHERE platform != '' GROUP BY platform ORDER BY cnt DESC"
        ).fetchall()
    finally:
        conn.close()
    return jsonify(rows_to_dicts(rows))


@db_bp.route('/gaps')
def get_gaps():
    """Items missing data."""
    conn = get_db()
    try:
        no_backup = rows_to_dicts(conn.execute(
            "SELECT id, name, artist, platform, chain, acq_date FROM nfts WHERE backup_has_media = 0 ORDER BY name LIMIT 100"
        ).fetchall())
        no_enrichment = rows_to_dicts(conn.execute(
            "SELECT id, name, artist, platform, chain FROM nfts WHERE token_uri IS NULL AND contract_address IS NOT NULL ORDER BY name LIMIT 100"
        ).fetchall())
        no_contract = rows_to_dicts(conn.execute(
            "SELECT id, name, artist, platform FROM nfts WHERE contract_address IS NULL ORDER BY name"
        ).fetchall())
    finally:
        conn.close()
    return jsonify({
        'no_backup': no_backup,
        'no_enrichment': no_enrichment,
        'no_contract': no_contract,
    })


@db_bp.route('/import/scan-wallet', methods=['POST'])
def trigger_wallet_scan():
    """Trigger wallet scan to import NFTs."""
    from backend.services.wallet_scan import scan_all_wallets
    scan_all_wallets()
    return jsonify({'status': 'ok'})


@db_bp.route('/import/backfill-eth', methods=['POST'])
def trigger_backfill_eth():
    """Trigger ETH metadata backfill via Alchemy."""
    from backend.services.backfill_metadata import backfill_eth
    api_key = request.json.get('api_key') if request.is_json else None
    if not api_key:
        return jsonify({'error': 'api_key is required'}), 400
    limit = request.args.get('limit', type=int)
    force = request.args.get('force', 'false').lower() == 'true'
    result = backfill_eth(api_key, limit=limit, force=force)
    return jsonify(result)


@db_bp.route('/import/backfill-xtz', methods=['POST'])
def trigger_backfill_xtz():
    """Trigger XTZ metadata backfill via TzKT."""
    from backend.services.backfill_metadata import backfill_xtz
    limit = request.args.get('limit', type=int)
    force = request.args.get('force', 'false').lower() == 'true'
    result = backfill_xtz(limit=limit, force=force)
    return jsonify(result)


@db_bp.route('/import/download-backups', methods=['POST'])
def trigger_download_backups():
    """Trigger backup download for missing items."""
    from backend.services.backup_download import run
    limit = request.args.get('limit', type=int)
    force = request.args.get('force', 'false').lower() == 'true'
    dry_run = request.args.get('dry_run', 'false').lower() == 'true'
    result = run(limit=limit, force=force, dry_run=dry_run)
    return jsonify(result)


@db_bp.route('/import/clubnft', methods=['POST'])
def trigger_clubnft_import():
    """Trigger ClubNFT backup scan."""
    from backend.services.import_clubnft import run
    result = run()
    return jsonify(result)


@db_bp.route('/recompute-scores', methods=['POST'])
def trigger_recompute():
    """Recompute all preservation scores."""
    from backend.services.preservation_v2 import recompute_all
    conn = get_db()
    try:
        updated = recompute_all(conn)
    finally:
        conn.close()
    return jsonify({'updated': updated})


@db_bp.route('/export/csv')
def export_csv():
    """Export full collection as CSV."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM nfts ORDER BY name"
        ).fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    if rows:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row))

    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name='collection_export.csv'
    )




def _find_acquisition_xtz(d, item_id):
    """Find candidate outgoing XTZ transactions near the earliest inflow."""
    import requests as _req
    from backend.config import WALLET_XTZ, VAULT_XTZ
    from backend.services.price_service import fetch_eth_price_at_timestamp

    # Gather all XTZ wallets
    all_xtz_wallets = set(WALLET_XTZ) | set(VAULT_XTZ)
    conn2 = get_db()
    try:
        db_wallets = conn2.execute("SELECT address FROM wallets WHERE chain='XTZ'").fetchall()
        for w in db_wallets:
            all_xtz_wallets.add(w['address'])
    finally:
        conn2.close()

    contract = d['contract_address']
    token_id = d['token_id']
    time_window = request.args.get('hours', 24, type=int)

    # Step 1: Find earliest inflow across all XTZ wallets via TzKT
    earliest_date = None
    earliest_wallet = None
    earliest_level = None

    for wallet in all_xtz_wallets:
        try:
            resp = _req.get('https://api.tzkt.io/v1/tokens/transfers', params={
                'to': wallet,
                'token.contract': contract,
                'token.tokenId': token_id,
                'limit': 10,
                'sort': 'timestamp',
            }, timeout=15)
            if resp.status_code == 200:
                for t in resp.json():
                    ts = t.get('timestamp', '')
                    if ts and (earliest_date is None or ts < earliest_date):
                        earliest_date = ts
                        earliest_wallet = wallet
                        earliest_level = t.get('level')
        except Exception as e:
            print(f"Error checking XTZ wallet {wallet[:10]}: {e}")

    if not earliest_date or not earliest_level:
        return jsonify({
            'item_id': item_id, 'name': d['name'],
            'candidates': [], 'scan_info': {'error': 'No inflow found across XTZ wallets'},
            'wallets_searched': len(all_xtz_wallets),
        })

    # Update DB with earliest inflow
    conn3 = get_db()
    try:
        conn3.execute("""
            UPDATE nfts SET
                acq_date = CASE WHEN ? < COALESCE(acq_date, '9999') THEN ? ELSE acq_date END,
                updated_at = datetime('now')
            WHERE id = ?
        """, (earliest_date, earliest_date, item_id))
        conn3.commit()
    finally:
        conn3.close()

    # Step 2: Search outgoing XTZ from all wallets around that level
    from datetime import datetime as _dt, timedelta as _td
    try:
        inflow_dt = _dt.fromisoformat(earliest_date.replace('Z', '+00:00'))
    except Exception:
        return jsonify({'item_id': item_id, 'name': d['name'], 'candidates': [], 'scan_info': {'error': 'Bad date'}})

    start_ts = (inflow_dt - _td(hours=time_window)).strftime('%Y-%m-%dT%H:%M:%SZ')
    end_ts = (inflow_dt + _td(hours=time_window)).strftime('%Y-%m-%dT%H:%M:%SZ')

    all_candidates = []
    for wallet in all_xtz_wallets:
        try:
            resp = _req.get('https://api.tzkt.io/v1/operations/transactions', params={
                'sender': wallet,
                'timestamp.ge': start_ts,
                'timestamp.le': end_ts,
                'amount.gt': 0,
                'status': 'applied',
                'limit': 50,
            }, timeout=15)
            if resp.status_code == 200:
                for tx in resp.json():
                    amount_xtz = tx.get('amount', 0) / 1_000_000
                    if amount_xtz < 0.01:
                        continue
                    ep = tx.get('parameter', {}).get('entrypoint', '')
                    tx_ts = tx.get('timestamp', '')

                    # Get XTZ/USD price at that time
                    usd_value = None
                    try:
                        quote_resp = _req.get(f'https://api.tzkt.io/v1/quotes?timestamp={tx_ts}&limit=1', timeout=10)
                        if quote_resp.status_code == 200:
                            quotes = quote_resp.json()
                            if quotes:
                                xtz_usd = quotes[0].get('usd', 0)
                                if xtz_usd > 0:
                                    usd_value = round(amount_xtz * xtz_usd, 2)
                    except Exception:
                        pass

                    all_candidates.append({
                        'tx_hash': tx.get('hash', ''),
                        'amount': round(amount_xtz, 4),
                        'token': 'XTZ',
                        'timestamp': tx_ts,
                        'usd_value': usd_value,
                        'entrypoint': ep,
                        'from_wallet': wallet[:8] + '...' + wallet[-4:],
                        'to_address': tx.get('target', {}).get('address', ''),
                    })
        except Exception as e:
            print(f"Error searching XTZ wallet {wallet[:10]}: {e}")

    # Deduplicate
    seen = set()
    unique = []
    for c in all_candidates:
        if c['tx_hash'] not in seen:
            seen.add(c['tx_hash'])
            unique.append(c)

    return jsonify({
        'item_id': item_id,
        'name': d['name'],
        'candidates': unique,
        'scan_info': {'earliest_inflow': earliest_date, 'time_range': [start_ts, end_ts]},
        'wallets_searched': len(all_xtz_wallets),
        'earliest_inflow': earliest_date,
        'earliest_wallet': earliest_wallet[:8] + '...' + earliest_wallet[-4:] if earliest_wallet else None,
    })


@db_bp.route('/collection/<int:item_id>/find-acquisition', methods=['POST'])
def find_acquisition_tx(item_id):
    """Find candidate outgoing transactions near the EARLIEST inflow across all wallets."""
    import os
    from backend.services.candidate_service import find_candidates

    api_key = os.getenv('ALCHEMY_API_KEY', '')
    if not api_key:
        return jsonify({'error': 'ALCHEMY_API_KEY not set'}), 500

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id, name, contract_address, token_id, chain, acq_date, inflow_tx, owner_address FROM nfts WHERE id = ?",
            (item_id,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return jsonify({'error': 'Not found'}), 404

    d = row_to_dict(row)

    if d['chain'] == 'XTZ':
        return _find_acquisition_xtz(d, item_id)

    # Gather ALL user ETH wallets
    from backend.config import WALLET_ETH, VAULT_ETH
    all_eth_wallets = set(WALLET_ETH) | set(VAULT_ETH)
    conn2 = get_db()
    try:
        db_wallets = conn2.execute("SELECT address FROM wallets WHERE chain='ETH'").fetchall()
        for w in db_wallets:
            all_eth_wallets.add(w['address'])
    finally:
        conn2.close()

    time_window = request.args.get('hours', 24, type=int)
    contract = d['contract_address']
    token_id = d['token_id']
    token_hex = hex(int(token_id)) if token_id.isdigit() else token_id

    # Step 1: Find the EARLIEST inflow of this NFT across all user wallets
    earliest_date = None
    earliest_wallet = None
    earliest_tx = None
    rpc_url = f"https://eth-mainnet.g.alchemy.com/v2/{api_key}"

    for wallet in all_eth_wallets:
        try:
            import requests as _req
            resp = _req.post(rpc_url, json={
                "jsonrpc": "2.0", "id": 1,
                "method": "alchemy_getAssetTransfers",
                "params": [{
                    "toAddress": wallet,
                    "contractAddresses": [contract],
                    "category": ["erc721", "erc1155"],
                    "fromBlock": "0x0", "toBlock": "latest",
                    "withMetadata": True, "maxCount": "0x100"
                }]
            }, timeout=15)
            transfers = resp.json().get("result", {}).get("transfers", [])
            for t in transfers:
                tid = t.get("tokenId", "")
                try:
                    tid_int = int(tid, 16) if tid.startswith("0x") else int(tid)
                except (ValueError, TypeError):
                    continue
                if str(tid_int) == str(token_id):
                    ts = t.get("metadata", {}).get("blockTimestamp", "")
                    if ts and (earliest_date is None or ts < earliest_date):
                        earliest_date = ts
                        earliest_wallet = wallet
                        earliest_tx = t.get("hash", "")
        except Exception as e:
            print(f"Error checking wallet {wallet[:10]}: {e}")

    if not earliest_date:
        return jsonify({
            'item_id': item_id, 'name': d['name'],
            'candidates': [], 'scan_info': {'error': 'No inflow found across wallets'},
            'wallets_searched': len(all_eth_wallets),
        })

    # Step 2: Update the DB with the earliest inflow date if it's earlier
    conn3 = get_db()
    try:
        conn3.execute("""
            UPDATE nfts SET
                acq_date = CASE WHEN ? < COALESCE(acq_date, '9999') THEN ? ELSE acq_date END,
                inflow_tx = CASE WHEN ? < COALESCE(acq_date, '9999') THEN ? ELSE inflow_tx END,
                updated_at = datetime('now')
            WHERE id = ?
        """, (earliest_date, earliest_date, earliest_date, earliest_tx, item_id))
        conn3.commit()
    finally:
        conn3.close()

    # Step 3: Search outgoing payments from ALL wallets around the earliest inflow
    nft_for_search = {
        'network': 'ETH',
        'contract_address': contract,
        'token_id': token_id,
        'acquired_date': earliest_date,
        'acquisition_price': 'N/A',
    }

    all_candidates = []
    scan_info = {}
    key = f"{contract}_{token_id}"

    for wallet in all_eth_wallets:
        result = find_candidates([nft_for_search], wallet, api_key, time_window_hours=time_window)
        wallet_candidates = result.get('candidates', {}).get(key, [])
        for c in wallet_candidates:
            c['from_wallet'] = wallet[:8] + '...' + wallet[-4:]
        all_candidates.extend(wallet_candidates)
        scan_info = result.get('scan_info', scan_info)

    # Deduplicate by tx_hash
    seen_tx = set()
    unique = []
    for c in all_candidates:
        if c['tx_hash'] not in seen_tx:
            seen_tx.add(c['tx_hash'])
            unique.append(c)

    return jsonify({
        'item_id': item_id,
        'name': d['name'],
        'candidates': unique,
        'scan_info': scan_info,
        'wallets_searched': len(all_eth_wallets),
        'earliest_inflow': earliest_date,
        'earliest_wallet': earliest_wallet[:8] + '...' + earliest_wallet[-4:] if earliest_wallet else None,
    })


@db_bp.route('/collection/<int:item_id>/set-acquisition', methods=['PUT'])
def set_acquisition_tx(item_id):
    """Set the acquisition tx and price for an item."""
    from datetime import datetime as dt, timezone as tz
    data = request.get_json() or {}
    tx_hash = data.get('tx_hash', '')
    price_crypto = data.get('price_crypto', '')
    price_usd = data.get('price_usd')

    conn = get_db()
    try:
        conn.execute("""
            UPDATE nfts SET
                acquisition_tx = ?,
                acq_price_crypto = COALESCE(NULLIF(?, ''), acq_price_crypto),
                acq_price_usd = COALESCE(?, acq_price_usd),
                updated_at = ?
            WHERE id = ?
        """, (tx_hash, price_crypto, price_usd, dt.now(tz.utc).isoformat(), item_id))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True})


@db_bp.route('/import-log')
def get_import_log():
    """View import history."""
    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM import_log ORDER BY id DESC LIMIT 50").fetchall()
    finally:
        conn.close()
    return jsonify(rows_to_dicts(rows))


# ── Backup Tester endpoints ──────────────────────────────────────

@db_bp.route('/tester/batch-scopes')
def get_batch_scopes():
    """Return item counts for each batch-fetch scope."""
    conn = get_db()
    try:
        no_artwork = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_has_media = 0 AND token_uri IS NOT NULL AND token_uri != ''"
        ).fetchone()[0]
        unreviewed = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_review_status IS NULL OR backup_review_status = ''"
        ).fetchone()[0]
        broken = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_review_status = 'broken'"
        ).fetchone()[0]
        total = conn.execute("SELECT COUNT(*) FROM nfts").fetchone()[0]
    finally:
        conn.close()
    return jsonify({
        'no_artwork': no_artwork,
        'unreviewed': unreviewed,
        'broken': broken,
        'all': total,
    })


@db_bp.route('/tester/queue')
def get_tester_queue():
    """Return filtered list of NFT IDs for the backup tester walkthrough."""
    conn = get_db()
    try:
        all_items = request.args.get('all', '').strip() == '1'
        scope = request.args.get('scope', '').strip()

        if all_items:
            conditions = ["1 = 1"]
        else:
            conditions = ["(backup_has_media = 1 OR backup_folder IS NOT NULL)"]
        params = []

        if scope == 'no_artwork':
            conditions.append("backup_has_media = 0 AND token_uri IS NOT NULL AND token_uri != ''")

        medium = request.args.get('medium', '').strip()
        platform = request.args.get('platform', '').strip()
        review_status = request.args.get('review_status', '').strip()
        token_uri_filter = request.args.get('token_uri', '').strip()
        media_filter = request.args.get('media', '').strip()

        if medium:
            conditions.append("medium = ?")
            params.append(medium)
        if platform:
            conditions.append("platform = ?")
            params.append(platform)
        if review_status == 'unreviewed':
            conditions.append("(backup_review_status IS NULL OR backup_review_status = '')")
        elif review_status in ('ok', 'needs_review', 'broken'):
            conditions.append("backup_review_status = ?")
            params.append(review_status)

        if token_uri_filter == 'no_uri':
            conditions.append("(token_uri IS NULL OR token_uri = '' OR token_uri = 'Invalid uri')")
        elif token_uri_filter in ('has_file', 'no_file'):
            # These need filesystem check — collect IDs first then filter
            pass  # handled below after query

        where = "WHERE " + " AND ".join(conditions)

        sort = request.args.get('sort', 'name')
        order = request.args.get('order', 'asc')
        if sort not in ('name', 'preservation_score', 'artist'):
            sort = 'name'
        if order not in ('asc', 'desc'):
            order = 'asc'
        sort_clause = f"ORDER BY {sort} IS NULL, {sort} {order}"

        needs_fs_check = token_uri_filter in ('has_file', 'no_file') or \
                         media_filter in ('no_artwork', 'no_thumbnail', 'no_both')

        if needs_fs_check:
            rows = conn.execute(
                f"SELECT id, backup_path FROM nfts {where} {sort_clause}", params
            ).fetchall()
            ids = []
            for r in rows:
                bp = r[1] or ''
                # Token URI check
                if token_uri_filter in ('has_file', 'no_file'):
                    has_file = bp and os.path.isfile(os.path.join(bp, 'token_uri.json'))
                    if token_uri_filter == 'has_file' and not has_file:
                        continue
                    if token_uri_filter == 'no_file' and has_file:
                        continue
                # Media file check
                if media_filter in ('no_artwork', 'no_thumbnail', 'no_both'):
                    has_artwork = False
                    has_thumb = False
                    if bp and os.path.isdir(bp):
                        for f in os.listdir(bp):
                            if f.startswith('artwork'):
                                has_artwork = True
                            elif f.startswith('thumbnail'):
                                has_thumb = True
                    if media_filter == 'no_artwork' and has_artwork:
                        continue
                    if media_filter == 'no_thumbnail' and has_thumb:
                        continue
                    if media_filter == 'no_both' and (has_artwork or has_thumb):
                        continue
                ids.append(r[0])
        else:
            ids = [r[0] for r in conn.execute(
                f"SELECT id FROM nfts {where} {sort_clause}", params
            ).fetchall()]

        total = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_has_media = 1"
        ).fetchone()[0]
        reviewed = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_has_media = 1 AND backup_review_status IS NOT NULL"
        ).fetchone()[0]
        ok_count = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_has_media = 1 AND backup_review_status = 'ok'"
        ).fetchone()[0]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_has_media = 1 AND backup_review_status = 'needs_review'"
        ).fetchone()[0]
        broken_count = conn.execute(
            "SELECT COUNT(*) FROM nfts WHERE backup_has_media = 1 AND backup_review_status = 'broken'"
        ).fetchone()[0]
    finally:
        conn.close()

    return jsonify({
        'ids': ids,
        'total': total,
        'reviewed': reviewed,
        'ok': ok_count,
        'needs_review': review_count,
        'broken': broken_count,
    })


@db_bp.route('/tester/item/<int:item_id>')
def get_tester_item(item_id):
    """Return item data needed by the Backup Tester preview + Report modal.

    Keeps the payload lean (no large JSON blobs like metadata_attributes or
    preservation_breakdown), but includes the on-chain identifiers (contract,
    token_id, chain) and the primary URI fields so the Report template can
    embed them without a second round-trip.
    """
    conn = get_db()
    try:
        row = conn.execute("""
            SELECT id, name, artist, creator_address, platform, medium,
                   collection_name, chain, contract_address, token_id,
                   token_uri, metadata_image, metadata_animation_url,
                   metadata_external_url, iteration_hash,
                   backup_path, backup_media_ext, backup_has_media,
                   backup_review_status, backup_review_note, backup_ipfs_issue,
                   preservation_score
            FROM nfts WHERE id = ?
        """, (item_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    d = row_to_dict(row)
    if d.get('backup_path'):
        folder_name = os.path.basename(d['backup_path'])
        ext = d.get('backup_media_ext') or ''
        d['backup_url'] = f'/backups/{folder_name}/artwork{ext}'
        d['backup_folder'] = folder_name
    return jsonify(d)


@db_bp.route('/tester/review/<int:item_id>', methods=['PUT'])
def set_review_status(item_id):
    """Set the backup review status for an item."""
    from datetime import datetime, timezone
    data = request.get_json() or {}
    status = data.get('status')
    note = data.get('note', '')

    if status is not None and status not in ('ok', 'needs_review', 'broken'):
        return jsonify({'error': 'Invalid status'}), 400

    conn = get_db()
    try:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """UPDATE nfts
               SET backup_review_status = ?,
                   backup_review_note = ?,
                   backup_reviewed_at = ?,
                   updated_at = ?
               WHERE id = ?""",
            (status, note or None, now if status else None, now, item_id)
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify({'ok': True, 'id': item_id, 'status': status})


@db_bp.route('/tester/ipfs-issue/<int:item_id>', methods=['PUT'])
def set_ipfs_issue(item_id):
    """Flag an item with an IPFS availability issue."""
    from datetime import datetime, timezone
    data = request.get_json() or {}
    issue = data.get('issue')  # null to clear, or string value

    valid_issues = ('unpinned', 'gateway_only', 'partial', None)
    if issue not in valid_issues:
        return jsonify({'error': f'Invalid issue. Use: {valid_issues}'}), 400

    conn = get_db()
    try:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE nfts SET backup_ipfs_issue = ?, updated_at = ? WHERE id = ?",
            (issue, now, item_id)
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify({'ok': True, 'id': item_id, 'issue': issue})


@db_bp.route('/tester/medium/<int:item_id>', methods=['PUT'])
def set_medium(item_id):
    """Update the medium classification for an item.

    Also checks the backup folder for the correct file type and updates
    backup_media_ext if a better match exists (e.g. artwork.html exists
    but ext was set to .jpg).
    """
    from datetime import datetime, timezone
    data = request.get_json() or {}
    medium = data.get('medium')

    if medium is not None and medium not in ('Software', 'Image', 'Video', ''):
        return jsonify({'error': 'Invalid medium'}), 400

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT backup_path, backup_media_ext FROM nfts WHERE id = ?", (item_id,)
        ).fetchone()

        now = datetime.now(timezone.utc).isoformat()
        new_ext = row['backup_media_ext'] if row else None
        backup_url = None

        # If medium changed to Software, check if artwork.html exists on disk
        # If medium changed to Image, check for image files
        if row and row['backup_path'] and os.path.isdir(row['backup_path']):
            bp = row['backup_path']
            if medium == 'Software' and row['backup_media_ext'] != '.html':
                if os.path.isfile(os.path.join(bp, 'artwork.html')):
                    new_ext = '.html'
            elif medium == 'Image' and row['backup_media_ext'] == '.html':
                for img_ext in ('.png', '.jpg', '.svg', '.gif', '.webp'):
                    if os.path.isfile(os.path.join(bp, f'artwork{img_ext}')):
                        new_ext = img_ext
                        break

        conn.execute(
            "UPDATE nfts SET medium = ?, backup_media_ext = ?, updated_at = ? WHERE id = ?",
            (medium or None, new_ext, now, item_id)
        )
        conn.commit()

        if row and row['backup_path']:
            folder_name = os.path.basename(row['backup_path'])
            backup_url = f'/backups/{folder_name}/artwork{new_ext}'
    finally:
        conn.close()

    return jsonify({
        'ok': True, 'id': item_id, 'medium': medium,
        'backup_media_ext': new_ext, 'backup_url': backup_url,
    })


@db_bp.route('/tester/backup-note/<int:item_id>')
def get_tester_backup_note(item_id):
    """Return the raw BACKUP_NOTE.md markdown for a backup folder.

    Every mutation the preservation pipeline applies to files in the
    backup (localize-deps, fxhash seed inject, url-param inject, root-
    relative rewrite, Bright Moments fix, patch-fetch, etc.) appends a
    structured section here with a unified diff. The Tester's "Patches
    applied" panel reads this endpoint to render the audit trail.
    Returns {exists: false} cleanly when no patches have run yet.
    """
    from backend.services.fetch.patch_log import BACKUP_NOTE_FILENAME
    conn = get_db()
    try:
        row = conn.execute("SELECT backup_path FROM nfts WHERE id = ?", (item_id,)).fetchone()
    finally:
        conn.close()
    if not row or not row['backup_path']:
        return jsonify({'exists': False, 'content': '', 'path': None})

    note_path = os.path.join(row['backup_path'], BACKUP_NOTE_FILENAME)
    if not os.path.isfile(note_path):
        return jsonify({'exists': False, 'content': '', 'path': note_path})

    try:
        with open(note_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except OSError as e:
        return jsonify({'error': f'Could not read backup note: {e}'}), 500

    return jsonify({'exists': True, 'content': content, 'path': note_path})


@db_bp.route('/tester/ipfs-manifest/<int:item_id>')
def get_tester_ipfs_manifest(item_id):
    """Return the ipfs_manifest.json for a backup folder.

    The manifest lists each file the preservation tool saved into the
    backup, along with its source URL and CID (when it came from IPFS).
    Collectors use it to verify that their local bytes still match the
    on-chain CID by running `ipfs add --only-hash --cid-version=0
    <pristine_path>`. Returns {exists: false} when no downloads have
    been recorded yet.
    """
    from backend.services.fetch.manifest import MANIFEST_FILENAME
    conn = get_db()
    try:
        row = conn.execute("SELECT backup_path FROM nfts WHERE id = ?", (item_id,)).fetchone()
    finally:
        conn.close()
    if not row or not row['backup_path']:
        return jsonify({'exists': False, 'manifest': None, 'path': None})

    manifest_path = os.path.join(row['backup_path'], MANIFEST_FILENAME)
    if not os.path.isfile(manifest_path):
        return jsonify({'exists': False, 'manifest': None, 'path': manifest_path})

    try:
        with open(manifest_path, 'r', encoding='utf-8') as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        return jsonify({'error': f'Could not read manifest: {e}'}), 500

    return jsonify({'exists': True, 'manifest': manifest, 'path': manifest_path})


@db_bp.route('/tester/folder/<int:item_id>')
def get_tester_folder(item_id):
    """List the contents of a backup folder with file sizes."""
    conn = get_db()
    try:
        row = conn.execute("SELECT backup_path FROM nfts WHERE id = ?", (item_id,)).fetchone()
    finally:
        conn.close()
    if not row or not row['backup_path']:
        return jsonify({'error': 'No backup path'}), 404

    backup_path = row['backup_path']
    if not os.path.isdir(backup_path):
        return jsonify({'error': 'Folder not found'}), 404

    files = []
    for root, dirs, filenames in os.walk(backup_path):
        for fname in filenames:
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, backup_path).replace('\\', '/')
            try:
                size = os.path.getsize(fpath)
            except OSError:
                size = 0
            files.append({'name': rel, 'size': size})
    files.sort(key=lambda f: f['name'])
    return jsonify({'folder': os.path.basename(backup_path), 'files': files})


@db_bp.route('/tester/search')
def tester_search():
    """Search NFTs by name or artist for the tester jump-to feature."""
    q = request.args.get('q', '').strip()
    if len(q) < 2:
        return jsonify([])
    conn = get_db()
    try:
        like = f"%{q}%"
        rows = conn.execute("""
            SELECT id, name, artist, platform
            FROM nfts WHERE backup_has_media = 1
            AND (name LIKE ? OR artist LIKE ?)
            ORDER BY name LIMIT 20
        """, (like, like)).fetchall()
    finally:
        conn.close()
    return jsonify(rows_to_dicts(rows))


@db_bp.route('/tester/metadata/<int:item_id>')
def get_tester_metadata(item_id):
    """Return metadata.json contents + DB token URI / on-chain fields for an item."""
    import json
    conn = get_db()
    try:
        row = conn.execute("""
            SELECT backup_path, token_uri, metadata_image, metadata_animation_url,
                   metadata_name, metadata_description, metadata_attributes,
                   metadata_external_url, contract_address, token_id, chain
            FROM nfts WHERE id = ?
        """, (item_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({'error': 'Not found'}), 404

    d = row_to_dict(row)
    result = {}

    # Read metadata.json from backup folder
    backup_path = d.get('backup_path') or ''
    meta_path = os.path.join(backup_path, 'metadata.json') if backup_path else ''
    if meta_path and os.path.isfile(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                result['backup_metadata'] = json.load(f)
        except (json.JSONDecodeError, OSError):
            result['backup_metadata'] = None
    else:
        result['backup_metadata'] = None

    # Read token_uri.json if it exists
    token_uri_path = os.path.join(backup_path, 'token_uri.json') if backup_path else ''
    if token_uri_path and os.path.isfile(token_uri_path):
        try:
            with open(token_uri_path, 'r', encoding='utf-8') as f:
                result['token_uri_metadata'] = json.load(f)
        except (json.JSONDecodeError, OSError):
            result['token_uri_metadata'] = None
    else:
        result['token_uri_metadata'] = None

    # On-chain references — every URL field found in token_uri.json (SoT)
    turi = result.get('token_uri_metadata') or {}
    result['token_uri_raw'] = d.get('token_uri')

    # Collect all URL-bearing fields from the token URI
    url_fields = {}
    for key in ('animation_url', 'artifactUri', 'generatorUri', 'generator_url',
                'primary_asset_url', 'animation', 'live_generator_url', 'audio_url', 'svg_url',
                'image', 'displayUri', 'image_url', 'preview_asset_url', 'thumbnailUri', 'image_still',
                'external_url', 'externalUri', 'external_uri', 'website', 'home_url'):
        val = turi.get(key)
        if val and isinstance(val, str):
            url_fields[key] = val

    # SuperRare-style media object: {uri, mimeType, dimensions, size}
    media = turi.get('media')
    if isinstance(media, dict) and media.get('uri'):
        url_fields['media.uri'] = media['uri']
        if media.get('mimeType'):
            url_fields['media.mimeType'] = media['mimeType']
    elif isinstance(media, list):
        for m in media:
            if isinstance(m, dict) and m.get('uri'):
                url_fields['media.uri'] = m['uri']
                if m.get('mimeType'):
                    url_fields['media.mimeType'] = m['mimeType']
                break

    result['onchain_urls'] = url_fields
    result['contract_address'] = d.get('contract_address') or ''
    result['token_id'] = d.get('token_id') or ''
    result['chain'] = d.get('chain') or ''

    return jsonify(result)


@db_bp.route('/tester/backup-log', methods=['POST'])
def generate_backup_log_endpoint():
    """Generate BACKUP_LOG.txt and return its contents."""
    from backend.services.backup_log import generate_backup_log
    log_path = generate_backup_log()
    with open(log_path, 'r', encoding='utf-8') as f:
        content = f.read()
    return jsonify({'ok': True, 'path': log_path, 'content': content})


# ── Refetch preview + URL assignment ──────────────────────────────

ARTWORK_KEYS = ('animation_url', 'artifactUri', 'generatorUri', 'generator_url',
                'primary_asset_url', 'animation', 'live_generator_url', 'svg_url')
AUDIO_KEYS = ('audio_url',)
THUMBNAIL_KEYS = ('image', 'displayUri', 'image_url', 'preview_asset_url', 'thumbnailUri', 'image_still')
EXTERNAL_KEYS = ('external_url', 'externalUri', 'external_uri', 'website', 'home_url')
ALL_URL_KEYS = ARTWORK_KEYS + AUDIO_KEYS + THUMBNAIL_KEYS + EXTERNAL_KEYS


# ── Batch fetch ───────────────────────────────────────────────────

_batch_job = {'status': 'idle', 'items': [], 'current': 0, 'results': {'ok': 0, 'failed': 0, 'total': 0}}
_batch_lock = threading.Lock()

@db_bp.route('/tester/batch-fetch', methods=['POST'])
def batch_fetch():
    """Start a batch re-fetch for all items matching current filters."""
    from backend.services.offline_backup import refetch_single

    with _batch_lock:
        if _batch_job['status'] == 'running':
            return jsonify({'ok': False, 'error': 'Batch already running'})

    data = request.get_json() or {}
    ids = data.get('ids', [])
    workers = min(max(int(data.get('workers', 1)), 1), 10)
    if not ids:
        return jsonify({'ok': False, 'error': 'No IDs provided'})

    conn = get_db()
    items = []
    for item_id in ids:
        row = conn.execute("SELECT id, name, platform, chain FROM nfts WHERE id = ?", (item_id,)).fetchone()
        if row:
            items.append({
                'id': row['id'], 'name': row['name'],
                'platform': row['platform'] or '', 'chain': row['chain'] or '',
                'status': 'pending', 'actions': [], 'error': '',
                'progress': '', 'started_at': None, 'finished_at': None,
            })
    conn.close()

    with _batch_lock:
        _batch_job['status'] = 'running'
        _batch_job['items'] = items
        _batch_job['current'] = 0
        _batch_job['results'] = {'ok': 0, 'failed': 0, 'total': len(items)}
        _batch_job['workers'] = workers
        _batch_job['started_at'] = __import__('time').time()

    def process_item(item):
        import time as _t
        item['status'] = 'running'
        item['started_at'] = _t.time()

        def on_progress(msg):
            item['progress'] = msg

        try:
            result = refetch_single(item['id'], on_progress=on_progress)
            item['finished_at'] = _t.time()
            if result.get('ok'):
                item['status'] = 'ok'
                item['actions'] = result.get('actions', [])
                item['progress'] = 'Done'
                return True
            else:
                item['status'] = 'failed'
                item['error'] = result.get('error', '')
                return False
        except Exception as e:
            item['finished_at'] = _t.time()
            item['status'] = 'failed'
            item['error'] = str(e)
            return False

    def run_batch():
        done_count = 0
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(process_item, item): item for item in items}
            for future in as_completed(futures):
                success = future.result()
                with _batch_lock:
                    if success:
                        _batch_job['results']['ok'] += 1
                    else:
                        _batch_job['results']['failed'] += 1
                    done_count += 1
                    _batch_job['current'] = done_count

        with _batch_lock:
            _batch_job['status'] = 'done'

    thread = threading.Thread(target=run_batch, daemon=True)
    thread.start()

    return jsonify({'ok': True, 'total': len(items), 'workers': workers})


@db_bp.route('/tester/batch-fetch', methods=['GET'])
def batch_fetch_status():
    """Poll batch fetch progress."""
    import time as _t
    now = _t.time()
    return jsonify({
        'status': _batch_job['status'],
        'current': _batch_job['current'],
        'results': _batch_job['results'],
        'workers': _batch_job.get('workers', 1),
        'elapsed': int(now - _batch_job['started_at']) if _batch_job.get('started_at') else 0,
        'items': [
            {
                'id': it['id'],
                'name': it['name'],
                'platform': it.get('platform', ''),
                'chain': it.get('chain', ''),
                'status': it['status'],
                'actions': it.get('actions', []),
                'error': it.get('error', ''),
                'progress': it.get('progress', ''),
                'duration': (
                    round((it.get('finished_at') or now) - it['started_at'], 1)
                    if it.get('started_at') else None
                ),
            }
            for it in _batch_job['items']
        ],
    })


@db_bp.route('/tester/refetch-preview/<int:item_id>', methods=['POST'])
def refetch_preview(item_id):
    """Fetch token URI and return URL fields with auto-assigned roles."""
    from backend.services.offline_backup import fetch_and_save_token_uri
    import json as _json

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id, name, token_uri, backup_path FROM nfts WHERE id = ?",
            (item_id,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return jsonify({'ok': False, 'error': 'Not found'}), 404

    d = row_to_dict(row)

    # Use existing token_uri.json if available (avoids slow remote fetch)
    turi = None
    if d.get('backup_path'):
        turi_path = os.path.join(d['backup_path'], 'token_uri.json')
        if os.path.isfile(turi_path):
            try:
                with open(turi_path, 'r', encoding='utf-8') as f:
                    turi = _json.load(f)
            except Exception:
                pass

    # Only fetch remotely if no local copy exists
    if not turi:
        turi_result = fetch_and_save_token_uri(row=d, backup_path=d.get('backup_path'))
        if turi_result.get('ok'):
            # Re-read from the saved file rather than using the in-memory result,
            # so we parse the exact same JSON that future calls will read
            turi_path = os.path.join(d['backup_path'], 'token_uri.json')
            if os.path.isfile(turi_path):
                try:
                    with open(turi_path, 'r', encoding='utf-8') as f:
                        turi = _json.load(f)
                except Exception:
                    turi = turi_result.get('metadata', {})
            else:
                turi = turi_result.get('metadata', {})
        else:
            turi = {}

    # Build URL list with auto-assigned roles
    urls = []
    artwork_assigned = False
    audio_assigned = False
    thumbnail_assigned = False

    for key in ALL_URL_KEYS:
        val = turi.get(key)
        if not val or not isinstance(val, str):
            continue

        # Auto-assign role — prefer onchfs:// URIs for artwork
        is_onchfs = 'onchfs' in val.lower()
        if not artwork_assigned and key in ARTWORK_KEYS:
            # If this is a dead gateway URL and there's an onchfs:// URI later, skip
            if val.startswith('https://onchfs.fxhash2.xyz'):
                role = 'skip'  # dead gateway, prefer onchfs:// URI
            else:
                role = 'artwork'
                artwork_assigned = True
        elif not audio_assigned and key in AUDIO_KEYS:
            role = 'audio'
            audio_assigned = True
        elif not thumbnail_assigned and key in THUMBNAIL_KEYS:
            role = 'thumbnail'
            thumbnail_assigned = True
        else:
            role = 'skip'

        urls.append({'key': key, 'url': val, 'role': role})

    # If no artwork was assigned but there are image URLs, promote the first image to artwork
    if not artwork_assigned and urls:
        for u in urls:
            if u['key'] in THUMBNAIL_KEYS:
                u['role'] = 'artwork'
                break

    # Auto-skip the known broken HEN/Objkt black circle thumbnail
    BROKEN_OBJKT_CID = 'QmNrhZHUaEqxhyLfqoq1mtHSipkWHeT31LNHb1QEbDHgnc'
    for u in urls:
        if BROKEN_OBJKT_CID in u['url'] and u['role'] == 'thumbnail':
            u['role'] = 'skip'
            # Promote displayUri to thumbnail if available
            for other in urls:
                if other['key'] == 'displayUri' and other['role'] == 'skip':
                    other['role'] = 'thumbnail'
                    break

    return jsonify({
        'ok': True,
        'name': d.get('name'),
        'token_uri_raw': d.get('token_uri'),
        'urls': urls,
    })


# Background refetch job tracking
_refetch_jobs = {}  # item_id -> {'status', 'result', 'log': []}
_refetch_lock = threading.Lock()

@db_bp.route('/tester/refetch/<int:item_id>', methods=['POST'])
def refetch_backup(item_id):
    """Kick off a background re-download for a single item."""
    from backend.services.offline_backup import refetch_single

    with _refetch_lock:
        job = _refetch_jobs.get(item_id)
        if job and job['status'] == 'running':
            return jsonify({'ok': True, 'status': 'running', 'message': 'Already in progress'})

    data = request.get_json(silent=True) or {}
    artwork_url = data.get('artwork_url')
    thumbnail_url = data.get('thumbnail_url')
    audio_url = data.get('audio_url')

    job_log = []

    def progress(msg):
        job_log.append(msg)

    def run_refetch():
        try:
            result = refetch_single(
                item_id,
                on_progress=progress,
                artwork_url_override=artwork_url,
                thumbnail_url_override=thumbnail_url,
                audio_url_override=audio_url,
            )
            with _refetch_lock:
                _refetch_jobs[item_id]['status'] = 'done'
                _refetch_jobs[item_id]['result'] = result
        except Exception as e:
            with _refetch_lock:
                _refetch_jobs[item_id]['status'] = 'error'
                _refetch_jobs[item_id]['result'] = {'ok': False, 'error': str(e)}

    with _refetch_lock:
        _refetch_jobs[item_id] = {'status': 'running', 'result': None, 'log': job_log}
    thread = threading.Thread(target=run_refetch, daemon=True)
    thread.start()

    return jsonify({'ok': True, 'status': 'running', 'message': 'Re-fetch started'})


@db_bp.route('/tester/refetch/<int:item_id>', methods=['GET'])
def refetch_status(item_id):
    """Poll for re-fetch job completion with live log."""
    with _refetch_lock:
        job = _refetch_jobs.get(item_id)
        if not job:
            return jsonify({'status': 'none'})

        resp = {'status': job['status'], 'log': list(job['log'])}
        if job['status'] in ('done', 'error'):
            resp['result'] = job['result']
            del _refetch_jobs[item_id]
    return jsonify(resp)


# ── Fetch 2.0 metrics ────────────────────────────────────────────

@db_bp.route('/tester/scan-missing/<int:item_id>')
def scan_missing_assets(item_id):
    """Deep scan: artwork.html + all JS/CSS files for referenced assets, report missing."""
    import re

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT backup_path, backup_media_ext, metadata_animation_url FROM nfts WHERE id = ?",
            (item_id,)
        ).fetchone()
    finally:
        conn.close()

    if not row or not row['backup_path']:
        return jsonify({'error': 'No backup path'}), 404

    bp = row['backup_path']
    html_path = os.path.join(bp, 'artwork.html')
    if not os.path.isfile(html_path):
        return jsonify({'error': 'No artwork.html'}), 404

    source_url = row['metadata_animation_url'] or ''

    # Regex for HTML: src="...", href="...", url("..."), ES import "..."
    html_ref_re = re.compile(
        r'''(?:src|href)\s*=\s*["']([^"'\s>]+)["']'''
        r'''|url\(\s*["']?([^"'\s)]+)["']?\s*\)'''
        r'''|(?:from|import)\s+["']([^"'\s]+)["']''',
        re.IGNORECASE,
    )

    # Regex for JS/CSS files: import/from statements, dynamic import(), url(), fetch()
    # Includes backtick template literals: import(`./path`) and from `./path`
    js_ref_re = re.compile(
        r'''(?:from|import)\s+["'`]([^"'`\s]+)["'`]'''
        r'''|import\s*\(\s*["'`]([^"'`\s)]+)["'`]'''
        r'''|url\(\s*["']?([^"'\s)]+)["']?\s*\)'''
        r'''|fetch\(\s*["'`]([^"'`\s)]+)["'`]'''
        r'''|(?:new\s+Audio|\.src\s*=)\s*\(\s*["'`]([^"'`\s)]+)["'`]''',
        re.IGNORECASE,
    )

    # Catch-all: any string literal that looks like a relative file path with extension
    # Covers variable assignments like: shaderSource = './shaders/simulate.glsl'
    _ASSET_EXTENSIONS = (
        'js', 'mjs', 'css', 'glsl', 'frag', 'vert',
        'png', 'jpg', 'jpeg', 'gif', 'svg', 'webp',
        'mp3', 'wav', 'ogg', 'flac', 'mp4', 'webm',
        'json', 'xml', 'csv', 'txt', 'woff', 'woff2', 'ttf', 'otf',
        'obj', 'mtl', 'glb', 'gltf', 'fbx', 'wasm', 'bin', 'data',
    )
    _ext_pattern = '|'.join(re.escape(e) for e in _ASSET_EXTENSIONS)
    js_path_literal_re = re.compile(
        rf"""["'`](\.{{0,2}}/[^"'`\s]*?\.(?:{_ext_pattern}))["'`]""",
    )

    def _classify_ref(path):
        """Classify a path reference and check if it exists locally."""
        if path.startswith(('data:', '#', 'javascript:', 'blob:', 'about:')):
            return None
        # Skip template literals with unresolved variables (handled separately)
        if '${' in path:
            return None
        # Skip MIME types and other false positives from JS string scanning
        if path in ('image/png', 'image/jpeg', 'text/plain', 'text/html',
                     'application/json', 'application/octet-stream'):
            return None
        # Skip JS code fragments that match path-like patterns
        if any(kw in path for kw in ('prototype', 'getResult', 'target.src',
                'this.', 'event.', 'window.', 'document.', 'suspended',
                'result', 'callback', 'undefined', 'function')):
            return None
        # Must contain a dot (file extension) to be a valid file path
        if '/' not in path and '.' not in path:
            return None
        if path.startswith(('https://', 'http://')):
            return {'path': path, 'type': 'cdn', 'local_path': None, 'exists': False}
        if path.startswith('/') and not path.startswith('//'):
            clean = path.lstrip('/')
            return {'path': path, 'type': 'root-relative', 'local_path': clean,
                    'exists': os.path.isfile(os.path.join(bp, clean.replace('/', os.sep)))}
        clean = path.lstrip('./')
        return {'path': path, 'type': 'relative', 'local_path': clean,
                'exists': os.path.isfile(os.path.join(bp, clean.replace('/', os.sep)))}

    def _resolve_relative(ref_path, from_file_rel):
        """Resolve a relative import path against the directory of the importing file."""
        if not ref_path.startswith('.'):
            return ref_path
        from_dir = os.path.dirname(from_file_rel)
        resolved = os.path.normpath(os.path.join(from_dir, ref_path)).replace('\\', '/')
        return resolved

    seen = set()
    refs = []

    def _add_ref(r):
        if r and r['path'] not in seen:
            seen.add(r['path'])
            refs.append(r)

    # Phase 1: Scan artwork.html
    try:
        with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
            html_content = f.read()
    except Exception:
        return jsonify({'error': 'Cannot read artwork.html'}), 500

    for m in html_ref_re.finditer(html_content):
        path = next((g for g in m.groups() if g), None)
        if path:
            _add_ref(_classify_ref(path))

    # Phase 2: Deep scan — walk all JS/CSS files in the backup folder
    # Also detect template-literal dynamic imports: import(`./dir/${var}.ext`)
    # by finding the directory pattern and string values that feed the variable
    _TEMPLATE_IMPORT_RE = re.compile(
        r'''import\s*\(\s*`([^`]*\$\{[^}]+\}[^`]*)`\s*\)'''
        r'''|`([^`]*\$\{[^}]+\}[^`]*\.(?:glsl|frag|vert|js|mjs|json))`''',
    )
    # Extract string values from object literals and assignments: 'value', "value"
    _STRING_LITERAL_RE = re.compile(r"""['"]([a-zA-Z0-9_.-]+)['"]""")

    for root, dirs, files in os.walk(bp):
        for fname in files:
            if not fname.endswith(('.js', '.mjs', '.css')):
                continue
            fpath = os.path.join(root, fname)
            file_rel = os.path.relpath(fpath, bp).replace('\\', '/')
            if '.min.' in fname or fname in ('metadata.json', 'token_uri.json'):
                continue
            try:
                with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
                    file_content = f.read()
            except Exception:
                continue

            # Standard static imports
            for m in js_ref_re.finditer(file_content):
                path = next((g for g in m.groups() if g), None)
                if not path:
                    continue
                resolved = _resolve_relative(path, file_rel)
                ref = _classify_ref(resolved)
                if ref:
                    ref['source'] = file_rel
                    _add_ref(ref)

            # Path-like string literals (covers XHR/variable-loaded assets)
            for m in js_path_literal_re.finditer(file_content):
                path = m.group(1)
                if not path or '${' in path:
                    continue
                resolved = _resolve_relative(path, file_rel)
                ref = _classify_ref(resolved)
                if ref:
                    ref['source'] = file_rel
                    _add_ref(ref)

            # Template literal dynamic imports:
            # import(`./algos/${combination.base}.js`) with base: 'crwly', 'stc', etc.
            for tm in _TEMPLATE_IMPORT_RE.finditer(file_content):
                template = tm.group(1) or tm.group(2)
                if not template:
                    continue
                # Extract the variable name: ${combination.base} -> base, ${x} -> x
                var_match = re.search(r'\$\{(?:[^}]*\.)?(\w+)\}', template)
                if not var_match:
                    continue
                var_name = var_match.group(1)
                # Split template into prefix/suffix around the ${...}
                prefix = re.sub(r'\$\{[^}]+\}.*', '', template)
                suffix = re.sub(r'.*\$\{[^}]+\}', '', template)
                # Find candidate values: look for the variable name as an object key
                # e.g. base: 'crwly', shader: 'pwdr'
                key_pattern = re.compile(
                    rf"""{re.escape(var_name)}\s*[:=]\s*['"]([a-zA-Z0-9_.-]+)['"]"""
                )
                candidates = set(key_pattern.findall(file_content))
                # Also grab any string literals assigned via bracket notation
                # or in arrays near the variable name
                for cand in candidates:
                    full_path = prefix + cand + suffix
                    resolved = _resolve_relative(full_path, file_rel)
                    ref = _classify_ref(resolved)
                    if ref:
                        ref['source'] = file_rel
                        ref['dynamic'] = True
                        _add_ref(ref)

    missing = [r for r in refs if not r['exists']]
    present = [r for r in refs if r['exists']]

    # Classify missing by file type
    _EXT_CATEGORIES = {
        'script': ('.js', '.mjs'),
        'style': ('.css',),
        'image': ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico'),
        'audio': ('.mp3', '.wav', '.ogg', '.flac'),
        'video': ('.mp4', '.webm', '.mov'),
        'font': ('.woff', '.woff2', '.ttf', '.otf', '.eot'),
        'data': ('.json', '.xml', '.csv', '.txt', '.data', '.bin', '.wasm'),
        'shader': ('.glsl', '.frag', '.vert'),
    }
    for r in missing:
        p = (r['path'] or '').lower()
        if 'google' in p or 'analytics' in p:
            r['category'] = 'analytics'
            continue
        matched = False
        for cat, exts in _EXT_CATEGORIES.items():
            if any(p.endswith(e) for e in exts):
                r['category'] = cat
                matched = True
                break
        if not matched:
            r['category'] = 'other'

    return jsonify({
        'id': item_id,
        'source_url': source_url,
        'total_refs': len(refs),
        'missing_count': len(missing),
        'present_count': len(present),
        'missing': missing,
    })


@db_bp.route('/tester/patch-fetch/<int:item_id>', methods=['POST'])
def patch_fetch_missing(item_id):
    """Download specific missing files for a backup, guided by scan results."""
    from urllib.parse import urlparse
    from backend.services.fetch.http import stream_download
    from backend.services.backup_download import resolve_ipfs_cid
    from backend.services.path_safety import safe_join, UnsafePathError
    from backend.config import IPFS_GATEWAYS
    import shutil

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT backup_path, metadata_animation_url FROM nfts WHERE id = ?",
            (item_id,)
        ).fetchone()
    finally:
        conn.close()

    if not row or not row['backup_path']:
        return jsonify({'ok': False, 'error': 'No backup path'}), 404

    bp = row['backup_path']
    source_url = row['metadata_animation_url'] or ''
    data = request.get_json() or {}
    files_to_fetch = data.get('files', [])

    if not files_to_fetch:
        return jsonify({'ok': False, 'error': 'No files specified'})

    parsed = urlparse(source_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme else ''
    base_url = source_url.rsplit('/', 1)[0] + '/' if '/' in source_url else ''

    # Detect IPFS source — if so, try multiple gateways
    ipfs_cid = resolve_ipfs_cid(source_url)

    results = []
    html_rewrites = {}

    for entry in files_to_fetch:
        path = entry.get('path', '')
        ref_type = entry.get('type', '')
        if not path:
            continue

        clean = path.lstrip('./')

        # Build download URL(s) based on type
        if ref_type == 'root-relative' and origin:
            urls_to_try = [origin + path]
            clean = path.lstrip('/')
        elif ref_type == 'relative':
            if ipfs_cid:
                # Try all IPFS gateways
                cid_base = ipfs_cid.split('?')[0].rstrip('/')
                urls_to_try = [f"{gw}{cid_base}/{clean}" for gw in IPFS_GATEWAYS]
            elif origin:
                # Try origin root first (for assets found in JS files),
                # then base_url (for assets relative to HTML)
                urls_to_try = []
                if origin:
                    urls_to_try.append(origin + '/' + clean)
                if base_url and base_url + clean != origin + '/' + clean:
                    urls_to_try.append(base_url + clean)
            else:
                results.append({'path': path, 'ok': False, 'error': 'Cannot resolve URL'})
                continue
        elif ref_type == 'cdn':
            urls_to_try = [path]
            clean = os.path.basename(urlparse(path).path) or 'dep.js'
        else:
            results.append({'path': path, 'ok': False, 'error': 'Cannot resolve URL'})
            continue

        # Containment check — `clean` is user-supplied (part of the request
        # body) and could carry `..` segments or absolute paths. Without
        # this guard, the handler is an arbitrary-file-write primitive:
        # attacker picks the URL (cdn type) AND the write destination,
        # stream_download happily persists it wherever the Flask process
        # can reach. safe_join rejects traversal + absolute paths and
        # realpath-verifies the result stays under the backup folder.
        try:
            local_path = safe_join(bp, clean)
        except UnsafePathError as e:
            results.append({'path': path, 'ok': False, 'error': f'Rejected unsafe path: {e}'})
            continue
        os.makedirs(os.path.dirname(local_path), exist_ok=True)

        from backend.services.fetch.manifest import record_source
        ok = False
        nbytes = 0
        used_url = ''
        for try_url in urls_to_try:
            nb = stream_download(try_url, local_path, timeout=30, retries=1)
            if nb is not None and nb > 0:
                ok = True
                nbytes = nb
                used_url = try_url
                break

        if ok:
            # IPFS paths route through gateway URLs — record the ipfs://
            # form as the source so the manifest extracts the CID cleanly.
            if ipfs_cid and ref_type == 'relative':
                cid_base = ipfs_cid.split('?')[0].rstrip('/')
                source_url = f"ipfs://{cid_base}/{clean}"
            else:
                source_url = used_url
            record_source(bp, clean, source_url, 'patch_fetch_asset')

        results.append({
            'path': path,
            'local': clean,
            'ok': ok,
            'size': nbytes if ok else 0,
            'url': used_url if ok else (urls_to_try[0] if urls_to_try else ''),
        })

        if ok and ref_type == 'root-relative':
            html_rewrites[path] = './' + clean

    # Rewrite HTML for root-relative paths
    if html_rewrites:
        from backend.services.fetch.patch_log import record_patch
        html_path = os.path.join(bp, 'artwork.html')
        if os.path.isfile(html_path):
            with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
                before = f.read()
            after = before
            for old_path, new_path in html_rewrites.items():
                after = after.replace(old_path, new_path)
            rewrites = '\n'.join(f'- `{k}` → `{v}`' for k, v in html_rewrites.items())
            record_patch(
                bp, 'artwork.html', 'patch_fetch',
                f'Patched {len(html_rewrites)} previously-missing root-relative '
                f'asset reference(s) via the Backup Tester. Assets were '
                f'downloaded into this backup folder; the HTML was rewritten '
                f'to reference the local copies.\n\n{rewrites}',
                before, after,
            )

    fetched = sum(1 for r in results if r['ok'])
    failed = sum(1 for r in results if not r['ok'])
    return jsonify({
        'ok': True,
        'fetched': fetched,
        'failed': failed,
        'results': results,
        'html_rewritten': len(html_rewrites),
    })


@db_bp.route('/fetch-metrics')
def get_fetch_metrics():
    """Return Fetch 2.0 pipeline timing and counter metrics."""
    from backend.services.fetch.metrics import report
    return jsonify(report())


@db_bp.route('/fetch-metrics', methods=['DELETE'])
def reset_fetch_metrics():
    """Reset all fetch metrics counters."""
    from backend.services.fetch.metrics import reset
    reset()
    return jsonify({'ok': True})
