"""Offline evidence contract for a direct employer. Not packaged or callable by the API.

A registry observation is a claim. Origin reviews and per-resource terms are
independent fixture inputs. No issuer, permission store or live adapter exists.
"""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re

from scripts import preview_policy_pilot as lab
from src.search_intelligence import social_members as members, social_registry as registry, social_market as market
from src.search_intelligence.social_discovery import Session, public
from src.search_intelligence.social_transport import Blocked, endpoint


@dataclass(frozen=True)
class Witness:
    # Reviewed ancestry includes the original producer and every intermediate
    # upstream record. Distinct dataset labels alone cannot populate this.
    channel: str
    observation: str
    ancestry: tuple
    legal_id: str
    name: str
    place: str


@dataclass(frozen=True)
class Claim:
    seed: tuple
    legal_id: str
    pool: str
    lineage: str
    evidence: str
    observed: datetime


@dataclass(frozen=True)
class Review:
    evidence: str
    reviewed_at: datetime
    purpose: str
    terms: tuple


def fingerprint(channel, row):
    return registry.digest(['observed-root-v1',channel,*row])


def qualify(db, pool, target, witnesses, now):
    """Resolve only an exact local placement. Output cannot authorize a request."""
    version = registry.pool_version(pool)[0]
    matches = [g for g in pool['groups'] if registry.lineage(g)==target]
    if (len(matches)!=1 or not members.permitted(db)
            or Path(db.execute('PRAGMA database_list').fetchone()[2]).name!='fixture.sqlite3'
            or db.execute('PRAGMA query_only').fetchone()!=(1,) or not db.in_transaction):
        raise Blocked('placement')
    # Rebuild the complete planning universe inside this read transaction.
    # A caller-selected subset must not conceal a second owner or a conflict.
    summary = members.daily.project(db,[])
    if summary is None and db.execute("SELECT 1 FROM sqlite_master WHERE name='directory_hint'").fetchone():
        raise Blocked('incomplete directory projection')
    current = market.research_pool(db,summary,now)
    if registry.pool_version(current)[0]!=version:
        raise Blocked('pool changed')
    report = registry.projection(db,current,summary,now)
    rows = [r for r in report['groups'] if r['lineage']==target]
    if (len(rows)!=1 or rows[0]['flags'] or report['ba_profiles']['conflicts']
            or rows[0]['prior_addresses'] or rows[0]['historical_digest_only']):
        raise Blocked('unresolved source conflict')
    group, = [g for g in current["groups"] if registry.lineage(g)==target]
    key = registry.atlas_key(group)
    if (not group['observations'] or not group['postal'] or not group['town']
            or any(o['conflict'] or o['origin']=='Directory' for o in group['observations'])
            or sum(g['label']==group['label'] for g in current['groups'])!=1):
        raise Blocked('ambiguous organization')
    if (not now.tzinfo or type(witnesses) is not tuple or len(witnesses)!=2
            or any(type(w) is not Witness for w in witnesses)
            or {w.channel for w in witnesses}!={'overture','osm'}):
        raise Blocked('independent reviews required')
    first,second = sorted(witnesses,key=lambda w:w.channel)
    identity = first.name,first.place,first.legal_id
    if (identity!=(second.name,second.place,second.legal_id)
            or not re.fullmatch(r'Amtsgericht [A-ZÄÖÜ][a-zäöüß-]{2,40} (?:HRB|VR) [1-9][0-9]{1,8}',first.legal_id)
            or first.place!=group['postal']+' '+group['town']
            or members.legal_key(first.name)!=group['label']
            or any(o['name']!=first.name for o in group['observations'])):
        raise Blocked('different legal identity')
    seen = {first.observation, second.observation}
    for w in (first,second):
        if (not registry.HEX.fullmatch(w.observation) or type(w.ancestry) is not tuple or not 1<=len(w.ancestry)<=12
                or any(not registry.HEX.fullmatch(a) for a in w.ancestry)
                or len(set(w.ancestry))!=len(w.ancestry) or seen.intersection(w.ancestry)):
            raise Blocked('unknown or dependent provenance')
        seen.update(w.ancestry)
    index = {}
    observed_times = []
    owners = set()
    domains = set()
    for channel in registry.SOURCES:
        for row in db.execute(f'SELECT version,placement,lineage,domain,url,grade,relation,release,licence,observed '
                              f'FROM registry_{channel} WHERE version=?',(version,)):
            _,placement,lineage,domain,url,grade,relation,release,licence,stamp = row
            owners.add((domain,placement,lineage))
            if placement!=key:
                continue
            if lineage!=target or (release,licence)!=registry.SOURCES[channel]:
                raise Blocked('different source')
            domains.add(domain)
            if channel in ('audit','wikidata') or not url:
                continue
            observed = datetime.fromisoformat(stamp)
            if (not observed.tzinfo or observed>now or observed.astimezone(now.tzinfo).date()!=now.date()
                    or registry.host_key(url)!=domain or grade!='literal_local'
                    or relation not in registry.ROLES[channel] or channel in index):
                raise Blocked('ambiguous or stale observation')
            observed_times.append(observed)
            index[channel] = fingerprint(channel,row),url
    if (len(domains)!=1 or any(d in domains and (p,l)!=(key,target) for d,p,l in owners)
            or any(index.get(w.channel,(None,))[0]!=w.observation for w in witnesses)
            or len({url for _,url in index.values()})!=1):
        raise Blocked('unbound or shared root')
    home = index[first.channel][1]
    if (not home.endswith('/') or not members.ROOT.fullmatch(home)
            or not members.prospective({(first.name,first.place):home})):
        raise Blocked('unsupported literal')
    evidence = registry.digest(['identity-v1',version,target,identity,home,
                                [[w.channel,w.observation,sorted(w.ancestry)] for w in (first,second)]])
    return Claim((first.name,first.place,home),first.legal_id,version,target,evidence,max(observed_times))


class _Documents:
    """Reuse production robots, canonical and challenge checks with in-memory replies only."""
    permit = Session.permit
    page = Session.page

    def __init__(self, fixture):
        self.fixture = fixture
        self.rules,self.member_vetoes,self.pages = {},{},{}
        self.stopped,self.denied = set(),set()

    def request(self,url,kind=None):
        policy = kind=='robots'
        r = self.fixture.responses.get(url)
        if (type(r) is not lab.Reply or r.status!=200 or r.locations!=()
                or kind not in (None,'robots')):
            raise Blocked('missing, refused or redirected resource')
        final,body = self.fixture._read(url,policy)
        if final!=url or not body:
            raise Blocked('incomplete evidence')
        return body.decode('utf-8')


def replay(db, pool, target, witnesses, review, responses, now, previous=None):
    """Evaluate technical readiness only. No registration, dispatch or persisted URL."""
    claim = qualify(db,pool,target,witnesses,now)
    if (type(review) is not Review
            or not now.tzinfo or not review.reviewed_at.tzinfo or review.reviewed_at>now
            or review.reviewed_at<claim.observed or review.reviewed_at.astimezone(now.tzinfo).date()!=now.date()
            or review.evidence!=claim.evidence or review.purpose!='offline-public-vacancy-read-v1'):
        raise Blocked('scope review required')
    name,place,home = claim.seed
    host = public(home)
    fixture = lab.FixtureReader(home,now.date(),review.terms,responses)
    if any(sum(type(t) is lab.Review and t.url==url and t.permitted is True
               and t.day==now.date() and t.purpose==purpose for t in review.terms)!=1
           for url,purpose in ((home,'public-vacancy-read'),(home+'robots.txt','robots'))):
        raise Blocked('root terms missing')
    docs = _Documents(fixture)
    root = members.observe(docs,home)
    # Strict direct-first-party subset. Neither an ATS tenant nor a redirect
    # can borrow the root's legal decision. The path must come from the root.
    legal = [u for u,v in root.links.items() if v.casefold() in ('impressum','imprint')]
    boards = [u for u,v in root.links.items() if re.search('stellen|jobs|karriere',v,re.I)]
    if (len(re.findall(r'<h1\b',root.source,re.I))!=1 or root.title!=name or len(legal)!=1 or len(boards)!=1
            or any(public(u)!=host for u in legal+boards)
            or not members.LEGAL.fullmatch(endpoint(legal[0]).path)
            or not members.BOARD.fullmatch(endpoint(boards[0]).path)
            or endpoint(boards[0]).path.strip('/').count('/')):
        raise Blocked('unbound delegation')
    imprint = members.observe(docs,legal[0])
    address = name+' · '+place
    if (len(re.findall(r'<address\b',imprint.source,re.I))!=1
            or len(re.findall(r'<h1\b',imprint.source,re.I))!=1 or imprint.title!='Impressum' or members.visible(imprint.source)!=
            ('Impressum '+address+' '+claim.legal_id).casefold()
            or re.findall(r'<address>([^<>]+)</address>',imprint.source)!=[address]
            or any(not re.search(r'</body>\s*</html>\s*\Z',p.source,re.I) for p in (root,imprint))
            or any(re.search(r'<!--|<(?:script|style|template|noscript)\b|<[^>]*\s(?:hidden|style|aria-hidden)\b',
                             p.source,re.I) for p in (root,imprint))):
        raise Blocked('legal block')
    # Resolve the single board using fresh observed links, then pin that
    # in-memory route for the detail pass. No model or URL supplied by a model.
    recipe,_ = members.routes(docs,claim.seed,[],None)
    if (recipe['entry']!=boards[0] or recipe['board']!=boards[0] or recipe['imprint']!=legal[0]
            or not members.valid_recipe(claim.seed,recipe)):
        raise Blocked('different route')
    scope = registry.digest(['direct-employer-v1',claim.seed,claim.legal_id,claim.lineage,recipe])
    if previous is not None and previous!=scope:
        raise Blocked('different recipe or tenant')
    _,jobs,complete,_ = members.check(docs,claim.seed,now.date(),[],saved=recipe)
    if not jobs or not all(j['postal']+' '+j['city']==place and
                           members.current_item(j,k,recipe,now.date()) for k,j in jobs.items()):
        raise Blocked('no current local proof')
    return dict(schema=1,scope=scope,pool=claim.pool,review=claim.evidence,
                proof=registry.digest([claim.evidence,scope,now.isoformat(),jobs]),
                observed=len(jobs),complete=complete,fixture_reads=fixture.requests,
                registered=False,live_access=False)
