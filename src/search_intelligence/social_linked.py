"""Bounded discovery from a public BA detail. Never navigate a supplied arbitrary origin."""
from datetime import datetime, timezone
import re
import json

from .social_routes import SENSOR, read, visible, phrases
from .social_transport import Blocked, endpoint

CAREER = re.compile(r'/(?:arbeiten/)?(?:jobs|karriere|stellenangebote)/?', re.I)
LEGAL = re.compile(r'/(?:service/|kontakt/)?impressum/?', re.I)
DETAIL = re.compile(r'/(?:arbeiten/)?(?:jobs|karriere|stellenangebote)/[a-z0-9*_-]{4,160}/?', re.I)


def host_stem(signal):
    name = signal.employer.casefold()
    town = signal.town.casefold()
    if town != 'hannover':
        return ''
    if name in ('landeshauptstadt '+town, 'stadt '+town, 'region '+town):
        return town
    stem = re.sub(r' (?:ggmbh|gmbh|e\. ?v\.)$', '', name)
    if stem.endswith(' '+town) and re.fullmatch('[a-z][a-z -]{5,70}', stem):
        return '-'.join(stem.split())
    return ''


def allowed(signal, url, kind):
    stem = host_stem(signal)
    if not stem or not isinstance(url, str):
        return False
    try:
        u = endpoint(url)
    except (Blocked, ValueError):
        return False
    if u.hostname not in (stem+'.de', 'www.'+stem+'.de', 'karriere.'+stem+'.de'):
        return False
    if url != 'https://'+u.hostname+u.path:
        return False
    if kind == 'entry':
        return bool(CAREER.fullmatch(u.path) or (u.path == '/' and u.hostname.startswith('karriere.')))
    if kind == 'legal':
        return bool(LEGAL.fullmatch(u.path))
    return bool(kind == 'detail' and DETAIL.fullmatch(u.path) and not re.search(r'login|bewerb|apply|konto|profil', u.path, re.I))


def deadline(text):
    dates = set(re.findall(r'(?:bewerbung bis zum|bewerbungsfrist|ausschreibungsschluss)\s*:?\s*(\d\d\.\d\d\.\d{4})', text))
    if len(dates) == 1:
        return datetime.strptime(dates.pop(), '%d.%m.%Y').date()


def discover(signal, ref, cache, *, read_page=None):
    read_page = read_page or read
    if not re.fullmatch('[A-Za-z0-9_-]{1,100}', ref):
        return None, 'Kein sicherer Einstieg aus Arbeitgeber und Ort'
    url = SENSOR + ref
    sensor = read_page(url)
    job, = sensor.jobs
    if (job['url'] != url or job['identifier']['value'] != ref
            or job['identifier']['name'] != signal.employer
            or job['hiringOrganization']['name'] != signal.employer or job['title'] != signal.title
            or job['jobLocation']['address']['addressLocality'] != signal.town):
        return None, 'BA-Angaben widersprüchlich'
    if not host_stem(signal):
        return None, 'BA-Detail geprüft · allgemeine Websuche noch nicht integriert'
    entries = [u for u in sensor.links if allowed(signal, u, 'entry')]
    if len(entries) != 1:
        return None, 'BA nennt keinen eindeutigen passenden Karriereeinstieg'
    entry, = entries
    host = endpoint(entry).hostname

    def fetch(link):
        if endpoint(link).hostname != host or host in cache:
            raise Blocked('route stopped')
        if link not in cache:
            try:
                cache[link] = read_page(link)
            except (OSError, ValueError):
                cache[host] = None
                raise
        return cache[link]

    board = fetch(entry)
    legal = [u for u in board.links if allowed(signal, u, 'legal') and endpoint(u).hostname == host]
    name = re.compile(r'(?<!\w)' + re.escape(signal.employer.casefold()) + r'(?!\w)')
    if (len(legal) != 1 or not name.search(visible(board.source))
            or not name.search(visible(fetch(legal[0]).source))):
        return None, 'Arbeitgeber im Impressum nicht eindeutig belegt'
    links = [u for u, label in board.links.items() if label.strip() == signal.title
             and allowed(signal, u, 'detail') and endpoint(u).hostname == host]
    evidence = dict(sensor=url, entry=entry, legal=legal[0])
    if len(links) != 1:
        return evidence, 'BA-Link und Impressum geprüft · kein eindeutiger Detailtreffer'
    doc = fetch(links[0])
    a, b = visible(job['description']), visible(doc.source)
    limit = deadline(a)
    now = datetime.now(timezone.utc).date()
    if (not limit or limit <= now or limit != deadline(b)
            or datetime.fromisoformat(job['datePosted']).date() > now
            or (job.get('validThrough') and datetime.fromisoformat(job['validThrough']).date() != limit)):
        return evidence, 'Termin fehlt, abgelaufen oder widersprüchlich'
    overlap = len(phrases(a) & phrases(b))
    if (doc.title.strip() != signal.title or not name.search(b) or signal.town.casefold() not in b
            or overlap < 60 or re.search('bereits besetzt|nicht mehr verfügbar|abgelaufen', b)):
        return evidence, 'Detailseite oder Aufgaben nicht eindeutig'
    evidence.update(detail=links[0], deadline=limit.isoformat(), overlap=overlap)
    return evidence, 'Arbeitgeberkandidat · Titel, Text und Frist stimmen überein. Stellenkennung offen.'


def profile_record(ref, checked, lineage):
    from hashlib import sha256
    return sha256(json.dumps(['profile-record-v1',ref,checked,lineage]).encode()).hexdigest()


def save(conn, ref, checked, evidence):
    if 'profile_lineage' in evidence:
        evidence = dict(evidence,profile_record=profile_record(ref,checked,evidence['profile_lineage']))
    with conn:
        conn.execute('CREATE TABLE IF NOT EXISTS linked_routes(ref TEXT PRIMARY KEY,checked TEXT,data TEXT)')
        conn.execute('INSERT OR REPLACE INTO linked_routes VALUES (?,?,?)',(ref,checked,json.dumps(evidence)))


def project(conn, reviews):
    from .social_portal import Signal
    for key, ref, checked, data in conn.execute("""SELECT r.id,r.ref,r.checked,l.data
            FROM social_reviews r JOIN linked_routes l ON r.ref=l.ref AND r.checked=l.checked
            WHERE r.origin='BA' AND r.status='review'"""):
        row = reviews[1-2*key]
        signal = Signal(row['company_name'], row['title'], row['city'])
        try:
            ev = json.loads(data)
            if 'disposition' in ev:
                from .social_discovery import project as project_discovery
                project_discovery(row, ref, checked, ev)
                continue
            now = datetime.now(timezone.utc)
            if (not 0 <= (now-datetime.fromisoformat(checked)).total_seconds() < 86400
                    or ev['sensor'] != SENSOR+ref or not allowed(signal, ev['entry'], 'entry')
                    or not allowed(signal, ev['legal'], 'legal')
                    or endpoint(ev['entry']).hostname != endpoint(ev['legal']).hostname):
                raise ValueError
            fields = {'BA':ev['sensor'], 'Portal':ev['entry'], 'Impressum':ev['legal']}
            if 'detail' in ev:
                link = ev['detail']
                if (not allowed(signal,link,'detail') or endpoint(link).hostname != endpoint(ev['entry']).hostname
                        or ev['overlap'] < 60 or now.date() >= datetime.fromisoformat(ev['deadline']).date()):
                    raise ValueError
                fields.update(Frist=ev['deadline'], Wortfolgen=ev['overlap'])
                row['linked_candidate'] = link
            row['source_details'] = {'Öffentlicher Arbeitgeberverweis':fields}
            row['source_warning'] = 'Zuordnung offen'
        except (KeyError, ValueError, TypeError, Blocked):
            row['review_reason'] = 'Arbeitgeberverweis erneut prüfen'


def reopen(conn, url):
    from .social_portal import Signal
    matches = [(Signal(employer,title,city),ref,ev)
               for employer,title,city,ref,data in conn.execute("""SELECT r.employer,r.title,r.city,r.ref,l.data
                   FROM social_reviews r JOIN linked_routes l ON r.ref=l.ref AND r.checked=l.checked
                   WHERE r.origin='BA' AND r.status='review'""")
               if (ev := json.loads(data)).get('detail') == url or ev.get('comparison',{}).get('detail') == url]
    if len(matches) != 1:
        return None
    signal, ref, saved = matches[0]
    if 'comparison' in saved:
        from .social_discovery import Session, discover as refresh
        session = Session()
        current, _ = refresh(signal,ref,session)
        return session.pages[url].source if current.get('comparison')==saved['comparison'] and url in session.pages else None
    cache = {}
    current, _ = discover(signal, ref, cache)
    return cache[url].source if current == saved else None


def reopen_original(conn, url):
    """Replay from the stored BA signal, never from the supplied URL."""
    from .social_discovery import Session, discover as refresh, ORIGINAL
    from .social_research import Signal
    matches = []
    for ref, employer, title, town, data in conn.execute("""
            SELECT r.ref,r.employer,r.title,r.city,l.data FROM social_reviews r
            JOIN linked_routes l ON l.ref=r.ref AND l.checked=r.checked
            WHERE r.origin='BA' AND r.status='review'"""):
        proof = json.loads(data).get('original')
        if proof and proof.get('detail')==url:
            matches.append((ref,Signal(employer,title,town),proof))
    if len(matches)!=1:
        return None
    ref, signal, saved = matches[0]
    session = Session()
    session.reopening = True
    fresh, _ = refresh(signal,ref,session)
    if fresh['disposition']==ORIGINAL and fresh.get('original')==saved and url in session.pages:
        return session.pages[url].source
    return None
