"""CLI for managing your NFT collection.

Usage:
    python manage.py setup                    Interactive first-run setup
    python manage.py update                   Safely pull latest code + deps (snapshots .env + DB first)
    python manage.py scan-wallet [--skip-prices]  Scan wallets for NFTs + fetch prices
    python manage.py backfill-eth [--limit N] [--force]   Enrich ETH metadata via Alchemy
    python manage.py backfill-xtz [--limit N] [--force]   Enrich XTZ metadata via TzKT
    python manage.py classify                  Auto-detect platform and medium
    python manage.py init-backups              Create backup folders with token_uri data
    python manage.py scan-backups             Scan local backup folders
    python manage.py download-backups [--limit N] [--force] [--dry-run]
    python manage.py localize-deps [--dry-run] [--limit N]  Localize JS deps in HTML backups
    python manage.py download-html [--dry-run] [--limit N]  Download HTML for software items
    python manage.py inject-seeds [--dry-run]  Inject fxhash seeds into HTML backups
    python manage.py fix-root-deps [--dry-run] [--limit N]  Fix root-relative deps
    python manage.py recompute-scores         Recompute all preservation scores
    python manage.py stats                    Show collection statistics
    python manage.py backup-log               Generate BACKUP_LOG.txt summary
    python manage.py serve                    Launch the web dashboard
    python manage.py kubo check               Check Kubo/IPFS installation status
    python manage.py kubo fetch <CID> [--out path]
    python manage.py kubo rescue <id> [--type thumb|art]
    python manage.py kubo rescue-all [--limit N]
"""

import io
import sys

if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import os
sys.path.insert(0, os.path.dirname(__file__))

from backend.services.database import init_db, get_db


def cmd_setup():
    """Interactive first-run setup."""
    from backend.services.setup_wizard import run_setup
    run_setup()


def cmd_scan_wallet(skip_prices=False):
    """Scan configured wallet addresses for NFTs."""
    from backend.services.wallet_scan import scan_all_wallets
    scan_all_wallets(skip_prices=skip_prices)


def cmd_scan_backups():
    print("Scanning backup folders...")
    from backend.services.import_clubnft import run
    result = run()
    print(f"  Folder matched: {result['folder_matched']}")
    print(f"  HTML matched: {result['html_matched']}")
    print(f"  Total matched: {result['total_matched']}")
    print(f"  Unmatched: {result['unmatched']}")
    print(f"  Spam: {result['spam']}")


def cmd_recompute():
    print("Recomputing preservation scores...")
    from backend.services.preservation_v2 import recompute_all
    conn = get_db()
    updated = recompute_all(conn)
    conn.close()
    print(f"  Updated: {updated} items")


def cmd_refresh_token_uris(limit=None, force=False):
    """Re-resolve every token_uri.json sidecar from its on-chain source.

    Covers every URI scheme the shared resolver understands — tezos-storage,
    data:, ipfs://, ar://, http(s). Idempotent: skeletons get replaced, real
    on-chain blobs are left alone unless `--force` is passed. Parallelized
    with 3 workers, same shape as init_backup_folders' resolve phase.
    """
    import json as _json
    import os as _os
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from backend.services.fetch.token_uri import resolve_token_uri_to_metadata

    conn = get_db()
    rows = conn.execute(
        """SELECT id, token_uri, backup_path, name, chain
           FROM nfts
           WHERE token_uri IS NOT NULL AND token_uri != ''
             AND backup_path IS NOT NULL AND backup_path != ''"""
    ).fetchall()
    conn.close()

    if limit:
        rows = rows[:limit]
    total = len(rows)
    print(f"Refreshing {total} sidecars (force={force})...")

    # Phase 1: split into skeleton-or-missing vs already-on-chain.
    skeleton_keys = {'token_uri', 'chain'}  # only the DB-synthesized sidecars carry both

    def _is_skeleton(path):
        if not _os.path.isfile(path):
            return True  # missing — treat as skeleton, resolver will create it
        try:
            with open(path, 'r', encoding='utf-8') as f:
                existing = _json.load(f)
        except (OSError, _json.JSONDecodeError):
            return True
        return isinstance(existing, dict) and skeleton_keys.issubset(existing.keys())

    to_work = []
    skipped = 0
    for row in rows:
        path = _os.path.join(row['backup_path'], 'token_uri.json')
        if not force and not _is_skeleton(path):
            skipped += 1
            continue
        to_work.append((row, path))

    work_total = len(to_work)
    print(f"  {skipped} already on-chain, {work_total} to resolve")

    refreshed = 0
    failed = 0
    completed = 0

    def _resolve(entry):
        row, path = entry
        try:
            return row, path, resolve_token_uri_to_metadata(row['token_uri'])
        except Exception:
            return row, path, None

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(_resolve, e): e for e in to_work}
        for fut in as_completed(futures):
            row, path, metadata = fut.result()
            completed += 1
            if metadata is None:
                failed += 1
                print(f"  [{completed}/{work_total}] FAILED {(row['name'] or '')[:50]}")
                continue
            _os.makedirs(_os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                _json.dump(metadata, f, indent=2, ensure_ascii=False)
            refreshed += 1
            print(f"  [{completed}/{work_total}] {(row['name'] or '')[:50]} [{row['chain']}]")

    print(f"Done. Refreshed: {refreshed}, Skipped (already on-chain): {skipped}, Failed: {failed}")


def cmd_stats():
    conn = get_db()
    total = conn.execute("SELECT COUNT(*) FROM nfts").fetchone()[0]
    has_media = conn.execute("SELECT COUNT(*) FROM nfts WHERE backup_has_media=1").fetchone()[0]
    scored = conn.execute("SELECT COUNT(*) FROM nfts WHERE preservation_score IS NOT NULL").fetchone()[0]
    avg_score = conn.execute("SELECT AVG(preservation_score) FROM nfts WHERE preservation_score IS NOT NULL").fetchone()[0]

    eth_count = conn.execute("SELECT COUNT(*) FROM nfts WHERE chain='ETH'").fetchone()[0]
    xtz_count = conn.execute("SELECT COUNT(*) FROM nfts WHERE chain='XTZ'").fetchone()[0]

    try:
        unmatched = conn.execute("SELECT COUNT(*) FROM unmatched_backups WHERE is_spam=0").fetchone()[0]
        spam = conn.execute("SELECT COUNT(*) FROM unmatched_backups WHERE is_spam=1").fetchone()[0]
    except Exception:
        unmatched = 0
        spam = 0
    conn.close()

    print(f"{'='*50}")
    print(f"NFT Collection Stats")
    print(f"{'='*50}")
    print(f"  Total items:          {total}")
    print(f"    ETH:                {eth_count}")
    print(f"    XTZ:                {xtz_count}")
    print(f"  Has media files:      {has_media}")
    print(f"  Preservation scored:  {scored}")
    print(f"  Avg preservation:     {round(avg_score, 1) if avg_score else 'N/A'}")
    print(f"  Unmatched backups:    {unmatched}")
    print(f"  Spam quarantined:     {spam}")


def cmd_update():
    """Safely pull the latest code + install deps, with a pre-update snapshot.

    Data safety guarantees:
    - `.env` and `backend/data/collection.db` are copied to
      `.backups/pre-update-<timestamp>/` before any pull
    - Pre-flight refuses to run if there are uncommitted changes to
      tracked files (so an accidental edit doesn't get stomped)
    - Old pre-update snapshots prune to the most recent 5
    """
    import shutil
    import subprocess
    from datetime import datetime

    repo_root = os.path.dirname(os.path.abspath(__file__))

    def _line(text=''):
        print(text)

    def _step(text):
        print(f"\n[update] {text}")

    def _git(args, check=True, capture=False):
        kwargs = {'cwd': repo_root}
        if capture:
            kwargs['capture_output'] = True
            kwargs['text'] = True
        return subprocess.run(['git'] + list(args), check=check, **kwargs)

    # 0. Confirm this is a git checkout.
    if not os.path.isdir(os.path.join(repo_root, '.git')):
        print("This install isn't a git repo — can't auto-update.")
        print("Re-install via `git clone https://github.com/nemocake/nft-preservation-tool.git` "
              "to enable updates.")
        return

    # 1. Pre-flight — no uncommitted edits to tracked files.
    _step("Checking working tree...")
    result = _git(['status', '--porcelain'], capture=True)
    dirty = [ln for ln in (result.stdout or '').splitlines() if ln.strip()]
    if dirty:
        print("You have uncommitted changes to tracked files:")
        for ln in dirty[:10]:
            print(f"  {ln}")
        print("\nStash or commit them before updating. Your data files "
              "(.env, DB, backups/) are gitignored and unaffected.")
        return

    # 2. Record current commit so rollback has a target.
    before_proc = _git(['rev-parse', 'HEAD'], capture=True)
    before = (before_proc.stdout or '').strip()

    # 3. Snapshot .env + DB.
    ts = datetime.now().strftime('%Y%m%d-%H%M%S')
    snap_dir = os.path.join(repo_root, '.backups', f'pre-update-{ts}')
    os.makedirs(snap_dir, exist_ok=True)
    env_path = os.path.join(repo_root, '.env')
    db_path = os.path.join(repo_root, 'backend', 'data', 'collection.db')
    _step(f"Snapshotting data to {os.path.relpath(snap_dir, repo_root)}...")
    snapped = []
    if os.path.isfile(env_path):
        shutil.copy2(env_path, os.path.join(snap_dir, '.env'))
        snapped.append('.env')
    if os.path.isfile(db_path):
        shutil.copy2(db_path, os.path.join(snap_dir, 'collection.db'))
        snapped.append('collection.db')
    with open(os.path.join(snap_dir, 'COMMIT-BEFORE.txt'), 'w', encoding='utf-8') as f:
        f.write(f"{before}\n")
    for name in snapped:
        print(f"  Snapshot saved: {name}")
    print(f"  Pre-update commit: {before[:7]}")

    # 4. git pull.
    _step("Pulling latest code...")
    try:
        _git(['pull', '--ff-only'])
    except subprocess.CalledProcessError:
        print("\nGit pull failed. Your snapshot is intact:")
        print(f"  {snap_dir}")
        print("\nIf you had local changes or a merge conflict, resolve and "
              "re-run `python manage.py update`. To revert, run:")
        print(f"  git reset --hard {before[:7]}")
        return

    # 5. Detect whether anything actually changed.
    after_proc = _git(['rev-parse', 'HEAD'], capture=True)
    after = (after_proc.stdout or '').strip()
    if before == after:
        _step("Already up to date — nothing to install.")
        # Clean the no-op snapshot to avoid clutter.
        try:
            shutil.rmtree(snap_dir)
        except OSError:
            pass
        return

    # 6. Install any new Python deps.
    _step("Installing Python dependencies...")
    try:
        subprocess.run(
            [sys.executable, '-m', 'pip', 'install', '-q', '-r',
             os.path.join(repo_root, 'requirements.txt')],
            cwd=repo_root,
            check=True,
        )
    except subprocess.CalledProcessError as e:
        print(f"\npip install failed (exit {e.returncode}).")
        print(f"Code was updated to {after[:7]} but dependencies may be stale.")
        print(f"Try manually: pip install -r requirements.txt")
        print(f"To fully revert: git reset --hard {before[:7]}")
        return

    # 7. Changelog.
    _step("What changed:")
    try:
        log = _git(['log', '--oneline', f'{before}..{after}'], capture=True)
        for ln in (log.stdout or '').splitlines():
            print(f"  {ln}")
    except subprocess.CalledProcessError:
        pass

    # 8. Prune old snapshots — keep the 5 most recent pre-update dirs.
    try:
        import glob
        snap_root = os.path.join(repo_root, '.backups')
        all_snaps = sorted(glob.glob(os.path.join(snap_root, 'pre-update-*')), reverse=True)
        for old in all_snaps[5:]:
            try:
                shutil.rmtree(old)
            except OSError:
                pass
    except Exception:
        pass

    # 9. Summary + rollback escape hatch.
    _line()
    _line(f"Updated {before[:7]} → {after[:7]}")
    _line(f"Restart the server to pick up the new code.")
    _line()
    _line(f"To revert:")
    _line(f"  git reset --hard {before[:7]}")
    _line(f"  cp .backups/pre-update-{ts}/collection.db backend/data/")
    _line()


def main():
    init_db()

    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1]

    if cmd == 'setup':
        cmd_setup()
    elif cmd == 'update':
        cmd_update()
    elif cmd == 'scan-wallet':
        skip_prices = '--skip-prices' in sys.argv
        cmd_scan_wallet(skip_prices=skip_prices)
    elif cmd == 'classify':
        print("Auto-classifying platform and medium...")
        from backend.services.backfill_metadata import classify_collection
        classify_collection()
    elif cmd == 'init-backups':
        from backend.services.backup_download import init_backup_folders
        init_backup_folders()
    elif cmd == 'refresh-token-uris':
        # Resolve every existing tezos-storage:// sidecar from the contract's
        # token_metadata big-map and overwrite the local token_uri.json with
        # the full on-chain blob. Idempotent — safe to re-run. Use when
        # older sidecars were written as DB-column skeletons before the
        # tezos-storage resolver landed.
        limit = None
        force = False
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
            if arg == '--force':
                force = True
        cmd_refresh_token_uris(limit=limit, force=force)
    elif cmd == 'scan-backups':
        cmd_scan_backups()
    elif cmd == 'recompute-scores':
        cmd_recompute()
    elif cmd == 'stats':
        cmd_stats()
    elif cmd == 'backfill-eth':
        limit = None
        force = False
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
            if arg == '--force':
                force = True
        api_key = os.getenv('ALCHEMY_API_KEY', '')
        if not api_key:
            print("Error: ALCHEMY_API_KEY not set in .env")
            return
        print(f"Backfilling ETH metadata via Alchemy (limit={limit}, force={force})...")
        from backend.services.backfill_metadata import backfill_eth
        result = backfill_eth(api_key, limit=limit, force=force)
        print(f"  Processed: {result['processed']}, Updated: {result['updated']}, Failed: {result['failed']}, Skipped: {result['skipped']}")
        print("Auto-classifying platform and medium...")
        from backend.services.backfill_metadata import classify_collection
        classify_collection()
    elif cmd == 'backfill-xtz':
        limit = None
        force = False
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
            if arg == '--force':
                force = True
        print(f"Backfilling XTZ metadata via TzKT (limit={limit}, force={force})...")
        from backend.services.backfill_metadata import backfill_xtz
        result = backfill_xtz(limit=limit, force=force)
        print(f"  Processed: {result['processed']}, Updated: {result['updated']}, Failed: {result['failed']}, Skipped: {result['skipped']}")
        print("Auto-classifying platform and medium...")
        from backend.services.backfill_metadata import classify_collection
        classify_collection()
    elif cmd == 'download-backups':
        limit = None
        force = False
        dry_run = False
        missing_media = False
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
            if arg == '--force':
                force = True
            if arg == '--dry-run':
                dry_run = True
            if arg == '--missing-media':
                missing_media = True
        from backend.services.backup_download import run as download_run
        result = download_run(limit=limit, force=force, dry_run=dry_run, missing_media=missing_media)
        print(f"\nDone: {result['downloaded']} downloaded, {result['failed']} failed, {result['partial']} partial, {result['skipped']} skipped")
    elif cmd == 'localize-deps':
        dry_run = '--dry-run' in sys.argv
        limit = None
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
        from backend.services.offline_backup import localize_dependencies
        result = localize_dependencies(dry_run=dry_run, limit=limit)
        print(f"\n  Checked: {result['checked']}")
        print(f"  Self-contained: {result['self_contained']}")
        print(f"  Localized: {result['localized']}")
        print(f"  Failed: {result['failed']}")
    elif cmd == 'download-html':
        dry_run = '--dry-run' in sys.argv
        limit = None
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
        from backend.services.offline_backup import download_missing_html
        result = download_missing_html(dry_run=dry_run, limit=limit)
        print(f"\n  Downloaded: {result['downloaded']}")
        print(f"  Failed: {result['failed']}")
        print(f"  Skipped: {result['skipped']}")
        print(f"  onchfs skipped: {result['onchfs_skipped']}")
    elif cmd == 'inject-seeds':
        dry_run = '--dry-run' in sys.argv
        from backend.services.offline_backup import inject_all_fxhash_seeds
        inject_all_fxhash_seeds(dry_run=dry_run)
    elif cmd == 'fix-root-deps':
        dry_run = '--dry-run' in sys.argv
        limit = None
        for i, arg in enumerate(sys.argv[2:], 2):
            if arg == '--limit' and i + 1 < len(sys.argv):
                limit = int(sys.argv[i + 1])
        from backend.services.fetch.fix_root_deps import fix_root_deps
        fix_root_deps(dry_run=dry_run, limit=limit)
    elif cmd == 'backup-log':
        from backend.services.backup_log import generate_backup_log
        generate_backup_log()
    elif cmd == 'serve':
        from backend.app import app
        port = int(os.environ.get('PORT', 5000))
        print(f"Starting dashboard at http://localhost:{port}")
        app.run(debug=False, port=port)
    elif cmd == 'kubo':
        sub = sys.argv[2] if len(sys.argv) > 2 else 'check'
        from backend.services.fetch.kubo import (
            cmd_kubo_check, cmd_kubo_fetch, cmd_kubo_rescue, cmd_kubo_rescue_all,
        )
        if sub == 'check':
            cmd_kubo_check()
        elif sub == 'fetch':
            cid = sys.argv[3] if len(sys.argv) > 3 else None
            if not cid:
                print("Usage: python manage.py kubo fetch <CID> [--out path]")
                sys.exit(1)
            out = None
            for i, arg in enumerate(sys.argv[3:], 3):
                if arg == '--out' and i + 1 < len(sys.argv):
                    out = sys.argv[i + 1]
            cmd_kubo_fetch(cid, out)
        elif sub == 'rescue':
            item_id = int(sys.argv[3]) if len(sys.argv) > 3 else None
            if not item_id:
                print("Usage: python manage.py kubo rescue <item_id> [--type thumb|art]")
                sys.exit(1)
            media_type = 'thumb'
            for i, arg in enumerate(sys.argv[3:], 3):
                if arg == '--type' and i + 1 < len(sys.argv):
                    media_type = sys.argv[i + 1]
            cmd_kubo_rescue(item_id, media_type)
        elif sub == 'rescue-all':
            limit = None
            for i, arg in enumerate(sys.argv[3:], 3):
                if arg == '--limit' and i + 1 < len(sys.argv):
                    limit = int(sys.argv[i + 1])
            cmd_kubo_rescue_all(limit=limit)
        else:
            print(f"Unknown kubo subcommand: {sub}")
    else:
        print(f"Unknown command: {cmd}")
        print(__doc__)


if __name__ == '__main__':
    main()
