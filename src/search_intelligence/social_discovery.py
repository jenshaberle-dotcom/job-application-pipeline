"""Bounded public discovery. Search results are hints, never an access grant."""
from datetime import datetime, timezone
import json
import re
from urllib.parse import quote_plus
from urllib.robotparser import RobotFileParser

from .social_transport import Reader, Blocked, endpoint
from .social_portal import Document
from .social_routes import SENSOR, visible
from .social_research import Link, Page, research

WIBY = 'https://wiby.me/'
CAREER = re.compile(r'/(?:[^/]+/)*(?:jobs|karriere|stellenangebote|stellenmarkt|arbeiten-bei-uns)/?$',re.I)
LEGAL = re.compile(r'/(?:[^/]+/)*(?:impressum|imprint)/?$',re.I)
PORTAL = 'EMPLOYER_PORTAL_VERIFIED'
SITE = 'EMPLOYER_WEBSITE_VERIFIED'
REVIEW = 'MANUAL_REVIEW_REQUIRED'
RESTRICTED = 'ACCESS_RESTRICTED'
ORIGINAL = 'ORIGINAL_VERIFIED'
EXPIRED = 'VACANCY_EXPIRED'
NOT_FOUND = 'SOURCE_NOT_FOUND'  # Reserved for an independently exhaustive search.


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


class Session:
    def __init__(self, *, parent_only=False):
        self.parent_only = parent_only
        self.reopening = False
        self.reader = Reader([])
        self.reader.byte_limit = 4000000
        self.rules = {}
        self.pages = {}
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
            if (not re.search(r'(?im)^\s*user-agent\s*:',raw)
                    or re.search(r'(?im)^\s*disallow\s*:[^#\n]*[*$]',raw)
                    or (rules.crawl_delay('JAP-Classic') or 0)>1 or rules.request_rate('JAP-Classic')):
                self.stopped.add(host)
                raise Blocked('policy unclear')
            self.rules[host] = rules
        if not self.rules[host].can_fetch('JAP-Classic',url):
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
                raise Blocked('canonical mismatch')
            self.pages[url] = doc
        return self.pages[url]

    def search(self, query):
        url = WIBY+'json/?q='+quote_plus(query)
        self.permit(url)
        results = json.loads(self.request(url,'wiby'))
        if not isinstance(results,list):
            raise ValueError
        return [Link(r['URL'],r['Title'][:160]) for r in results[:5]
                if isinstance(r,dict) and isinstance(r.get('URL'),str)
                and isinstance(r.get('Title'),str)]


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


def discover(signal, ref, session=None):
    session = session or Session()
    if not re.fullmatch('[A-Za-z0-9_-]{1,100}',ref):
        raise ValueError('invalid reference')
    url = SENSOR+ref
    ev = dict(sensor=url,kind='BA',verification=None,obstacle=None,disposition=REVIEW,
              provider=WIBY, results=None, ranked=0)
    session.blocked = session.failed = False
    try:
        sensor = session.page(url)
        job, = sensor.jobs
        if not (job['url']==url and job['identifier']['value']==ref
                and job['identifier']['name']==job['hiringOrganization']['name']==signal.employer
                and job['title']==signal.title and job['jobLocation']['address']['addressLocality']==signal.town):
            raise ValueError
        # Only a matching public BA observation can renew the fallback.
        until = job.get('validThrough')
        if until is not None and datetime.fromisoformat(until).date() <= datetime.now(timezone.utc).date():
            return ev, 'BA-Frist erreicht · Anzeige nicht freigegeben'
        ev['ba_until'] = until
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


def navigate(session, signal, sensor, ev):
    employer, town = signal.employer, signal.town
    # Only organization names with a legal form and a place go to Wiby.
    hints = []
    if (not session.parent_only and not session.reopening and re.fullmatch(r"[A-Za-zÄÖÜäöüß0-9 .-]{2,100} (?:g?GmbH|e\. ?V\.|AG)",employer,re.I)
            and re.fullmatch(r'[A-Za-zÄÖÜäöüß -]{2,50}',town)):
        try:
            hints = session.search(f'{employer} {town} Karriere')
            ev['results'] = len(hints)
        except (OSError,ValueError):
            ev['search_error'] = 'unavailable'
    entries = [Link(u,label) for u,label in sensor.links.items() if candidate(u)
               and (endpoint(u).path=='/' or CAREER.fullmatch(endpoint(u).path))]
    hosts = {candidate(x.url) for x in entries}
    ranked = sorted(hints, key=lambda x: sum(w in x.label.casefold()
                    for w in (employer.casefold(),town.casefold(),'karriere','jobs')),reverse=True)
    ev['ranked'] = len(ranked)
    # Do not grant arbitrary search hits a network capability.
    additions = [x for x in ranked if candidate(x.url) in hosts and
                 (endpoint(x.url).path=='/' or CAREER.fullmatch(endpoint(x.url).path))]
    if not hosts:
        # No BA corroboration. Never promote a search hit to a verified employer.
        ev['obstacle'] = 'NO_BOUND_ROUTE'
        independent = [x for x in ranked if candidate(x.url) and
                       (endpoint(x.url).path=='/' or CAREER.fullmatch(endpoint(x.url).path))
                       and employer.casefold() in x.label.casefold() and town.casefold() in x.label.casefold()]
        ev['unbound_candidates'] = len(independent)
        if not independent:
            return
        # An uncorroborated search result can only yield a review candidate.
        hosts = {candidate(x.url) for x in independent}
        additions = independent
    if len(hosts)!=1:
        ev['obstacle'] = 'AMBIGUOUS'
        return
    host, = hosts
    if len({x.url for x in entries if CAREER.fullmatch(endpoint(x.url).path)}) > 1:
        raise ValueError('competing BA career targets')
    # Provider hits cannot by themselves establish a navigable BA -> portal chain.
    observed = {x.url for x in entries}

    def same(u):
        return candidate(u)==host

    def observe(u):
        if not same(u):
            raise Blocked('off route')
        doc = session.page(u)
        legal = [x for x in doc.links if same(x) and LEGAL.fullmatch(endpoint(x).path)]
        name = r'(?<!\w)'+re.escape(employer.casefold())+r'(?!\w)'
        if len(legal)!=1 or not re.search(name,visible(doc.source)):
            return Page(u)
        imprint = visible(session.page(legal[0]).source)
        if not re.search(name,imprint) or not re.search(r'\b'+re.escape(town.casefold())+r'\b',imprint):
            return Page(u)
        if not entries:
            ev['unbound_site'] = u
            return Page(u)
        is_portal = bool(CAREER.fullmatch(endpoint(u).path))
        if ev['verification'] != PORTAL:
            ev.update(entry=u,legal=legal[0],kind='portal' if is_portal else 'website',
                      verification=PORTAL if is_portal else SITE)
        if is_portal and session.parent_only:
            return Page(u,employer_bound=True)
        if is_portal:
            # Count competitors before filtering URLs, including unsafe alternatives.
            def role(label):
                return re.sub(r'\s*\([mwd](?:/[mwd]){2}\)\s*$', '', label.strip().casefold())
            details = [x for x,label in doc.links.items() if role(label)==role(signal.title)]
            if (len(details)==1 and doc.links[details[0]].strip()==signal.title
                    and u in observed and detail_path(u,details[0]) and not doc.frames):
                detail = session.page(details[0])
                proof = prove_detail(signal,sensor,detail,u,legal[0])
                if proof:
                    if ev.get('original',proof)!=proof:
                        raise ValueError('competing details')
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

    # Prefer the observed BA entry before trying corroborated search results.
    # A provider request has already produced this batch. Never reissue it
    # for synthetic query variants or after a policy stop.
    batches = iter([entries, additions])
    research(signal,search=lambda _:next(batches,()),observe=observe)
    if ev['verification'] is None and 'unbound_site' not in ev:
        ev['obstacle'] = 'UNCONFIRMED'


def project(row, ref, checked, ev):
    age = (datetime.now(timezone.utc)-datetime.fromisoformat(checked)).total_seconds()
    if not 0 <= age < 86400 or ev['sensor']!=SENSOR+ref or ev['disposition'] not in (REVIEW,ORIGINAL):
        raise ValueError
    row['ba_eligible'] = False
    if 'ba_until' in ev:
        until = ev['ba_until']
        row['ba_eligible'] = until is None or datetime.fromisoformat(until).date() > datetime.now(timezone.utc).date()
    level = ev['verification']
    if level not in (None,SITE,PORTAL):
        raise ValueError
    fields = {'Suchanbieter': WIBY,'Treffer':str(ev['results']) if ev['results'] is not None else 'offen'}
    if ev['kind'] != {PORTAL:'portal',SITE:'website',None:'BA'}[level]:
        raise ValueError
    if ev['obstacle'] not in (None,RESTRICTED,'INCOMPLETE','AMBIGUOUS','TENANT_UNPROVEN',
                              'UNCONFIRMED','NO_BOUND_ROUTE'):
        raise ValueError
    if level:
        if (public(ev['entry'])!=public(ev['legal']) or not LEGAL.fullmatch(endpoint(ev['legal']).path)
                or (level==SITE and endpoint(ev['entry']).path!='/')
                or (level==PORTAL and not CAREER.fullmatch(endpoint(ev['entry']).path))):
            raise ValueError
        fields.update(Arbeitgeber=ev['entry'],Impressum=ev['legal'])
        row['parent_evidence'] = dict(entry=ev['entry'],legal=ev['legal'])
    row['research_state'] = {k:ev[k] for k in ('kind','verification','obstacle','disposition')}
    if ev.get('blocked_hop')=='frame':
        row['research_state']['blocked_hop'] = 'frame'
    row['source_details'] = {'Öffentliche Recherche · Wiby':fields}
    if ev['disposition']==ORIGINAL:
        # A rejected stored proof must never leave an original disposition behind.
        row['research_state']['disposition'] = REVIEW
        proof = ev['original']
        now = datetime.now(timezone.utc).date()
        identity = [row['company_name'],row['title'],row['city']]
        if (level!=PORTAL or ev['obstacle'] or proof['identity']!=identity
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
