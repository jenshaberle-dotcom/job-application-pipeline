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
        navigate(session,signal,sensor,ev)
    except (KeyError,ValueError,IndexError,TypeError,AttributeError,RecursionError):
        ev['obstacle'] = 'AMBIGUOUS'
    except OSError:
        ev['obstacle'] = 'INCOMPLETE'
    if session.blocked:
        ev['obstacle'] = RESTRICTED
    elif session.failed:
        ev['obstacle'] = 'INCOMPLETE'
    reason = {PORTAL:'Karriereseite geprüft',SITE:'Arbeitgeberseite geprüft'}.get(
        ev['verification'],'BA-Hinweis · Arbeitgeberzuordnung offen')
    if ev['obstacle']==RESTRICTED:
        reason += ' · automatischer Zugriff eingeschränkt'
    return ev, reason+' · Original offen · manuell prüfen'


def navigate(session, signal, sensor, ev):
    employer, town = signal.employer, signal.town
    # Only organization names with a legal form and a place go to Wiby.
    hints = []
    if (not session.parent_only and re.fullmatch(r"[A-Za-zÄÖÜäöüß0-9 .-]{2,100} (?:g?GmbH|e\. ?V\.|AG)",employer,re.I)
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
    if session.parent_only and len({x.url for x in entries if CAREER.fullmatch(endpoint(x.url).path)}) > 1:
        raise ValueError('competing BA career targets')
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
            details = [x for x,label in doc.links.items() if same(x)
                       and x.startswith(u.rstrip('/')+'/') and label.strip()==signal.title]
            if len(details)==1 and not doc.frames:
                from .social_direct import corroborate
                detail = session.page(details[0])
                # Retain the prior comparison path only with its original checks
                # and only over pages already policy-checked during this run.
                from . import social_linked
                if social_linked.allowed(signal,details[0],'detail'):
                    old, _ = social_linked.discover(signal,sensor.jobs[0]['identifier']['value'],{},
                                                    read_page=session.pages.__getitem__)
                    if old and old.get('detail')==details[0] and old.get('entry')==u:
                        ev['comparison'] = old
                if detail.title.strip()==signal.title and len(detail.jobs)==1:
                    proof = corroborate(signal,sensor,detail,datetime.now(timezone.utc))
                    if proof and proof.employer_id!=sensor.jobs[0]['identifier']['value']:
                        ev['candidate'] = details[0]
                        ev['candidate_id'] = proof.employer_id
                        ev['candidate_deadline'] = proof.deadline.isoformat()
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
    if not 0 <= age < 86400 or ev['sensor']!=SENSOR+ref or ev['disposition']!=REVIEW:
        raise ValueError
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
    if level == PORTAL and 'comparison' in ev:
        from .social_linked import allowed
        from .social_research import Signal
        proof = ev['comparison']
        signal = Signal(row['company_name'],row['title'],row['city'])
        if (all(proof[k]==ev[k] for k in ('entry','sensor','legal')) and proof['overlap']>=60
                and allowed(signal,proof['detail'],'detail') and proof['detail'].startswith(ev['entry'].rstrip('/')+'/')
                and datetime.now(timezone.utc).date()<datetime.fromisoformat(proof['deadline']).date()):
            row['linked_candidate'] = proof['detail']
