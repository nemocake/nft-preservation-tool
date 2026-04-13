"""
Proxy Routes - Image proxy and price fetching endpoints
"""
from flask import Blueprint, jsonify, request, Response
import base64

from backend.services.image_service import get_cached_image_bytes, normalize_image_url, get_best_image_urls
from backend.services.price_service import fetch_etherscan_tx_value, fetch_tzkt_tx_value

proxy_bp = Blueprint('proxy', __name__)


@proxy_bp.route('/image', methods=['GET'])
def proxy_image():
    """
    Proxy an image through IPFS/Arweave gateways with fallbacks.

    Query params:
        url: Primary image URL
        cached_url: Cached/CDN URL (optional)

    Returns:
        Base64 encoded image data or error
    """
    url = request.args.get('url', '')
    cached_url = request.args.get('cached_url', '')

    if not url and not cached_url:
        return jsonify({'error': 'No URL provided'}), 400

    img_bytes = get_cached_image_bytes(url, cached_url, timeout=10)

    if img_bytes:
        # Return as base64 for easy frontend consumption
        img_base64 = base64.b64encode(img_bytes).decode('utf-8')
        return jsonify({
            'success': True,
            'data': f'data:image/png;base64,{img_base64}'
        })
    else:
        return jsonify({'error': 'Failed to fetch image'}), 404


@proxy_bp.route('/image/raw', methods=['GET'])
def proxy_image_raw():
    """
    Proxy an image and return raw bytes.

    Query params:
        url: Primary image URL
        cached_url: Cached/CDN URL (optional)

    Returns:
        Raw image bytes with proper content type
    """
    url = request.args.get('url', '')
    cached_url = request.args.get('cached_url', '')

    if not url and not cached_url:
        return jsonify({'error': 'No URL provided'}), 400

    img_bytes = get_cached_image_bytes(url, cached_url, timeout=10)

    if img_bytes:
        return Response(img_bytes, mimetype='image/png')
    else:
        return jsonify({'error': 'Failed to fetch image'}), 404


@proxy_bp.route('/eth-price/<tx_hash>', methods=['GET'])
def get_eth_price(tx_hash: str):
    """
    Fetch ETH/WETH transaction value from Etherscan.

    Args:
        tx_hash: Transaction hash

    Query params:
        wallet: Wallet address (optional, helps with WETH detection)

    Returns:
        JSON with crypto_amount and usd_amount
    """
    wallet = request.args.get('wallet', '')

    crypto, usd = fetch_etherscan_tx_value(tx_hash, wallet)

    return jsonify({
        'crypto_amount': crypto,
        'usd_amount': usd
    })


@proxy_bp.route('/xtz-price/<int:block_level>', methods=['GET'])
def get_xtz_price(block_level: int):
    """
    Fetch XTZ transaction value from TzKT.

    Args:
        block_level: Block level of the transaction

    Query params:
        wallet: Wallet address
        timestamp: Transaction timestamp (optional)

    Returns:
        JSON with crypto_amount, usd_amount, and op_hash
    """
    wallet = request.args.get('wallet', '')
    timestamp = request.args.get('timestamp', '')

    crypto, usd, op_hash = fetch_tzkt_tx_value(block_level, wallet, timestamp)

    return jsonify({
        'crypto_amount': crypto,
        'usd_amount': usd,
        'op_hash': op_hash
    })
