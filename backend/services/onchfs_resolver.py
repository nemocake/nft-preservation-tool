"""Resolve onchfs:// URIs by reading artwork code directly from blockchain.

Supports Ethereum (via Alchemy RPC) and Tezos (via public RPC views).
No web3.py dependency — uses raw eth_call and Tezos run_script_view.
"""

import gzip
import os
import re
import requests
from urllib.parse import urlparse, parse_qs

from Crypto.Hash import keccak


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

ONCHFS_CONTRACTS = {
    'ETH': '0x9e0f2864c6f125bbf599df6ca6e6c3774c5b2e04',
    'XTZ': 'KT1Ae7dT1gsLw2tRnUMXSCmEyF74KVkM6LUo',
    'BASE': '0x2983008f292a43f208bba0275afd7e9b3d39af3b',
}

TEZ_RPC = 'https://mainnet.smartpy.io'
TEZ_CHAIN_ID = 'NetXdQprcVkpaWU'

# Function selectors
SEL_INODE_EXISTS = '31c11f6b'
SEL_READ_FILE = '3a72a9c4'
SEL_READ_DIRECTORY = '3430ce6e'
SEL_GET_INODE_AT = '8d0c7318'


def _get_eth_rpc():
    """Load Alchemy RPC URL from .env file."""
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), '.env')
    if os.path.isfile(env_path):
        with open(env_path) as f:
            for line in f:
                if 'ALCHEMY_API_KEY' in line:
                    key = line.strip().split('=', 1)[1]
                    return f'https://eth-mainnet.g.alchemy.com/v2/{key}'
    return None


def _keccak256(data):
    k = keccak.new(digest_bits=256)
    k.update(data)
    return k.digest()


# ---------------------------------------------------------------------------
# ABI encoding/decoding helpers
# ---------------------------------------------------------------------------

def _eth_call(rpc, contract, calldata):
    """Make an eth_call and return the hex result (without 0x prefix)."""
    resp = requests.post(rpc, json={
        'jsonrpc': '2.0',
        'method': 'eth_call',
        'params': [{'to': contract, 'data': '0x' + calldata}, 'latest'],
        'id': 1,
    }, timeout=30)
    result = resp.json()
    if 'error' in result:
        raise Exception(f"eth_call error: {result['error']}")
    return result.get('result', '0x')[2:]  # strip 0x


def _decode_bytes(hex_data, offset=0):
    """Decode ABI-encoded bytes from hex string at given word offset."""
    # Read offset pointer
    data_offset = int(hex_data[offset:offset + 64], 16) * 2
    # Read length
    length = int(hex_data[data_offset:data_offset + 64], 16)
    # Read data
    data_start = data_offset + 64
    data_hex = hex_data[data_start:data_start + length * 2]
    return bytes.fromhex(data_hex)


def _decode_string_array(hex_data, offset=0):
    """Decode ABI-encoded string[] from hex string."""
    # Offset to the array data
    arr_offset = int(hex_data[offset:offset + 64], 16) * 2
    # Array length
    arr_len = int(hex_data[arr_offset:arr_offset + 64], 16)
    # Each element is an offset pointer
    strings = []
    for i in range(arr_len):
        elem_offset_pos = arr_offset + 64 + i * 64
        elem_offset = int(hex_data[elem_offset_pos:elem_offset_pos + 64], 16) * 2
        # String data is relative to array start
        str_data_pos = arr_offset + 64 + elem_offset
        str_len = int(hex_data[str_data_pos:str_data_pos + 64], 16)
        str_hex = hex_data[str_data_pos + 64:str_data_pos + 64 + str_len * 2]
        strings.append(bytes.fromhex(str_hex).decode('utf-8'))
    return strings


def _decode_bytes32_array(hex_data, offset=0):
    """Decode ABI-encoded bytes32[] from hex string."""
    arr_offset = int(hex_data[offset:offset + 64], 16) * 2
    arr_len = int(hex_data[arr_offset:arr_offset + 64], 16)
    items = []
    for i in range(arr_len):
        item_pos = arr_offset + 64 + i * 64
        items.append(hex_data[item_pos:item_pos + 64])
    return items


# ---------------------------------------------------------------------------
# URI parsing
# ---------------------------------------------------------------------------

def parse_onchfs_uri(uri):
    """Parse an onchfs URI or gateway URL into CID and query params.

    Handles:
      onchfs://CID?params
      https://onchfs.fxhash2.xyz/CID/?params
    Returns (cid_hex, query_params_dict)
    """
    if uri.startswith('onchfs://'):
        # onchfs://CID?fxhash=...
        rest = uri[len('onchfs://'):]
        if '?' in rest:
            cid_part, query = rest.split('?', 1)
        else:
            cid_part, query = rest, ''
        cid = cid_part.strip('/')
    elif 'onchfs' in uri and 'http' in uri:
        # Gateway URL: https://onchfs.fxhash2.xyz/CID/?params
        parsed = urlparse(uri)
        path_parts = [p for p in parsed.path.split('/') if p]
        cid = path_parts[0] if path_parts else ''
        query = parsed.query
    else:
        return None, {}

    # Validate CID is 64 hex chars
    cid = cid.strip('/')
    if not re.match(r'^[0-9a-f]{64}$', cid):
        return None, {}

    params = {}
    if query:
        params = {k: v[0] for k, v in parse_qs(query).items() if v}

    return cid, params


# ---------------------------------------------------------------------------
# Ethereum resolver
# ---------------------------------------------------------------------------

def _resolve_eth(cid, backup_path, rpc, contract, on_progress=None):
    """Resolve an onchfs CID from Ethereum and save files to backup_path."""
    def log(msg):
        if on_progress:
            on_progress(msg)

    # Step 1: Check if it's a directory or file
    log(f"Checking inode on ETH...")
    exists_data = _eth_call(rpc, contract, SEL_INODE_EXISTS + cid)
    if not exists_data or int(exists_data, 16) == 0:
        log(f"Inode not found on ETH")
        return False

    # Step 2: Try reading as directory first
    try:
        log(f"Reading directory...")
        dir_data = _eth_call(rpc, contract, SEL_READ_DIRECTORY + cid)

        # Decode: (string[] filenames, bytes32[] checksums)
        filenames = _decode_string_array(dir_data, offset=0)
        checksums = _decode_bytes32_array(dir_data, offset=64)

        log(f"Directory has {len(filenames)} files: {', '.join(filenames)}")

        # Step 3: Download each file
        for fname, checksum in zip(filenames, checksums):
            log(f"  Reading {fname}...")
            file_data = _eth_call(rpc, contract, SEL_READ_FILE + checksum)

            # Decode bytes
            content = _decode_bytes(file_data, offset=0)

            # Decompress if gzip
            if content[:2] == b'\x1f\x8b':
                content = gzip.decompress(content)
                log(f"  Decompressed {fname}: {len(content)} bytes")
            else:
                log(f"  {fname}: {len(content)} bytes")

            # Save file
            file_path = os.path.join(backup_path, fname)
            os.makedirs(os.path.dirname(file_path) if '/' in fname else backup_path, exist_ok=True)
            with open(file_path, 'wb') as f:
                f.write(content)

        # Rename index.html to artwork.html if present
        index_path = os.path.join(backup_path, 'index.html')
        artwork_path = os.path.join(backup_path, 'artwork.html')
        if os.path.isfile(index_path) and not os.path.isfile(artwork_path):
            os.rename(index_path, artwork_path)
            log("Renamed index.html to artwork.html")

        log(f"Resolved {len(filenames)} files from chain")
        return True

    except Exception as e:
        # Might be a single file, not a directory
        log(f"Directory read failed, trying as single file...")
        try:
            file_data = _eth_call(rpc, contract, SEL_READ_FILE + cid)
            content = _decode_bytes(file_data, offset=0)
            if content[:2] == b'\x1f\x8b':
                content = gzip.decompress(content)
            # Save as artwork.html
            with open(os.path.join(backup_path, 'artwork.html'), 'wb') as f:
                f.write(content)
            log(f"Saved single file: {len(content)} bytes")
            return True
        except Exception as e2:
            log(f"Single file read also failed: {e2}")
            return False


# ---------------------------------------------------------------------------
# Tezos resolver
# ---------------------------------------------------------------------------

def _resolve_tez(cid, backup_path, on_progress=None):
    """Resolve an onchfs CID from Tezos and save files to backup_path."""
    def log(msg):
        if on_progress:
            on_progress(msg)

    contract = ONCHFS_CONTRACTS['XTZ']

    # Step 1: Get inode (directory listing)
    log(f"Reading inode from Tezos...")
    try:
        resp = requests.post(
            f'{TEZ_RPC}/chains/main/blocks/head/helpers/scripts/run_script_view',
            json={
                'contract': contract,
                'view': 'get_inode_at',
                'input': {'prim': 'Pair', 'args': [{'bytes': cid}, []]},
                'chain_id': TEZ_CHAIN_ID,
                'unlimited_gas': True,
                'unparsing_mode': 'Readable',
            },
            timeout=60,
        )
    except Exception as e:
        log(f"Tezos RPC error: {e}")
        return False

    if resp.status_code != 200:
        error_str = str(resp.json())
        if 'ONCHFS_INODE_NOT_FOUND' in error_str:
            log(f"Inode not found on Tezos")
        else:
            log(f"Tezos error: {error_str[:200]}")
        return False

    data = resp.json().get('data', {})

    # Parse directory (Left variant = directory, Right variant = file)
    args = data.get('args', [])
    if len(args) < 2:
        log(f"Unexpected response format")
        return False

    inode_data = args[1]

    # Check if it's a directory (Left = list of Elt entries)
    if inode_data.get('prim') == 'Left':
        entries = inode_data.get('args', [[]])[0]
        files = {}
        for entry in entries:
            if entry.get('prim') == 'Elt':
                fname = entry['args'][0].get('string', '')
                checksum = entry['args'][1].get('bytes', '')
                files[fname] = checksum

        log(f"Directory has {len(files)} files: {', '.join(files.keys())}")

        # Download each file
        for fname, checksum in files.items():
            log(f"  Reading {fname}...")
            try:
                file_resp = requests.post(
                    f'{TEZ_RPC}/chains/main/blocks/head/helpers/scripts/run_script_view',
                    json={
                        'contract': contract,
                        'view': 'read_file',
                        'input': {'bytes': checksum},
                        'chain_id': TEZ_CHAIN_ID,
                        'unlimited_gas': True,
                        'unparsing_mode': 'Readable',
                    },
                    timeout=60,
                )
                if file_resp.status_code != 200:
                    log(f"  Failed to read {fname}")
                    continue

                file_data = file_resp.json().get('data', {})
                content_hex = file_data.get('args', [{}])[0].get('bytes', '')
                if not content_hex:
                    content_hex = file_data.get('bytes', '')

                content = bytes.fromhex(content_hex)

                # Decompress if gzip
                if content[:2] == b'\x1f\x8b':
                    content = gzip.decompress(content)
                    log(f"  Decompressed {fname}: {len(content)} bytes")
                else:
                    log(f"  {fname}: {len(content)} bytes")

                file_path = os.path.join(backup_path, fname)
                with open(file_path, 'wb') as f:
                    f.write(content)

            except Exception as e:
                log(f"  Error reading {fname}: {e}")

        # Rename index.html to artwork.html
        index_path = os.path.join(backup_path, 'index.html')
        artwork_path = os.path.join(backup_path, 'artwork.html')
        if os.path.isfile(index_path) and not os.path.isfile(artwork_path):
            os.rename(index_path, artwork_path)
            log("Renamed index.html to artwork.html")

        log(f"Resolved {len(files)} files from chain")
        return True

    else:
        # Single file (Right variant)
        log(f"Single file inode")
        try:
            file_resp = requests.post(
                f'{TEZ_RPC}/chains/main/blocks/head/helpers/scripts/run_script_view',
                json={
                    'contract': contract,
                    'view': 'read_file',
                    'input': {'bytes': cid},
                    'chain_id': TEZ_CHAIN_ID,
                    'unlimited_gas': True,
                    'unparsing_mode': 'Readable',
                },
                timeout=60,
            )
            file_data = file_resp.json().get('data', {})
            content_hex = file_data.get('args', [{}])[0].get('bytes', '')
            content = bytes.fromhex(content_hex)
            if content[:2] == b'\x1f\x8b':
                content = gzip.decompress(content)
            with open(os.path.join(backup_path, 'artwork.html'), 'wb') as f:
                f.write(content)
            log(f"Saved single file: {len(content)} bytes")
            return True
        except Exception as e:
            log(f"Error: {e}")
            return False


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def resolve_onchfs(uri, backup_path, chain='ETH', on_progress=None):
    """Resolve an onchfs:// URI and save files to backup_path.

    Args:
        uri: onchfs:// URI or gateway URL
        backup_path: directory to save files into
        chain: 'ETH' or 'XTZ' (determines which contract to query)
        on_progress: callback for status messages

    Returns True if files were saved successfully.
    """
    def log(msg):
        if on_progress:
            on_progress(msg)

    cid, params = parse_onchfs_uri(uri)
    if not cid:
        log(f"Could not parse onchfs URI: {uri[:60]}")
        return False

    log(f"Resolving onchfs CID: {cid[:16]}... on {chain}")
    os.makedirs(backup_path, exist_ok=True)

    if chain == 'XTZ':
        return _resolve_tez(cid, backup_path, on_progress)
    else:
        # ETH (or BASE — same ABI, different RPC)
        rpc = _get_eth_rpc()
        if not rpc:
            log("No Alchemy API key found in .env")
            return False
        contract = ONCHFS_CONTRACTS.get(chain, ONCHFS_CONTRACTS['ETH'])
        return _resolve_eth(cid, backup_path, rpc, contract, on_progress)
