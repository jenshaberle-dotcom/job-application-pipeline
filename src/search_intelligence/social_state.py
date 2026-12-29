"""Reviewed state employer directory. SAP application links are evidence only."""
from datetime import date, datetime, timezone
from html import unescape
import re

from .social_portal import Document, Reader, Signal
from .social_preview import save_review
from .social_transport import Blocked

EMPLOYER = 'Medizinische Hochschule Hannover (MHH)'
HOME = 'https://www.mhh.de/'
CAREER = 'https://karriere.mhh.de/'
TENANT = 'https://mhh.jobs.hr.cloud.sap/'
LAND = 'https://karriere.niedersachsen.de/'
OFFICE = LAND + 'dienststellen/medizinische-hochschule-hannover-mhh.html'
DETAIL = re.compile(re.escape(LAND) + r'stellenausschreibungen/[a-z0-9-]+-([1-9][0-9]+)\.html')
ROLE = re.compile(r'\bsozial(?:arbeit|p[a\u00e4]dagog|paedagog)', re.I)


def fetch(reader, url):
    final, body = reader.read(url)
    doc = Document(final, body)
    if final != url or doc.challenge:
        raise Blocked('unexpected state route')
    return doc


def discover():
    reader = Reader([HOME, CAREER, OFFICE])
    if CAREER not in fetch(reader, HOME).links or TENANT+'search/' not in fetch(reader, CAREER).links:
        raise Blocked('employer delegation missing')
    office = fetch(reader, OFFICE)
    if office.canonicals != [OFFICE] or not any(u.startswith(HOME) for u in office.links):
        raise Blocked('office relationship missing')
    return [(url, title) for url, title in office.links.items()
            if DETAIL.fullmatch(url) and ROLE.search(title)][:5]


def verify(doc, title, today):
    match = DETAIL.fullmatch(doc.url)
    if (not match or doc.challenge or doc.canonicals != [doc.url] or len(doc.jobs) != 1
            or doc.title.strip() != title or not ROLE.search(title) or OFFICE not in doc.links):
        return None
    targets = [u for u, label in doc.links.items() if label.casefold() == 'jetzt bewerben']
    if len(targets) != 1 or not re.fullmatch(
            re.escape(TENANT) + r'talentcommunity/apply/[1-9]\d*/\?locale=de_DE', targets[0]):
        return None
    visible = re.sub(r'<(script|style|template|noscript)\b[^>]*>.*?</\1>', ' ', doc.source, flags=re.S | re.I)
    text = ' '.join(unescape(re.sub('<[^>]+>', ' ', visible)).split())
    try:
        job = doc.jobs[0]
        org = job['hiringOrganization']
        location, = job['jobLocation']
        address = location['address']
        posted, deadline = (date.fromisoformat(job[k]) for k in ('datePosted', 'validThrough'))
        dates = set(re.findall(r'Bewerbungsschluss:\s+([\d.]+)', text))
        if (job['title'] != title or job.get('url', doc.url) != doc.url or org['name'] != EMPLOYER
                or not org['sameAs'].startswith('www.mhh.de/') or not posted <= today < deadline
                or address['addressCountry'] != 'DE' or address['addressRegion'] != 'Hannover'
                or address['addressLocality'] not in ('Hannover', 'Niedersachsen')
                or not re.fullmatch(r'30\d{3}', address['postalCode'])
                or EMPLOYER+' '+address['postalCode']+' Hannover' not in text
                or re.findall(r'Stellennummer\s+(\d+)', text) != [match[1]]
                or deadline.strftime('%d.%m.%Y') not in dates
                or dates - {deadline.strftime('%d.%m.%Y'), deadline.strftime('%d.%m.%y')}
                or re.search(r'bereits besetzt|nicht mehr verf\u00fcgbar|frist abgelaufen', text, re.I)):
            return None
        return match[1], deadline.isoformat(), targets[0], posted.isoformat()
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def state_fields(doc, posted):
    visible = re.sub(r'<(script|style|template|noscript)\b[^>]*>.*?</\1>', ' ', doc.source, flags=re.S | re.I)
    text = ' '.join(unescape(re.sub('<[^>]+>', ' ', visible)).split())
    values = {'Veröffentlichung': posted}
    kind = doc.jobs[0].get('employmentType')
    if kind in ('FULL_TIME', 'PART_TIME'):
        values['Umfang'] = 'Vollzeit' if kind == 'FULL_TIME' else 'Teilzeit'
    patterns = {
        'Tarifhinweis': r'Vergütung bis zur Entgeltgruppe S\s?\d+ gemäß TV-SuE möglich',
        'Entgeltgruppe': r'Besoldungs-/Entgeltgruppe: S\s?\d+ TV-L S\b',
        'Aufgabenhinweis': r'Ihre Aufgaben Casemanagement\b',
        'Qualifikationshinweis': r'abgeschlossenes \(Fach-\)Hochschulstudium der Sozialen Arbeit',
        'Befristung': r'Befristung: \d\d\.\d\d\.\d{4}\b',
    }
    for label, pattern in patterns.items():
        hits = set(re.findall(pattern, text, re.I))
        if len(hits) == 1:
            values[label] = hits.pop()
    if 'Befristung' in values:
        values['Vertrag'] = 'befristet'
    return values


def scan(conn):
    links = discover()
    reader = Reader([url for url, _ in links])
    for url, title in links:
        doc = fetch(reader, url)
        checked = datetime.now(timezone.utc)
        evidence = verify(doc, title, checked.date())
        save_review(conn, 'Census', url, Signal(EMPLOYER, title, 'Hannover'), checked.isoformat(),
                    'Landesportal: Identit\u00e4t oder Frist offen')
        if evidence:
            from .social_preview import save_census_fields
            ref, deadline, target, posted = evidence
            with conn:
                save_census_fields(conn, url, checked.isoformat(), state_fields(doc, posted))
                conn.execute('''CREATE TABLE IF NOT EXISTS census_details (
                    url TEXT PRIMARY KEY, listing TEXT, identifier TEXT, deadline TEXT, checked TEXT)''')
                conn.execute('''CREATE TABLE IF NOT EXISTS state_routes (
                    url TEXT PRIMARY KEY, career TEXT, application TEXT, posted TEXT, checked TEXT)''')
                conn.execute('INSERT OR REPLACE INTO state_routes VALUES (?,?,?,?,?)',
                             (url, CAREER, target, posted, checked.isoformat()))
                conn.execute('INSERT OR REPLACE INTO census_details VALUES (?,?,?,?,?)',
                             (url, OFFICE, ref, deadline, checked.isoformat()))
    return len(links)


def reopen(conn, url):
    links = dict(discover())
    if url not in links:
        return None
    doc = fetch(Reader([url]), url)
    saved = conn.execute('''SELECT d.identifier,d.deadline,s.application,s.posted,r.title
        FROM census_details d JOIN state_routes s ON s.url=d.url AND s.checked=d.checked
        JOIN social_reviews r ON r.origin='Census' AND r.ref=d.url AND r.checked=d.checked
        WHERE d.url=? AND d.listing=?''', (url, OFFICE)).fetchone()
    current = verify(doc, links[url], datetime.now(timezone.utc).date())
    return doc.source if current and (*current, links[url]) == saved else None
