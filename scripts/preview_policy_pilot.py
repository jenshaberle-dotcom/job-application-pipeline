"""Local Preview policy experiment. No socket, file, model or live Session interface.

Only controlled in-memory observations, never shipped. Protocol decisions
are separate from the Preview veto and a positive review of the intended use.
"""
from dataclasses import dataclass
from datetime import date
from ipaddress import ip_address
import re
from urllib.parse import urljoin

from src.search_intelligence import social_members as members
from src.search_intelligence.social_transport import Blocked, endpoint
from src.search_intelligence.social_documents import BoardPage
from src.search_intelligence.social_discovery import public

TOKEN = 'jap-classic'
ROBOTS = '/robots.txt'
POLICY_LIMIT = 500 * 1024
UNRESERVED = b'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~'


def octets(text, *, pattern=False):
    """One comparison unit per octet. Encoded reserved delimiters stay distinct."""
    if not text.startswith('/') or len(text)>4096 or re.search(r'[\x00-\x20\x7f\\#]',text):
        raise Blocked('invalid path')
    data = text.encode('utf-8')
    result = []
    i = 0
    while i<len(data):
        b = data[i]
        i += 1
        if b==37:
            pair = data[i:i+2]
            if not re.fullmatch(b'[0-9A-Fa-f]{2}',pair):
                raise Blocked('invalid encoding')
            b = int(pair,16)
            i += 2
            if b not in UNRESERVED:
                b += 256
        elif b>=128 or (not pattern and b in (36,42)):
            b += 256
        result.append(b)
    return tuple(result)


def matches(rule,path):
    """Anchored prefix glob. Search literal chunks without a user-supplied regex."""
    exact = rule[-1]==36
    if exact:
        rule=rule[:-1]
    chunks=[[]]
    for unit in rule:
        if unit==42:
            chunks.append([])
        else:
            chunks[-1].append(unit)
    def pack(seq):
        return ''.join(map(chr,seq))
    text=pack(path)
    first=pack(chunks[0])
    if len(chunks)==1:
        return text==first if exact else text.startswith(first)
    if not text.startswith(first):
        return False
    start=len(first)
    for part in chunks[1:-1]:
        index=text.find(pack(part),start)
        if index<0:
            return False
        start=index+len(part)
    last=pack(chunks[-1])
    return text.endswith(last,start) if exact else last in text[start:]


@dataclass(frozen=True)
class Decision:
    protocol: str
    veto: bool


def evaluate(raw,path):
    """RFC 9309 section 2.2 for the fixed JAP-Classic product token.

    Keep valid rules even when the local veto rejects a malformed file.
    Unsupported extensions other than sitemap are not silently trusted.
    """
    if type(raw) is not bytes or len(raw)>POLICY_LIMIT:
        raise Blocked('policy size')
    try:
        body=raw.decode('utf-8-sig')
    except UnicodeError as exc:
        raise Blocked('policy encoding') from exc
    groups=[]
    agents=set()
    rules=[]
    has_rule=False
    uncertain=False
    for line in re.split(r'\r\n?|\n',body):
        field=line.partition('#')[0].strip(' \t')
        if not field:
            continue
        key,sep,value=field.partition(':')
        key=key.strip(' \t').lower()
        value=value.strip(' \t')
        if not sep:
            uncertain=True
        elif key=='user-agent':
            if has_rule:
                groups.append((agents,rules))
                agents,rules,has_rule=set(),[],False
            if not re.fullmatch(r'\*|[A-Za-z_-]+',value):
                uncertain=True
            else:
                agents.add(value.lower())
        elif key in ('allow','disallow'):
            has_rule=True
            if not agents:
                uncertain=True
            if not value:
                continue
            try:
                rule=octets(value,pattern=True)
                if 36 in rule[:-1]:
                    raise Blocked('ambiguous anchor')
                rules.append((key,rule))
            except Blocked:
                uncertain=True
        elif key=='sitemap':
            # Inert metadata, never a discovery source.
            if not re.fullmatch(r'https?://[^\s\x00-\x1f\x7f]+',value):
                uncertain=True
        else:
            # Includes crawl-delay and request-rate, even on malformed groups.
            uncertain=True
    groups.append((agents,rules))
    if not any(a for a,_ in groups):
        uncertain=True
    selected=TOKEN if any(TOKEN in a for a,_ in groups) else '*'
    target=octets(path)
    hits=[(key,pattern) for names,entries in groups if selected in names
          for key,pattern in entries if matches(pattern,target)]
    if path==ROBOTS or not hits:
        return Decision('implicit',uncertain)
    longest=max(len(pattern) for _,pattern in hits)
    winners={(k,p) for k,p in hits if len(p)==longest}
    winner='allow' if any(k=='allow' for k,_ in winners) else 'disallow'
    # RFC preference for an equivalent Allow never cancels a local safety veto.
    return Decision(winner,uncertain or any(k=='disallow' for k,_ in hits))


def _check_inert_root(page):
    """Accept only an explicit, passive subset with a second literal link view.

    No HTML error recovery, rewriting, URL repair or network calls. This is
    deliberately narrower than the parent HTMLParser's accepted language.
    """
    root=page.url
    raw=page.source.strip(' \t\r\n')
    if (not members.ROOT.fullmatch(root) or not root.endswith('/')
            or page.og not in ([],[root]) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]',raw)
            or not raw.startswith('<html><head>') or not raw.endswith('</body></html>')):
        raise Blocked('ambiguous root document')
    head,sep,body=raw[len('<html><head>'):-len('</body></html>')].partition('</head><body>')
    if (not sep or any(c.isspace() and c not in ' \t\n\r' for c in raw)):
        raise Blocked('incomplete root structure')
    allowed={page.literal_base,f'<link rel="canonical" href="{root}">',
             f'<meta property="og:url" content="{root}">'}
    seen=set()
    while head.strip():
        head=head.lstrip()
        token=next((v for v in allowed if head.startswith(v)),None)
        if not token:
            title=re.match(r'<title>[^<>&]{1,200}</title>',head)
            if not title or 'title' in seen:
                raise Blocked('ambiguous root head')
            seen.add('title')
            head=head[title.end():]
        else:
            if token in seen:
                raise Blocked('duplicate head field')
            seen.add(token)
            head=head[len(token):]
    if page.literal_base not in seen or len(seen-{'title'})!=2+len(page.og):
        raise Blocked('missing root identity')

    # Permit simple text links only. Compare their observed names, order and
    # destinations against the parent's URL resolution without rewriting HTML.
    links={}
    stack=[]
    heading=None
    for token in re.finditer(r'<a href="([^"<>]{1,250})">([^<>&]{1,160})</a>|'
                             r'<h1>([^<>&]{1,160})</h1>|'
                             r'<(/?)(nav|main|header|footer|div|section)>|\s+|.',body,re.S):
        href,label,title,close,tag=token.groups()
        if tag:
            if close:
                if not stack or stack.pop()!=tag:
                    raise Blocked('unbalanced container')
            elif len(stack)>=12 or tag in stack and tag!='div':
                raise Blocked('ambiguous container')
            else:
                stack.append(tag)
        elif title and heading is None:
            heading=title
        elif href:
            path=href.removeprefix(root)
            if (not re.fullmatch(r'/?[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*/?',path)
                    or not label.strip() or href.startswith(root+'/')):
                raise Blocked('ambiguous root link')
            dest=root+path.lstrip('/')
            if dest in links or urljoin(root,href)!=dest or urljoin(page.base,href)!=dest:
                raise Blocked('ambiguous root destination')
            links[dest]=' '.join(label.split())
        elif not token[0].isspace():
            raise Blocked('unsupported root markup')
    if (stack or list(links.items())!=list(page.links.items())
            or (heading or '')!=page.title or not links):
        raise Blocked('different root interpretation')


class RootTrial:
    """One isolated fixture comparison. Never a reader or a source of URLs."""
    def __init__(self,seed):
        self.name,self.place,self.home=seed
        self.pending=None

    def __call__(self,url,body):
        if self.pending is not None:
            if url!=self.pending:
                raise Blocked('legal observation required')
            legal=BoardPage(url,body)
            expected=(f'<html><head><link rel="canonical" href="{url}"></head><body>'
                      f'<h1>Impressum</h1><address>{self.name} · {self.place}</address></body></html>')
            if body!=expected or legal.title!='Impressum' or legal.canonical_refs!=[url]:
                raise Blocked('ambiguous legal identity')
            self.pending=None
            return legal
        if url!=self.home:
            return BoardPage(url,body)
        page=PilotPage(url,body)
        if page.base:
            legal=[u for u,t in page.links.items() if t.casefold() in ('impressum','imprint')]
            if (page.title!=self.name or len(legal)!=1 or public(legal[0])!=public(url)
                    or not members.LEGAL.fullmatch(endpoint(legal[0]).path)):
                raise Blocked('unbound landing')
            self.pending=legal[0]
        return page


class PilotPage(BoardPage):
    """An inert single root base is the sole variation from BoardPage."""
    def __init__(self,url,body):
        self.base=None
        self.head=self.head_seen=self.body_seen=False
        self.references=[]
        super().__init__(url,body)
        if (self.challenge or self.frames or self.canonicals!=[url] or self.canonical_refs!=[url]
                or self.og not in ([],[url],[url.rstrip('/')])):
            raise Blocked('page identity')
        if len(re.findall(r'<\s*base\b',body,re.I))!=int(self.base is not None):
            raise Blocked('ambiguous base')
        if self.base:
            _check_inert_root(self)
            if self.head or not self.body_seen:
                raise Blocked('incomplete document')
            if any(urljoin(url,v)!=urljoin(self.base,v) for v in self.references):
                raise Blocked('changed link resolution')

    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if len(a)!=len(attrs):
            raise Blocked('duplicate attributes')
        if tag=='head':
            if self.head_seen or self.body_seen:
                raise Blocked('duplicate head')
            self.head=self.head_seen=True
        if tag=='body':
            if self.head:
                raise Blocked('unclosed head')
            self.body_seen=True
        if tag=='base':
            literal=re.fullmatch(r'''(?i)<base\s+href\s*=\s*(["'])([^"']+)\1\s*/?>''',self.get_starttag_text())
            if (self.base is not None or not self.head or self.skip or self.body_seen
                    or endpoint(self.url).path!='/' or attrs!=[('href',self.url)]
                    or not literal or literal[2]!=self.url):
                raise Blocked('non-inert base')
            self.literal_base=self.get_starttag_text()
            self.base=self.url
            return
        if (tag in ('iframe','frame','frameset','object','embed','form')
                or tag=='meta' and (a.get('http-equiv') or '').strip().lower()=='refresh'
                or tag=='input' and (a.get('type') or '').strip().lower()=='password'
                or any(re.search(r'captcha|challenge-platform',v or '',re.I)
                       for k,v in attrs if k in ('id','class','src'))):
            raise Blocked('active page or challenge')
        for k,v in attrs:
            if k in ('href','src','action','formaction','poster'):
                if v is None or '\\' in v or re.search(r'[\x00-\x1f\x7f]',v):
                    raise Blocked('ambiguous reference')
                self.references.append(v)
        super().handle_starttag(tag,attrs)

    def handle_endtag(self,tag):
        if tag=='head':
            self.head=False
        super().handle_endtag(tag)

    def handle_data(self,data):
        super().handle_data(data)
        if not self.skip and re.search(r'\b(?:login required|please sign in|bitte anmelden|zugriff verweigert)\b',data,re.I):
            raise Blocked('login or restriction')


@dataclass(frozen=True)
class Review:
    """Synthetic independent terms evidence for one exact resource."""
    day: date
    url: str
    purpose: str
    permitted: bool


@dataclass(frozen=True)
class Reply:
    status: int
    answers: tuple
    peer: str
    tls_name: str
    certificate_ok: bool
    mime: str
    body: bytes
    locations: tuple=()
    elapsed: float=0.1
    # Any rate, authentication, policy or navigation header is a stop here.
    controls: tuple=()
    complete: bool=True


def check_transport(host,r):
    if (type(r) is not Reply or type(r.answers) is not tuple or not r.answers
            or r.peer not in r.answers or r.tls_name!=host or r.certificate_ok is not True):
        raise Blocked('unverified peer')
    for raw in r.answers:
        if type(raw) is not str or '%' in raw:
            raise Blocked('address')
        try:
            ip=ip_address(raw)
        except ValueError as exc:
            raise Blocked('address') from exc
        if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local
                or ip.version==6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo)):
            raise Blocked('non-public address')


def redirect(source,locations,policy):
    """One ordinary HTTPS hop, never resolve against another authority."""
    if type(locations) is not tuple or len(locations)!=1 or type(locations[0]) is not str:
        raise Blocked('ambiguous redirect')
    start=endpoint(source)
    raw=locations[0]
    origin='https://'+start.hostname
    target=origin+raw if raw.startswith('/') else raw
    final=endpoint(target)
    if (final.hostname!=start.hostname or target!=origin+final.path or target==source
            or len(target)>254 or not re.fullmatch(r'/[A-Za-z0-9_./-]+',final.path)
            or any(segment in ('.','..') for segment in final.path.split('/'))):
        raise Blocked('redirect scope')
    if policy:
        if start.path!=ROBOTS or final.path not in ('/robots/robots.txt','/robots.txt/'):
            raise Blocked('policy redirect scope')
    else:
        public(target)
        if not (start.path=='/' and final.path in ('/de/','/startseite/')
                or re.fullmatch('/(impressum|imprint|karriere|jobs|stellenangebote)',start.path)
                and final.path==start.path+'/'):
            raise Blocked('page redirect scope')
    return target


class FixtureReader:
    """One simulated origin. No network adapter, callback or live settings."""
    def __init__(self,home,day,reviews,responses):
        if (type(responses) is not dict or type(reviews) is not tuple or type(day) is not date
                or not re.fullmatch(r'https://(?:www\.)?[a-z0-9][a-z0-9-]{1,60}\.de/',home)):
            raise Blocked('fixture scope')
        self.host=public(home)
        self.day=day
        self.reviews=reviews
        self.responses=responses.copy()
        self.observed={home}
        self.pages={}
        self.attempts=[]
        self.policy=None
        self.stop=None
        self.missing=False
        self.stopped=False
        self.bytes_read=0
        self.clock=0.0
        self.last=-1.0
        self.hop=None
        self.redirected=False
        self.requests=0
        self.decisions=[]

    def _read(self,url,policy):
        purpose='robots' if policy else 'public-vacancy-read'
        reviews=[x for x in self.reviews if type(x) is Review and x.url==url]
        if (len(reviews)!=1 or reviews[0].day!=self.day or reviews[0].purpose!=purpose
                or reviews[0].permitted is not True):
            raise Blocked('independent terms review required')
        if endpoint(url).hostname!=self.host or self.stopped or self.requests>=14:
            raise Blocked('scope or budget')
        self.clock=max(self.clock,self.last+1)
        self.last=self.clock
        if self.clock>=40 or self.bytes_read>=4_000_000:
            raise Blocked('budget')
        self.attempts.append((self.host,'robots' if policy else 'page'))
        self.requests+=1
        r=self.responses.get(url)
        if r is None:
            raise Blocked('missing response',fact='UNREACHABLE')
        check_transport(self.host,r)
        if (type(r.elapsed) not in (int,float) or not 0<=r.elapsed<=4
                or type(r.body) is not bytes or len(r.body)>(POLICY_LIMIT if policy else 1_000_000)):
            raise Blocked('timeout or size',fact='TRANSPORT_LIMIT')
        self.clock+=r.elapsed
        self.bytes_read+=len(r.body)
        if self.clock>40 or self.bytes_read>4_000_000:
            raise Blocked('budget')
        if r.complete is not True:
            raise Blocked('incomplete transfer')
        if r.controls!=():
            raise Blocked('additional response constraints')
        if type(r.status) is not int or r.status not in (200,301,302,307,308,404,410):
            code=r.status if type(r.status) is int else None
            fact=('RESTRICTED' if code in (401,403,407,429,451) else
                  'UNREACHABLE' if code and 500<=code<600 else 'UNKNOWN')
            raise Blocked('HTTP stop',fact=fact,status=code)
        if re.search(rb'captcha|verify you are human|access denied|login required|<form\b|<input\b[^>]*password',r.body,re.I):
            raise Blocked('access barrier',fact='CHALLENGE')
        if r.status in (301,302,307,308):
            if self.redirected:
                raise Blocked('second redirect')
            self.redirected=True
            target=redirect(url,r.locations,policy)
            if not policy:
                self._permit(target)
            final,content=self._read(target,policy)
            if not policy:
                self.hop=(url,r.status,final)
            return final,content
        if r.locations!=():
            raise Blocked('ambiguous response')
        if policy and r.status in (404,410) and not self.redirected:
            if r.body.strip().lower() not in (b'',b'not found',b'gone'):
                raise Blocked('ambiguous missing policy')
            self.decisions.append(('missing',r.status))
            self.missing=True
            return url,None
        if r.status!=200 or r.mime!=('text/plain' if policy else 'text/html'):
            raise Blocked('response status or type')
        return url,r.body

    def _permit(self,url):
        if public(url)!=self.host or not endpoint(url).path or '?' in url:
            raise Blocked('host or path')
        if self.policy is None and not self.missing:
            raise Blocked('no policy decision')
        if self.policy is not None:
            outcome=evaluate(self.policy,endpoint(url).path)
            self.decisions.append((outcome.protocol,outcome.veto))
            if outcome.veto:
                fact='DISALLOWED' if outcome.protocol=='disallow' else 'POLICY_UNCERTAIN'
                raise Blocked('policy veto',fact=fact)

    def page(self,url):
        if self.stopped or url not in self.observed or public(url)!=self.host:
            raise Blocked('not observed')
        if url in self.pages:
            return self.pages[url]
        try:
            if not self.requests:
                _,self.policy=self._read('https://'+self.host+ROBOTS,True)
            self._permit(url)
            final,body=self._read(url,False)
            page=PilotPage(final,body.decode('utf-8'))
            self.observed.update(page.links)
            self.pages[url]=page
            if final!=url:
                # Record the document under the effective URL without rewriting
                # its canonical, relative references or the directory seed.
                self.observed.add(final)
                self.pages[final]=page
            return page
        except (Blocked,ValueError,TypeError) as exc:
            self.stopped=True
            self.stop=(getattr(exc,'fact',None) or 'UNKNOWN',getattr(exc,'status',None))
            if isinstance(exc,Blocked):
                raise
            raise Blocked('malformed observation') from exc


@dataclass(frozen=True)
class Landing:
    """A result of this replay only. Never an input to a later request."""
    seed: tuple
    origin: str
    status: int
    effective: str
    canonical: str
    imprint: str


def bind_landing(reader,seed,directory):
    """Check one fresh, first-party root to /de/ observation on synthetic fixtures.

    An HTTP hop connects two URLs, not two legal entities. Demand independent
    directory uniqueness, a single named landing and one explicit legal block.
    No aliasing of the board, imprint, vacancy or structured sameAs is allowed.
    """
    if (type(reader) is not FixtureReader or reader.requests or reader.stopped
            or type(directory) is not dict or type(seed) is not tuple or len(seed)!=3):
        raise Blocked('fresh offline directory observation required')
    try:
        if (not all(type(x) is str for x in seed)
                or any(type(k) is not tuple or len(k)!=2 or type(v) is not str
                       or any(type(field) is not str for field in k) for k,v in directory.items())):
            raise Blocked('invalid directory data')
        return _verify_landing(reader,seed,directory)
    except (Blocked,ValueError,TypeError) as exc:
        reader.stopped=True
        if reader.stop is None:
            reader.stop=('IDENTITY',None)
        if isinstance(exc,Blocked):
            raise
        raise Blocked('invalid directory evidence') from exc


def _verify_landing(reader,seed,directory):
    eligible,_,_,_,_=members.plan(directory,{},reader.day.isoformat())
    if eligible.get(members.key_for(seed))!=seed:
        raise Blocked('ambiguous directory identity')
    name,place,home=seed
    origin=home.rstrip('/')+'/'
    if reader.observed!={origin} or reader.pages or reader.hop is not None:
        raise Blocked('unbound root')
    landing=reader.page(origin)
    if (reader.hop not in ((origin,301,landing.url),(origin,308,landing.url))
            or landing.url!=origin+'de/' or public(landing.url)!=reader.host
            or reader.missing or reader.policy is None):
        raise Blocked('unproven directory hop')
    page=members.observe(reader,landing.url)
    if (page.title.strip()!=name or len(re.findall(r'<h1\b',page.source,re.I))!=1
            or page.og not in ([],[page.url]) or page.canonical_refs!=[page.url]):
        raise Blocked('landing identity')
    # Keep the pilot on a single explicitly named organization. Reject
    # tenant-prefixed first-party boards, even when the hostname matches.
    for link,label in page.links.items():
        if re.fullmatch(r'(?:alle |aktuelle )?(?:jobs(?: & karriere)?|karriere|stellenangebote|stellenausschreibungen|stellenmarkt|offene stellen)',label,re.I):
            if (public(link)!=reader.host or not re.fullmatch(
                    r'/(?:de/)?(?:jobs|karriere|stellenangebote|stellenausschreibungen|stellenmarkt|offene-stellen)/?',
                    endpoint(link).path)):
                raise Blocked('unbound directory board')
    legal=[u for u,t in page.links.items() if t.casefold() in ('imprint','impressum')]
    if (len(legal)!=1 or public(legal[0])!=reader.host
            or not members.LEGAL.fullmatch(endpoint(legal[0]).path)):
        raise Blocked('legal link')
    imprint=members.observe(reader,legal[0])
    # Avoid a substring match across tenants or unrelated address records.
    blocks=re.findall(r'<address>\s*([^<>]+?)\s*</address>',imprint.source,re.I)
    for doc in (page,imprint):
        if ('<!--' in doc.source or not re.search(r'</body>\s*</html>\s*\Z',doc.source,re.I)
                or re.search(r'<(?:script|style|template|noscript)\b|<[^>]*\s(?:hidden|style|aria-hidden)\b',
                             doc.source,re.I)):
            raise Blocked('ambiguous identity markup')
    address=name+' · '+place
    if (blocks!=[address] or len(re.findall(r'<address\b',imprint.source,re.I))!=1
            or imprint.title.strip().casefold() not in ('impressum','imprint')
            or members.visible(imprint.source)!=(imprint.title.strip()+' '+address).casefold()):
        raise Blocked('ambiguous tenant')
    return Landing(seed,origin,reader.hop[1],page.url,page.canonical_refs[0],imprint.url)
