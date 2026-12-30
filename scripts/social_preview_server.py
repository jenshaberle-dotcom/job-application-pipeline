"""Loopback host for the Classic social build and isolated SQLite projection."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import hmac
import secrets
import re
from src.search_intelligence import social_linked, social_discovery, social_handoff
from pathlib import Path
from src.search_intelligence.social_fit import enrich, store
import sqlite3
from datetime import datetime, timezone
from threading import Lock
from contextlib import closing
from src.search_intelligence.social_search import acquire, SNAPSHOT, DIRECT, SOURCE_ERRORS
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


_SECRET = secrets.token_bytes(32)


class SelectionConflict(Exception):
    def __init__(self, after_request=False):
        self.after_request = after_request


def token(value):
    return hmac.digest(_SECRET, json.dumps(value, sort_keys=True).encode(), 'sha256').hex()


def selectable(conn):
    """Bind the visible projection to its backing BA observations, never list offsets."""
    payload = preview_payload(conn)
    jobs = payload['job_readiness']
    order = token([j['silver_job_id'] for j in jobs])
    targets = {}
    for job in jobs:
        if job.get('origin') not in ('BA', 'BA + Census') or job['product_readiness_status'] == 'excluded':
            continue
        key = job['silver_job_id']
        if key > 0:
            query = 'SELECT sensor_ref FROM social_preview_ba WHERE id=? AND checked=?'
            pk = key
        elif key % 2:
            query = "SELECT ref FROM social_reviews WHERE origin='BA' AND status='review' AND id=? AND checked=?"
            pk = (1-key)//2
        else:
            query = 'SELECT ref,listing,identifier,url FROM social_direct WHERE id=? AND checked=?'
            pk = -key//2
        row = conn.execute(query, (pk,job['last_checked'])).fetchone()
        if not row or not re.fullmatch('[A-Za-z0-9_-]{1,100}',row[0]):
            continue
        ref, *route = row
        # A rejected or expired direct proof is not a fresh BA observation.
        if job['origin']=='BA' and not route and job.get('ba_eligible',True):
            job['ba_reference'] = ref
        opaque = token(['BA',ref])
        version = token([order, job, row])
        job['recheck'] = {'key': opaque, 'version': version}
        if opaque in targets:
            targets[opaque] = None
        else:
            targets[opaque] = (version, ref, Signal(job['company_name'],job['title'],job['city'],
                                                   route[1] if route else ''), route)
    return payload, targets


def resolve(conn, selection, *, after_request=False):
    target = selectable(conn)[1].get(selection['key'])
    if not target or target[0] != selection['version']:
        raise SelectionConflict(after_request)
    return target[1:]


def research_selected(ref, signal, route, *, session=None):
    listing = route[0] if route else DIRECT.get(signal.employer)
    if listing:
        evidence, _ = find_direct(Portal(signal.employer, listing), signal, ref)
        if evidence and (not route or (evidence.url == route[2] and evidence.employer_id == route[1])):
            return evidence, listing, None, ''
        return None, None, None, 'Zuordnung oder Aktualität nicht erneut bestätigt'
    linked, reason = social_discovery.discover(signal, ref, session)
    return None, None, linked, reason


def refresh_one(db, selection, *, session=None):
    conn = preview_connection(db, 'rw')
    try:
        conn.execute('BEGIN')
        ref, signal, route = resolve(conn, selection)
        conn.rollback()
        options = {'session': session} if session else {}
        evidence, listing, linked, reason = research_selected(ref, signal, route, **options)
        conn.execute('BEGIN IMMEDIATE')
        resolve(conn, selection, after_request=True)
        if evidence:
            save_direct(conn, ref, signal, listing, evidence)
            return 'verified'
        checked = datetime.now(timezone.utc).isoformat()
        save_review(conn, 'BA', ref, signal, checked, reason)
        if linked:
            social_linked.save(conn, ref, checked, linked)
            if linked.get('disposition')==social_discovery.ORIGINAL:
                rows = preview_payload(conn)['job_readiness']
                if any(j.get('generic_original') and j.get('source_url')==linked['original']['detail']
                       for j in rows):
                    return 'verified'
        return 'review'
    finally:
        conn.close()


def selection_body(handler):
    length = handler.headers.get('Content-Length', '')
    if (not re.fullmatch('[1-9][0-9]{0,2}', length) or int(length)>256
            or handler.headers.get_content_type() != 'application/json'):
        raise ValueError
    handler.connection.settimeout(4)
    raw = handler.rfile.read(int(length))
    if len(raw) != int(length):
        raise ValueError
    pairs = json.loads(raw.decode(), object_pairs_hook=list)
    if type(pairs) is not list or len(pairs)!=2 or any(type(pair) is not tuple for pair in pairs):
        raise ValueError
    body = dict(pairs)
    if set(body) != {'key','version'} or not all(
            type(v) is str and re.fullmatch('[a-f0-9]{64}',v) for v in body.values()):
        raise ValueError
    return body


def handoff(db, path, opener):
    def snapshot(request):
        with closing(preview_connection(db,'ro')) as conn:
            conn.execute('BEGIN')
            return social_handoff.lookup(conn,request,selectable,token)
    return social_handoff.resolve(path,snapshot,lambda url:opener(db,url))


def server(dist: Path, db: Path, archive=None, *, native=False, public_boards=None, extract_pdf=None):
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
                    or any(len(self.headers.get_all(name, [])) > 1 for name in
                           ('Host','Origin','Content-Length','Content-Type','X-JAP-Action'))
                    or (action == 'search' and self.headers.get('Content-Length', '0') != '0')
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
                if action == 'recheck':
                    try:
                        selection = selection_body(self)
                    except (ValueError, OSError, RecursionError):
                        return self.send_error(400)
                if monotonic() < next_allowed:
                    return self.send_error(429)
                next_allowed = monotonic() + 30
                options = {}
                if public_boards or extract_pdf:
                    options['session'] = social_discovery.Session(public_boards=public_boards,extract_pdf=extract_pdf)
                if action == 'search':
                    with closing(preview_connection(db, 'rw')) as conn:
                        result = acquire(conn, archive or db.parent.parent.parent / 'Cache' / SNAPSHOT, publish, **options)
                else:
                    result = {'status': refresh_one(db, selection, **options)}
            except SelectionConflict as conflict:
                if not conflict.after_request:
                    next_allowed = 0
                return self.send_error(409)
            except (*SOURCE_ERRORS, sqlite3.Error):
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
            if self.path.startswith('/open/'):
                if (native or self.headers.get('Sec-Fetch-User')!='?1'
                        or self.headers.get('Sec-Fetch-Site')!='same-origin'
                        or self.headers.get('Sec-Fetch-Mode')!='navigate'
                        or self.headers.get('Sec-Fetch-Dest')!='document'):
                    return self.send_error(403)
                if not gate.acquire(blocking=False):
                    return self.send_error(409)
                try:
                    # The packaged entry point sits at the release root.
                    if Path(__file__).with_name('social_desktop.py').is_file():
                        from scripts.social_desktop import original
                    else:
                        from social_desktop import original
                    _, url, _ = handoff(db,self.path,original)
                except (*SOURCE_ERRORS,sqlite3.Error,ImportError):
                    return self.send_error(409)
                finally:
                    gate.release()
                self.send_response(303)
                self.send_header('Location',url)
                self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Cache-Control','no-store')
                return self.end_headers()
            if self.path == '/favicon.ico':
                self.send_response(204)
                self.end_headers()
                return
            if self.path == '/api/v1/product-v1':
                conn = preview_connection(db, 'ro')
                try:
                    conn.execute('BEGIN')
                    data = json.dumps(enrich(conn, social_handoff.issue(selectable(conn)[0],token))).encode()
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
