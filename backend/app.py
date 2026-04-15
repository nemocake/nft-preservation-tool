"""
NFT Preservation Tool - Flask Backend
Serves API endpoints and static frontend files
"""
from flask import Flask, Response, abort, request, send_from_directory, jsonify
import mimetypes
import os
import re
from urllib.parse import urlparse

# Fix Windows MIME type mapping for JS files
mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('text/css', '.css')

# Create Flask app
app = Flask(__name__, static_folder='../frontend')

# ---------------------------------------------------------------------------
# Cross-origin hardening
#
# Why we do NOT enable flask-cors: this app serves its own frontend
# (index.html, app.js, styles.css) from the same Flask process that hosts
# the API. Every legitimate request is same-origin, so CORS response
# headers would only exist to allow *external* origins to read our
# responses. That's a release-blocker here because /api/db/config/alchemy-key
# writes to .env, /api/db/wallets/scan triggers background jobs + persists
# keys, /api/db/collection/<id>/open-folder launches the OS file manager,
# and the tester patch endpoints mutate local files. Leaving the default
# same-origin policy in place means a malicious tab in the user's browser
# can *fire* a cross-origin POST but cannot read the response — which kills
# data-exfil. To also kill CSRF-style "fire and forget" state changes
# (simple form-encoded POSTs bypass CORS preflight), we gate every write
# verb on Origin/Referer below.
# ---------------------------------------------------------------------------

def _allowed_origins():
    """Compute the set of trusted origins once per process start.

    We honor the PORT env var because users who have :5000 taken can move
    the server to any other port in .env. Both `localhost` and `127.0.0.1`
    are accepted since browsers treat them as distinct origins.
    """
    port = int(os.environ.get('PORT', 5000) or 5000)
    return {
        f'http://localhost:{port}',
        f'http://127.0.0.1:{port}',
    }


_ALLOWED_ORIGINS = _allowed_origins()


def _origin_is_trusted(url: str) -> bool:
    if not url:
        return False
    try:
        p = urlparse(url)
        if not p.scheme or not p.netloc:
            return False
        return f'{p.scheme}://{p.netloc}' in _ALLOWED_ORIGINS
    except Exception:
        return False


@app.before_request
def _enforce_same_origin_on_writes():
    """Reject state-changing requests that didn't originate from our own UI.

    GET/HEAD/OPTIONS bypass the check — reads are already protected by the
    browser's same-origin policy (no CORS headers = no cross-origin read).
    POST/PUT/PATCH/DELETE must carry an Origin or Referer header pointing
    at localhost:PORT / 127.0.0.1:PORT. A missing OR untrusted header is
    treated as a cross-origin attempt and refused.
    """
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return
    origin = request.headers.get('Origin') or ''
    referer = request.headers.get('Referer') or ''
    if _origin_is_trusted(origin) or _origin_is_trusted(referer):
        return
    # Log once — helps diagnose a legitimate integration that forgot to
    # set Origin, without flooding for a real CSRF probe.
    app.logger.warning(
        "Blocked cross-origin %s %s (origin=%r referer=%r)",
        request.method, request.path, origin[:80], referer[:80],
    )
    abort(403)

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


# Warm the update-check cache in the background so the first dashboard
# load already has a fresh answer. Daemon thread so it can't block shutdown.
def _prime_version_cache():
    try:
        from backend.services.version import check_for_update
        check_for_update(force=True)
    except Exception:
        # Version check is a nicety — never crash startup because of it.
        pass


# Only run in the reloader child (when debug=True forks) or when debug=False,
# to avoid double-hitting GitHub on every reload.
if os.environ.get('WERKZEUG_RUN_MAIN') == 'true' or not app.debug:
    import threading
    threading.Thread(target=_prime_version_cache, daemon=True).start()


# Serve frontend static files
@app.route('/')
def serve_index():
    """Serve the main HTML file."""
    return send_from_directory(app.static_folder, 'index.html')

# ---------------------------------------------------------------------------
# Tester console shim
#
# When the Backup Tester loads an HTML piece in its iframe, it appends
# `?testerConsole=1` so the server can inject a small error-capture script
# into the <head>. The shim runs synchronously before any artwork code, so
# it catches errors that would otherwise happen before the tester's JS can
# attach listeners to the new iframe window (race condition fixed).
#
# The shim wraps console.error/warn, window 'error' + 'unhandledrejection',
# fetch, and XMLHttpRequest — and postMessages every failure up to the
# parent (the tester page) so it can render them in the visible console
# panel. Non-tester requests (no flag, or non-HTML files) stream through
# send_from_directory unchanged.
# ---------------------------------------------------------------------------

_TESTER_CONSOLE_SHIM = """<script>
(function(){
    var parent = window.parent;
    if (!parent || parent === window) return;
    function send(level, message){
        try { parent.postMessage({type:'tester-console', level:level, message:String(message)}, '*'); }
        catch(e){}
    }
    // console.error / console.warn passthrough
    ['error','warn'].forEach(function(level){
        var orig = console[level];
        console[level] = function(){
            var parts = [];
            for (var i=0; i<arguments.length; i++) {
                var a = arguments[i];
                try {
                    if (a instanceof Error) parts.push(a.stack || a.message || String(a));
                    else if (typeof a === 'object') parts.push(JSON.stringify(a));
                    else parts.push(String(a));
                } catch(e){ parts.push(String(a)); }
            }
            send(level, parts.join(' '));
            return orig.apply(console, arguments);
        };
    });
    // Runtime JS errors and resource load failures. Capture phase = true so
    // <img>/<script>/<link> errors bubble here before the artwork swallows them.
    window.addEventListener('error', function(e){
        if (e.target && e.target !== window) {
            var t = e.target;
            var src = t.src || t.href || '';
            if (src) {
                var file = String(src).split('/').pop().split('?')[0];
                send('error', 'Failed to load: ' + file);
            }
        } else if (e.message) {
            var loc = e.filename ? ' (' + String(e.filename).split('/').pop() + ':' + e.lineno + ')' : '';
            send('error', e.message + loc);
        }
    }, true);
    window.addEventListener('unhandledrejection', function(e){
        var r = e.reason;
        send('error', (r && (r.message || r.stack)) ? (r.message || r.stack) : String(r));
    });
    // fetch wrapper — catches non-2xx and network failures.
    var origFetch = window.fetch;
    if (origFetch) {
        window.fetch = function(){
            var args = arguments;
            var url = typeof args[0] === 'string' ? args[0] : (args[0] && args[0].url) || '';
            return origFetch.apply(this, args).then(function(resp){
                if (!resp.ok) {
                    var file = String(url).split('/').pop().split('?')[0];
                    send('error', 'Fetch ' + resp.status + ': ' + file);
                }
                return resp;
            }).catch(function(err){
                var file = String(url).split('/').pop().split('?')[0];
                send('error', 'Fetch failed: ' + file);
                throw err;
            });
        };
    }
    // XHR wrapper — p5.loadFont / loadJSON / loadImage all route through here.
    var OrigXHR = window.XMLHttpRequest;
    if (OrigXHR) {
        var origOpen = OrigXHR.prototype.open;
        OrigXHR.prototype.open = function(method, url){
            this._tcUrl = url;
            return origOpen.apply(this, arguments);
        };
        var origSend = OrigXHR.prototype.send;
        OrigXHR.prototype.send = function(){
            var self = this;
            this.addEventListener('loadend', function(){
                if (self.status >= 400 || self.status === 0) {
                    var u = String(self._tcUrl || '');
                    var file = u.split('/').pop().split('?')[0];
                    if (file) send('error', (self.status || 'failed') + ': ' + file);
                }
            });
            return origSend.apply(this, arguments);
        };
    }
    send('info', 'Tester console attached');
})();
</script>
"""


def _inject_tester_shim(html_bytes: bytes) -> bytes:
    """Prepend the tester-console shim into the served HTML.

    Tries to place it right after <head> so it runs before any artwork
    <script> tag. Falls back to before <body>, then to the very top.
    Case-insensitive tag match.
    """
    try:
        text = html_bytes.decode('utf-8', errors='replace')
    except Exception:
        return html_bytes
    shim = _TESTER_CONSOLE_SHIM
    m = re.search(r'<head\b[^>]*>', text, flags=re.IGNORECASE)
    if m:
        idx = m.end()
        text = text[:idx] + shim + text[idx:]
    else:
        m = re.search(r'<body\b[^>]*>', text, flags=re.IGNORECASE)
        if m:
            idx = m.start()
            text = text[:idx] + shim + text[idx:]
        else:
            text = shim + text
    return text.encode('utf-8')


@app.route('/backups/<path:path>', methods=['GET', 'POST', 'PUT', 'OPTIONS', 'HEAD'])
def serve_backup(path):
    """Serve backup artwork files (HTML, JS deps, images) via local server.

    HTML requests with ?testerConsole=1 get the console-capture shim injected
    at the top of <head>. All other requests stream the file unchanged —
    important for hot paths like fetching hundreds of small texture files
    during a Three.js artwork load.
    """
    backups_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backups')
    inject = request.args.get('testerConsole') == '1'
    lower = path.lower()
    is_html = lower.endswith('.html') or lower.endswith('.htm')
    if inject and is_html and request.method == 'GET':
        file_path = os.path.join(backups_dir, path)
        if os.path.isfile(file_path):
            with open(file_path, 'rb') as f:
                html = f.read()
            html = _inject_tester_shim(html)
            resp = Response(html, mimetype='text/html; charset=utf-8')
            # Don't let the browser cache the injected version — a re-fetch
            # without the flag should return the pristine file.
            resp.headers['Cache-Control'] = 'no-store'
            return resp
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
