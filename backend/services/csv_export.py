"""
CSV Export Service - Generate CSV exports for NFT data
"""
import csv
from io import StringIO
from datetime import datetime
from typing import Dict, List


def build_csv_row_data(nft_data: dict, network: str, acquisition_date: str = "") -> dict:
    """
    Build a simplified CSV row dictionary with essential NFT data.

    Args:
        nft_data: NFT metadata dictionary
        network: Network identifier (ETH, XTZ, etc.)
        acquisition_date: Optional acquisition date (when NFT entered wallet)

    Returns:
        Dictionary with 7 essential fields in display order
    """
    # Get contract address and token ID
    contract_address = nft_data.get("token_address") or nft_data.get("contract_address", "")
    token_id = str(nft_data.get("token_id", ""))

    # Get artwork title/name
    artwork_title = nft_data.get("name") or nft_data.get("title", "Unnamed")

    # Generate acquisition link (transaction link on block explorer)
    tx_hash = nft_data.get("tx_hash", "")
    if network == "ETH" and tx_hash:
        acquisition_link = f"https://etherscan.io/tx/{tx_hash}"
    elif network == "XTZ" and tx_hash:
        acquisition_link = f"https://tzkt.io/{tx_hash}"
    else:
        acquisition_link = ""

    # Use provided acquisition date or try to extract from data
    acq_date = acquisition_date
    if not acq_date:
        acq_date = nft_data.get("acquired_date", "")

    # Format the date properly if it exists
    if acq_date:
        try:
            if "T" in acq_date:
                parsed_date = datetime.fromisoformat(acq_date.replace("Z", "+00:00"))
                acq_date = parsed_date.strftime("%Y-%m-%d")
        except:
            pass
    else:
        acq_date = "Unknown"

    # Get acquisition prices
    acq_price_crypto = nft_data.get("acquisition_price", "N/A")
    acq_price_usd = nft_data.get("acquisition_price_usd", "N/A")

    return {
        "Acquisition Date": acq_date,
        "Artwork Title": artwork_title,
        "Acquisition Link": acquisition_link,
        "Token ID": token_id,
        "Contract Address": contract_address,
        "Acquisition Price (Crypto)": acq_price_crypto,
        "Acquisition Price (USD)": acq_price_usd,
    }


def create_csv_export(data: Dict, network: str) -> str:
    """
    Creates a CSV string from NFT metadata.

    Args:
        data: NFT metadata dictionary
        network: Network identifier (ETH or XTZ)

    Returns:
        CSV string with header and data row
    """
    csv_data = build_csv_row_data(data, network)

    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=csv_data.keys())
    writer.writeheader()
    writer.writerow(csv_data)

    return output.getvalue()


def create_batch_csv_export(nft_list: List[Dict], network: str) -> str:
    """
    Creates a CSV string from multiple NFT metadata entries.

    Args:
        nft_list: List of NFT metadata dictionaries
        network: Network identifier (ETH or XTZ)

    Returns:
        CSV string with header and multiple data rows
    """
    output = StringIO()
    writer = None

    for nft_data in nft_list:
        acq_date = nft_data.get("acquired_date", "")
        csv_data = build_csv_row_data(nft_data, network, acq_date)

        if writer is None:
            writer = csv.DictWriter(output, fieldnames=csv_data.keys())
            writer.writeheader()

        writer.writerow(csv_data)

    return output.getvalue()
