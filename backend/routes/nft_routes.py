"""
NFT Routes - Single NFT lookup endpoints
"""
from flask import Blueprint, jsonify, request

from backend.services.ethereum import fetch_nft_metadata
from backend.services.validators import validate_eth_address, validate_tezos_address, validate_token_id

nft_bp = Blueprint('nft', __name__)


@nft_bp.route('/<network>/<contract>/<token>', methods=['GET'])
def get_nft_metadata(network: str, contract: str, token: str):
    """
    Fetch detailed NFT metadata via Alchemy (ETH) or TzKT (XTZ).

    Args:
        network: Network identifier (ETH or XTZ)
        contract: NFT contract address
        token: Token ID

    Returns:
        JSON with NFT metadata or error
    """
    # Validate network
    network = network.upper()
    if network not in ['ETH', 'XTZ']:
        return jsonify({'error': 'Invalid network. Use ETH or XTZ'}), 400

    # Validate contract address
    if network == 'ETH' and not validate_eth_address(contract):
        return jsonify({'error': 'Invalid Ethereum contract address'}), 400
    elif network == 'XTZ' and not validate_tezos_address(contract):
        return jsonify({'error': 'Invalid Tezos contract address'}), 400

    # Validate token ID
    if not validate_token_id(token):
        return jsonify({'error': 'Invalid token ID'}), 400

    # Fetch metadata via Alchemy (ETH only for now)
    if network == 'ETH':
        import os
        api_key = os.getenv('ALCHEMY_API_KEY', '')
        if not api_key:
            return jsonify({'error': 'ALCHEMY_API_KEY not configured'}), 500
        data = fetch_nft_metadata(contract, token, api_key)
        if data:
            return jsonify(data)
    return jsonify({'error': 'Failed to fetch NFT metadata'}), 404
