"""Bounded public discovery. Search results are hints, never an access grant."""
from datetime import datetime, timezone
import json
import re
import unicodedata
from http.client import HTTPException
from html.parser import HTMLParser
from time import monotonic
from hashlib import sha256
from urllib.parse import quote_plus, unquote
from urllib.robotparser import RobotFileParser

from . import social_research
from .social_transport import Reader, Blocked, PermanentRedirect, endpoint
from .social_portal import Document
from .social_routes import SENSOR, visible
from .social_research import Link, Page, research

CAREER = re.compile(r'/(?:[^/]+/)*(?:jobs|jobs-karriere|karriere|stellenangebote|stellenmarkt|arbeiten-bei-uns)/?$',re.I)
LEGAL = re.compile(r'/(?:[^/]+/)*(?:impressum|imprint)/?$',re.I)
# These sections require a fresh member anchor AND a counted board. Keep
# them out of CAREER, which also controls generic discovery and redirects.
MEMBER_SECTION = re.compile(r'/(?:mitarbeit|fachkraefte)/?')
PORTAL = 'EMPLOYER_PORTAL_VERIFIED'
SITE = 'EMPLOYER_WEBSITE_VERIFIED'
REVIEW = 'MANUAL_REVIEW_REQUIRED'
RESTRICTED = 'ACCESS_RESTRICTED'
ORIGINAL = 'ORIGINAL_VERIFIED'
EXPIRED = 'VACANCY_EXPIRED'
NOT_FOUND = 'SOURCE_NOT_FOUND'  # Reserved for an independently exhaustive search.


def member_listing_hint(path,label):
    '''Passive classification only. A URL alone cannot qualify a section.'''
    if not MEMBER_SECTION.fullmatch(path):
        return False
    if path.rstrip('/')=='/mitarbeit' and label.casefold() in ('karriere','mitarbeit'):
        return True
    return bool(re.fullmatch(r'(?:alle |aktuelle )?(?:jobs|stellenangebote|stellenausschreibungen|offene stellen)'
                             r'(?: für fachkräfte)?',label,re.I))


def outcome(*, original=False, expired=False, exhaustive_miss=False):
    if sum((original, expired, exhaustive_miss)) != 1:
        return REVIEW
    return ORIGINAL if original else EXPIRED if expired else NOT_FOUND


def public(url):
    u = endpoint(url)
    if (len(url)>400 or '..' in u.hostname or '//' in u.path or u.query or not re.fullmatch(r'/[a-zA-Z0-9_/-]*',u.path)
            or re.search('bewerb|apply|login|admin|account|logout|register|delete',u.path,re.I)
            or not u.hostname.endswith('.de') or u.hostname.endswith('.arbeitsagentur.de')):
        raise Blocked('outside public navigation')
    return u.hostname


def candidate(url):
    try:
        return public(url)
    except (Blocked, ValueError, TypeError):
        return None


def _member_vetoes(raw):
    """Only add stops. A first-match allowance must not hide a later veto.

    Member navigation has simple ASCII paths. Retain the live pattern stop
    and withhold ambiguous rules until a separate reader review.
    """
    paths = set()
    agents = set()
    seen_rule = False
    for raw_line in raw.splitlines():
        line = raw_line.partition('#')[0].strip(' \t')
        if not line:
            continue
        name,sep,value = line.partition(':')
        name,value = name.strip(' \t').lower(),value.strip(' \t')
        if not sep:
            raise ValueError
        if name=='user-agent':
            if seen_rule:
                agents.clear()
                seen_rule = False
            if not re.fullmatch(r'\*|[a-zA-Z_-]+',value):
                raise ValueError
            agents.add(value.lower())
        elif name in ('allow','disallow'):
            if not agents:
                raise ValueError
            seen_rule = True
            if not value:
                continue
            if (not value.startswith('/') or re.search(r'[\x00-\x20\x7f\\]|%(?![a-fA-F0-9]{2})',value)):
                raise ValueError
            if name=='disallow' and any(a=='*' or a in 'jap-classic' for a in agents):
                if '*' in value or '$' in value:
                    raise ValueError
                path = unquote(value,errors='strict')
                if re.search(r'[\x00-\x20\x7f\\%]',path):
                    raise ValueError
                paths.add(path)
        elif name=='sitemap' and re.fullmatch(r'https?://[^\s\x00-\x1f\x7f]+',value):
            continue
        elif name=='crawl-delay' and value in ('0','1') and agents:
            continue
        else:
            raise ValueError
    if not agents:
        raise ValueError
    return tuple(sorted(paths))


class Session:
    def __init__(self, *, parent_only=False, advisor=True, public_boards=None, extract_pdf=None, member_guard=False):
        self.public_boards = dict(public_boards or {})
        self.observation_only = False
        self.extract_pdf = extract_pdf
        self.advisor = advisor
        self.advisor_failure = None
        self.model_attempts = 0
        self.queries = set()
        self.parent_only = parent_only
        self.reopening = False
        self.member_vetoes = {} if member_guard else None
        self.reader = Reader([],report_redirects=True,member_guard=member_guard)
        self.reader.byte_limit = 4000000
        self.rules = {}
        self.pages = {}
        self.profiles = {}
        self.slashes = {}
        self.failed = False
        self.stopped = set()
        self.denied = set()
        self.attempts = []
        self.blocked = False

    def request(self, url, kind=None):
        host = endpoint(url).hostname
        if self.reader.stopped or host in self.stopped or self.reader.bytes_read >= self.reader.byte_limit:
            self.failed = True
            raise Blocked('route unavailable')
        # Singleton scope rejects even same-host redirects before the next GET.
        self.reader.allowed = frozenset([url])
        self.attempts.append((host,kind or 'page'))
        try:
            final, body = self.reader.read(url,asset=kind)
            if final != url:
                raise Blocked('redirect')
            return body
        except PermanentRedirect:
            # Never give Reader more than one URL. Only navigation() can
            # authorize a fresh request for a reported Location.
            raise
        except OSError:
            self.failed = True
            if self.reader.stopped:
                self.blocked = True
                self.denied.add(host)
            self.stopped.add(host)
            raise

    def permit(self, url):
        host = endpoint(url).hostname
        if host in self.stopped:
            self.blocked |= host in self.denied
            raise Blocked('route stopped')
        if host not in self.rules:
            raw = self.request('https://'+host+'/robots.txt','robots')
            rules = RobotFileParser()
            rules.parse(raw.splitlines())
            fact = None
            if not re.search(r'(?im)^\s*user-agent\s*:',raw):
                fact = 'POLICY_NO_AGENT'
            elif re.search(r'(?im)^\s*disallow\s*:[^#\n]*[*$]',raw):
                fact = 'POLICY_PATTERN'
            elif (rules.crawl_delay('JAP-Classic') or 0)>1:
                fact = 'POLICY_DELAY'
            elif rules.request_rate('JAP-Classic'):
                fact = 'POLICY_RATE'
            if not fact and self.member_vetoes is not None:
                try:
                    self.member_vetoes[host] = _member_vetoes(raw)
                except ValueError:
                    fact = 'POLICY_UNCERTAIN'
            if fact:
                self.stopped.add(host)
                raise Blocked('policy unclear',fact=fact)
            self.rules[host] = rules
        if (not self.rules[host].can_fetch('JAP-Classic',url)
                or self.member_vetoes is not None and
                endpoint(url).path.startswith(self.member_vetoes[host])):
            self.blocked = True
            self.denied.add(host)
            self.stopped.add(host)
            raise Blocked('robots disallow')

    def page(self, url):
        if url not in self.pages:
            self.permit(url)
            doc = Document(url,self.request(url))
            if doc.challenge:
                self.blocked = True
                self.denied.add(endpoint(url).hostname)
                self.stopped.add(endpoint(url).hostname)
                raise Blocked('challenge')
            if doc.canonicals != [url]:
                fact = ('CANONICAL_MISSING' if not doc.canonicals else
                        'CANONICAL_MULTIPLE' if len(doc.canonicals)>1 else 'CANONICAL_CONFLICT')
                raise Blocked('canonical mismatch',fact=fact)
            self.pages[url] = doc
        return self.pages[url]

    def navigation(self, url):
        """Only an observed imprint or career link may gain a trailing slash."""
        host = public(url)
        path = endpoint(url).path
        if not (LEGAL.fullmatch(path) or CAREER.fullmatch(path)):
            raise Blocked('not a navigation link')
        if url in self.slashes:
            return self.pages[self.slashes[url]]
        try:
            return self.page(url)
        except PermanentRedirect as redirect:
            if (url != 'https://'+host+path or path.count('/') != 1
                    or redirect.location not in (path+'/',url+'/')):
                self.failed = True
                self.stopped.add(host)
                raise
        target = url+'/'
        if public(target) != host:
            raise Blocked('redirect outside scope')
        # page rechecks the policy for the new path and requires its own
        # canonical. No recursion, second redirect or alias in the page cache.
        try:
            doc = self.page(target)
        except OSError:
            self.failed = True
            self.stopped.add(host)
            raise
        self.slashes[url] = target
        return doc

    # No approved search provider. No setting or request field enables one.
    search = None

    def parse_results(self, results):
        self.raw_page = dict(hits=[])
        if not isinstance(results,list):
            raise ValueError
        # Retain only digests for independent scoring. Never admit a sixth
        # result to navigation. Report truncation instead of a false miss.
        hits = []
        for position,row in enumerate(results[:50],1):
            url = row.get('URL') if isinstance(row,dict) else None
            if not isinstance(url,str):
                continue
            fact = dict(position=position,route=sha256(url.encode()).hexdigest(),
                        gate='outside_window' if position>5 else 'invalid_label')
            self.raw_page['hits'].append(fact)
            if position<=5 and isinstance(row.get('Title'),str):
                fact['gate'] = 'pending'
                hits.append(Link(url,row['Title'][:160]))
        self.raw_page.update(returned=len(results),truncated=len(results)>50)
        return hits


PROFILE = 'https://web.arbeitsagentur.de/vermittlung/ag-darstellung-ui/anzeigen/'
LOGO = 'https://rest.arbeitsagentur.de:443/vermittlung/ag-darstellung-service/ct/v1/arbeitgeberlogo/sharing/'
BACK = 'https://www.arbeitsagentur.de/jobsuche/suche?suchbereich=jobs&kundennummer='
PROFILE_STATUS = {
    'unbound': 'Profil nicht eindeutig zugeordnet',
    'missing': 'Kein Homepage-Verweis im Profil',
    'unsafe': 'Homepage nicht als sicheres HTTPS-Ziel belegt',
    'conflict': 'Widersprüchliche Profilverweise',
    'candidate': 'HTTPS-Verweis aus dem Profil · Arbeitgeberprüfung separat',
    'unavailable': 'Profil nicht abrufbar',
}


class OrganizationProfile(Document):
    """Extract only the BA employer heading and the designated homepage field."""
    def __init__(self, url, body):
        self.headings = []
        self.homepages = []
        self.website = None
        self.canonical_refs = []
        super().__init__(url, body)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.skip:
            return
        a = dict(attrs)
        if tag == 'link' and 'canonical' in (a.get('rel') or '').lower().split():
            self.canonical_refs.append(a.get('href'))
        if tag == 'h1':
            self.headings.append(a.get('id'))
        if tag == 'a':
            self.website = None
            if re.fullmatch('agdarstellung-websitelink-[0-9]+',a.get('id') or ''):
                if self.anchor and self.anchor == a.get('href') and len(a) == len(attrs):
                    self.website = self.anchor

    def handle_endtag(self, tag):
        if tag == 'a' and self.website:
            self.homepages.append((self.website,self.label.strip()))
            self.website = None
        super().handle_endtag(tag)


def profile_entry(session, org, ev):
    """A sameAs record is a directory hint, never a canonical employer page."""
    url = org.get('sameAs')
    if not url or org.get('@type')!='Organization':
        return []
    ev['profile_status'] = 'unbound'
    if not isinstance(url,str) or not url.startswith(PROFILE):
        return []
    key = url[len(PROFILE):]
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}=',key) or org.get('logo') != LOGO+key:
        return []
    # These server-rendered BA records omit rel=canonical. Do not put them
    # into the canonical page cache. Keep every transport and policy gate.
    ev['profile_status'] = 'unavailable'
    session.permit(url)
    if url not in session.profiles:
        session.profiles[url] = OrganizationProfile(url,session.request(url))
    doc = session.profiles[url]
    if doc.challenge:
        session.blocked = True
        session.denied.add(endpoint(url).hostname)
        session.stopped.add(endpoint(url).hostname)
        raise Blocked('profile challenge')
    ev['profile_status'] = 'unbound'
    name = org['name']
    backs = [u for u in doc.links if u.startswith(BACK)]
    if (doc.canonical_refs not in ([],[url]) or doc.headings!=['agdarstellung-heading']
            or doc.title.strip() != 'Unternehmensdarstellung: '+name
            or len(backs)!=1 or unquote(backs[0])!=BACK+key+'__del__'+name):
        raise ValueError('profile mismatch')
    homes = [u for u,label in doc.homepages if label=='Homepage']
    if not homes:
        ev['profile_status'] = 'missing'
        return []
    if len(homes)!=1:
        ev['profile_status'] = 'conflict'
        raise ValueError('competing homepages')
    home, = homes
    if re.fullmatch(r'https://[a-z0-9.-]+',home):
        home += '/'
    host = candidate(home)
    if not host or host=='arbeitsagentur.de' or endpoint(home).path!='/':
        ev['profile_status'] = 'unsafe'
        return []
    if any(candidate(u) not in (None,host) for u,_ in doc.homepages):
        ev['profile_status'] = 'conflict'
        raise ValueError('competing organizations')
    ev['profile_status'] = 'candidate'
    ev['profile_proof'] = dict(home=home, binding=sha256(url.encode()).hexdigest())
    return [Link(home,'Homepage')]


def detail_path(board, url):
    """Only an observed child slug. Preserve the exact URL, even for a star."""
    try:
        public(board)
        endpoint(url)
        prefix = board.rstrip('/') + '/'
        if not url.startswith(prefix) or len(url) > 400:
            return False
        slug = url[len(prefix):]
        if not re.fullmatch(r'[A-Za-z0-9_-]+(?:(?:\*|%2[Aa])[A-Za-z0-9_-]+)*/?', slug):
            return False
        # Run the existing deny list on a collapsed spelling too. Never fetch it.
        public(prefix + re.sub(r'\*|%2[Aa]', '', slug))
        return True
    except (Blocked, TypeError, ValueError, AttributeError):
        return False


def html_facts(signal, job, detail, today):
    """Corroborate a non-ATS listing without relying on snippets or a model."""
    from .social_linked import deadline
    from .social_routes import phrases
    from datetime import date
    a, b = visible(job['description']), visible(detail.source)
    if (re.search(r'JobPosting',detail.source,re.I)
            or re.search(r'\b(?:stelle (?:ist )?besetzt|bewerbung nicht mehr möglich|'
                         r'bewerbungsfrist (?:ist )?(?:vorbei|abgelaufen)|zurückgezogen)\b',a+' '+b)
            or len(re.findall(r'<h1\b',detail.source,re.I))!=1
            or not re.search(r'(?<!\w)'+re.escape(signal.employer.casefold())+r'(?!\w)',b)
            or re.search(r'bereits besetzt|nicht mehr (?:verfügbar|aktuell)|abgelaufen|'
                         r'bewerbungsfrist beendet|kennziffer|stellen[- ]?(?:nummer|nr|id)|'
                         r'ausschreibungsnummer|referenznummer|aktenzeichen',a+' '+b)):
        return None
    limit = deadline(a)
    if (not limit or limit != deadline(b) or not date.fromisoformat(job['datePosted']) <= today < limit
            or (job.get('validThrough') and date.fromisoformat(job['validThrough']) != limit)):
        return None
    zip_code = job['jobLocation']['address'].get('postalCode','')
    locations = re.findall(r'\b(?:standort|dienstort|arbeitsort)\s*:?\s*(\d{5})\s+',b)
    if (locations != [zip_code] or not re.search(r'\b(?:standort|dienstort|arbeitsort)\s*:?\s*'
            +re.escape(zip_code+' '+signal.town.casefold())+r'\b',b)):
        return None
    modes = job.get('employmentType')
    if not isinstance(modes,list) or set(modes) != {'FULL_TIME','TEMPORARY'}:
        return None
    if not all(re.search(r'\bvollzeit', text) for text in (a,b)):
        return None
    facts = {}
    for key, pattern in (
        ('contract_end', r'\bbefristet bis (?:zum )?(\d\d\.\d\d\.\d{4})'),
        ('weekly', r'\bwöchentlich (\d{1,2}(?:[,.]\d+)?(?: bzw\. \d{1,2})?) stunden\b'),
        ('grade', r'\bentgeltgruppe ([a-z] ?\d{1,2}[a-z]?)\b'),
        ('unit', r'\b(?:sachgebiet|abteilung|referat) (\d+(?:\.\d+)+)\b'),
    ):
        left, right = (set(re.findall(pattern,text)) for text in (a,b))
        if left != right or len(left)>1 or (not left and key!='unit'):
            return None
        if left:
            facts[key] = next(iter(left))
    if datetime.strptime(facts['contract_end'],'%d.%m.%Y').date() <= limit:
        return None
    tasks = []
    for text in (a,b):
        _, marker, duties = text.partition('ihre aufgaben')
        if not marker or 'ihre aufgaben' in duties:
            return None
        tasks.append(phrases(' '.join(duties.split()[:100])))
    common = len(tasks[0] & tasks[1])
    if common < 60 or common < .85 * max(map(len,tasks)):
        return None
    return dict(mode='html',deadline=limit.isoformat(),posted=job['datePosted'],
                postal=zip_code,shared_tasks=common,**facts)


def prove_detail(signal, sensor, detail, board, legal):
    from .social_direct import corroborate
    now = datetime.now(timezone.utc)
    job, = sensor.jobs
    if detail.frames or detail.title.strip()!=signal.title:
        return None
    if detail.jobs:
        proof = corroborate(signal,sensor,detail,now)
        if not proof or proof.employer_id==job['identifier']['value']:
            return None
        facts = dict(mode='structured',identifier=proof.employer_id,deadline=proof.deadline.isoformat(),
                     posted=proof.posted.isoformat(),weekly=proof.hours,contract=proof.contract)
    else:
        facts = html_facts(signal,job,detail,now.date())
        if not facts:
            return None
    return dict(sensor=sensor.url,entry=board,legal=legal,detail=detail.url,
                identity=[signal.employer,signal.title,signal.town],**facts)


BA_CHECKS = {
    'exact':'BA-Referenz und Stellenangaben stimmen überein',
    'format':'Nur Schreibformat abweichend · Original offen',
    'alias':'Ortszusatz über PLZ zugeordnet · Original offen',
    'count':'Keine eindeutige strukturierte BA-Anzeige',
    'url':'BA-Detailadresse weicht ab',
    'reference':'BA-Kennung fehlt oder weicht ab',
    'employer':'Arbeitgeberangaben fehlen oder widersprechen sich',
    'title':'Stellentitel fehlt oder weicht ab',
    'short':'Gekürzter Titel · Stellenidentität offen',
    'location':'Arbeitsort fehlt oder weicht ab',
    'postal':'PLZ oder Land nicht eindeutig',
    'multiple':'Keine eindeutige Zuordnung in der Ortsliste',
    'date':'Datumsangaben unklar oder widersprüchlich',
    'expired':'BA-Frist erreicht · Anzeige nicht freigegeben',
}
BA_OK = ('exact','format','alias')


def presentation(text):
    """Preserve words, case, legal form, numbers, punctuation and boundaries."""
    if (not isinstance(text,str) or not text.strip() or len(text)>512
            or any(c!='\t' and unicodedata.category(c) in ('Cc','Cf') for c in text)):
        return None
    return re.sub(r'[ \t\u00a0\u202f]+',' ',unicodedata.normalize('NFC',text)).strip(' ')


class PartnerNotice(HTMLParser):
    """Inspect BA controls only. Preserve duplicate controls instead of deduplicating links."""
    ids = ('detail-beschreibung-externe-url-btn', 'externe-url-quelle')
    void = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self, source):
        super().__init__()
        self.stack = []
        self.targets = {}
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        hidden = (tag in ('template', 'noscript', 'script', 'style') or 'hidden' in a or 'inert' in a
                  or (a.get('aria-hidden') or '').lower() == 'true'
                  or re.search(r'display:none|visibility:hidden', re.sub(r'\s+', '', a.get('style') or '').lower()))
        if len(self.stack) >= 128:
            raise ValueError('BA markup too deep')
        if tag not in self.void:
            self.stack.append((tag, hidden))
        for key, value in attrs:
            if key == 'id' and value in self.ids:
                if (tag != 'a' or value in self.targets or len(a) != len(attrs) or any(x[1] for x in self.stack)
                        or 'download' in a or any(k.startswith('on') for k in a)):
                    raise ValueError('ambiguous BA control')
                self.targets[value] = a['href']

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def partner_notice(signal, sensor, ref):
    """Evidence for the BA page only. Never request, persist or hand off the partner URL."""
    from .social_regional import postal_codes
    job, = sensor.jobs
    if (sensor.url != SENSOR+ref or sensor.canonicals != [sensor.url] or sensor.challenge
            or job.get('directApply') is not False or not job.get('datePosted')
            or job["title"] != signal.title or sensor.title.strip() != f"Stellenangebot: {signal.title} bei {signal.employer}"
            or job['identifier']['name'] != signal.employer or job['hiringOrganization']['name'] != signal.employer
            or job['identifier']['value'] != ref or not re.fullmatch(r'[0-9]{4,6}-[a-zA-Z0-9_-]+-S',ref)):
        return None
    text = visible(sensor.source)
    if (re.findall(r'\breferenz-nr\.:\s*([\w-]+)', text) != [ref.casefold()]
            or text.count('stellenbeschreibung bei unserem kooperationspartner einsehen: externe seite öffnen quelle:') != 1
            or re.search(r'abgelaufen|nicht mehr verfügbar|bereits besetzt', text)):
        return None
    ctl = PartnerNotice(sensor.source).targets
    target, source = (ctl[k] for k in PartnerNotice.ids)
    if (not target or not source or target != job['url'] or sensor.links.get(target) != 'Externe Seite öffnen'
            or not sensor.links.get(source) or len(target)>400):
        return None
    u, base = endpoint(target), endpoint(source)
    domain = base.hostname.removeprefix('www.')
    if (not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*\.de',domain) or domain=='arbeitsagentur.de'
            or source not in ('https://'+base.hostname,'https://'+base.hostname+'/')
            or u.hostname not in (base.hostname,domain,'www.'+domain,'jobboard.'+domain,'jobs.'+domain)
            or not re.fullmatch(r'/(?:listing|jobs?|stellenangebot)/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)?/?',u.path)
            or not re.search(r'\d',u.path) or re.search('redirect|login|bewerb|apply|anmeld',u.path,re.I)
            or u.query not in ('source=arbeitsagentur','utm_source=arbeitsagentur')
            or target != 'https://'+u.hostname+u.path+'?'+u.query):
        return None
    places = job['jobLocation']
    places = places if isinstance(places,list) else [places]
    address, = [p['address'] for p in places if p['address']['addressLocality']==signal.town]
    postal = address.get('postalCode')
    if address.get('addressCountry') != 'DE' or postal not in postal_codes(signal.town).split():
        return None
    return dict(identity=[ref,signal.employer,signal.title,signal.town],postal=postal,
                locations=len(places),posted=job['datePosted'],until=job.get('validThrough'),
                binding=sha256(target.encode()).hexdigest())


def project_partner(row, ref, ev):
    from .social_regional import postal_codes
    proof = ev['partner']
    today = datetime.now(timezone.utc).date()
    if (not isinstance(proof,dict) or set(proof)!={'identity','postal','locations','posted','until','binding'}
            or ev.get('ba_check')!='partner' or ev['kind']!='BA' or ev['verification'] is not None
            or ev['obstacle']!='UNCONFIRMED' or ev['disposition']!=REVIEW
            or set(ev) != {'sensor','kind','verification','obstacle','disposition','provider','results',
                           'ranked','ba_check','partner'}
            or proof['identity'] != [ref,row['company_name'],row['title'],row['city']]
            or proof['postal'] not in postal_codes(row['city']).split()
            or type(proof['locations']) is not int or not 1<=proof['locations']<=50
            or not re.fullmatch('[0-9a-f]{64}',proof['binding'])
            or datetime.fromisoformat(proof['posted']).date()>today
            or (proof['until'] is not None and datetime.fromisoformat(proof['until']).date()<=today)):
        raise ValueError('invalid BA partner evidence')
    multiple = proof['locations']>1
    reason = 'BA-Kooperationsangebot · Partnerziel und Arbeitgeberoriginal nicht bestätigt'
    if multiple:
        reason += ' · mehrere Arbeitsorte'
    row.update(ba_eligible=True, ba_partner=True, review_reason=reason, source_warning=reason,
               research_state={k:ev[k] for k in ('kind','verification','obstacle','disposition')},
               source_details={'BA-Kooperationsangebot':{'Referenz':ref,'PLZ':proof['postal'],
                   'Arbeitsorte':str(proof['locations']),'Veröffentlicht':proof['posted'],
                   'Frist':proof['until'] or 'offen','Partnerziel':'nicht abgerufen · keine Arbeitgeberfreigabe'}})


def ba_check(signal, sensor, url, ref, today):
    if len(sensor.jobs)!=1 or not isinstance(sensor.jobs[0],dict):
        return 'count'
    job, = sensor.jobs
    if job.get('url')!=url or sensor.url!=url:
        return 'url'
    return ba_fields_check(signal, job, ref, today)


def ba_fields_check(signal, job, ref, today):
    from .social_regional import ALIASES, postal_codes
    marker = job.get('identifier')
    if not isinstance(marker,dict) or marker.get('value')!=ref:
        return 'reference'
    org = job.get('hiringOrganization')
    names = (marker.get('name'),org.get('name') if isinstance(org,dict) else None)
    expected = presentation(signal.employer)
    if not expected or any(presentation(n)!=expected for n in names):
        return 'employer'
    title = presentation(job.get('title'))
    hint = presentation(signal.title)
    if not title or not hint:
        return 'title'
    if title!=hint:
        for short,long in ((title,hint),(hint,title)):
            prefix = short.rstrip('.…').rstrip()
            if prefix and short.endswith(('…','...')) and long.startswith(prefix):
                return 'short'
        return 'title'
    result = 'exact' if job['title']==signal.title and names==(signal.employer,)*2 else 'format'
    locations = job.get('jobLocation')
    multi = isinstance(locations,list)
    locations = locations if multi else [locations]
    if not 1<=len(locations)<=50:
        return 'multiple'
    matches = 0
    codes = postal_codes(signal.town).split()
    for location in locations:
        addr = location.get('address') if isinstance(location,dict) else None
        town = presentation(addr.get('addressLocality')) if isinstance(addr,dict) else None
        if not town:
            return 'location'
        if ALIASES.get(town,town)!=signal.town:
            continue
        postal = addr.get('postalCode')
        if addr.get('addressCountry','DE')!='DE' or (postal and codes and postal not in codes):
            return 'postal'
        if town!=signal.town:
            if addr.get('addressCountry')!='DE' or postal not in codes:
                return 'postal'
            result = 'alias'
        elif addr['addressLocality']!=signal.town:
            result = 'format'
        matches += 1
    if matches!=1:
        return 'multiple' if multi else 'location'
    try:
        posted = datetime.fromisoformat(job['datePosted']).date() if 'datePosted' in job else None
        until = datetime.fromisoformat(job['validThrough']).date() if job.get('validThrough') is not None else None
    except (TypeError,ValueError):
        return 'date'
    if posted and (posted>today or (until and posted>until)):
        return 'date'
    if until and until<=today:
        return 'expired'
    return result


def discover(signal, ref, session=None):
    session = session or Session()
    if not re.fullmatch('[A-Za-z0-9_-]{1,100}',ref):
        raise ValueError('invalid reference')
    url = SENSOR+ref
    ev = dict(sensor=url,kind='BA',verification=None,obstacle=None,disposition=REVIEW,
              provider=None, results=None, ranked=0)
    session.blocked = session.failed = False
    try:
        sensor = session.page(url)
        check = ba_check(signal,sensor,url,ref,datetime.now(timezone.utc).date())
        if check == 'url' and sensor.url == url:
            try:
                fields = ba_fields_check(signal, sensor.jobs[0], ref, datetime.now(timezone.utc).date())
                proof = partner_notice(signal, sensor, ref) if fields=='exact' else None
            except (TypeError, KeyError, ValueError, AttributeError, Blocked):
                proof = None
            if proof:
                ev.update(ba_check='partner',partner=proof,obstacle='UNCONFIRMED')
                return ev, 'BA-Kooperationsangebot · Original offen'
        ev['ba_check'] = check
        if check not in BA_OK:
            if check!='expired':
                ev['obstacle'] = 'AMBIGUOUS'
            return ev, BA_CHECKS[check]
        job, = sensor.jobs
        if isinstance(job['jobLocation'],list):
            ev['location_list'] = True
        ev['ba_until'] = job.get('validThrough')
        navigate(session,signal,sensor,ev)
    except (KeyError,ValueError,IndexError,TypeError,AttributeError,RecursionError):
        ev['obstacle'] = 'AMBIGUOUS'
    except OSError:
        ev['obstacle'] = 'INCOMPLETE'
    if session.blocked:
        ev['obstacle'] = RESTRICTED
    elif session.failed:
        ev['obstacle'] = 'INCOMPLETE'
    if 'original' in ev:
        if (ev['obstacle'] is None and ev['original']['entry']==ev['entry']
                and ev['original']['legal']==ev['legal']):
            ev.pop('comparison',None)
            ev['disposition'] = ORIGINAL
            return ev, 'Arbeitgeberoriginal geprüft'
        del ev['original']
    reason = {PORTAL:'Karriereseite geprüft',SITE:'Arbeitgeberseite geprüft'}.get(
        ev['verification'],'BA-Hinweis · Arbeitgeberzuordnung offen')
    if ev['obstacle']==RESTRICTED:
        reason += ' · automatischer Zugriff eingeschränkt'
    return ev, reason+' · Original offen · manuell prüfen'


def advise(session, ev, task, signal, choices, default):
    # Share the reader deadline across all signals. One failure disables inference
    # for the remainder of this run, without changing network permissions.
    budget = 8 if task == 'query' else 3
    if session.reader.deadline is not None:
        budget = min(budget, session.reader.deadline - monotonic() - 5)
    skip = (session.advisor_failure or 'disabled' if not session.advisor else
            'call_limit' if session.model_attempts>=2 else 'deadline' if budget<1 else
            'stopped' if session.reader.stopped else 'no_choice' if len(set(choices))<2 else None)
    if skip:
        ev.setdefault('skipped',{})[task] = skip
        return default
    session.model_attempts += 1
    start = monotonic()
    record = dict(task=task, baseline=default, index=None, status='fallback')
    ev.setdefault('advice', []).append(record)
    try:
        index = social_research.choose_local(signal, choices, task=task, timeout=budget)
        if type(index) is not int or not 0 <= index < len(choices):
            raise ValueError('invalid choice')
        record.update(index=index, status='same' if index == default else 'changed')
        return index
    except (ValueError, TypeError, KeyError, OSError, HTTPException, RecursionError) as exc:
        session.advisor = False
        session.advisor_failure = 'prior_failure'
        record['error'] = type(exc).__name__
        return default
    finally:
        record['ms'] = round((monotonic()-start)*1000)


def search_identity(employer, title, town):
    """Local comparison key only. No authorization or title inference."""
    return sha256(json.dumps([employer, title, town]).encode()).hexdigest()


def rank_results(session, safe, options, ev):
    """Order eligible observations without granting any host or path."""
    role = set(re.findall(r'\w{3,}', safe.title.casefold()))
    summaries, scores, evidence = [], [], []
    for hit, position, step in options:
        words = set(re.findall(r'\w+', hit.label.casefold()))
        matched = sorted(role & words)
        terms = sorted(words & {'jobs', 'karriere', 'stellenangebote', 'stellenmarkt'})
        career = bool(CAREER.fullmatch(endpoint(hit.url).path))
        # Only fixed labels and words already present in the validated signal.
        summaries.append(' '.join(['Karriereseite' if career else 'Startseite', *matched, *terms]))
        scores.append(3 * career + bool(terms) + min(3, len(matched)))
        evidence.append(dict(position=position, step=step, career=career, role_terms=len(matched),
                             jobs_term=bool(terms), score=scores[-1],
                             route=sha256(hit.url.encode()).hexdigest()))
    order = sorted(range(len(options)), key=lambda i: -scores[i])
    for rank,index in enumerate(order,1):
        evidence[index]['baseline_rank'] = rank
    first = advise(session, ev, 'ranking', safe, summaries, order[0])
    order.remove(first)
    order.insert(0, first)
    ev['search_order'] = [evidence[i] for i in order]
    return [options[i][0] for i in order]


def unbound_search(session, signal, ev):
    if (session.parent_only or session.reopening or session.reader.stopped or
            session.reader.requests >= 14):
        return []
    if session.search is None:
        ev.setdefault('skipped',{})['query'] = 'provider_not_approved'
        ev['search_error'] = 'provider_not_approved'
        return []
    plan = social_research.public_plan(signal)
    if not plan:
        ev['search_error'] = 'public_fields_unavailable'
        return []
    safe, variants = plan
    available = []
    for q in variants:
        if (q.casefold() not in session.queries and len(quote_plus(q))<=600
                and not any(q.casefold()==v.casefold() for v in available)):
            available.append(q)
    if len(session.queries)>=3:
        ev['search_error'] = 'query_limit'
        return []
    if not available:
        ev['search_error'] = 'duplicate_or_limit'
        return []
    # Offer the model concise occupation-specific alternatives for long
    # titles. Only exact public role tokens may be combined with fixed terms.
    options = list(available)
    for term in dict.fromkeys(re.findall(r'\w+',safe.title.casefold())):
        if term not in {'sozialarbeit','sozialarbeiter','sozialpädagoge','sozialpädagogin',
                        'schulsozialarbeit','jugendhilfe','erzieher','erzieherin','sozialarbeiterin'}:
            continue
        query = f'{safe.employer} {term} Jobs {safe.town}'
        if (term!=safe.title.casefold() and query.casefold() not in session.queries
                and len(quote_plus(query))<=600 and query.casefold() not in {v.casefold() for v in options}):
            options.append(query)
        if len(options)>=4:
            break
    first = advise(session, ev, 'query', safe, options, 0)
    if first>=len(available):
        available = [options[first],available[-1]]
    else:
        available.insert(0,available.pop(first))
    # Two attempts per signal within the existing shared three-query limit.
    # A lone homepage is a lead, not yet a career result. Retain it while
    # using the remaining attempt. Never erase conflicting host observations.
    reformulate = False
    links = {}
    seen_hosts = set()
    for query in available:
        variant = variants.index(query) if query in variants else 3
        if reformulate and safe.title and variant == 1:
            alternate = f'{safe.employer} Karriere {safe.town}'
            if alternate.casefold() not in session.queries and len(quote_plus(alternate))<=600:
                query,variant = alternate,2
        if session.reader.stopped or session.reader.requests>=14 or len(session.queries)>=3:
            break
        session.queries.add(query.casefold())
        ev.setdefault('variants',[]).append(variant)
        step = ('role', 'jobs', 'career', 'focus')[variant] if safe.title else ('jobs', 'career')[variant]
        ev.setdefault('query_steps', []).append(step)
        session.raw_page = None
        page = dict(step=step,query=sha256(query.encode()).hexdigest(),status='unavailable')
        ev.setdefault('provider_pages',[]).append(page)
        try:
            hints = session.search(query)
        except (OSError, ValueError, RecursionError):
            ev['search_error'] = 'unavailable'
            return []
        ev['results'] = (ev['results'] or 0) + len(hints)
        reformulate = bool(hints)
        if session.raw_page is None:  # Alternate search adapter with parsed hits only.
            page.update(status='parsed_only',hits=[dict(position=i,gate='pending',
                        route=sha256(h.url.encode()).hexdigest()) for i,h in enumerate(hints,1)])
        else:
            page.update(session.raw_page,status='observed')
        pending = [v for v in page['hits'] if v['gate']=='pending']
        for fact,hit in zip(pending,hints,strict=True):
            position = fact['position']
            fact['gate'] = 'address'
            host = candidate(hit.url)
            if not host or not (endpoint(hit.url).path=='/' or CAREER.fullmatch(endpoint(hit.url).path)):
                continue
            fact['gate'] = 'identity'
            text = hit.label.lower()
            fields = (signal.employer, signal.town)
            # Keep the earlier conservative multi-host veto even for weak
            # substring matches. A lookalike cannot itself be selected.
            if not all(x.casefold() in hit.label.casefold() for x in fields):
                continue
            seen_hosts.add(host)
            if hit.aggregator or not all(re.search(r'(?<![\w-])'+re.escape(x.lower())+r'(?![\w-])', text)
                                         for x in fields):
                continue
            fact['gate'] = 'duplicate' if hit.url in links else 'eligible'
            links.setdefault(hit.url, (hit, position, step))
        ev['candidate_hosts'] = len(seen_hosts)
        if len(seen_hosts)>1 or any(CAREER.fullmatch(endpoint(url).path) for url in links):
            break
    if not links:
        return []
    ev['search_identity'] = search_identity(signal.employer, signal.title, signal.town)
    # Retain at most five for the choice, even across two different lists.
    eligible = list(links.values())
    if len(eligible)>5:
        eligible.sort(key=lambda item: endpoint(item[0].url).path=='/')
    return rank_results(session, safe, eligible[:5], ev)


def profile_lineage(sensor,name,title,town,postal,until,proof):
    """Local join checksum only. Neither authentication nor a navigation grant."""
    return sha256(json.dumps(['ba-profile-v1',sensor,name,title,town,postal,until,proof],
                             sort_keys=True).encode()).hexdigest()


def navigate(session, signal, sensor, ev):
    employer, town = signal.employer, signal.town
    entries = [Link(u,label) for u,label in sensor.links.items() if candidate(u)
               and (endpoint(u).path=='/' or CAREER.fullmatch(endpoint(u).path))]
    ev['ranked'] = 0
    if session.observation_only and entries:
        return  # An external suggestion must not displace an observed HTTPS route.
    if not entries:
        job = sensor.jobs[0]
        entries = profile_entry(session, job['hiringOrganization'], ev)
        if entries and ev.get('ba_check')=='exact' and isinstance(job.get('jobLocation'),dict):
            address = job['jobLocation']['address']
            postal = address.get('postalCode')
            if (address.get('addressCountry')=='DE' and address.get('addressLocality')==town
                    and isinstance(postal,str) and re.fullmatch('[0-9]{5}',postal)):
                ev['profile_lineage'] = profile_lineage(sensor.url,employer,signal.title,town,
                                                        postal,ev['ba_until'],ev['profile_proof'])
    if not entries and ev.get('profile_status')=='unsafe':
        # A public observation supplied locally is not an HTTP request field.
        # Only an exact BA ref with a separately validated directory may use it.
        job, = sensor.jobs
        board = session.public_boards.get(job['identifier']['value'])
        if board:
            from . import social_documents
            profile_url = job['hiringOrganization']['sameAs']
            homepage, = session.profiles[profile_url].homepages
            social_documents.observe(session,signal,sensor,ev,board,homepage[0],profile_url)
            return
    if session.observation_only:
        return  # No verified directory binding. Never fall through to web or model calls.
    if entries:
        hosts = {candidate(x.url) for x in entries}
        if len(hosts)!=1 or len({x.url for x in entries if CAREER.fullmatch(endpoint(x.url).path)})>1:
            ev['obstacle'] = 'AMBIGUOUS'
            return
        target = social_research.Signal(employer, signal.title, town)
        result = follow(session, signal, sensor, ev, entries, target, bound=True)
        if ev['verification'] or session.failed or session.blocked:
            return
        ev['obstacle'] = 'UNCONFIRMED'
        if any(step == 'open_error' for step, _ in result.trace):
            return
    else:
        ev['obstacle'] = 'NO_BOUND_ROUTE'

    additions = unbound_search(session, signal, ev)
    ev['provider_calls'] = len(ev.get('provider_pages',()))
    ev['unbound_candidates'] = len(additions)
    if not additions:
        return
    ev['ranked'] = len(additions)
    if ev['candidate_hosts'] != 1:
        ev['obstacle'] = 'AMBIGUOUS'
        return
    safe, _ = social_research.public_plan(signal)
    # Consume the ranked order once. Neither the score nor the model
    # supplies a new address or an employer binding.
    follow(session, signal, sensor, ev, additions, safe, bound=False, chooser=lambda *_: 0)


PROFILE_GAPS = {
    'entity': 'Rechtsträger im Anbieterblock nicht eindeutig belegt',
    'location': 'Arbeitsort im Impressum offen · keine eindeutige regionale Zuordnung',
    'listing': 'Keine eindeutige verlinkte Anzeige für die Region',
}


def listed_role(home, url, title):
    # Compare an observed root slug with the complete title. Never synthesize
    # a URL or accept an unrelated page just because its anchor looks right.
    if not candidate(url) or public(home)!=public(url):
        return False
    tokens = re.findall('[a-z0-9]+',title.casefold())
    path = endpoint(url).path
    return (len(tokens)>=2 and not re.search(r'anmeld|registrier|sign-in|password|kennwort',path)
            and bool(re.fullmatch(r'/[a-z0-9]+(?:-[a-z0-9]+)+/?',path))
            and path.strip('/').split('-')==tokens)


def named_provider(legal, employer):
    """Require the whole operator line, not a prefix or a later mention."""
    lines = visible(re.sub(r'<(?:br\b|/p\b|/div\b|/h[1-6]\b|/li\b)[^>]*>', ' | ', legal.source, flags=re.I))
    parts = re.split(r'\bangaben (?:gemäss|nach) §\s*5 (?:tmg|ddg)\b:?',lines)
    if len(parts)==1:
        return None
    return len(parts)==2 and parts[1].lstrip(' |').partition('|')[0].strip()==employer.casefold()


def role(label):
    return re.sub(r'\s*\([mwd](?:/[mwd]){2}\)\s*$', '', label.strip().casefold())


def regional_parent(session, signal, job, ev, home, legal, name):
    """A multi-site listing can corroborate the portal, never a vacancy."""
    from .social_routes import phrases
    host = public(home.url)
    boards = [u for u in home.links if candidate(u)==host and CAREER.fullmatch(endpoint(u).path)]
    if len(boards)!=1 or home.frames:
        return
    ev['profile_gap'] = 'listing'
    board = session.navigation(boards[0])

    def consistent(doc):
        imprints = [u for u in doc.links if candidate(u)==host and LEGAL.fullmatch(endpoint(u).path)]
        return (not doc.frames and not doc.challenge and len(imprints)==1
                and session.slashes.get(imprints[0],imprints[0])==legal.url
                and re.search(name,visible(doc.source)))

    if not consistent(board):
        return
    matches = [u for u,label in board.links.items() if role(label)==role(signal.title)]
    if (len(matches)!=1 or board.links[matches[0]]!=signal.title
            or not listed_role(home.url,matches[0],signal.title)):
        return
    detail = session.page(matches[0])
    if (not consistent(detail) or detail.title.strip()!=signal.title
            or len(re.findall(r'<h1\b',detail.source,re.I))!=1):
        return
    text, description = visible(detail.source), visible(job.get('description',''))
    towns = {v['address']['addressLocality'].casefold() for v in job['jobLocation']}
    shared = {t for t in towns if len(t)>=3 and all(re.search(r'\b'+re.escape(t)+r'\b',v)
                                                   for v in (text,description))}
    if (signal.town.casefold() not in shared or len(shared)<2 or not re.search(name,description)
            or re.search(r'abgelaufen|bereits besetzt|nicht mehr verfügbar',text)):
        return
    terms = phrases(description)
    overlap = len(terms & phrases(text))
    if overlap < 60 or overlap < .8*len(terms):
        return
    ev.pop('profile_gap',None)
    ev.update(entry=board.url, legal=legal.url, kind='portal', verification=PORTAL,
              regional_proof=dict(detail=detail.url, towns=len(shared), shared=overlap))


def follow(session, signal, sensor, ev, initial, target, *, bound, chooser=None):
    employer, town = signal.employer, signal.town
    host = candidate(initial[0].url)
    observed = {x.url for x in initial} if bound else set()

    def same(u):
        return candidate(u)==host

    def observe(u):
        if not same(u):
            raise Blocked('off route')
        if CAREER.fullmatch(endpoint(u).path):
            doc = session.navigation(u)
            if u in observed:
                observed.add(doc.url)
            u = doc.url
        else:
            doc = session.page(u)
        legal = [x for x in doc.links if same(x) and LEGAL.fullmatch(endpoint(x).path)]
        name = r'(?<!\w)'+re.escape(employer.casefold())+r'(?!\w)'
        profile_home = bound and ev.get('profile_proof',{}).get('home')==u
        page_name = re.search(name,visible(doc.source))
        if len(legal)!=1:
            return Page(u)
        if not page_name:
            # Typography may warrant inspecting the legal notice, never a
            # positive binding. Retain all words and the complete legal form.
            if not profile_home or employer.replace(' - ',' ').casefold()!=doc.title.strip().casefold():
                return Page(u)
        legal_doc = session.navigation(legal[0])
        imprint = visible(legal_doc.source)
        if profile_home:
            provider = named_provider(legal_doc,employer)
            if not page_name or provider is False:
                ev['profile_gap'] = 'entity'
                return Page(u)
        if not re.search(name,imprint):
            return Page(u)
        if not re.search(r'\b'+re.escape(town.casefold())+r'\b',imprint):
            if profile_home:
                ev['profile_gap'] = 'location'
                if (ev.get('location_list') and provider is True and not legal_doc.frames
                        and legal_doc.title.strip().casefold()=='impressum'):
                    regional_parent(session,signal,sensor.jobs[0],ev,doc,legal_doc,name)
            return Page(u)
        if not bound:
            ev['unbound_site'] = u
            return Page(u)
        is_portal = bool(CAREER.fullmatch(endpoint(u).path))
        if ev['verification'] != PORTAL:
            ev.update(entry=u,legal=legal_doc.url,kind='portal' if is_portal else 'website',
                      verification=PORTAL if is_portal else SITE)
        if is_portal and session.parent_only:
            return Page(u,employer_bound=True)
        if is_portal:
            from . import social_documents
            # Count competitors before filtering URLs, including unsafe alternatives.
            details = [x for x,label in doc.links.items() if role(label)==role(signal.title)]
            if (not details and not doc.frames and
                    any(social_documents.eligible(host,x,label) for x,label in doc.links.items())):
                social_documents.compare(session,signal,sensor,ev,social_documents.BoardPage(u,doc.source))
                return Page(u,employer_bound=True)
            if (ev.get('ba_check')=='exact' and not ev.get('location_list')
                    and len(details)==1 and doc.links[details[0]].strip()==signal.title
                    and u in observed and detail_path(u,details[0]) and not doc.frames):
                detail = session.page(details[0])
                proof = prove_detail(signal,sensor,detail,u,legal_doc.url)
                if proof:
                    if ev.get('original',proof)!=proof:
                        raise ValueError('competing details')
                    if 'profile_proof' in ev:
                        proof['profile_proof'] = ev['profile_proof']
                    ev['original'] = proof
                    return Page(u,employer_bound=True)
                # Retain the prior comparison path only with its original checks
                # and only over pages already policy-checked during this run.
                from . import social_linked
                if social_linked.allowed(signal,details[0],'detail'):
                    old, _ = social_linked.discover(signal,sensor.jobs[0]['identifier']['value'],{},
                                                    read_page=session.pages.__getitem__)
                    if old and old.get('detail')==details[0] and old.get('entry')==u:
                        ev['comparison'] = old
            if doc.frames:
                ev['frames'] = len(doc.frames)
                ev['obstacle'] = 'TENANT_UNPROVEN'
                if len(doc.frames)==1:
                    frame = doc.frames[0]
                    ev['frame_host'] = endpoint(frame).hostname
                    # Only check the public policy. No tenant content without delegation proof.
                    try:
                        session.permit(frame)
                    except Blocked:
                        if session.blocked:
                            ev['blocked_hop'] = 'frame'
                        raise
            return Page(u,employer_bound=True)
        links = tuple(Link(x,label) for x,label in doc.links.items()
                      if same(x) and CAREER.fullmatch(endpoint(x).path))
        if session.parent_only and len(links)>1:
            raise ValueError('competing career targets')
        if u in observed:
            observed.update(link.url for link in links)
        return Page(u,links,True)

    # Never import a caller-provided portal or identifier into this path.
    batch = iter([initial])
    return research(target,search=lambda _:next(batch,()),observe=observe,choose=chooser)


def project(row, ref, checked, ev):
    row['ba_eligible'] = False
    age = (datetime.now(timezone.utc)-datetime.fromisoformat(checked)).total_seconds()
    if not 0 <= age < 86400 or ev['sensor']!=SENSOR+ref or ev['disposition'] not in (REVIEW,ORIGINAL):
        raise ValueError
    check = ev.get('ba_check')
    if check=='partner' or 'partner' in ev:
        return project_partner(row,ref,ev)
    if check is not None and check not in BA_OK and ('ba_until' in ev or ev.get('verification') or ev.get('original')):
        raise ValueError('unbound BA observation')
    if 'ba_until' in ev:
        until = ev['ba_until']
        row['ba_eligible'] = until is None or datetime.fromisoformat(until).date() > datetime.now(timezone.utc).date()
    level = ev['verification']
    if level not in (None,SITE,PORTAL):
        raise ValueError
    fields = {'Suchanbieter': 'Keine Suchmaschine freigegeben','Treffer':str(ev['results']) if ev['results'] is not None else 'offen'}
    if 'variants' in ev:
        fields['Anfragen'] = str(ev.get('provider_calls',0))
        fields['Suchvarianten'] = str(len(ev['variants']))
        fields['Lokale Modellversuche'] = str(len(ev.get('advice', [])))
    elif ev['results'] is None:
        fields['Treffer'] = 'nicht abgefragt'
    if ev['kind'] != {PORTAL:'portal',SITE:'website',None:'BA'}[level]:
        raise ValueError
    if ev['obstacle'] not in (None,RESTRICTED,'INCOMPLETE','AMBIGUOUS','TENANT_UNPROVEN',
                              'UNCONFIRMED','NO_BOUND_ROUTE'):
        raise ValueError
    profile = ev.get('profile_proof')
    profile_fields = {}
    if 'profile_status' in ev:
        profile_fields['Prüfung'] = PROFILE_STATUS[ev['profile_status']]
        if (ev['profile_status']=='candidate') != (profile is not None):
            raise ValueError
    if profile is not None:
        if (ev.get('profile_status')!='candidate' or not re.fullmatch('[0-9a-f]{64}',profile['binding'])
                or not candidate(profile['home']) or endpoint(profile['home']).path!='/'
                or (level and public(profile['home'])!=public(ev['entry']))):
            raise ValueError
        profile_fields['Homepage-Hinweis'] = endpoint(profile['home']).hostname
    if profile and 'profile_gap' in ev:
        profile_fields['Zuordnung'] = PROFILE_GAPS[ev['profile_gap']]
    if ev.get('location_list'):
        profile_fields['BA-Arbeitsorte'] = 'Ortsliste · keine eindeutige Stellenbestätigung'
    if level:
        if (public(ev['entry'])!=public(ev['legal']) or not LEGAL.fullmatch(endpoint(ev['legal']).path)
                or (level==SITE and endpoint(ev['entry']).path!='/')
                or (level==PORTAL and not CAREER.fullmatch(endpoint(ev['entry']).path))):
            raise ValueError
        fields.update(Arbeitgeber=ev['entry'],Impressum=ev['legal'])
        row['parent_evidence'] = dict(entry=ev['entry'],legal=ev['legal'],profile_proof=profile)
    if 'regional_proof' in ev:
        evidence = ev['regional_proof']
        if (not profile or not ev.get('location_list') or level!=PORTAL
                or ev['disposition']!=REVIEW or 'comparison' in ev or 'original' in ev
                or evidence['towns']<2 or evidence['shared']<60
                or not listed_role(profile['home'],evidence['detail'],row['title'])):
            raise ValueError
        row['parent_evidence']['regional_proof'] = evidence
        profile_fields['Zuordnung'] = 'Impressum und verlinkte Mehrort-Anzeige · nur Karriereportal bestätigt'
        profile_fields['Gemeinsame Orte'] = str(evidence['towns'])
    if 'document_route' in ev or 'document_check' in ev:
        from . import social_documents
        if (level!=PORTAL or ev['disposition']!=REVIEW or 'original' in ev or 'comparison' in ev):
            raise ValueError
        if 'document_route' in ev:
            route = ev['document_route']
            if (profile or ev.get('profile_status')!='unsafe' or not re.fullmatch('[0-9a-f]{64}',route['binding'])
                    or route['home']!='https://'+public(ev['entry'])+'/'):
                raise ValueError
        documents, warning = social_documents.projection(ev)
    row['research_state'] = {k:ev[k] for k in ('kind','verification','obstacle','disposition')}
    if not level and ev.get('profile_status')=='missing':
        row['research_state']['profile_home_missing'] = True
    if ev.get('blocked_hop')=='frame':
        row['research_state']['blocked_hop'] = 'frame'
    row['source_details'] = {'Öffentliche Recherche':fields}
    if profile_fields:
        if not ev.get('provider_calls'):
            # No search provider supplied this evidence.
            fields.pop('Suchanbieter')
            fields.pop('Treffer')
            row['source_details'] = {}
            if level:
                row['source_details']['Arbeitgeberprüfung'] = fields
        row['source_details']['BA-Arbeitgeberprofil'] = profile_fields
        if profile and not level:
            row['source_warning'] = 'Profilhinweis ohne bestätigte Arbeitgeberseite'
    if 'document_route' in ev or 'document_check' in ev:
        if 'document_route' in ev:
            row['parent_evidence']['document_route'] = ev['document_route']
            profile_fields['Prüfung'] = 'BA nennt nur HTTP · nicht abgerufen'
            if ev.get('operator_checked'):
                documents['Hinweis manuell geprüft (UTC)'] = datetime.fromisoformat(
                    ev['operator_checked']).astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M')
            documents['Portalbeleg'] = 'Öffentlicher Hinweis · Profil, gegenseitige Links und Impressum geprüft'
        row['source_details']['Stellenanzeige als PDF'] = documents
        row['source_warning'] = warning
        row['review_reason'] = warning
    if check is not None:
        detail = {'Zuordnung':BA_CHECKS[check]}
        if 'search_error' in ev:
            detail['Suchanbieter'] = {'duplicate_or_limit':'Keine weitere zulässige Suchvariante',
                'query_limit':'Suchlimit für diesen Lauf erreicht',
                'unavailable':'Abruf nicht möglich','public_fields_unavailable':'Keine freigegebene Suchanfrage'}[ev['search_error']]
        row['source_details']['BA-Vorprüfung'] = detail
    if ev['disposition']==ORIGINAL:
        # A rejected stored proof must never leave an original disposition behind.
        row['research_state']['disposition'] = REVIEW
        proof = ev['original']
        now = datetime.now(timezone.utc).date()
        identity = [row['company_name'],row['title'],row['city']]
        if (check not in (None,'exact') or level!=PORTAL or ev['obstacle'] or proof['identity']!=identity
                or ev.get('location_list') or proof.get('profile_proof')!=profile
                or any(proof[k]!=ev[k] for k in ('sensor','entry','legal'))
                or not detail_path(ev['entry'],proof['detail'])
                or not datetime.fromisoformat(proof['posted']).date() <= now <
                    datetime.fromisoformat(proof['deadline']).date()):
            raise ValueError
        if proof['mode']=='html':
            if (proof['shared_tasks']<60 or not re.fullmatch(r'[0-9]{5}',proof['postal'])
                    or not proof['grade'] or not proof['weekly']
                    or datetime.strptime(proof['contract_end'],'%d.%m.%Y').date() <=
                       datetime.fromisoformat(proof['deadline']).date()):
                raise ValueError
        elif proof['mode']!='structured' or not proof['identifier'] or proof['identifier']==ref:
            raise ValueError
        fields.update(Frist=proof['deadline'], Wochenstunden=proof['weekly'], BA=ev['sensor'])
        if proof['mode']=='html':
            fields.update(PLZ=proof['postal'], Entgeltgruppe=proof['grade'],
                          Befristungsende=proof['contract_end'], Aufgabenvergleich=str(proof['shared_tasks']))
        row.update(source_url=proof['detail'], product_readiness_status='exact_match',
                   vacancy_identity=(ref,proof.get('identifier',proof['detail']),proof['deadline']),
                   review_reason='Arbeitgeberoriginal geprüft · Frist '+proof['deadline'],
                   generic_original=True)
    elif level == PORTAL and 'comparison' in ev:
        from .social_linked import allowed
        from .social_research import Signal
        proof = ev['comparison']
        signal = Signal(row['company_name'],row['title'],row['city'])
        if (all(proof[k]==ev[k] for k in ('entry','sensor','legal')) and proof['overlap']>=60
                and allowed(signal,proof['detail'],'detail') and proof['detail'].startswith(ev['entry'].rstrip('/')+'/')
                and datetime.now(timezone.utc).date()<datetime.fromisoformat(proof['deadline']).date()):
            row['linked_candidate'] = proof['detail']
