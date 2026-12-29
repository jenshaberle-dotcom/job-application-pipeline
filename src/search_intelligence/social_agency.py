"""Find current agency vacancies independently. Never promote BA identity on a repost."""
from datetime import datetime, timezone
from html import unescape
import json
import re
from urllib.parse import unquote, urljoin

from .social_portal import Document, Reader
from .social_transport import Blocked

COMPANY = 'PERSO PLANKONTOR GmbH'
BRANCH = COMPANY+' - NL Hannover'
ROOT = 'https://www.perso-plankontor.de'
SEARCH = ROOT+'/jobs/suche?search=Sozialp%C3%A4dagoge&industries=paedagogik'
DETAIL = ROOT+'/jobs/job/'
BROKER = 'https://www.europersonal.com/stelle/'
SENSOR = 'https://www.arbeitsagentur.de/jobsuche/jobdetail/'


def page(reader, url):
    final, body = reader.read(url)
    doc = Document(final, body)
    if final != url or doc.challenge:
        raise Blocked('unverified route')
    return doc


def norm(value):
    return ' '.join(value.casefold().split())


def number(job):
    # Read the employer's published job reference as text. Never invoke contact links.
    refs = set(re.findall(r'folgende Stelle:\s*([1-9][0-9]{2,9})\s', unquote(unescape(job['description']))))
    return refs.pop() if len(refs) == 1 else None


def agency_terms(job):
    text = norm(unescape(re.sub('<[^>]+>', ' ', unescape(job['description']))))
    if ('unbefristetes arbeitsverh\u00e4ltnis' not in text or 'gvp-tarifvertrag' not in text
            or re.search('direktvermittlung|personalvermittlung|direktanstellung|bereits besetzt', text)):
        raise ValueError('employment model unclear')
    words = re.findall(r'\w+', text)
    return set(zip(words, words[1:], words[2:], words[3:]))


def listing():
    result = {}
    url = SEARCH
    for _ in range(2):
        doc = page(Reader([url]), url)
        if ':href="`/jobs/job/${job.slug}`"' not in doc.source:
            raise ValueError('unknown job link template')
        _, data = doc.source.split('window.initialJobData = ')
        obj, _ = json.JSONDecoder().raw_decode(data)
        jobs = obj['jobs']
        for row in jobs.values() if isinstance(jobs, dict) else jobs:
            if row['city'] != 'Hannover':
                continue
            slug = row['slug']
            match = re.fullmatch(r'[a-z0-9-]+-([1-9][0-9]{2,9})', slug)
            if match:
                result.setdefault(match[1], []).append((url, DETAIL+slug, norm(row['title'])))
        next_url = obj.get('nextUrl')
        if next_url != '/jobs/suche?industries=paedagogik&search=Sozialp%C3%A4dagoge&page=2':
            break
        url = urljoin(url, next_url)
    return result


def check(signal, ref, index):
    if signal.employer != COMPANY or signal.town != 'Hannover' or not re.fullmatch('[A-Za-z0-9_-]+', ref):
        raise ValueError('outside approved agency')
    sensor = SENSOR+ref
    ba = page(Reader([sensor]), sensor)
    a, = ba.jobs
    external = a['url']
    if (ba.canonicals != [sensor] or a['identifier']['value'] != ref
            or a['hiringOrganization']['name'] != COMPANY
            or not re.fullmatch(re.escape(BROKER)+r'[a-z0-9-]+-[a-f0-9]{32}', external)
            or external not in ba.links):
        raise ValueError('no explicit external route')
    b, = page(Reader([external]), external).jobs
    key = number(b)
    (board, url, label), = index.get(key, [])
    if label != norm(signal.title):
        raise ValueError('listing conflict')
    direct = page(Reader([url]), url)
    c, = direct.jobs
    now = datetime.now(timezone.utc)
    today = now.date()
    posted = [datetime.fromisoformat(j['datePosted']).date() for j in (a,b,c)]
    expiry = datetime.fromisoformat(b['validThrough']).date()
    if (not key or number(c) != key or direct.canonicals != [DETAIL+key]
            or any(norm(t) != label for t in (a['title'], b['title'], c['title'], direct.title))
            or any(j['hiringOrganization']['name'] != BRANCH for j in (b,c))
            or b['hiringOrganization']['sameAs'] != 'www.perso-plankontor.de'
            or c['hiringOrganization']['sameAs'] != ROOT+'/'
            or any(j['employmentType'] != 'FULL_TIME' for j in (b,c))
            or 'FULL_TIME' not in a['employmentType']
            or not posted[0] <= posted[1] <= posted[2] <= today < expiry
            or (today-posted[2]).days > 30):
        raise ValueError('identity or date conflict')
    locations = a['jobLocation']
    if not isinstance(locations, list):
        locations = [locations]
    addresses = [j['jobLocation']['address'] for j in (b,c)]
    postal = addresses[0]['postalCode']
    if (not re.fullmatch('30[0-9]{3}', postal) or addresses[1]['postalCode'] != postal
            or any(x['addressLocality'] != signal.town for x in addresses)
            or not any(x['address']['addressLocality'] == signal.town
                       and x['address']['postalCode'] == postal for x in locations)):
        raise ValueError('postal conflict')
    x,y,z = map(agency_terms, (a,b,c))
    if len(x & y & z) < max(100, .75 * min(len(x), len(y), len(z))):
        raise ValueError('duties unclear')
    return (ref, sensor, external, board, url, key, *map(str, posted), str(expiry), now.isoformat()), direct.source


def save(conn, evidence):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS agency_evidence(
            ref TEXT PRIMARY KEY, sensor TEXT, external TEXT, board TEXT, url TEXT, number TEXT,
            ba_posted TEXT, external_posted TEXT, posted TEXT, expires TEXT, checked TEXT)''')
        conn.execute('INSERT OR REPLACE INTO agency_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?)', evidence)
