"""CLI for managing your NFT collection.

Usage:
    python manage.py setup                    Interactive first-run setup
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


def main():
    init_db()

    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1]

    if cmd == 'setup':
        cmd_setup()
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
