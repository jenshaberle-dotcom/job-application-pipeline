"""Corroborate a BA detail against a current direct employer listing, never an ATS guess."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from html import unescape
import re
from urllib.parse import unquote, urlsplit

from .social_portal import Document, Reader
from .social_transport import Blocked, endpoint


@dataclass(frozen=True)
class Evidence:
    url: str
    employer_id: str
    posted: date
    deadline: date
    hours: str
    contract: str
    checked: datetime
    attributes: dict | None = None


def words(text):
    return re.findall(r'\w+', text.casefold())


def single(value):
    if isinstance(value, list):
        if len(value) != 1:
            raise ValueError('ambiguous')
        return value[0]
    return value


def facts(doc, target):
    if doc.challenge or doc.canonicals != [doc.url] or len(doc.jobs) != 1:
        raise ValueError('not one canonical detail')
    job = doc.jobs[0]
    employer = job['hiringOrganization']['name']
    town = single(job['jobLocation'])['address']['addressLocality']
    if (job.get('url', doc.url) != doc.url or employer != target.employer or town != target.town
            or job['title'] != target.title or target.title not in doc.title):
        raise ValueError('identity conflict')
    text = ' '.join(unescape(re.sub('<[^>]*>', ' ', job['description'])).split())
    hours = single(re.findall(r'\b(\d{1,2}(?:\s*[-–]\s*\d{1,2})?) Wochenstunden\b', text, re.I))
    contract = single(re.findall(r'\b(unbefristet|befristet)\b', text.casefold()))
    limit = single(re.findall(r'Bewerbungsfrist(?: bis zum)?\s*:?\s*(\d{2}\.\d{2}\.\d{4})', text, re.I))
    deadline = datetime.strptime(limit, '%d.%m.%Y').date()
    if job.get('validThrough') and date.fromisoformat(job['validThrough']) != deadline:
        raise ValueError('deadline conflict')
    tokens = words(text)
    if len(tokens) < 100:
        raise ValueError('insufficient distinct detail')
    shingles = set(zip(tokens, tokens[1:], tokens[2:], tokens[3:]))
    return (date.fromisoformat(job['datePosted']), deadline, hours, contract,
            single(job['employmentType'])), shingles


def attributes(doc):
    """Only bounded phrases, never names, contact blocks or the full description."""
    text = ' '.join(unescape(re.sub('<[^>]*>', ' ', doc.jobs[0]['description'])).split())
    patterns = {
        'Vergütungshinweis': r'(?:auf dem Niveau des|in Anlehnung an|nach) TV[öo]D(?:-\w+)?',
        'Arbeitszeit': r'Arbeitszeit:?\s+(?:von )?\d{1,2}:\d\d (?:bis|-) \d{1,2}:\d\d Uhr',
        'Aufgabenhinweis': r'Ihre Aufgaben:?\s+(?:Telefonische und persönliche Beratung|Beratung und Begleitung|Gruppenarbeit)',
        'Qualifikationshinweis': r'(?:Sie besitzen Beratungskompetenz|abgeschlossenes Studium der Sozialen Arbeit|staatliche Anerkennung als Sozialarbeiterin?)',
    }
    result = {}
    for label, pattern in patterns.items():
        hits = {m[0] for m in re.finditer(pattern, text, re.I)
                if not re.search(r'\b(?:nicht|kein\w*|ohne)\b', text[max(0,m.start()-35):m.start()], re.I)}
        if hits:
            result[label] = sorted(hits)
    return result


def compare_attributes(sensor, detail):
    sources = [attributes(sensor), attributes(detail)]
    return {key: {name: row.get(key, []) for name, row in zip(('BA', 'Original'), sources)}
            for key in sorted(set(sources[0]) | set(sources[1]))}


def corroborate(signal, sensor, detail, checked):
    try:
        left, a = facts(sensor, signal)
        right, b = facts(detail, signal)
        identifier = detail.jobs[0]['identifier']
        value = identifier['value']
        if (type(value) not in (int, str) or not str(value).strip()
                or identifier['name'] != signal.employer
                or (signal.employer_ref and signal.employer_ref != str(value))
                or left != right or not left[0] <= checked.date() < left[1]
                or len(a & b) < max(60, .90 * len(a | b))):
            return None
        return Evidence(detail.url, str(value), *left[:4], checked, compare_attributes(sensor, detail))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def find_direct(portal, signal, ref, *, observed_only=False):
    """Portal must already have an independently approved direct employer binding."""
    if signal.employer != portal.employer or not re.fullmatch(r'[A-Za-z0-9_-]+', ref):
        raise Blocked('invalid route')
    sensor_url = 'https://www.arbeitsagentur.de/jobsuche/jobdetail/' + ref
    sensor_reader = Reader([sensor_url])
    try:
        final, body = sensor_reader.read(sensor_url)
    finally:
        if observed_only:
            portal.sensor_requests += sensor_reader.requests
    sensor = Document(final, body)
    if sensor.challenge:
        raise Blocked('sensor challenge')
    if observed_only:
        if final != sensor_url or len(sensor.jobs) != 1:
            return None, []
        job = sensor.jobs[0]
        marker = job.get('identifier')
        if (job.get('url') != sensor_url or not isinstance(marker, dict)
                or marker.get('value') != ref or marker.get('name') != signal.employer):
            return None, []
    terms = {w for w in words(signal.title) if len(w) >= 4}
    if len(terms) < 3:
        return None, []
    ranked = []
    for link in portal.discover():
        if endpoint(link.url).hostname != portal.host:
            continue
        score = len(terms.intersection(words(unquote(urlsplit(link.url).path) + ' ' + link.label)))
        ranked.append((score, link.url))
    ranked.sort(reverse=True)
    plausible = [u for score, u in ranked if score >= max(3, len(terms) * .6)]
    if len(plausible) != 1:
        return None, ranked[:5]
    if observed_only and plausible[0] not in portal.cache:
        return None, ranked[:5]
    doc = portal.document(plausible[0])
    return corroborate(signal, sensor, doc, datetime.now(timezone.utc)), ranked[:5]
