"""
Image Service - Handles image fetching with IPFS/Arweave gateway fallbacks
"""
import requests
from PIL import Image
from io import BytesIO
from typing import Optional
import functools
import time

from backend.config import IPFS_GATEWAYS, ARWEAVE_GATEWAY

# Simple in-memory cache for images
_image_cache = {}
_cache_ttl = 3600  # 1 hour


def normalize_image_url(url: str, gateway_index: int = 0) -> str:
    """
    Normalize an image URL, converting IPFS/Arweave to HTTP gateways.

    Args:
        url: Original image URL
        gateway_index: Which IPFS gateway to use (for fallback rotation)

    Returns:
        Normalized HTTP URL
    """
    if not url:
        return ""

    # Handle IPFS protocol URLs
    if url.startswith("ipfs://"):
        cid = url.replace("ipfs://", "")
        gateway = IPFS_GATEWAYS[gateway_index % len(IPFS_GATEWAYS)]
        return f"{gateway}{cid}"

    # Handle Arweave URLs
    if url.startswith("ar://"):
        tx_id = url.replace("ar://", "")
        return f"{ARWEAVE_GATEWAY}{tx_id}"

    # Handle existing IPFS gateway URLs - allow rotation
    for gw in IPFS_GATEWAYS:
        if gw in url:
            cid = url.split("/ipfs/")[-1]
            new_gateway = IPFS_GATEWAYS[gateway_index % len(IPFS_GATEWAYS)]
            return f"{new_gateway}{cid}"

    # Handle pinata URLs
    if "gateway.pinata.cloud" in url:
        cid = url.split("/ipfs/")[-1] if "/ipfs/" in url else url.split("/")[-1]
        gateway = IPFS_GATEWAYS[gateway_index % len(IPFS_GATEWAYS)]
        return f"{gateway}{cid}"

    return url


def fetch_image_with_fallback(url: str, cached_url: str = "", timeout: int = 8) -> Optional[Image.Image]:
    """
    Fetch an image with multiple fallback options.

    Args:
        url: Primary image URL (original)
        cached_url: Cached/CDN URL (usually from Alchemy)
        timeout: Request timeout in seconds

    Returns:
        PIL Image object or None if all attempts fail
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "image/*, */*"
    }

    # Build list of URLs to try
    urls_to_try = []

    # 1. Try cached URL first (usually Alchemy CDN - most reliable)
    if cached_url and cached_url.startswith("http"):
        urls_to_try.append(("cached", cached_url))

    # 2. Try original URL with multiple gateways if it's IPFS
    if url:
        if url.startswith("ipfs://") or any(gw in url for gw in IPFS_GATEWAYS) or "pinata" in url:
            # Try multiple IPFS gateways
            for i in range(len(IPFS_GATEWAYS)):
                normalized = normalize_image_url(url, i)
                if normalized and ("cached", normalized) not in urls_to_try:
                    urls_to_try.append((f"ipfs_gw_{i}", normalized))
        elif url.startswith("ar://") or "arweave.net" in url:
            normalized = normalize_image_url(url, 0)
            urls_to_try.append(("arweave", normalized))
        elif url.startswith("http"):
            urls_to_try.append(("original", url))

    # Try each URL
    for source, try_url in urls_to_try:
        try:
            response = requests.get(try_url, timeout=timeout, headers=headers)
            if response.status_code == 200 and response.content:
                # Verify it's actually an image
                img = Image.open(BytesIO(response.content))
                img.verify()  # Verify image integrity
                # Re-open after verify (verify() makes image unusable)
                img = Image.open(BytesIO(response.content))
                return img
        except Exception:
            continue

    return None


def get_cached_image_bytes(url: str, cached_url: str = "", timeout: int = 8) -> Optional[bytes]:
    """
    Fetch image bytes with simple in-memory caching.
    """
    cache_key = f"{url}:{cached_url}"

    # Check cache
    if cache_key in _image_cache:
        cached_data, cached_time = _image_cache[cache_key]
        if time.time() - cached_time < _cache_ttl:
            return cached_data

    # Fetch image
    img = fetch_image_with_fallback(url, cached_url, timeout)
    if img:
        buffer = BytesIO()
        # Convert to RGB if necessary (for PNG compatibility)
        if img.mode in ('RGBA', 'LA', 'P'):
            img = img.convert('RGBA')
        elif img.mode != 'RGB':
            img = img.convert('RGB')
        img.save(buffer, format="PNG")
        img_bytes = buffer.getvalue()

        # Cache the result
        _image_cache[cache_key] = (img_bytes, time.time())

        return img_bytes
    return None


def get_cached_image(url: str, cached_url: str = "", timeout: int = 8) -> Optional[Image.Image]:
    """
    Get image from cache or fetch if not cached.
    """
    img_bytes = get_cached_image_bytes(url, cached_url, timeout)
    if img_bytes:
        return Image.open(BytesIO(img_bytes))
    return None


def get_best_image_urls(nft: dict) -> tuple:
    """
    Extract the best available image URLs from NFT data.

    Returns:
        Tuple of (original_url, cached_url)
    """
    original_url = ""
    cached_url = ""

    # Check for Alchemy-style image data
    if nft.get("image"):
        if isinstance(nft["image"], dict):
            cached_url = nft["image"].get("cachedUrl", "") or nft["image"].get("thumbnailUrl", "")
            original_url = nft["image"].get("originalUrl", "") or nft["image"].get("pngUrl", "")
        elif isinstance(nft["image"], str):
            original_url = nft["image"]

    # Check metadata.image
    if not original_url and nft.get("metadata", {}).get("image"):
        original_url = nft["metadata"]["image"]

    # Check media collection
    if not original_url and nft.get("media", {}).get("media_collection"):
        media = nft["media"]["media_collection"]
        original_url = media.get("high", {}).get("url", "") or media.get("medium", {}).get("url", "")

    # Check raw metadata
    if not original_url and nft.get("raw", {}).get("metadata", {}).get("image"):
        original_url = nft["raw"]["metadata"]["image"]

    # Use stored URLs from our processing
    if not original_url:
        original_url = nft.get("image_url", "") or nft.get("img_url", "")
    if not cached_url:
        cached_url = nft.get("cached_image_url", "")

    return original_url, cached_url


def get_image_url(nft_data: dict) -> str:
    """Extract and normalize NFT image URL from various metadata formats."""
    image_url = ""

    # Try metadata.image first
    if nft_data.get("metadata") and nft_data["metadata"].get("image"):
        image_url = nft_data["metadata"]["image"]
    # Try media collection as fallback
    elif nft_data.get("media") and nft_data["media"].get("media_collection"):
        image_url = nft_data["media"]["media_collection"].get("high", {}).get("url", "")

    # Convert IPFS URLs to HTTP gateway
    if image_url and image_url.startswith("ipfs://"):
        image_url = normalize_image_url(image_url, 0)

    return image_url
