"""Private stdin channel owned by the Preview window. EOF closes the loopback host."""
import base64
import json
from pathlib import Path
import sqlite3
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from scripts.social_preview_server import server, preview_connection, handoff
from src.search_intelligence.social_preview import preview_payload
from src.search_intelligence.social_portal import Portal, Signal
from src.search_intelligence.social_direct import find_direct


def original(db, url):
    conn = preview_connection(db, 'ro')
    try:
        rows = preview_payload(conn)['job_readiness']
        for row in rows:
            if url and row.get('daily_id') and row.get('source_url')==url:
                if row.get('member_id'):
                    from src.search_intelligence import social_members
                    return social_members.reopen(conn,url,row['daily_id'])
                from src.search_intelligence import social_daily
                return social_daily.reopen(conn,url,row['daily_id'])
        if url and any(r.get('generic_original') and r.get('source_url')==url for r in rows):
            from src.search_intelligence.social_linked import reopen_original
            return reopen_original(conn, url)
        if url and any(r.get('linked_candidate') == url for r in rows):
            from src.search_intelligence.social_linked import reopen
            return reopen(conn, url)
        if url and any(r.get('board_url') == url for r in rows):
            from src.search_intelligence.social_routes import bethel
            matched = conn.execute('''SELECT r.employer,r.title,r.city,c.* FROM board_candidates c
                JOIN social_reviews r ON r.ref=c.ref AND r.checked=c.checked
                WHERE r.origin='BA' AND r.status='review' AND c.url=?''', (url,)).fetchall()
            if len(matched) != 1:
                return None
            row = matched[0]
            current = bethel(Signal(*row[:3]), row[3])
            return current[1] if current and current[0][:4] == row[3:7] else None
        if url and any(r.get('comparison_url') == url for r in rows):
            from src.search_intelligence import social_routes
            matches = conn.execute('''SELECT r.employer,r.title,r.city,c.* FROM comparison_routes c
                JOIN social_reviews r ON r.ref=c.ref AND r.checked=c.checked
                WHERE r.origin='BA' AND r.status='review' AND c.url=?''', (url,)).fetchall()
            if len(matches) != 1:
                return None
            row = matches[0]
            current = social_routes.discover(Signal(*row[:3]), row[3])
            return current[1] if current and current[0][:6] == row[3:9] else None
        if url and any(r.get('employer_url') == url for r in rows):
            from src.search_intelligence import social_agency
            linked = conn.execute('''SELECT r.ref,r.employer,r.title,r.city,e.external,e.number
                FROM agency_evidence e JOIN social_reviews r ON r.ref=e.ref AND r.checked=e.checked
                WHERE e.url=? AND r.origin='BA' AND r.status='review' ''', (url,)).fetchall()
            if len(linked) != 1:
                return None
            ref, employer, title, city, external, number = linked[0]
            evidence, body = social_agency.check(Signal(employer, title, city), ref, social_agency.listing())
            return body if (evidence[2], evidence[4], evidence[5]) == (external, url, number) else None
        if not any(r['source_url'] == url for r in rows):
            return None
        if any(r['source_url'] == url and r['origin'] in ('Land','Land + BA') for r in rows):
            from src.search_intelligence import social_regional
            return social_regional.reopen(conn, url)
        if any(r['source_url'] == url and r['origin'] == 'Census' for r in rows):
            from src.search_intelligence import social_state
            if social_state.DETAIL.fullmatch(url):
                return social_state.reopen(conn, url)
            from datetime import datetime, timezone
            from src.search_intelligence.social_search import ASSOCIATION, BOARD, census_identity
            saved = conn.execute('SELECT identifier,deadline FROM census_details WHERE url=?', (url,)).fetchone()
            board = Portal(ASSOCIATION, BOARD)
            board.discover()
            identity = census_identity(board, url, datetime.now(timezone.utc))
            return board.document(url).source if identity and identity == saved else None
        matches = conn.execute('SELECT ref, employer, title, city, listing, identifier FROM social_direct WHERE url=?',
                               (url,)).fetchall()
    finally:
        conn.close()
    if len(matches) != 1:
        return None
    ref, employer, title, city, listing, identifier = matches[0]
    portal = Portal(employer, listing)
    evidence, _ = find_direct(portal, Signal(employer, title, city, identifier), ref)
    if not evidence or evidence.url != url:
        return None
    return portal.document(url).source


def native_handoff(db, path):
    """Only return a revalidated original URL to the shell. Comparisons stay local."""
    from src.search_intelligence import social_handoff
    def checked(database, url):
        body = original(database, url)
        if body and path.startswith('/open/original/'):
            social_handoff.public_address(social_handoff.endpoint(url).hostname)
        return body
    action, url, body = handoff(db, path, checked)
    return dict(action=action, url=url, html=None if action=='original' else body)


def main():
    args = sys.argv[1:]
    smoke = args == ['--registry-review', '--smoke']
    if args and not smoke and args != ['--registry-review']:
        raise SystemExit(2)
    db = Path('C:/Development/Runtime/JAP/Preview/social.sqlite3')
    if smoke:
        import tempfile
        import re
        parent = ROOT.parent
        if (ROOT.name!='app' or parent.parent!=Path(tempfile.gettempdir()).resolve()
                or not re.fullmatch('JAP-Social-QA-[a-z0-9_]{8}',parent.name)):
            raise SystemExit(2)
        db = parent/'fixture.sqlite3'
    if not db.is_file() or db.resolve() != db or (smoke and db.stat().st_nlink!=1):
        raise RuntimeError('Preview database unavailable')
    run(db,ROOT / 'ui',registry_review=bool(args))


def due_loop(http, stop):
    # Owned by the desktop child. No external scheduler or process.
    while not stop.is_set():
        try:
            http.daily(stop)
        except (OSError,ValueError,sqlite3.Error,KeyError,TypeError,IndexError,AttributeError):
            if stop.wait(900):
                break
        if stop.wait(60):
            break


def run(db,dist,*,registry_review=False):
    with server(dist, db, native=True, registry_review=registry_review) as http:
        worker = Thread(target=http.serve_forever, daemon=True)
        worker.start()
        from threading import Event
        stop = Event()
        if not registry_review:
            Thread(target=due_loop, args=(http,stop), daemon=True).start()
        print(('review:' if registry_review else '')+str(http.server_port), flush=True)
        try:
            for line in sys.stdin:
                if registry_review:
                    print('-', flush=True)
                    continue
                try:
                    if line.startswith('/observe/'):
                        print(http.observe(line.rstrip('\r\n')), flush=True)
                        continue
                    body = json.dumps(native_handoff(db,line.rstrip('\r\n')))
                    print(base64.b64encode(body.encode()).decode() if body else '-', flush=True)
                except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, IndexError, AttributeError):
                    print('-', flush=True)
        finally:
            stop.set()
            http.shutdown()
            worker.join()


if __name__ == '__main__':
    main()
