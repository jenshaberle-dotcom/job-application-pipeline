"""Discover public listings from reviewed employer roots. Comparison only."""
from datetime import date, datetime, timezone
from html import unescape
import re

from .social_portal import Document, Reader
from .social_transport import Blocked, endpoint

# Only employer origins are trusted. No job path, sensor URL or contact is a seed.
ROOTS = {'SeWo e.V. Selbsthilfe für Wohnungslose e Selbsthilfe für Wohnungslose e':
         'https://sewo-online.de/'}
SENSOR = 'https://www.arbeitsagentur.de/jobsuche/jobdetail/'


def local(root, url):
    return bool(root and isinstance(url, str) and url.startswith(root)
                and re.fullmatch(r'(?:[a-z0-9-]+/){1,6}', url[len(root):])
                and not re.search('bewerb|apply|login|kontakt|admin|account', url, re.I))


def read(url):
    final, body = Reader([url]).read(url)
    doc = Document(final, body)
    if final != url or doc.challenge or doc.canonicals != [url]:
        raise Blocked('unverified page')
    return doc


def visible(raw):
    raw = re.sub(r'<(script|style|template|noscript|nav|footer)\b[^>]*>.*?</\1>', ' ', raw, flags=re.I | re.S)
    return ' '.join(unescape(re.sub('<[^>]*>', ' ', raw)).casefold().split())


def terms(text):
    if re.search(r'abgelaufen|bereits besetzt|nicht mehr verfügbar|bewerbungsfrist', text):
        return None
    starts = set(re.findall(r'\bzum (\d\d\.\d\d\.\d{4})\b', text))
    hours = set(re.findall(r'\bmit (\d{1,2}(?:,\d)?) wochenstunden\b', text))
    if len(starts) == len(hours) == 1:
        start = datetime.strptime(starts.pop(), '%d.%m.%Y').date()
        if start > datetime.now(timezone.utc).date():
            return start.isoformat(), hours.pop()
    return None


def phrases(text):
    tokens = re.findall(r'\w+', text)
    return set(zip(*(tokens[i:] for i in range(6))))


def discover(signal, ref):
    root = ROOTS[signal.employer]
    if signal.town != 'Hannover' or not re.fullmatch('[A-Za-z0-9_-]+', ref):
        raise ValueError('scope')
    sensor = SENSOR + ref
    job, = read(sensor).jobs
    body = visible(job['description'])
    if (job['url'] != sensor or job['identifier']['value'] != ref
            or job['identifier']['name'] != signal.employer or job['title'] != signal.title
            or job['hiringOrganization']['name'] != signal.employer
            or job['jobLocation']['address']['addressLocality'] != signal.town
            or not re.search('@' + re.escape(endpoint(root).hostname) + r'(?![\w.-])', body)
            or date.fromisoformat(job['datePosted']) > datetime.now(timezone.utc).date()):
        raise ValueError('binding')
    if job.get('validThrough') and datetime.fromisoformat(job['validThrough']).date() <= datetime.now(timezone.utc).date():
        return None
    facts = terms(body)
    if not facts:
        return None
    listing, = [u for u, label in read(root).links.items() if local(root, u)
                and label.strip().casefold() in ('jobs','karriere','stellenangebote')]
    board = read(listing)
    links = [u for u, label in board.links.items() if local(root, u) and u != listing
             and label.strip().casefold() in ('zum stellenangebot','zur stelle','stellendetails')]
    if not 1 <= len(links) <= 5:
        return None
    matches = []
    for url in links:
        doc = read(url)
        text = visible(doc.source)
        overlap = phrases(text) & phrases(body)
        if (terms(text) == facts and len(overlap) >= 35
                and signal.town.casefold() in text and listing in doc.links
                and any(w in doc.title.casefold() for w in re.findall(r'\w{8,}', signal.title.casefold()))):
            matches.append(((ref, root, listing, url, *facts, len(overlap), datetime.now(timezone.utc).isoformat()),
                            doc.source))
    return matches[0] if len(matches) == 1 else None


def save(conn, evidence):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS comparison_routes(
            ref TEXT PRIMARY KEY, root TEXT, listing TEXT, url TEXT, start TEXT, hours TEXT,
            overlap INTEGER, checked TEXT)''')
        conn.execute('INSERT OR REPLACE INTO comparison_routes VALUES (?,?,?,?,?,?,?,?)', evidence)
