"""
NFT Preservation Tool — development server.
Run this file to start the application locally.

Port defaults to 5000. Override with the PORT env var (e.g. PORT=5055).
Opens your default browser to the dashboard once the server is up.
Set NO_OPEN_BROWSER=1 to suppress that (useful for headless / SSH sessions).
"""
import sys
import os
import threading
import time
import webbrowser

# Add the project root to the Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

from backend.app import app


def _open_browser_when_ready(url: str, delay: float = 1.5) -> None:
    """Wait briefly for Flask to bind, then open the dashboard in the
    user's default browser. Runs in a daemon thread so it can't block
    shutdown."""
    time.sleep(delay)
    try:
        webbrowser.open(url)
    except Exception:
        # Browser open is a nicety, not a requirement — never crash the
        # server because of it.
        pass


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    url = f'http://localhost:{port}/'
    print("=" * 50)
    print("NFT Preservation Tool")
    print("=" * 50)
    print(f"Starting server at {url}")
    print("Press Ctrl+C to stop")
    print("=" * 50)

    # Auto-open the dashboard unless explicitly suppressed. Guard against
    # Flask's debug-mode reloader firing this twice — the reloader re-execs
    # run.py as a child with WERKZEUG_RUN_MAIN='true', so we only open from
    # the initial parent process.
    is_reloader_child = os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
    if not is_reloader_child and os.environ.get('NO_OPEN_BROWSER') != '1':
        threading.Thread(
            target=_open_browser_when_ready,
            args=(url,),
            daemon=True,
        ).start()

    app.run(host='127.0.0.1', port=port, debug=True)
