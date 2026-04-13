"""
Preservation Score (Phase 1) — scores NFTs 1-100 based on storage durability.

Categories:
  1. Token URI Source      (20 pts) — where tokenURI() points
  2. Metadata Storage      (15 pts) — where JSON metadata lives
  3. Media Storage         (30 pts) — where image/animation lives
  4. Contract Immutability (15 pts) — Phase 2 (on-chain analysis)
  5. External Dependencies (10 pts) — Phase 2 (content analysis)
  6. Redundancy            (10 pts) — recoverability if a system fails
"""

# Known IPFS gateway domains — using these instead of native ipfs:// is penalized
IPFS_GATEWAYS = [
    "ipfs.io", "gateway.pinata.cloud", "cloudflare-ipfs.com",
    "nftstorage.link", "dweb.link", "w3s.link",
    "ipfs.infura.io", "ipfs.fleek.co", "gateway.ipfs.io",
    "ipfs.cf-ipfs.com", "ipfs.eth.aragon.network",
]

# Known Arweave gateway domains
ARWEAVE_GATEWAYS = [
    "arweave.net", "ar-io.net",
]


def classify_url(url):
    """Classify a URL into a storage type + whether it uses native protocol."""
    if not url or url == "Invalid uri":
        return "missing", False

    if url.startswith("data:"):
        return "onchain", True

    # onchfs:// is Tezos on-chain file system (fxhash) — fully on-chain
    if url.startswith("onchfs://"):
        return "onchain", True

    # tezos-storage: is metadata stored in contract storage (big_map) — on-chain
    if url.startswith("tezos-storage:"):
        return "onchain", True

    # Native protocol URIs — best form
    if url.startswith("ipfs://"):
        return "ipfs", True
    if url.startswith("ar://"):
        return "arweave", True

    # HTTP URLs that contain IPFS content via a gateway
    if url.startswith("http"):
        lower = url.lower()
        # Check for IPFS content served through gateways
        if "/ipfs/" in lower or "/ipns/" in lower:
            return "ipfs", False  # gateway-wrapped
        for gw in IPFS_GATEWAYS:
            if gw in lower:
                return "ipfs", False
        # Check for Arweave content served through gateways
        for gw in ARWEAVE_GATEWAYS:
            if gw in lower:
                return "arweave", False
        return "https", False

    return "missing", False


# --- Scoring tables ---
# Each has a "native" and "gateway" variant for IPFS/Arweave

URI_SOURCE_SCORES = {
    ("onchain", True): 20,
    ("arweave", True): 14,
    ("arweave", False): 13,   # gateway-wrapped arweave
    ("ipfs", True): 12,       # native ipfs://
    ("ipfs", False): 9,       # gateway-wrapped IPFS (bakes in gateway dep)
    ("https", False): 4,
    ("missing", False): 0,
}

METADATA_SCORES = {
    ("onchain", True): 15,
    ("arweave", True): 11,
    ("arweave", False): 10,
    ("ipfs", True): 9,
    ("ipfs", False): 7,
    ("https", False): 3,
    ("missing", False): 0,
}

MEDIA_SCORES = {
    ("onchain", True): 30,
    ("arweave", True): 22,
    ("arweave", False): 20,
    ("ipfs", True): 18,
    ("ipfs", False): 14,      # gateway-wrapped = significant penalty
    ("https", False): 6,
    ("missing", False): 0,
}


def _score_lookup(table, storage_type, is_native):
    """Look up score from table, falling back to non-native variant."""
    key = (storage_type, is_native)
    if key in table:
        return table[key]
    # Fallback: try False variant
    key = (storage_type, False)
    return table.get(key, 0)


def _best_media(item):
    """Pick the best (most durable) media storage from all URL fields."""
    candidates = [
        item.get("metadata_animation_url", ""),
        item.get("metadata_image", ""),
    ]
    priority = ["onchain", "arweave", "ipfs", "https", "missing"]
    best_type = "missing"
    best_native = False
    best_url = ""
    for url in candidates:
        t, native = classify_url(url)
        idx_new = priority.index(t)
        idx_cur = priority.index(best_type)
        # Prefer better storage type, or native over gateway for same type
        if idx_new < idx_cur or (idx_new == idx_cur and native and not best_native):
            best_type = t
            best_native = native
            best_url = url
    return best_type, best_native, best_url


def _classify_all_urls(item):
    """Classify every URL field on the item. Returns list of (field, url, type, native)."""
    fields = [
        ("token_uri", item.get("token_uri", "")),
        ("metadata_image", item.get("metadata_image", "")),
        ("metadata_animation_url", item.get("metadata_animation_url", "")),
        ("metadata_external_url", item.get("metadata_external_url", "")),
    ]
    results = []
    for field_name, url in fields:
        if url:
            t, native = classify_url(url)
            results.append({
                "field": field_name,
                "url": url[:300],
                "type": t,
                "native": native,
            })
    return results


def _storage_layers(url_details):
    """Get distinct storage layers from classified URLs."""
    types = set()
    for d in url_details:
        if d["type"] != "missing":
            types.add(d["type"])
    return types


def score_redundancy(url_details, uri_type, media_type):
    """Score redundancy based on storage diversity and recoverability.

    Bonus: protocol-native URIs (ipfs://, ar://) are gateway-agnostic
    and more resilient than gateway-wrapped equivalents.
    """
    if uri_type == "onchain" and media_type == "onchain":
        return 10

    layers = _storage_layers(url_details)

    # Count native protocol URIs (ipfs://, ar://) — gateway-independent
    native_count = sum(1 for d in url_details if d["native"] and d["type"] in ("ipfs", "arweave"))
    native_bonus = min(native_count, 2)  # up to +2 for protocol-native URIs

    durable = layers & {"onchain", "arweave", "ipfs"}
    if len(durable) >= 2:
        return min(8 + native_bonus, 10)
    if "ipfs" in layers:
        return min(6 + native_bonus, 10)
    if "arweave" in layers:
        return min(5 + native_bonus, 10)
    if "https" in layers:
        return 1
    return 0


def score_item(item):
    """Score a single collection item. Returns dict with score + breakdown."""
    token_uri = item.get("token_uri", "")
    uri_type, uri_native = classify_url(token_uri)

    # Metadata lives wherever the tokenURI points
    meta_type, meta_native = uri_type, uri_native

    # Media: best storage across image/animation fields
    media_type, media_native, media_url = _best_media(item)

    # Classify all URLs for details panel
    url_details = _classify_all_urls(item)

    # Score each category
    s_uri = _score_lookup(URI_SOURCE_SCORES, uri_type, uri_native)
    s_meta = _score_lookup(METADATA_SCORES, meta_type, meta_native)
    s_media = _score_lookup(MEDIA_SCORES, media_type, media_native)
    s_contract = 6   # Phase 2 — default "unknown" for now
    s_deps = 5       # Phase 2 — default "unknown" for now
    s_redundancy = score_redundancy(url_details, uri_type, media_type)

    total = s_uri + s_meta + s_media + s_contract + s_deps + s_redundancy

    return {
        "preservation_score": total,
        "preservation_breakdown": {
            "uri_source": s_uri,
            "metadata": s_meta,
            "media": s_media,
            "contract": s_contract,
            "dependencies": s_deps,
            "redundancy": s_redundancy,
        },
        "preservation_details": {
            "uri_type": uri_type,
            "uri_native": uri_native,
            "meta_type": meta_type,
            "meta_native": meta_native,
            "media_type": media_type,
            "media_native": media_native,
            "media_url": media_url[:200] if media_url else "",
            "storage_layers": sorted(_storage_layers(url_details)),
            "contract_status": "unknown",
            "dependency_status": "unknown",
            "url_classifications": url_details,
        },
    }


def score_collection(data):
    """Score an entire collection list in-place. Returns the modified list."""
    for item in data:
        result = score_item(item)
        item.update(result)
    return data
