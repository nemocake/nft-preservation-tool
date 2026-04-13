"""
NFT Preservation Tool — development server.
Run this file to start the application locally.
"""
import sys
import os

# Add the project root to the Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.app import app

if __name__ == '__main__':
    print("=" * 50)
    print("NFT Preservation Tool")
    print("=" * 50)
    print("Starting server at http://localhost:5000")
    print("Press Ctrl+C to stop")
    print("=" * 50)
    app.run(host='127.0.0.1', port=5000, debug=True)
