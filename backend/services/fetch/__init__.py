"""Fetch 2.0 — modular NFT backup fetch pipeline.

Provides HTTP, IPFS, asset downloading, localization, injection,
and pipeline orchestration as focused sub-modules.

Importing this package applies the Arweave TLS workaround globally
(monkey-patches requests.get/head to route arweave.net through curl).
"""

import requests
from backend.services.fetch.http import fetch as _fetch, head as _head

# Apply Arweave monkey-patch so that any code using requests.get/head
# (including backup_download.py) benefits from the curl workaround.
requests.get = _fetch
requests.head = _head
