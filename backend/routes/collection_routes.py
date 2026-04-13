"""
Collection Routes - Serve collection metadata
"""
import json
import os
import csv
import io
from flask import Blueprint, jsonify, Response

from backend.services.preservation import score_collection

collection_bp = Blueprint('collection', __name__)

COLLECTION_PATH = os.path.join(os.path.dirname(__file__), '..', '..', 'collection_metadata.json')


def load_collection():
    """Load collection metadata from JSON file."""
    if not os.path.exists(COLLECTION_PATH):
        return []
    with open(COLLECTION_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


@collection_bp.route('/', methods=['GET'])
def get_collection():
    """Return full collection with preservation scores."""
    data = load_collection()
    score_collection(data)
    return jsonify(data)


@collection_bp.route('/export', methods=['GET'])
def export_collection_csv():
    """Export collection as CSV."""
    data = load_collection()
    if not data:
        return jsonify({'error': 'No collection data found'}), 404

    output = io.StringIO()
    fields = [
        'name', 'artist', 'chain', 'platform', 'contract_address', 'token_id',
        'medium', 'edition_type', 'edition_number', 'mint_date', 'acq_number', 'acq_date',
        'csv_render_url', 'csv_thumbnail', 'csv_link',
        'token_uri', 'api_render_url', 'metadata_image',
        'metadata_animation_url', 'metadata_original_url', 'metadata_external_url',
        'metadata_name', 'owner_of', 'contract_type', 'block_number',
    ]
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction='ignore')
    writer.writeheader()
    for row in data:
        writer.writerow(row)

    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=collection_export.csv'}
    )
