"""Seed the database from existing collection_metadata.json."""

import json
import os
from datetime import datetime, timezone

from backend.services.database import get_db, normalize_name, log_import


def run():
    """Import collection_metadata.json into the nfts table.
    Merges with existing rows via contract+token+chain key.
    """
    seed_path = os.path.join(os.path.dirname(__file__), '..', '..', 'collection_metadata.json')
    if not os.path.exists(seed_path):
        return {'error': f'File not found: {seed_path}'}

    started = datetime.now(timezone.utc).isoformat()
    conn = get_db()

    with open(seed_path, 'r', encoding='utf-8') as f:
        items = json.load(f)

    added = 0
    updated = 0
    failed = 0

    for item in items:
        try:
            name = item.get('name') or item.get('title') or ''
            if not name:
                failed += 1
                continue

            contract = item.get('contract_address') or item.get('token_address') or None
            token_id = str(item.get('token_id', '')) or None
            network = (item.get('network') or item.get('chain') or '').upper() or None

            # Normalize chain
            chain = None
            if network:
                if network in ('ETH', 'ETHEREUM'):
                    chain = 'ETH'
                elif network in ('XTZ', 'TEZOS'):
                    chain = 'XTZ'
                else:
                    chain = network

            norm = normalize_name(name)

            # Check if already exists
            existing = None
            if contract and token_id and chain:
                existing = conn.execute(
                    "SELECT id, contract_address FROM nfts WHERE contract_address=? AND token_id=? AND chain=?",
                    (contract, token_id, chain)
                ).fetchone()

            if not existing and norm:
                existing = conn.execute(
                    "SELECT id, contract_address FROM nfts WHERE name_normalized=?",
                    (norm,)
                ).fetchone()

            attrs = item.get('metadata_attributes') or item.get('attributes')
            if isinstance(attrs, (list, dict)):
                attrs = json.dumps(attrs)
            elif attrs is None:
                attrs = ''

            values = {
                'token_uri': item.get('token_uri', ''),
                'metadata_image': item.get('metadata_image', ''),
                'metadata_animation_url': item.get('metadata_animation_url', ''),
                'metadata_external_url': item.get('metadata_external_url', ''),
                'metadata_name': item.get('metadata_name', ''),
                'metadata_description': item.get('metadata_description', ''),
                'metadata_attributes': attrs,
                'api_render_url': item.get('api_render_url', ''),
                'csv_render_url': item.get('csv_render_url', ''),
                'csv_thumbnail': item.get('csv_thumbnail', ''),
                'csv_link': item.get('csv_link', ''),
                'owner_of': item.get('owner_of', ''),
                'contract_type': item.get('contract_type', ''),
                'block_number': str(item.get('block_number', '')) or '',
                'symbol': item.get('symbol', ''),
                'collection_logo': item.get('collection_logo', ''),
                'medium': item.get('medium', ''),
                'enriched_at': item.get('backfilled_at') or item.get('scraped_at') or '',
                'updated_at': datetime.now(timezone.utc).isoformat(),
            }

            if existing:
                # Update API fields on existing row, don't overwrite Notion data
                set_clause = ', '.join(f'{k}=?' for k in values.keys())
                conn.execute(
                    f"UPDATE nfts SET {set_clause} WHERE id=?",
                    list(values.values()) + [existing['id']]
                )
                # Also update contract/token if the existing row was missing them
                if not existing['contract_address'] and contract:
                    conn.execute(
                        "UPDATE nfts SET contract_address=?, token_id=?, chain=? WHERE id=?",
                        (contract, token_id, chain, existing['id'])
                    )
                updated += 1
            else:
                # New row not in Notion
                all_values = {
                    'name': name,
                    'artist': item.get('artist', ''),
                    'platform': item.get('platform', ''),
                    'collection_name': item.get('collection_name', ''),
                    'contract_address': contract,
                    'token_id': token_id,
                    'chain': chain,
                    'name_normalized': norm,
                    **values,
                }
                cols = ', '.join(all_values.keys())
                placeholders = ', '.join('?' * len(all_values))
                conn.execute(
                    f"INSERT INTO nfts ({cols}) VALUES ({placeholders})",
                    list(all_values.values())
                )
                added += 1

        except Exception as e:
            failed += 1
            print(f"  Seed error: {e}")

    conn.commit()
    log_import(conn, 'seed', started, len(items), added, updated, failed)
    conn.close()

    return {'processed': len(items), 'added': added, 'updated': updated, 'failed': failed}
