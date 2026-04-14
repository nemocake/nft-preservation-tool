"""
NFT Preservation Tool — development server.
Run this file to start the application locally.

Port defaults to 5000. Override with the PORT env var (e.g. PORT=5055).
"""
import sys
import os

# Add the project root to the Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

from backend.app import app

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    print("=" * 50)
    print("NFT Preservation Tool")
    print("=" * 50)
    print(f"Starting server at http://localhost:{port}")
    print("Press Ctrl+C to stop")
    print("=" * 50)
    app.run(host='127.0.0.1', port=port, debug=True)
