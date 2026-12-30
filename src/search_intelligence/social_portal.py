"""Read-only search of a reviewed public employer listing, scoped to one lookup."""
from datetime import date, datetime, timezone
from html.parser import HTMLParser
import json
from threading import RLock
from weakref import finalize
import re
from dataclasses import replace
from urllib.parse import quote, urljoin, urlsplit

from .social_research import Link, Page, Signal, research
from .social_transport import BA, Blocked, Reader, endpoint


def ba_fields(row):
    modes = [name for suffix, name in (
        ('Vollzeit', 'Vollzeit'), ('TeilzeitVormittag', 'Teilzeit vormittags'),
        ('TeilzeitNachmittag', 'Teilzeit nachmittags'), ('TeilzeitAbend', 'Teilzeit abends'),
        ('TeilzeitFlexibel', 'Teilzeit flexibel'), ('SchichtNachtWochenende', 'Schicht/Nacht/Wochenende')
    ) if row.get('arbeitszeit' + suffix) is True]
    fields = {'Arbeitszeitmodelle': ', '.join(modes)} if modes else {}
    try:
        fields['Erstveröffentlichung'] = date.fromisoformat(row.get('datumErsteVeroeffentlichung')).isoformat()
    except (ValueError, TypeError):
        pass
    return tuple(fields.items())


def ba_signals(api_key, endpoint_url=BA):
    if not api_key:
        raise Blocked("missing BA access")
    payload = json.loads(Reader([endpoint_url]).read(endpoint_url, api_key=api_key)[1])
    for row in payload.get('ergebnisliste', payload.get('stellenangebote', [])):
        locations = row.get('stellenlokationen', [])
        if len(locations) != 1:
            continue
        town = locations[0].get('adresse', {}).get('ort')
        if town and row.get('firma') and row.get('stellenangebotsTitel'):
            # Sensor reference stays separate from the employer identifier.
            yield row.get('referenznummer'), Signal(row['firma'], row['stellenangebotsTitel'], town, sensor_fields=ba_fields(row))


class SourceBudget:
    """Shared across concurrent lookups. Never evict evidence mid-verification."""
    def __init__(self, limit=128_000_000):
        self.limit = limit
        self.used = 0
        self.lock = RLock()

    def reserve(self, owner, size):
        with self.lock:
            if size > self.limit - self.used:
                raise Blocked("source cache capacity")
            finalize(owner, self.release, size)
            self.used += size

    def release(self, size):
        with self.lock:
            self.used -= size


_SOURCE_BUDGET = SourceBudget()


class Document(HTMLParser):
    def __init__(self, url, body):
        super().__init__()
        self.url = url
        _SOURCE_BUDGET.reserve(self, len(body.encode("utf-8")))
        self.source = body  # transient only, never serialized to the Preview database
        self.links = {}
        self.frames = []
        self.jobs = []
        self.canonicals = []
        self.title = ''
        self.anchor = None
        self.heading = self.ld = self.skip = self.challenge = False
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'input' and a.get('type') == 'password':
            self.challenge = True
        if tag in ('script', 'style', 'template', 'noscript'):
            self.skip = True
            self.ld = tag == 'script' and a.get('type') == 'application/ld+json'
        if self.skip:
            return
        if tag == 'link' and a.get('rel') == 'canonical':
            self.canonicals.append(a.get('href'))
        if tag == 'iframe' and a.get('src') and 'srcdoc' not in a and 'hidden' not in a:
            self.frames.append(urljoin(self.url, a['src']))
        if tag == 'h1':
            self.heading = True
        if tag == 'a' and a.get('href') and 'hidden' not in a and a.get('aria-hidden') != 'true':
            self.anchor = urljoin(self.url, quote(a['href'], safe=':/?&=%*+@,;-_#'))
            self.label = ''

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'template', 'noscript'):
            self.ld = self.skip = False
        if tag == 'h1':
            self.heading = False
        if tag == 'a' and self.anchor:
            if self.label.strip():
                self.links.setdefault(self.anchor, ' '.join(self.label.split()))
            self.anchor = None

    def handle_data(self, data):
        if self.ld:
            try:
                obj = json.loads(data)
            except (ValueError, RecursionError):
                return
            if isinstance(obj, dict) and obj.get('@type') == 'JobPosting':
                self.jobs.append(obj)
        if self.skip:
            return
        if re.search(r'captcha|verify you are human|access denied|anmeldung erforderlich', data, re.I):
            self.challenge = True
        if self.heading:
            self.title += data
        if self.anchor:
            self.label += data


def tenant_detail(listing, url):
    """Only linked vacancy routes on the already reviewed tenant. Never apply URLs."""
    board, target = urlsplit(listing), urlsplit(url)
    return bool(re.fullmatch(r'[a-z0-9-]+\.softgarden\.io', board.netloc)
                and board.path == '/de/vacancies' and not board.query
                and target.scheme == board.scheme == 'https' and target.netloc == board.netloc
                and re.fullmatch(r'/job/[1-9]\d*/(?:[A-Za-z0-9_-]|%[89A-Fa-f][0-9A-Fa-f])+', target.path)
                and not target.fragment
                and re.fullmatch(r'jobDbPVId=[1-9]\d*&l=de', target.query))


class Portal:
    """Use only with an independently approved employer listing and explicit ATS routes."""
    def __init__(self, employer, listing, *, ats=()):
        self.employer = employer
        self.listing = listing
        self.host = endpoint(listing).hostname
        self.ats = frozenset(ats)  # exact delegated detail URLs, including tenant
        self.reader = Reader([listing])
        self.cache = {}
        self.routes = {}
        self.checked = {}
        self.target = None
        self.reasons = {}
        self.sensor_requests = 0

    def document(self, url):
        if self.reader.stopped:
            raise Blocked("challenge")
        if url not in self.cache:
            final, body = self.reader.read(url)
            if final != url:
                raise Blocked("changed identity")
            try:
                doc = Document(final, body)
            except (ValueError, AssertionError) as exc:
                raise Blocked("invalid document") from exc
            if doc.challenge:
                self.reader.stopped = True
                raise Blocked("challenge")
            self.cache[url] = doc
            self.checked[url] = datetime.now(timezone.utc).isoformat()
        return self.cache[url]

    def discover(self):
        listing = self.document(self.listing)
        for url, label in listing.links.items():
            try:
                u = endpoint(url)
            except Blocked:
                continue
            prefix = urlsplit(self.listing).path.rstrip('/') + '/'
            slug = u.path.removeprefix(prefix)
            # Some reviewed job indexes link to numeric siblings, not children.
            indexed = (u.hostname == self.host and not u.query and (
                (prefix == '/jobs/index.php/' and re.fullmatch(r'/jobs/[1-9][0-9]*/[a-z0-9-]+/?', u.path))
                or (prefix in ('/karriere/index.htm/', '/karriere/index.html/')
                    and re.fullmatch(r'/karriere/[1-9][0-9]*-[a-z0-9-]+[.]html?', u.path))))
            if (indexed or u.hostname == self.host and u.path.startswith(prefix) and not u.query
                    and re.fullmatch(r'(?:(?:[A-Za-z0-9_*-]|%[89a-fA-F][0-9a-fA-F])+/){0,1}(?:[A-Za-z0-9_*-]|%[89a-fA-F][0-9a-fA-F])+/?', slug)
                    or url in self.ats or tenant_detail(self.listing, url)):
                self.routes[url] = label
        self.reader.allowed = frozenset([self.listing, *self.routes])
        return tuple(Link(k, v) for k, v in self.routes.items())

    def search(self, query):
        words = set(re.findall(r'\w+', query.casefold()))
        links = self.discover()
        if self.target is not None:
            exact = [link for link in links if link.label.casefold() == self.target.title.casefold()]
            if exact:
                return exact[:5]
        return sorted(links, key=lambda link: -len(
            words.intersection(re.findall(r'\w+', link.label.casefold()))))[:5]

    def observe(self, url):
        if url == self.listing:
            links = self.discover()
            if self.target:
                exact = tuple(link for link in links if link.label.casefold() == self.target.title.casefold())
                links = exact or links
            return Page(url, links, True)
        if url not in self.routes:
            self.discover()
        if url not in self.routes:
            raise Blocked("no employer delegation")
        doc = self.document(url)
        if len(doc.jobs) != 1:
            self.reasons[url] = 'missing_or_ambiguous_jobposting'
            return Page(url)
        job = doc.jobs[0]
        try:
            title = job['title']
            company = job['hiringOrganization']['name']
            town = job['jobLocation']['address']['addressLocality']
            identifier = job.get('identifier', {})
            if not isinstance(identifier, dict):
                return Page(url)
            ref = identifier.get('value', '')
            if tenant_detail(self.listing, url):
                # Organization identifiers identify the tenant, not the vacancy.
                if ref == job['hiringOrganization'].get('@id') or doc.canonicals != [url.split('?')[0]]:
                    self.reasons[url] = 'tenant_only_or_canonical_conflict'
                    return Page(url)
            if not isinstance(ref, str):
                return Page(url)
            if (not all(isinstance(x, str) and x.strip() for x in (title, company, town))
                    or company != self.employer or job['url'] != url
                    or title != doc.title.strip() or title != self.routes[url]):
                return Page(url)
            today = datetime.now(timezone.utc).date()
            active = date.fromisoformat(job['datePosted']) <= today < date.fromisoformat(job['validThrough'])
        except (KeyError, TypeError, ValueError):
            return Page(url)
        return Page(url, employer_bound=True, detail=Signal(
            company, title, town, ref, original_url=url, posted=job['datePosted'],
            deadline=job['validThrough']), active=active)

    def lookup(self, signal, *, ba_ref=None):
        if signal.employer != self.employer:
            raise Blocked("wrong employer")
        if self.target is not None:
            raise Blocked("create a fresh portal for revalidation")
        self.target = signal
        result = research(signal, search=self.search, observe=self.observe)
        # Only this adapter can corroborate the alternative with observed listing
        # and detail evidence. A caller-supplied Page alone is insufficient.
        if (not signal.employer_ref and signal.original_url and signal.posted and signal.deadline
                and not self.reader.stopped
                and ('review_identity', signal.original_url) in result.trace
                and signal.original_url in self.routes and signal.original_url in self.cache):
            result = replace(result, status='exact_match', detail_url=signal.original_url,
                             trace=result.trace + (('verified_url_and_dates', signal.original_url),))
        if (ba_ref and result.status == 'review' and not self.reader.stopped and not self.ats
                and not any((signal.employer_ref, signal.original_url, signal.posted, signal.deadline))
                and any(url in self.cache for url in self.routes)):
            from .social_search import DIRECT
            from .social_direct import find_direct
            if DIRECT.get(signal.employer) == self.listing:
                try:
                    evidence, _ = find_direct(self, signal, ba_ref, observed_only=True)
                except (OSError, ValueError, TypeError, KeyError):
                    evidence = None
                if evidence:
                    result = replace(result, status='exact_match', detail_url=evidence.url,
                                     trace=result.trace + (('direct_corroborated', evidence.url),))
                else:
                    result = replace(result, trace=result.trace + (('direct_unresolved', self.listing),))
        self.cache.clear()
        return result
