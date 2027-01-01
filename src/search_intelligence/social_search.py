"""Explicit, bounded regional SOCIAL acquisition. Validate public employer links before use."""
from datetime import datetime, timezone
from copy import deepcopy
import os
import re

from .social_census import import_preview
from .social_direct import find_direct
from .social_portal import Portal, Signal
from .social_preview import save_direct, save_review, save_ba_fields
from . import social_market, social_transport
from .social_market import collect as ba_signals

# Independently reviewed public listings. The regional association and the
# local company are different employers; no inherited trust across domains.
DIRECT = {'Parit\u00e4tischer Hannover gGmbH':
          'https://www.paritaetischer-hannover.de/jobs/stellenangebote'}
ASSOCIATION = 'Parit\u00e4tischer Wohlfahrtsverband Niedersachsen e.V.'
BOARD = 'https://www.paritaetischer.de/karriere/karriere-beim-paritaetischen/stellenboerse/'
SNAPSHOT = 'jap-corrected-census-37284528867.zip'
SOURCE_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError)


def now():
    return datetime.now(timezone.utc).isoformat()


class RotationComplete(ValueError):
    pass


def acquire(conn, archive, publish, *, regional=True, session=None, continuation=False):
    state = dict(ba=0, census=0, verified=0, issues=[])

    def report(phase, status='running'):
        snapshot = dict(deepcopy(state), phase=phase, status=status)
        publish(snapshot)
        return snapshot

    from . import social_state, social_ats, social_agency, social_routes, social_linked, social_coverage, social_discovery
    agency_index = None
    agency_count = 0
    visited_roots = set()
    session = session or social_discovery.Session()
    linked_budget = 5
    ats_attempted = False
    started = now()
    enabled = social_transport.ba_authorized()
    if not enabled:
        if continuation:
            raise RotationComplete('BA automation withheld')
        state['ba_withheld'] = True
    cursor = social_market.resume(conn) if enabled else None
    if continuation and not (cursor.get('done') or cursor['next']):
        raise RotationComplete('No unfinished BA rotation')
    market = state['market'] = dict(continuation=continuation)

    def finish():
        from .social_preview import preview_payload
        jobs = preview_payload(conn)['job_readiness']
        state['verified'] = sum(bool(row['source_url']) and row['last_checked'] >= started for row in jobs)
        market['stored'] = len(jobs)
        market['open'] = sum(row['origin']=='BA' and row['product_readiness_status']=='review' for row in jobs)
        market['originals'] = sum(bool(row.get('source_url')) for row in jobs)
        if enabled:
            social_market.checkpoint(conn,cursor,market,now())
        return report('Ende', 'partial' if state['issues'] else 'done')

    signals = []
    if enabled:
        report('BA')
        try:
            signals = ba_signals(os.getenv('BA_API_KEY', 'jobboerse-jobsuche'),
                                 cursor=cursor,stats=market,progress=report)
            if market.get('errors'):
                state['issues'].append('BA')
        except SOURCE_ERRORS:
            market.update(stopped=True,errors=1)
            state['issues'].append('BA')
    captured = []
    seen = set()
    attempts = 0
    portal = None
    for ref, signal in signals:
        if not isinstance(ref, str) or not re.fullmatch('[A-Za-z0-9_-]+', ref) or ref in seen:
            continue
        if not all(isinstance(s, str) and s.strip() for s in (signal.employer, signal.title, signal.town)):
            continue
        seen.add(ref)
        captured.append((ref,signal))
    state['ba'] = len(captured)
    work = social_market.store(conn,captured,now(),market) if enabled else []
    market['unique'] = len(captured)
    market['attempted'] = 0
    if continuation:
        return finish()
    if enabled:
        social_market.checkpoint(conn,cursor,market,now())
    if market.get('pages'):
        report('BA · Hinweise gespeichert')
    try:
        rows = import_preview(archive, conn)
    except SOURCE_ERRORS:
        rows = []
    eligible = {r['employer']:r for r in rows if ('REGION_HANNOVER','SOCIAL') in map(tuple,r['memberships'])}
    state['census'] += social_coverage.scan(conn, rows, report, state['issues'], {social_state.EMPLOYER, ASSOCIATION})
    land = eligible.get(social_state.EMPLOYER)
    if land:
        report('Census Land')
        try:
            inspected = social_state.scan(conn)
            state['census'] += inspected
            social_coverage.record(conn, land, 'Liste geprüft', f'{inspected} Detailprüfungen · SAP ausgenommen',
                                   social_state.OFFICE, inspected)
        except SOURCE_ERRORS as exc:
            social_coverage.record(conn, land, social_coverage.failure(exc), 'Landesportal nicht vollständig geprüft',
                                   social_state.OFFICE)
            state['issues'].append('Landesportal')
    from . import social_regional
    if regional:
        rotation = dict(cursor=social_regional.last_attempt(conn))
        try:
            schools, problems = social_regional.scan(report, rotation)
        except SOURCE_ERRORS:
            schools, problems = [], ['Abruf fehlgeschlagen']
    remaining = 0 if market.get('stopped') else 10
    for ref, signal in work:
        if not remaining:
            break
        listing = DIRECT.get(signal.employer)
        evidence = None
        reason = 'BA-Hinweis ohne freigegebene Arbeitgeberroute'
        agency = None
        linked = None
        comparison = None
        board_match = None
        if signal.employer == social_routes.BETHEL and signal.employer not in visited_roots:
            visited_roots.add(signal.employer)
            report('Regionaler Stellenmarkt')
            try:
                found = social_routes.bethel(signal, ref)
                if found:
                    board_match = found[0]
                    reason = 'Stellen-ID, Titel und PLZ stimmen überein. Rechtsträger und Frist offen.'
                else:
                    reason = 'Kein eindeutiger Vergleich im regionalen Stellenmarkt'
            except SOURCE_ERRORS:
                reason = 'Regionaler Stellenmarkt oder BA-Detail nicht prüfbar'
                state['issues'].append('Regionaler Stellenmarkt')
        elif signal.employer in social_routes.ROOTS and signal.employer not in visited_roots:
            visited_roots.add(signal.employer)
            report('Arbeitgeberseite und Stellenliste')
            try:
                found = social_routes.discover(signal, ref)
                if found:
                    comparison = found[0]
                    reason = 'Arbeitgeberkandidat · Beginn, Stunden und Text stimmen überein. Frist und Identität offen.'
                else:
                    reason = 'Kein eindeutiger Stellenvergleich über die Arbeitgeberseite'
            except SOURCE_ERRORS:
                reason = 'Arbeitgeberroute nicht verifizierbar'
                state['issues'].append('Arbeitgeberseite')
        elif signal.employer == social_agency.COMPANY and agency_count < 8:
            report('Arbeitgeber')
            try:
                if agency_index is None:
                    agency_index = {}
                    agency_index = social_agency.listing()
                if not any(title == social_agency.norm(signal.title)
                           for entries in agency_index.values() for _, _, title in entries):
                    raise ValueError('not listed')
                agency_count += 1
                agency, _ = social_agency.check(signal, ref, agency_index)
                reason = ('Aktuelle Arbeitgeberanzeige Nr. ' + agency[5]
                          + ' gefunden. Zuordnung zur BA-Meldung offen (Ver\u00f6ffentlichungsdaten).')
            except OSError:
                state['issues'].append('Arbeitgeber')
                agency_count = 8
                reason = 'Arbeitgeberabruf unterbrochen'
            except SOURCE_ERRORS as exc:
                reason = ('Abweichende Postleitzahl' if str(exc) == 'postal conflict'
                          else 'Keine eindeutige Arbeitgeberanzeige')
        elif signal.employer == social_ats.HOLDING and not ats_attempted:
            ats_attempted = True
            report('ATS')
            try:
                reason = social_ats.review(conn, signal, ref)
            except SOURCE_ERRORS:
                reason = 'ATS-Abruf unterbrochen'
                state['issues'].append('ATS')
        elif listing:
            reason = 'Originalpr\u00fcfung ausstehend'
            if attempts >= 3:
                continue
            attempts += 1
            report('Original')
            try:
                portal = portal or Portal(signal.employer, listing)
                evidence, _ = find_direct(portal, signal, ref)
                reason = 'Identit\u00e4t oder Aktualit\u00e4t offen'
            except SOURCE_ERRORS:
                state['issues'].append('Original')
                attempts = 3  # stop this route on access failures
                reason = 'Originalabruf unterbrochen'
        elif linked_budget and not session.reader.stopped and session.reader.requests < 14:
            report('BA · Websuche und Arbeitgeberprüfung')
            linked_budget -= 1
            try:
                linked, reason = social_discovery.discover(signal, ref, session)
                if linked.get('obstacle') or linked.get('search_error'):
                    if 'Webrecherche' not in state['issues']:
                        state['issues'].append('Webrecherche')
            except OSError:
                reason = 'BA- oder Arbeitgeberabruf gesperrt oder unterbrochen'
                linked_budget = 0
                state['issues'].append('BA-Verweis')
            except SOURCE_ERRORS:
                reason = 'BA- oder Arbeitgeberdaten nicht eindeutig'
        else:
            continue
        remaining -= 1
        market['attempted'] += 1
        if evidence:
            save_direct(conn, ref, signal, listing, evidence)
            state['verified'] += 1
        else:
            stamp = comparison[-1] if comparison else agency[-1] if agency else now()
            if board_match:
                stamp = board_match[-1]
                social_routes.save_board(conn, board_match)
            if comparison:
                social_routes.save(conn, comparison)
            save_review(conn, 'BA', ref, signal, stamp, reason)
            if linked:
                social_linked.save(conn, ref, stamp, linked)
            if signal.sensor_fields:
                save_ba_fields(conn, ref, stamp, signal)
            if agency:
                social_agency.save(conn, agency)

    if regional:
        report('Land · BA-Abgleich' if enabled else 'Land')
        comparable = [] if market.get('stopped') else work
        if enabled:
            problems.extend(social_regional.correlate(schools,comparable))
        if 'BA' in state['issues']:
            problems.append('BA nicht verfügbar')
        social_regional.persist(conn, schools, problems, now(), len(comparable), rotation['cursor'])
        state['regional'] = len(schools)
        if problems:
            state['issues'].append('Landesstellen')
    report('Census')
    try:
        if not any(row['employer'] == ASSOCIATION and
                   ('REGION_HANNOVER', 'SOCIAL') in map(tuple, row['memberships']) for row in rows):
            raise ValueError('no approved member')
        board = Portal(ASSOCIATION, BOARD)
        local = [link for link in board.discover() if '/hannover/' in link.url.lower()]
        for link in local[:3]:
            report('Census')
            observe_census(conn, board, link)
            state['census'] += 1
        social_coverage.record(conn, eligible[ASSOCIATION], 'Liste geprüft',
                               f'{len(local[:3])} Detailprüfungen Hannover', BOARD, len(local[:3]))
    except SOURCE_ERRORS as exc:
        if ASSOCIATION in eligible:
            social_coverage.record(conn, eligible[ASSOCIATION], social_coverage.failure(exc),
                                   'Stellenliste nicht vollständig geprüft', BOARD)
        state['issues'].append('Census')
    return finish()


def census_identity(board, url, checked):
    """A listed first-party detail must carry its own employer ID and deadline."""
    from .social_direct import facts
    try:
        if (board.listing != BOARD or board.employer != ASSOCIATION
                or not url.startswith(BOARD + 'hannover/') or url not in board.routes):
            return None
        doc = board.document(url)
        title = board.routes[url]
        if (doc.url != url or not re.search(r'\bsozial(?:arbeit|p[a\u00e4]dagog|paedagog)', title, re.I)
                or re.search(r'abgelaufen|nicht mehr verf\u00fcgbar|bereits besetzt', doc.source, re.I)):
            return None
        details, _ = facts(doc, Signal(ASSOCIATION, title, 'Hannover'))
        identifier = doc.jobs[0]['identifier']
        value = identifier['value']
        if (identifier['name'] == ASSOCIATION and type(value) in (int, str)
                and str(value).strip() and details[0] <= checked.date() < details[1]):
            return str(value), details[1].isoformat()
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def observe_census(conn, board, link):
    doc = board.document(link.url)
    title = link.label or doc.title.strip()
    if not title:
        return
    excluded = bool(re.search(r'\b(?:arbeitsrecht|personalsachbearbeitung|leitung personal)\b', title, re.I)
                    and title in doc.title and not re.search('sozial', title, re.I))
    checked = datetime.now(timezone.utc)
    identity = None if excluded else census_identity(board, link.url, checked)
    save_review(conn, 'Census', link.url, Signal(ASSOCIATION, title, 'Hannover'),
                checked.isoformat(), 'Personalwesen oder Arbeitsrecht' if excluded else
                'Portalhinweis: Rechtstr\u00e4ger, SOCIAL-Eignung oder Frist offen', excluded=excluded)
    if identity:
        from .social_direct import facts, attributes
        from .social_preview import save_census_fields
        details, _ = facts(doc, Signal(ASSOCIATION, title, 'Hannover'))
        fields = {k: ' / '.join(v) for k, v in attributes(doc).items()}
        fields.update(Veröffentlichung=details[0].isoformat(), Umfang=details[2]+' Wochenstunden',
                      Vertrag=details[3])
        with conn:
            save_census_fields(conn, link.url, checked.isoformat(), fields)
            conn.execute('''CREATE TABLE IF NOT EXISTS census_details (
                url TEXT PRIMARY KEY, listing TEXT, identifier TEXT, deadline TEXT, checked TEXT)''')
            conn.execute('INSERT OR REPLACE INTO census_details VALUES (?,?,?,?,?)',
                         (link.url, BOARD, *identity, checked.isoformat()))
