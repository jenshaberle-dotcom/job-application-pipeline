"""Independent active ATS observation. Corroboration does not imply BA identity."""
from datetime import date, datetime, timezone
from html import unescape
import re

from .social_portal import Document, Reader, tenant_detail
from .social_transport import Blocked

HOLDING = 'Akademie \u00dcberlingen Holding GmbH & Co. KG'
BRAND = 'Akademie \u00dcberlingen'
ENTITY = BRAND + ' N. Glasmeyer GmbH'
CAREER = 'https://akademie-ueberlingen.de/karriere/'
TENANT = 'https://akademie-ueberlingen.softgarden.io'
BOARD = TENANT + '/de/vacancies'


def read(reader, url):
    final, body = reader.read(url)
    doc = Document(final, body)
    if final != url or doc.challenge:
        raise Blocked('ATS route changed or blocked')
    return doc


def clean(text):
    return ' '.join(unescape(re.sub('<[^>]+>', ' ', text)).split()).casefold()


def select(board, signal):
    """Inspect all equal titles for competing local listings before opening one."""
    if board.url != BOARD or board.challenge:
        return None
    links = {url for url, title in board.links.items() if clean(title) == clean(signal.title)}
    if not links or not all(tenant_detail(BOARD, url) for url in links):
        return None
    matches = []
    cards = re.split(r'<div class="matchElement" id="job_id_(\d+)">', board.source)
    for url in links:
        job_id = url.split('/')[4]
        if cards[1::2].count(job_id) != 1:
            return None
        card = cards[cards.index(job_id)+1]
        if url not in Document(BOARD, card).links:
            return None
        cities = re.findall(r'<span class="location-view-item">([^<]+)</span>', card)
        dates = re.findall(r'<div class="matchValue date">([^<]+)</div>', card)
        if not cities or len(dates) != 1:
            return None
        if any(clean(signal.town) in clean(city) for city in cities):
            if len(cities) != 1 or clean(cities[0]) != clean(signal.town):
                return None
            matches.append((url, dates[0]))
    return matches[0] if len(matches) == 1 else None


def compare_text(left, right, town, postal):
    texts = [clean(t) for t in (left, right)]
    for text in texts:
        if (ENTITY.casefold() not in text or postal+' '+town.casefold() not in text
                or 'vertragstyp:' not in text or 'arbeitszeit:' not in text):
            return False
    addresses = [re.findall(r'(\w+(?:stra\u00dfe|weg|allee|platz)|\w+ (?:allee|stra\u00dfe|weg|platz)) \d+(?:-\d+)? '+postal, t) for t in texts]
    if not addresses[0] or addresses[0] != addresses[1]:
        return False
    for pattern in (r'berufsausbildung als .{1,90}?berufserfahrung',
                    r'vertragstyp: .{1,90}?arbeitsort: \w+', r'\b\d+\b'):
        a, b = (re.findall(pattern, t) for t in texts)
        if not a or a != b:
            return False
    def shingles(text):
        words = re.findall(r'\w+', text)
        return set(zip(words, words[1:], words[2:], words[3:]))
    x, y = map(shingles, texts)
    return len(x & y) >= max(120, .90 * len(x | y))


def inspect(signal, ref):
    if signal.employer != HOLDING or not re.fullmatch('[A-Za-z0-9_-]+', ref):
        return None
    sensor = 'https://www.arbeitsagentur.de/jobsuche/jobdetail/' + ref
    reader = Reader([CAREER, TENANT, BOARD, sensor])
    if TENANT not in read(reader, CAREER).links:
        return None
    final, body = reader.read(TENANT)
    if final != BOARD:
        return None
    candidate = select(Document(final, body), signal)
    if not candidate:
        return None
    url, listed = candidate
    ba = read(reader, sensor)
    ats = read(Reader([url]), url)
    if (ba.canonicals != [sensor] or ats.canonicals != [url.split('?')[0]]
            or len(ba.jobs) != 1 or len(ats.jobs) != 1):
        return None
    a, b = ba.jobs[0], ats.jobs[0]
    checked = datetime.now(timezone.utc)
    posted = datetime.fromisoformat(b['datePosted'])
    end = datetime.fromisoformat(b['validThrough'])
    if (not posted <= checked < end or posted.strftime('%d.%m.%y') != listed
            or a['url'] != sensor or a['identifier']['value'] != ref
            or date.fromisoformat(a['datePosted']) > checked.date()
            or a['hiringOrganization']['name'] != HOLDING
            or b['hiringOrganization']['sameAs'] != TENANT or b['hiringOrganization']['name'] != BRAND
            or b.get('url', url) not in (url, ats.canonicals[0])
            or any(clean(t) != clean(signal.title) for t in (ats.title, a['title'], b['title']))
            or any(clean(j['jobLocation']['address']['addressLocality']) != clean(signal.town) for j in (a,b))
            or re.search('nicht mehr verf.gbar|bereits besetzt|abgelaufen', clean(ats.source))):
        return None
    postal = a['jobLocation']['address']['postalCode']
    if not re.fullmatch('[0-9]{5}', postal):
        return None
    similar = compare_text(a['description'], b['description'], signal.town, postal)
    return (sensor, CAREER, BOARD, url, ats.canonicals[0], a['datePosted'], posted.isoformat(),
            end.isoformat(), checked.isoformat(), int(similar))


def review(conn, signal, ref):
    evidence = inspect(signal, ref)
    if not evidence:
        return 'ATS-Zuordnung offen'
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS ats_observations (
            ref TEXT PRIMARY KEY, sensor TEXT, career TEXT, board TEXT, detail TEXT, canonical TEXT,
            ba_posted TEXT, ats_posted TEXT, valid_until TEXT, checked TEXT, similar INTEGER)''')
        conn.execute('INSERT OR REPLACE INTO ats_observations VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                     (ref, *evidence))
    if evidence[-1]:
        return 'ATS-Anzeige bei Pr\u00fcfung aktiv, Text sehr \u00e4hnlich. Gemeinsame Stellenkennung fehlt.'
    return 'ATS-Anzeige gefunden. Abweichende oder fehlende Besch\u00e4ftigungsdetails.'
