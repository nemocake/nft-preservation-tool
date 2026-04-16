"""Audit log for every byte we change inside a backup folder.

`record_patch` is the ONE entry point every mutation must route through —
localize-deps, root-relative fixes, fxhash seed inject, URL-param inject,
Chromium Math.pow fix, Bright Moments inline-IPFS fix, hash-fragment asset
download, tester patch-fetch. It does three things:

  1. Writes `<backup_path>/<file_rel>.bak` on first touch. That's the
     pristine on-chain snapshot — never overwritten on subsequent patches.
  2. Writes the new content to the active file.
  3. Appends a markdown section to `<backup_path>/BACKUP_NOTE.md` with a
     fenced ```diff block containing the unified diff.

Idempotent: if before == after, nothing is written and the function
returns False. Otherwise returns True.

Why markdown instead of a separate patch_log.json: the file stays human-
readable in any viewer (GitHub, VSCode preview, plain text). Collectors
who want to revert a patch can read the diff and reverse-apply it with
the standard `patch -R` tool, or just restore from `<file>.bak`.
"""

import difflib
import os
from datetime import datetime, timezone

BACKUP_NOTE_FILENAME = "BACKUP_NOTE.md"


def _unified_diff(before: str, after: str, file_rel: str) -> str:
    """Produce a standard unified-diff string with the pristine file name
    on the `---` line and the active file name on the `+++` line."""
    lines = difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile=f"{file_rel}.pristine",
        tofile=file_rel,
        lineterm="",
    )
    return "\n".join(lines)


def _append_markdown_section(backup_path: str, kind: str, description: str,
                              file_rel: str, diff_text: str) -> None:
    """Append a structured section to BACKUP_NOTE.md in the backup folder."""
    note_path = os.path.join(backup_path, BACKUP_NOTE_FILENAME)
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    # Prefix a top-level header on first write so the file opens with
    # context when a collector browses it cold.
    if not os.path.exists(note_path):
        header = (
            "# Backup Patch Log\n\n"
            "Every section below records a mutation the preservation tool "
            "applied to files in this backup folder. The unified diff inside "
            "each section is the exact byte-level change. To revert any "
            "patch manually, either restore the corresponding `.bak` file "
            "in this folder or reverse-apply the diff with `patch -R`.\n\n"
            "---\n\n"
        )
        with open(note_path, 'w', encoding='utf-8') as f:
            f.write(header)

    section = (
        f"## {kind} — {now}\n\n"
        f"**File:** `{file_rel}`\n\n"
        f"**Reason:** {description}\n\n"
        f"<details><summary>Unified diff (click to expand)</summary>\n\n"
        f"```diff\n{diff_text}\n```\n\n"
        f"</details>\n\n"
        f"---\n\n"
    )
    with open(note_path, 'a', encoding='utf-8') as f:
        f.write(section)


def record_patch(backup_path: str, file_rel: str, kind: str,
                 description: str, before: str, after: str) -> bool:
    """Write `after` to the active file, snapshot pristine, log the diff.

    Args:
        backup_path: absolute path to the NFT's backup folder.
        file_rel:   path relative to backup_path (e.g. "artwork.html" or
                    "deps/p5.min.js"). Forward slashes OK on all OSes.
        kind:       short stable identifier for the patch type (e.g.
                    "fxhash_seed", "localize_deps"). Surfaces in UI.
        description: one-paragraph human-readable reason, rendered in
                    BACKUP_NOTE.md exactly as given.
        before:     pre-mutation file content (string).
        after:      post-mutation file content (string).

    Returns True if a change was written, False if before == after
    (no-op path — safe to wrap idempotent patches in).
    """
    if before == after:
        return False

    # Normalize file_rel to OS-native separators for the filesystem writes,
    # but keep the forward-slash form in the markdown for readability.
    os_rel = file_rel.replace('/', os.sep).replace('\\', os.sep)
    active_path = os.path.join(backup_path, os_rel)
    bak_path = active_path + '.bak'

    # Preserve pristine on first touch only — subsequent patches leave
    # the first-seen snapshot alone so the .bak is always the original.
    os.makedirs(os.path.dirname(active_path) or backup_path, exist_ok=True)
    if not os.path.exists(bak_path):
        try:
            with open(bak_path, 'w', encoding='utf-8') as f:
                f.write(before)
        except OSError:
            # Non-fatal — diff still gets logged. A missing .bak just means
            # the manual-revert path is unavailable for this specific patch.
            pass

    with open(active_path, 'w', encoding='utf-8') as f:
        f.write(after)

    diff_text = _unified_diff(before, after, file_rel)
    _append_markdown_section(backup_path, kind, description, file_rel, diff_text)

    # Re-point any ipfs_manifest.json entries for files we just touched
    # at the new .bak — that's now the byte-pristine copy collectors
    # should re-pin for CID verification. Non-fatal if no manifest exists.
    try:
        from backend.services.fetch.manifest import refresh_pristine_paths
        refresh_pristine_paths(backup_path)
    except Exception:
        pass

    return True
