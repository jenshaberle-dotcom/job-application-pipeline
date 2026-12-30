"""Loopback host for the Classic social build and isolated SQLite projection."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from src.search_intelligence.social_fit import enrich, store
import sqlite3
from datetime import datetime, timezone
from threading import Lock
from contextlib import closing
from src.search_intelligence.social_search import acquire, SNAPSHOT
from time import monotonic

from src.search_intelligence.social_direct import find_direct
from src.search_intelligence.social_portal import Portal, Signal
from src.search_intelligence.social_preview import preview_payload, save_direct, save_review


def preview_connection(db, mode):
    # Connection-local scratch only. Preserve normal SQLite durability/journaling.
    conn = sqlite3.connect(db.resolve().as_uri() + '?mode=' + mode, uri=True)
    try:
        conn.execute('PRAGMA temp_store=MEMORY')
        if conn.execute('PRAGMA temp_store').fetchone() != (2,):
            raise sqlite3.OperationalError('memory scratch unavailable')
        return conn
    except Exception:
        conn.close()
        raise


def refresh_one(db):
    """Recheck one previously approved direct route. No client-supplied URLs."""
    conn = preview_connection(db, 'rw')
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='social_direct'").fetchone():
            return 'empty'
        row = conn.execute('SELECT ref,employer,title,city,listing,identifier,url FROM social_direct '
                           'ORDER BY checked,id LIMIT 1').fetchone()
        if not row:
            return 'empty'
        ref, employer, title, city, listing, identifier, url = row
        target = Signal(employer, title, city, identifier)
        evidence, _ = find_direct(Portal(employer, listing), target, ref)
        if evidence is None or evidence.url != url:
            save_review(conn, 'BA', ref, target, datetime.now(timezone.utc).isoformat(),
                        'Zuordnung oder Aktualität nicht erneut bestätigt')
            return 'review'
        save_direct(conn, ref, target, listing, evidence)
        return 'verified'
    finally:
        conn.close()


def server(dist: Path, db: Path, archive=None):
    progress = {'status': 'idle'}

    def publish(snapshot):
        nonlocal progress
        progress = snapshot

    files = {'/': (dist / 'index.html', 'text/html')}
    for path in (dist / 'assets').iterdir():
        if path.suffix in ('.js', '.css') and not path.is_symlink():
            files['/assets/' + path.name] = (path, 'text/javascript' if path.suffix == '.js' else 'text/css')

    gate = Lock()
    next_allowed = 0.0

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # No paths or request data in persistent logs.

        def do_POST(self):
            nonlocal next_allowed
            host = f'127.0.0.1:{self.server.server_port}'
            action = self.headers.get('X-JAP-Action')
            if (action not in ('search', 'recheck', 'profile') or self.path != '/api/v1/product-v1/' + action or self.headers.get('Host') != host
                    or self.headers.get('Origin') != 'http://' + host
                    or (action != 'profile' and self.headers.get('Content-Length', '0') != '0')
                    or 'Transfer-Encoding' in self.headers):
                return self.send_error(403)
            if not gate.acquire(blocking=False):
                return self.send_error(409)
            try:
                if action == 'profile':
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                        if not 0 < size <= 8192 or self.headers.get_content_type() != 'application/json':
                            raise ValueError
                        self.connection.settimeout(4)
                        with closing(preview_connection(db, 'rw')) as conn:
                            store(conn, json.loads(self.rfile.read(size)))
                    except (ValueError, RecursionError):
                        return self.send_error(400)
                    self.send_response(204)
                    return self.end_headers()
                if monotonic() < next_allowed:
                    return self.send_error(429)
                next_allowed = monotonic() + 30
                if action == 'search':
                    with closing(preview_connection(db, 'rw')) as conn:
                        result = acquire(conn, archive or db.parent.parent.parent / 'Cache' / SNAPSHOT, publish)
                else:
                    result = {'status': refresh_one(db)}
            except (OSError, sqlite3.Error, ValueError):
                return self.send_error(503)
            finally:
                gate.release()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

        def do_GET(self):
            if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                return self.send_error(403)
            if self.path == '/favicon.ico':
                self.send_response(204)
                self.end_headers()
                return
            if self.path == '/api/v1/product-v1':
                conn = preview_connection(db, 'ro')
                try:
                    data = json.dumps(enrich(conn, preview_payload(conn))).encode()
                finally:
                    conn.close()
                mime = 'application/json'
            elif self.path == '/api/v1/product-v1/search':
                data = json.dumps(progress).encode()
                mime = 'application/json'
            elif self.path in files:
                path, mime = files[self.path]
                data = path.read_bytes()
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type', mime + '; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'")
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return ThreadingHTTPServer(('127.0.0.1', 0), Handler)
