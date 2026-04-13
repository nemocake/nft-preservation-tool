"""Backward-compatible facade for the Fetch 2.0 pipeline.

All functions have been extracted into focused modules under
backend.services.fetch/. This file re-exports them so existing
callers (manage.py, db_routes.py) continue working unchanged.
"""

# Apply Arweave TLS workaround on import (monkey-patches requests.get/head)
import backend.services.fetch  # noqa: F401

# Pipeline orchestration
from backend.services.fetch.pipeline import refetch_single, download_missing_html  # noqa: F401

# Localization
from backend.services.fetch.localize import (  # noqa: F401
    localize_single, localize_dependencies,
)

# Injection
from backend.services.fetch.injection import (  # noqa: F401
    inject_fxhash_seed, inject_all_fxhash_seeds, inject_url_params,
    inject_chromium_pow_fix, inject_all_chromium_pow_fixes,
)

# Token URI
from backend.services.fetch.token_uri import fetch_and_save_token_uri  # noqa: F401
