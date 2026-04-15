"""Path-safety helpers.

Anywhere the server takes a relative path from a request body and joins
it into a local directory to write a file, it MUST route through
`safe_join` (or do an equivalent realpath-based containment check
itself). Past releases shipped handlers that used only `lstrip('./')`
to "sanitize" input — which doesn't strip `../` segments — turning a
user-facing backup-repair endpoint into an arbitrary-file-write primitive
against whatever the Flask process could touch.

This module exists so future writers of similar handlers don't reinvent
(and forget) the check.
"""

import os


class UnsafePathError(ValueError):
    """Raised when a caller-supplied path can't be safely joined to a base."""


def safe_join(base: str, rel: str) -> str:
    """Join `rel` under `base`, refusing anything that could escape.

    Rejections (in order):
      1. Empty or non-string inputs.
      2. Absolute paths — Unix-style `/etc/passwd`, Windows drive-letter
         `C:\\foo`, UNC-prefixed `\\\\server\\share`.
      3. Any `..` segment — even `foo/../bar` which happens to resolve
         inside base. We don't try to reason about benign vs malicious
         traversal; strict is safer and honest inputs never contain `..`.
      4. Resolved path that, after symlink/realpath resolution, doesn't
         sit inside `base`. Catches symlink farms that point outside.

    Returns an absolute, resolved path safe to pass to `open(..., 'w')`
    or `os.makedirs`. Raises `UnsafePathError` otherwise.
    """
    if not isinstance(base, str) or not base:
        raise UnsafePathError("base must be a non-empty string")
    if not isinstance(rel, str) or not rel:
        raise UnsafePathError("rel must be a non-empty string")

    # Normalize slashes so the split below catches `..` on Windows paths
    # that came from an HTTP body with either kind of separator.
    rel_norm = rel.replace('\\', '/')

    # Absolute-path checks — catch Unix root, UNC, and drive-letter forms.
    if (
        rel_norm.startswith('/')
        or rel_norm.startswith('//')
        or os.path.isabs(rel)
        or (len(rel) >= 2 and rel[1] == ':')
    ):
        raise UnsafePathError(f"absolute path not allowed: {rel!r}")

    # Explicit `..` rejection — strict. Does NOT allow paths that
    # resolve-within-base but contain ..; those are suspicious inputs.
    segments = [s for s in rel_norm.split('/') if s]
    if any(s == '..' for s in segments):
        raise UnsafePathError(f"parent traversal not allowed: {rel!r}")
    # Also reject segments that *start* with `..` followed by nothing else
    # stripping would catch, e.g. `..\\foo` on Windows after normalization —
    # defensive belt-and-braces against odd encodings.
    if any(s.startswith('..') and s == '..' for s in segments):
        raise UnsafePathError(f"parent traversal not allowed: {rel!r}")

    base_abs = os.path.realpath(base)
    candidate = os.path.join(base_abs, *segments)
    target = os.path.realpath(candidate)

    # Trailing-separator guard — prevents prefix-match false positives
    # (`/data/backups` vs `/data/backupsEVIL`).
    if target != base_abs and not target.startswith(base_abs + os.sep):
        raise UnsafePathError(
            f"resolved path escapes base: {rel!r} -> {target!r} (base {base_abs!r})"
        )
    return target
