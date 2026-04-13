"""
Validation utilities for addresses and token IDs
"""


def validate_eth_address(address: str) -> bool:
    """Validate Ethereum address format."""
    if not address:
        return False
    # Remove any whitespace
    address = address.strip()
    # Check if it starts with 0x and is 42 characters long
    if not address.startswith('0x') or len(address) != 42:
        return False
    # Check if remaining characters are valid hex
    try:
        int(address[2:], 16)
        return True
    except ValueError:
        return False


def validate_tezos_address(address: str) -> bool:
    """Validate Tezos address format."""
    if not address:
        return False
    # Remove any whitespace
    address = address.strip()
    # Tezos addresses start with tz1, tz2, tz3, or KT1 and are 36 characters long
    if len(address) != 36:
        return False
    if not (address.startswith('tz1') or address.startswith('tz2') or
            address.startswith('tz3') or address.startswith('KT1')):
        return False
    return True


def validate_token_id(token_id: str) -> bool:
    """Validate token ID is a valid number."""
    if not token_id:
        return False
    try:
        int(token_id.strip())
        return True
    except ValueError:
        return False


def is_valid_acquisition_date(timestamp: str) -> bool:
    """
    Check if an acquisition date is valid.
    Returns False for epoch timestamps (1970-01-01) or missing/invalid dates.
    """
    if not timestamp:
        return False
    try:
        # Check for epoch timestamp (Alchemy default for missing data)
        if timestamp.startswith("1970-01-01"):
            return False
        return True
    except Exception:
        return False
