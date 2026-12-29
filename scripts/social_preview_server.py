"""Read-only loopback host for the Classic social build and isolated SQLite projection."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from src.search_intelligence.social_preview import preview_payload


def server(dist: Path, db: Path):
    files = {'/': (dist / 'index.html', 'text/html')}
    for path in (dist / 'assets').iterdir():
        if path.suffix in ('.js', '.css') and not path.is_symlink():
            files['/assets/' + path.name] = (path, 'text/javascript' if path.suffix == '.js' else 'text/css')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # No paths or request data in persistent logs.

        def do_GET(self):
            if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                return self.send_error(403)
            if self.path == '/favicon.ico':
                self.send_response(204)
                self.end_headers()
                return
            if self.path == '/api/v1/product-v1':
                conn = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
                try:
                    data = json.dumps(preview_payload(conn)).encode()
                finally:
                    conn.close()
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
