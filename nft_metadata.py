"""
NFT Metadata Retrieval Tool

A tool for retrieving metadata from NFT contracts across various blockchains.
"""

import requests
import json
from web3 import Web3
from typing import Dict, Optional, List
import os
from dotenv import load_dotenv
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()


class NFTMetadataRetriever:
    """Retrieve NFT metadata from blockchain contracts."""

    # Standard ERC-721 ABI for tokenURI function
    ERC721_ABI = [
        {
            "inputs": [{"internalType": "uint256", "name": "tokenId", "type": "uint256"}],
            "name": "tokenURI",
            "outputs": [{"internalType": "string", "name": "", "type": "string"}],
            "stateMutability": "view",
            "type": "function"
        }
    ]

    def __init__(self, rpc_url: Optional[str] = None, ipfs_gateway: str = "https://ipfs.io/ipfs/"):
        """
        Initialize the NFT metadata retriever.

        Args:
            rpc_url: RPC endpoint URL (defaults to Infura if not provided)
            ipfs_gateway: IPFS gateway URL for resolving IPFS links
        """
        if rpc_url is None:
            infura_key = os.getenv("INFURA_API_KEY", "")
            if infura_key:
                rpc_url = f"https://mainnet.infura.io/v3/{infura_key}"
            else:
                # Default to public endpoint (rate limited)
                rpc_url = "https://eth.llamarpc.com"

        self.web3 = Web3(Web3.HTTPProvider(rpc_url))
        self.ipfs_gateway = ipfs_gateway

    def get_token_uri(self, contract_address: str, token_id: int) -> Optional[str]:
        """
        Get the tokenURI for a specific NFT.

        Args:
            contract_address: The NFT contract address
            token_id: The token ID

        Returns:
            The token URI string or None if not found
        """
        try:
            # Checksum the address
            contract_address = Web3.to_checksum_address(contract_address)

            # Create contract instance
            contract = self.web3.eth.contract(
                address=contract_address,
                abi=self.ERC721_ABI
            )

            # Call tokenURI function
            token_uri = contract.functions.tokenURI(token_id).call()
            return token_uri

        except Exception as e:
            logger.error(f"Error getting tokenURI for {contract_address}:{token_id}: {e}")
            return None

    def resolve_ipfs_uri(self, uri: str) -> str:
        """
        Convert IPFS URI to HTTP gateway URL.

        Args:
            uri: The URI (may be IPFS or HTTP)

        Returns:
            HTTP-accessible URL
        """
        if uri.startswith("ipfs://"):
            # Remove ipfs:// prefix and add gateway
            ipfs_hash = uri.replace("ipfs://", "")
            return f"{self.ipfs_gateway}{ipfs_hash}"
        return uri

    def fetch_metadata(self, uri: str) -> Optional[Dict]:
        """
        Fetch metadata from a URI.

        Args:
            uri: The metadata URI

        Returns:
            Dictionary containing the metadata
        """
        try:
            # Resolve IPFS URIs
            http_uri = self.resolve_ipfs_uri(uri)

            # Fetch the metadata
            response = requests.get(http_uri, timeout=10)
            response.raise_for_status()

            return response.json()

        except Exception as e:
            logger.error(f"Error fetching metadata from {http_uri}: {e}")
            return None

    def get_metadata(self, contract_address: str, token_id: int) -> Optional[Dict]:
        """
        Get complete metadata for an NFT.

        Args:
            contract_address: The NFT contract address
            token_id: The token ID

        Returns:
            Dictionary containing the full metadata
        """
        # Get tokenURI
        token_uri = self.get_token_uri(contract_address, token_id)
        if not token_uri:
            return None

        # Fetch metadata from URI
        metadata = self.fetch_metadata(token_uri)

        # Add contract info to metadata
        if metadata:
            metadata["_contract_address"] = contract_address
            metadata["_token_id"] = token_id
            metadata["_token_uri"] = token_uri

        return metadata

    def get_batch_metadata(self, contract_address: str, token_ids: List[int]) -> List[Dict]:
        """
        Get metadata for multiple tokens.

        Args:
            contract_address: The NFT contract address
            token_ids: List of token IDs

        Returns:
            List of metadata dictionaries
        """
        results = []
        for token_id in token_ids:
            logger.info(f"Fetching metadata for token {token_id}...")
            metadata = self.get_metadata(contract_address, token_id)
            if metadata:
                results.append(metadata)
        return results

    def save_metadata(self, metadata: Dict, filename: str):
        """
        Save metadata to a JSON file.

        Args:
            metadata: The metadata dictionary
            filename: Output filename
        """
        with open(filename, 'w') as f:
            json.dump(metadata, f, indent=2)
        logger.info(f"Metadata saved to {filename}")


def main():
    """Example usage."""
    # Initialize retriever
    retriever = NFTMetadataRetriever()

    # Example: Get metadata for a popular NFT collection
    # (Replace with actual contract address and token ID)
    contract = "0xBC4CA0EdA7647A8aB7C2061c2E118A18a936f13D"  # Bored Ape Yacht Club
    token_id = 1

    logger.info(f"Retrieving metadata for token {token_id}...")
    metadata = retriever.get_metadata(contract, token_id)

    if metadata:
        logger.info("\nMetadata retrieved successfully:")
        print(json.dumps(metadata, indent=2))  # Keep print for JSON output

        # Save to file
        retriever.save_metadata(metadata, f"nft_{token_id}_metadata.json")
    else:
        logger.error("Failed to retrieve metadata")


if __name__ == "__main__":
    main()
