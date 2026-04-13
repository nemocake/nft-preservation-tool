"""Generate backup status summary log at backups/BACKUP_LOG.txt.

Auto-updates with current DB stats, broken piece details, and needs_review list.
Called after any batch operation or manually via `python manage.py backup-log`.
"""

import os
from datetime import datetime, timezone

from backend.config import BACKUPS_DIR
from backend.services.database import get_db


def generate_backup_log():
    """Write BACKUP_LOG.txt to the backups folder with current status summary."""
    conn = get_db()

    total = conn.execute('SELECT COUNT(*) FROM nfts').fetchone()[0]
    has_media = conn.execute('SELECT COUNT(*) FROM nfts WHERE backup_has_media=1').fetchone()[0]
    no_media = total - has_media
    ok = conn.execute("SELECT COUNT(*) FROM nfts WHERE backup_review_status='ok'").fetchone()[0]
    needs = conn.execute("SELECT COUNT(*) FROM nfts WHERE backup_review_status='needs_review'").fetchone()[0]
    broken = conn.execute("SELECT COUNT(*) FROM nfts WHERE backup_review_status='broken'").fetchone()[0]
    unreviewed = conn.execute("SELECT COUNT(*) FROM nfts WHERE backup_review_status IS NULL").fetchone()[0]
    offline_ready = conn.execute("SELECT COUNT(*) FROM nfts WHERE backup_offline_ready=1").fetchone()[0]

    # Broken pieces with notes
    broken_rows = conn.execute("""
        SELECT id, name, artist, platform, backup_review_note
        FROM nfts WHERE backup_review_status = 'broken'
        ORDER BY platform, name
    """).fetchall()

    # Needs review pieces
    needs_rows = conn.execute("""
        SELECT id, name, artist, platform, backup_review_note
        FROM nfts WHERE backup_review_status = 'needs_review'
        ORDER BY platform, name
    """).fetchall()

    # Missing media
    missing_rows = conn.execute("""
        SELECT id, name, artist, platform
        FROM nfts WHERE backup_has_media = 0 OR backup_has_media IS NULL
        ORDER BY platform, name
    """).fetchall()

    conn.close()

    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')

    lines = []
    lines.append(f'BACKUP STATUS LOG')
    lines.append(f'Last updated: {now}')
    lines.append(f'{"=" * 60}')
    lines.append(f'')
    lines.append(f'Collection: {total} pieces')
    lines.append(f'With backup media: {has_media}')
    lines.append(f'Missing media: {no_media}')
    lines.append(f'Offline ready: {offline_ready}')
    lines.append(f'')
    lines.append(f'Review status:')
    lines.append(f'  OK:           {ok}')
    lines.append(f'  Needs review: {needs}')
    lines.append(f'  Broken:       {broken}')
    lines.append(f'  Unreviewed:   {unreviewed}')
    lines.append(f'')

    if broken_rows:
        lines.append(f'{"=" * 60}')
        lines.append(f'BROKEN ({len(broken_rows)} pieces)')
        lines.append(f'{"=" * 60}')
        for r in broken_rows:
            lines.append(f'')
            lines.append(f'[{r["id"]}] {r["name"]} — {r["artist"]}')
            lines.append(f'  Platform: {r["platform"]}')
            note = r['backup_review_note'] or 'No note'
            lines.append(f'  Reason: {note}')

    if needs_rows:
        lines.append(f'')
        lines.append(f'{"=" * 60}')
        lines.append(f'NEEDS REVIEW ({len(needs_rows)} pieces)')
        lines.append(f'{"=" * 60}')
        for r in needs_rows:
            lines.append(f'')
            lines.append(f'[{r["id"]}] {r["name"]} — {r["artist"]}')
            lines.append(f'  Platform: {r["platform"]}')
            if r['backup_review_note']:
                lines.append(f'  Note: {r["backup_review_note"]}')

    if missing_rows:
        lines.append(f'')
        lines.append(f'{"=" * 60}')
        lines.append(f'MISSING MEDIA ({len(missing_rows)} pieces)')
        lines.append(f'{"=" * 60}')
        for r in missing_rows:
            lines.append(f'[{r["id"]}] {r["name"]} — {r["artist"]} ({r["platform"]})')

    lines.append(f'')

    log_path = os.path.join(BACKUPS_DIR, 'BACKUP_LOG.txt')
    with open(log_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

    print(f'Wrote {log_path} ({len(lines)} lines)')
    return log_path
