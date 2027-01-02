"""Loopback host for the Classic social build and isolated SQLite projection."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import hmac
import secrets
import re
from src.search_intelligence import social_linked, social_discovery, social_handoff, social_documents, social_transport
from src.search_intelligence.social_research import public_plan
from pathlib import Path
from src.search_intelligence.social_fit import enrich, store
import sqlite3
from datetime import datetime, timezone
from threading import Lock
from contextlib import closing
from src.search_intelligence.social_search import acquire, SNAPSHOT, DIRECT, SOURCE_ERRORS, RotationComplete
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


def public_brief(job):
    """Explicit manual transfer only. No notes, profile, source text or local identifiers."""
    state = job['research_state']
    ref = job.get('ba_reference','')
    if (not social_handoff.current(job) or job['origin']!='BA'
            or not (job.get('ba_eligible') or 'BA-Suche' in job.get('source_details',{}))
            or not social_handoff.BA_REFERENCE.fullmatch(ref)
            or job['product_readiness_status']!='review' or state['verification']
            or state['disposition']!=social_discovery.REVIEW
            or state['obstacle'] in (social_discovery.EXPIRED,social_discovery.RESTRICTED)
            or any(job.get(field) for field in social_handoff.COMPARISONS)):
        return
    plan = public_plan(Signal(job['company_name'],job['title'],job['city']))
    if plan:
        signal, _ = plan
        return dict(Arbeitgeber=signal.employer,Stelle=signal.title,Ort=signal.town,BA=ref)


def selectable(conn):
    """Bind the visible projection to its backing BA observations, never list offsets."""
    payload = preview_payload(conn)
    if not social_transport.ba_authorized():
        return payload, {}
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
        brief = public_brief(job)
        if brief:
            job['public_brief'] = brief
        opaque = token(['BA',ref])
        version = token([order, job, row])
        job['recheck'] = {'key': opaque, 'version': version}
        if opaque in targets:
            targets[opaque] = None
        else:
            targets[opaque] = (version, ref, Signal(job['company_name'],job['title'],job['city'],
                                                   route[1] if route else ''), route)
    return payload, targets


def selected_observation(conn, selection, *, after_request=False):
    payload, targets = selectable(conn)
    target = targets.get(selection['key'])
    rows = [job for job in payload['job_readiness'] if job.get('recheck')==selection]
    if not target or target[0]!=selection['version'] or len(rows)!=1:
        raise SelectionConflict(after_request)
    return (*target[1:], rows[0])


def resolve(conn, selection, *, after_request=False):
    return selected_observation(conn,selection,after_request=after_request)[:3]


def research_selected(ref, signal, route, *, session=None):
    if not social_transport.ba_authorized():
        raise SelectionConflict()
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
        ref, signal, route, row = selected_observation(conn, selection)
        conn.rollback()
        parent = row.get('parent_evidence',{})
        replay = not route and 'document_route' in parent
        if replay:
            # Reuse only a still-current, projected board as a hint. The new
            # observation must independently pass BA/profile and site checks.
            session = social_discovery.Session(advisor=False,public_boards={ref:parent['entry']},
                                                extract_pdf=session.extract_pdf if session else None)
            session.observation_only = True
        options = {'session': session} if session else {}
        evidence, listing, linked, reason = research_selected(ref, signal, route, **options)
        conn.execute('BEGIN IMMEDIATE')
        resolve(conn, selection, after_request=True)
        if replay and linked:
            if 'document_route' in linked:
                linked['operator_checked'] = datetime.now(timezone.utc).isoformat()
            attach_review(conn,ref,row['last_checked'],linked,reason)
            return 'review'
        if evidence:
            save_direct(conn, ref, signal, listing, evidence)
            return 'verified'
        checked = datetime.now(timezone.utc).isoformat()
        if not save_review(conn, 'BA', ref, signal, checked, reason):
            raise SelectionConflict(True)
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


def observation_target(conn, selection):
    ref,signal,route,row = selected_observation(conn,selection)
    if (route or not row.get('public_brief') or row['research_state'].get('profile_home_missing')
            or row['silver_job_id']>=0 or not row['silver_job_id']%2):
        raise SelectionConflict()
    return ref,signal,row['last_checked']


def attach_review(conn,ref,stamp,evidence,reason):
    # Keep the BA timestamp, manual facts and selection binding. Commit the
    # changed reason and new evidence in the same transaction.
    updated = conn.execute("UPDATE social_reviews SET reason=? WHERE origin='BA' AND ref=? "
                           "AND status='review' AND checked=?", (reason,ref,stamp))
    if updated.rowcount!=1:
        raise SelectionConflict(True)
    social_linked.save(conn,ref,stamp,evidence)


def check_observation(db, selection, board):
    """Private desktop input, never an HTTP request, search result or shell target."""
    social_documents.board_host(board)
    with closing(preview_connection(db,'rw')) as conn:
        conn.execute('BEGIN')
        ref,signal,stamp = observation_target(conn,selection)
        conn.rollback()
        session = social_discovery.Session(advisor=False,public_boards={ref:board})
        session.observation_only = True
        evidence, _ = social_discovery.discover(signal,ref,session)
        if evidence.get('obstacle')==social_discovery.RESTRICTED:
            return 'restricted'
        if (evidence.get('verification')!=social_discovery.PORTAL or evidence.get('obstacle')
                or evidence.get('disposition')!=social_discovery.REVIEW or 'document_route' not in evidence
                or evidence.get('entry')!=board or 'original' in evidence):
            return 'unconfirmed'
        evidence['operator_checked'] = datetime.now(timezone.utc).isoformat()
        social_discovery.project({},ref,stamp,evidence)
        conn.execute('BEGIN IMMEDIATE')
        if observation_target(conn,selection)!=(ref,signal,stamp):
            raise SelectionConflict(True)
        attach_review(conn,ref,stamp,evidence,'Karriereseite geprüft · Original offen')
        return 'portal'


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


def server(dist: Path, db: Path, archive=None, *, native=False, registry_review=False, public_boards=None, extract_pdf=None):
    progress = {'status': 'idle'}
    snapshot = 'inactive'
    if native and db.is_file() and db.resolve()==db and not db.is_symlink():
        from src.search_intelligence.social_atlas import startup
        with closing(preview_connection(db,'rw')) as conn:
            snapshot = startup(conn)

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
            if (registry_review or action not in ('search', 'continue', 'recheck', 'profile') or self.path != '/api/v1/product-v1/' + action or self.headers.get('Host') != host
                    or self.headers.get('Origin') != 'http://' + host
                    or any(len(self.headers.get_all(name, [])) > 1 for name in
                           ('Host','Origin','Content-Length','Content-Type','X-JAP-Action'))
                    or (action in ('search','continue') and self.headers.get('Content-Length', '0') != '0')
                    or 'Transfer-Encoding' in self.headers):
                return self.send_error(403)
            if action in ('continue','recheck') and not social_transport.ba_authorized():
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
                if action in ('search','continue'):
                    if action == 'continue':
                        options['continuation'] = True
                    with closing(preview_connection(db, 'rw')) as conn:
                        result = acquire(conn, archive or db.parent.parent.parent / 'Cache' / SNAPSHOT, publish, **options)
                else:
                    result = {'status': refresh_one(db, selection, **options)}
            except RotationComplete:
                next_allowed = 0
                return self.send_error(409)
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
                if (registry_review or native or self.headers.get('Sec-Fetch-User')!='?1'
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
                    # No URL, request token or exception text in the browser error page.
                    text = 'Quelle konnte nicht erneut bestätigt werden. Bitte später erneut prüfen.'
                    return self.content(409,'text/plain',text.encode('utf-8'))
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
                    if registry_review:
                        view = preview_payload(conn)
                        from src.search_intelligence.social_atlas import publications
                        view['registry_review'] = True
                        if native:
                            view['source_connector_overview']['registry']['publications'] = publications(conn)
                        for job in view['job_readiness']:
                            job['actions'] = {}
                            job.pop('recheck',None)
                            job.pop('public_brief',None)
                    else:
                        view = social_handoff.issue(selectable(conn)[0],token)
                    view['source_connector_overview']['registry']['snapshot'] = snapshot
                    data = json.dumps(enrich(conn, view)).encode()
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
            self.content(200,mime,data)

        def content(self,status,mime,data):
            self.send_response(status)
            self.send_header('Content-Type', mime + '; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'")
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def manual(selection, url):
        # Transient comparison only. No stored destination or opening action.
        def target():
            with closing(preview_connection(db,'ro')) as conn:
                ref,signal,route,row = selected_observation(conn,selection)
                if (route or not row.get('public_brief') or not row['research_state'].get('profile_home_missing')
                        or row['silver_job_id']>=0 or not row['silver_job_id']%2):
                    raise SelectionConflict()
                return ref,signal
        ref,signal = target()
        session = social_discovery.Session(advisor=False)
        try:
            matches = social_documents.compare_manual(session,signal,ref,url)
        except SOURCE_ERRORS:
            return 'unconfirmed'
        if target()!=(ref,signal):
            raise SelectionConflict()
        return 'comparison' if matches else 'unconfirmed'

    def observe(line):
        # Only the private stdin reader has this entry point. Share HTTP mutation guards.
        nonlocal next_allowed
        match = re.fullmatch(r'/observe/([a-f0-9]{64})/([a-f0-9]{64}) ([!-~]{1,240})',line)
        if registry_review or not native or not match or not social_transport.ba_authorized():
            return 'invalid'
        if not gate.acquire(blocking=False):
            return 'busy'
        try:
            if monotonic()<next_allowed:
                return 'busy'
            key,version,board = match.groups()
            if board.endswith('.html'):
                social_documents.comparison_host(board)
                next_allowed = monotonic()+30
                return manual(dict(key=key,version=version),board)
            social_documents.board_host(board)
            next_allowed = monotonic()+30
            return check_observation(db,dict(key=key,version=version),board)
        except SelectionConflict:
            return 'stale'
        except (*SOURCE_ERRORS, sqlite3.Error):
            return 'invalid'
        finally:
            gate.release()

    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    def daily(stop):
        from src.search_intelligence.social_daily import cycle
        if registry_review or not native or not gate.acquire(blocking=False):
            return
        try:
            with closing(preview_connection(db,'rw')) as conn:
                return cycle(conn,stop)
        finally:
            gate.release()

    http.daily = daily
    http.observe = observe
    return http
