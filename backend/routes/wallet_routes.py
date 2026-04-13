"""
Wallet Routes - Wallet NFT tracking endpoints
"""
from flask import Blueprint, jsonify, request, Response
import time

from backend.services.ethereum import fetch_ethereum_nfts, fetch_nft_metadata
from backend.services.tezos import fetch_tezos_nfts

from backend.services.price_service import fetch_etherscan_tx_value, fetch_tzkt_tx_value
from backend.services.csv_export import create_batch_csv_export
from backend.services.validators import validate_eth_address, validate_tezos_address
from backend.services.candidate_service import find_candidates
from backend.config import RATE_LIMIT_DELAY

wallet_bp = Blueprint('wallet', __name__)


@wallet_bp.route('/fetch', methods=['POST'])
def fetch_wallet_nfts():
    """
    Fetch NFTs from a wallet address.

    Request body:
        network: ETH or XTZ
        address: Wallet address
        api_key: Alchemy API key (required for ETH)
        historical: Include historical transfers (default: false)

    Returns:
        JSON array of NFT data
    """
    data = request.get_json()

    network = data.get('network', 'ETH').upper()
    address = data.get('address', '')
    api_key = data.get('api_key', '')
    historical = data.get('historical', False)

    # Validate inputs
    if network == 'ETH':
        if not validate_eth_address(address):
            return jsonify({'error': 'Invalid Ethereum wallet address'}), 400
        if not api_key:
            return jsonify({'error': 'Alchemy API key required for Ethereum'}), 400
        nfts = fetch_ethereum_nfts(address, api_key, historical)
    elif network == 'XTZ':
        if not validate_tezos_address(address):
            return jsonify({'error': 'Invalid Tezos wallet address'}), 400
        nfts = fetch_tezos_nfts(address, historical)
    else:
        return jsonify({'error': 'Invalid network. Use ETH or XTZ'}), 400

    return jsonify(nfts)


@wallet_bp.route('/enrich', methods=['POST'])
def enrich_wallet_nfts():
    """
    Enrich NFTs with metadata and prices.

    Request body:
        nfts: Array of NFT objects with contract_address, token_id, network, etc.
        api_key: Alchemy API key (for ETH metadata enrichment)

    Returns:
        JSON array of enriched NFT data
    """
    data = request.get_json()
    nfts = data.get('nfts', [])
    api_key = data.get('api_key', '')

    enriched = []

    for nft in nfts:
        network = nft.get('network', 'ETH')
        contract = nft.get('contract_address', '')
        token_id = nft.get('token_id', '')

        # Copy original data
        enriched_nft = dict(nft)

        # Enrich with metadata if missing name/image
        if (not nft.get('name') or nft.get('name') in ['Unnamed', 'None', None] or not nft.get('image')):
            if network == 'ETH' and api_key:
                metadata = fetch_nft_metadata(contract, token_id, api_key)
                if metadata:
                    enriched_nft['name'] = metadata.get('name', nft.get('name', 'Unnamed'))
                    enriched_nft['image'] = metadata.get('image', nft.get('image', ''))
                    enriched_nft['image_url'] = metadata.get('image_url', '')
                    enriched_nft['cached_image_url'] = metadata.get('cached_image_url', '')
                    enriched_nft['animation_url'] = metadata.get('animation_url', '')
                    enriched_nft['file_type'] = metadata.get('file_type', 'Other')
                time.sleep(RATE_LIMIT_DELAY)

        # Fetch prices if not already present
        if not nft.get('acquisition_price'):
            if network == 'ETH' and nft.get('tx_hash'):
                crypto, usd = fetch_etherscan_tx_value(nft['tx_hash'], nft.get('wallet_address', ''))
                enriched_nft['acquisition_price'] = crypto
                enriched_nft['acquisition_price_usd'] = usd
                # If payment was found in the inflow tx, they share the same hash
                if crypto and crypto not in ('N/A', '0', '0 ETH'):
                    enriched_nft['acquisition_tx_hash'] = nft['tx_hash']
                time.sleep(0.5)  # Rate limit for Etherscan
            elif network == 'XTZ' and nft.get('block_level'):
                crypto, usd, op_hash = fetch_tzkt_tx_value(
                    nft['block_level'],
                    nft.get('wallet_address', ''),
                    nft.get('acquired_date', '')
                )
                enriched_nft['acquisition_price'] = crypto
                enriched_nft['acquisition_price_usd'] = usd
                if op_hash:
                    enriched_nft['tx_hash'] = op_hash
                    if crypto and crypto not in ('N/A', '0', '0 XTZ'):
                        enriched_nft['acquisition_tx_hash'] = op_hash
                time.sleep(0.3)  # Rate limit for TzKT

        enriched.append(enriched_nft)

    return jsonify(enriched)


@wallet_bp.route('/candidates', methods=['POST'])
def fetch_candidates():
    """
    Find candidate outgoing transfers for NFTs with N/A prices.

    Request body:
        nfts: Array of NFT objects (should include acquired_date, contract_address, token_id, etc.)
        api_key: Alchemy API key
        time_window: Time window in hours (1, 6, 12, 24, or 48)

    Returns:
        JSON with candidates keyed by contract_tokenId and scan_info
    """
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Invalid JSON body'}), 400

    nfts = data.get('nfts', [])
    api_key = data.get('api_key', '')
    time_window = data.get('time_window', 24)

    if not nfts:
        return jsonify({'error': 'No NFTs provided'}), 400

    if not api_key:
        return jsonify({'error': 'Alchemy API key required'}), 400

    # Constrain time window
    try:
        time_window = int(time_window)
    except (ValueError, TypeError):
        time_window = 24
    allowed_windows = [1, 6, 12, 24, 48]
    if time_window not in allowed_windows:
        time_window = 24

    # Get and validate wallet address from first NFT
    wallet_address = nfts[0].get('wallet_address', '')
    if not wallet_address or not validate_eth_address(wallet_address):
        return jsonify({'error': 'Invalid wallet address in NFTs'}), 400

    result = find_candidates(nfts, wallet_address, api_key, time_window)
    return jsonify(result)


@wallet_bp.route('/export', methods=['POST'])
def export_csv():
    """
    Generate CSV export for NFTs.

    Request body:
        nfts: Array of NFT objects
        network: Network for all NFTs (default: first NFT's network or ETH)

    Returns:
        CSV file download
    """
    data = request.get_json()
    nfts = data.get('nfts', [])

    if not nfts:
        return jsonify({'error': 'No NFTs to export'}), 400

    # Determine network from first NFT or default
    network = data.get('network') or nfts[0].get('network', 'ETH')

    csv_content = create_batch_csv_export(nfts, network)

    return Response(
        csv_content,
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=nfts_export.csv'}
    )
