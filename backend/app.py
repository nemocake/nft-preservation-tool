"""
NFT Metadata Tool - Flask Backend
Serves API endpoints and static frontend files
"""
from flask import Flask, send_from_directory, jsonify
from flask_cors import CORS
import mimetypes
import os

# Fix Windows MIME type mapping for JS files
mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('text/css', '.css')

# Create Flask app
app = Flask(__name__, static_folder='../frontend')
CORS(app)  # Enable CORS for local development

# Initialize database
from backend.services.database import init_db
init_db()

# Register API blueprints
from backend.routes.nft_routes import nft_bp
from backend.routes.wallet_routes import wallet_bp
from backend.routes.proxy_routes import proxy_bp
from backend.routes.collection_routes import collection_bp
from backend.routes.db_routes import db_bp

app.register_blueprint(nft_bp, url_prefix='/api/nft')
app.register_blueprint(wallet_bp, url_prefix='/api/wallet')
app.register_blueprint(proxy_bp, url_prefix='/api/proxy')
app.register_blueprint(collection_bp, url_prefix='/api/collection')
app.register_blueprint(db_bp, url_prefix='/api/db')

# Serve frontend static files
@app.route('/')
def serve_index():
    """Serve the main HTML file."""
    return send_from_directory(app.static_folder, 'index.html')

@app.route('/backups/<path:path>', methods=['GET', 'POST', 'PUT', 'OPTIONS', 'HEAD'])
def serve_backup(path):
    """Serve backup artwork files (HTML, JS deps, images) via local server to avoid CORS."""
    backups_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backups')
    return send_from_directory(backups_dir, path)

@app.route('/tester')
def serve_tester():
    """Serve the backup tester page."""
    return send_from_directory(app.static_folder, 'tester.html')

@app.route('/<path:path>')
def serve_static(path):
    """Serve static files (CSS, JS, etc.)."""
    return send_from_directory(app.static_folder, path)

@app.route('/api/health')
def health_check():
    """Health check endpoint."""
    return jsonify({'status': 'ok'})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='127.0.0.1', port=port, debug=True, threaded=True)
