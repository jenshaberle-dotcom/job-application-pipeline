"""Private QA helper, excluded from the Preview. No CLI, URLs from callers or persistence."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import re

from src.search_intelligence import social_discovery as d, social_market as market
from src.search_intelligence import social_members as members, social_registry as registry
from src.search_intelligence.social_handoff import BA_REFERENCE
from src.search_intelligence.social_transport import Blocked, PermanentRedirect, endpoint


@dataclass(frozen=True, repr=False)
class Hint:
    index: int
    ref: str
    signal: d.social_research.Signal
    postal: str
    bucket: str


def select(conn, frozen, excluded, now):
    """Current public pending fields joined to the fixed public cohort. No label inputs."""
    if conn.execute('PRAGMA query_only').fetchone()!=(1,) or not conn.in_transaction:
        raise ValueError('read transaction required')
    version = registry.pool_version(frozen)[0]
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not all('registry_'+source in tables for source in registry.SOURCES):
        raise ValueError('incomplete local register')
    unavailable = set(excluded)
    hints = []
    for name,place,home,checked in conn.execute('SELECT employer,place,home,checked FROM directory_hint'):
        unavailable.add(members.legal_key(name))
        hints.append(dict(employer=name,place=place,homepage=home,checked=checked,stage='unassessed'))
    report = registry.projection(conn,frozen,dict(hints=hints),now)
    if report['version']!=version:
        raise ValueError('wrong version')
    refs = {}
    for i,(g,row) in enumerate(zip(frozen['groups'],report['groups'],strict=True)):
        if (row['addresses'] or row['prior_addresses'] or row.get('ba_profile_refs')
                or any(o['origin']!='BA' or o['conflict'] for o in g['observations'])):
            unavailable.add(g['label'])
        elif g['postal']:
            for o in g['observations']:
                refs[o['token']] = (i,g,o)
    choices = {}
    for ref,name,title,town,stamp,raw in conn.execute("""
            SELECT r.ref,r.employer,r.title,r.city,r.checked,b.data
            FROM social_reviews r JOIN ba_fields b ON r.ref=b.ref AND r.checked=b.checked
            WHERE r.origin='BA' AND r.status='review' AND r.reason=?
            AND NOT EXISTS (SELECT 1 FROM linked_routes l WHERE l.ref=r.ref)""",(market.PENDING,)):
        item = refs.get(registry.observation_token('BA',ref))
        if not item or not BA_REFERENCE.fullmatch(ref):
            continue
        i,g,o = item
        label = g['label']
        if (label in unavailable or members.legal_key(name)!=label or name!=o['name'] or town!=g['town']
                or not any(f['source']=='social_reviews' and f['state']=='review' and f['checked']==stamp
                           for f in o['evidence'])):
            continue
        try:
            delta = now-datetime.fromisoformat(stamp)
            postal = market._placement(json.loads(raw),town,now.date())
        except (TypeError,ValueError,OverflowError):
            continue
        # The earlier timestamp only nominates a hint. Re-read the BA job today.
        if not timedelta(0)<=delta<=timedelta(days=2) or not postal or postal!=g['postal']:
            continue
        region = 'city' if town=='Hannover' else 'district' if town in market.SCHAUMBURG else 'region'
        bucket = region+('_multiple' if len(g['observations'])>1 else '_single')
        rank = registry.digest([version,i,ref])
        if label not in choices or rank<choices[label][0]:
            choices[label] = rank,Hint(i,ref,d.social_research.Signal(name,title,town),postal,bucket)
    selected = []
    counts = Counter()
    for _,item in sorted(choices.values(),key=lambda x:x[0]):
        selected.append((counts[item.bucket],item))
        counts[item.bucket] += 1
    return tuple(h for _,h in sorted(selected,key=lambda x:x[0])[:5]),dict(counts)


class _Publisher(d.Session):
    """One shared reader. Only exact job and bound sameAs may cross the transport boundary."""
    def __init__(self):
        super().__init__(advisor=False)
        self.observation_only = True
        self.allowed_pages = set()
        self.calls = Counter()
        self.stop = None
        self.stage = 'initial'
        self.direct = 0

    def permit(self,url):
        if url not in self.allowed_pages:
            raise Blocked('not a BA observation')
        super().permit(url)

    def request(self,url,kind=None):
        policies = {'https://'+endpoint(page).hostname+'/robots.txt' for page in self.allowed_pages}
        if self.stop or sum(self.calls.values())>=12:
            raise Blocked('publisher stopped')
        if kind=='robots' and url in policies:
            action = 'policy'
        elif (kind is None and url in self.allowed_pages and
              (url.startswith(d.SENSOR) and BA_REFERENCE.fullmatch(url[len(d.SENSOR):])
               or url.startswith(d.PROFILE) and re.fullmatch(r'[A-Za-z0-9_-]{43}=',url[len(d.PROFILE):]))):
            action = 'job' if url.startswith(d.SENSOR) else 'profile'
        else:
            self.stop = 'scope'
            raise Blocked('outside observation')
        self.stage = action
        self.calls[action] += 1
        try:
            return super().request(url,kind)
        except PermanentRedirect:
            self.stop = 'redirect'
            raise
        except Blocked as exc:
            self.stop = ('http_'+str(exc.status) if exc.status in (401,403,407,429,503)
                         else 'policy_or_transport')
            raise

    def observe(self,hint):
        if not BA_REFERENCE.fullmatch(hint.ref) or self.stop:
            raise Blocked('invalid or closed batch')
        url = d.SENSOR+hint.ref
        self.allowed_pages = {url}
        job_page = self.page(url)
        today = datetime.now(timezone.utc).date()
        check = d.ba_check(hint.signal,job_page,url,hint.ref,today)
        if check!='exact':
            return 'posting_'+check,None
        self.direct += any(d.candidate(u) and (endpoint(u).path=='/' or d.CAREER.fullmatch(endpoint(u).path))
                           for u in job_page.links)
        job, = job_page.jobs
        place = job.get('jobLocation')
        if not isinstance(place,dict):
            return 'multiple_places',None
        addr = place['address']
        if addr.get('addressCountry')!='DE' or addr.get('postalCode')!=hint.postal:
            return 'placement_mismatch',None
        org = job['hiringOrganization']
        same = org.get('sameAs')
        if not isinstance(same,str) or not same.startswith(d.PROFILE):
            return 'no_profile',None
        key = same[len(d.PROFILE):]
        if (org.get('@type')!='Organization' or not re.fullmatch(r'[A-Za-z0-9_-]{43}=',key)
                or org.get('logo')!=d.LOGO+key):
            return 'profile_unbound',None
        self.allowed_pages.add(same)
        ev = {}
        entries = d.profile_entry(self,org,ev)
        if not entries:
            return 'profile_'+ev.get('profile_status','missing'),None
        # A public publisher observation only. Never feed this URL into follow().
        proof = ev['profile_proof']
        if any(u!=proof['home'] and u.rstrip('/')!=proof['home'].rstrip('/')
               for u,_ in self.profiles[same].homepages):
            return 'profile_conflict',None
        return 'profile_candidate',proof


def measure(hints):
    """Caller must have separate source permission. One pass. No retry, model or search fallback."""
    if (type(hints) is not tuple or not 1<=len(hints)<=5
            or any(type(h) is not Hint or not BA_REFERENCE.fullmatch(h.ref) for h in hints)
            or len({h.ref for h in hints})!=len(hints)
            or len({members.legal_key(h.signal.employer) for h in hints})!=len(hints)):
        raise ValueError('invalid plan')
    from src.search_intelligence import social_transport
    social_transport.require_ba()
    s = _Publisher()
    stages = Counter()
    homes = Counter()
    for h in hints:
        try:
            stage,proof = s.observe(h)
            stages[stage] += 1
            if proof:
                homes[registry.host_key(proof['home'])] += 1
        except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError,HTTPException,RecursionError):
            s.stop = s.stop or ('access_stop' if s.blocked else 'unresolved_response')
            stages['stopped'] += 1
            break
    return dict(selected=len(hints),attempted=sum(stages.values()),stages=dict(stages),calls=dict(s.calls),
                stop=s.stop,stopped_at=s.stage if s.stop else None,direct_link_hints=s.direct,
                distinct_homes=len(homes),shared_homes=sum(n>1 for n in homes.values()),
                bytes_read=s.reader.bytes_read,requests=s.reader.requests)
