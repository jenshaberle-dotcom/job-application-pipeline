"""Isolated read-only observation for QA, outside the release and scheduling path.

No registration, database access, autonomous retries, desktop handoff or production import.
A partial observation can corroborate one advert, never an entire portal inventory.
"""
from datetime import date, datetime
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin
import json
import re

from src.search_intelligence import social_daily as daily
from src.search_intelligence.social_discovery import candidate, public
from src.search_intelligence.social_documents import BoardPage
from src.search_intelligence.social_routes import visible
from src.search_intelligence.social_transport import Blocked, endpoint

ROOT = re.compile(r'https://(?:www\.)?[a-z0-9][a-z0-9-]{1,60}\.de/?')
PORTAL = re.compile(r'/(?:karriere|jobs|arbeiten-bei-uns)/?')
BOARD = re.compile(r'/(?:[a-z-]+/)?(?:alle-)?(?:stellenangebote|jobs|stellenmarkt|offene-stellen)/?')
LEGAL = re.compile(r'/(?:impressum|imprint)/?')
DATE = r'\d\d\.\d\d\.20\d\d'
ROLE = re.compile(r'erzieher|sozialarbeit|sozialpädagog|jugendhilfe|pädagogische fachkraft',re.I)
DENY = re.compile(r'abgelaufen|bereits besetzt|nicht mehr (?:verfügbar|aktuell|vakant)|'
                  r'bewerbungsschluss|bewerbungsfrist|bewerben sie sich bis|initiativbewerbung',re.I)
LIMIT = 3


def normalize(link):
    base, sep, fragment = link.partition('#')
    if sep and not re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,32}',fragment):
        return ''
    return base if candidate(base) and len(base)<254 else ''


def observe(s,url):
    public(url)
    page = s.page(url)
    parsed = BoardPage(url,page.source)
    if parsed.frames or parsed.canonical_refs!=[url] or parsed.og not in ([],[url],[url.rstrip('/')]):
        raise Blocked('ambiguous page')
    return parsed


def routes(s,seed,trace,saved):
    name,place,home = seed
    if not ROOT.fullmatch(home) or not daily.clean(name):
        raise ValueError('directory')
    home = home.rstrip('/')+'/'
    root = public(home)
    hosts = {root,'jobs.'+root.removeprefix('www.'),'karriere.'+root.removeprefix('www.')}
    first = observe(s,home)
    imprint, = [u for u,v in first.links.items() if candidate(u)==root and LEGAL.fullmatch(endpoint(u).path)
                and v.casefold() in ('impressum','imprint')]
    if saved and imprint!=saved['imprint']:
        raise ValueError('imprint changed')
    legal = observe(s,imprint)
    info = visible(legal.source)
    if (legal.title.strip().casefold() not in ('impressum','imprint')
            or not re.search(r'(?<!\w)'+re.escape(name.casefold())+r'(?!\w)',info)
            or not re.search(r'(?<!\w)'+re.escape(place.casefold())+r'(?!\w)',info)):
        raise ValueError('imprint mismatch')
    choices = {}
    for raw,label in first.links.items():
        u = normalize(raw)
        if not u or endpoint(u).hostname not in hosts:
            continue
        path = endpoint(u).path
        if ((PORTAL.fullmatch(path) or BOARD.fullmatch(path) or path=='/' and public(u)!=root)
                and re.fullmatch(r'(?:alle |aktuelle )?(?:jobs(?: & karriere)?|karriere|stellenangebote|stellenmarkt|offene stellen)',label,re.I)):
            choices[u] = label
    if not choices or len(choices)>5:
        raise ValueError('no route')
    if saved:
        entry = saved['entry']
        if entry not in choices:
            raise ValueError('route changed')
    else:
        entry = daily.rank(list(choices),list(choices.values()),trace,'Karriere')[0]
    page = observe(s,entry)
    if imprint not in page.links:
        raise ValueError('missing delegation')
    board = entry
    if not BOARD.fullmatch(endpoint(entry).path) or not re.search(r'stellenangebote|offene stellen|stellenmarkt',page.title,re.I):
        board, = {normalize(u) for u,t in page.links.items()
                  if normalize(u) and candidate(normalize(u))==public(entry)
                  and BOARD.fullmatch(endpoint(normalize(u)).path)
                  and re.search(r'stellenangebote|offene stellen|alle jobs',t,re.I)}
    recipe = dict(version=1,imprint=imprint,entry=entry,board=board)
    if saved and recipe!=saved:
        raise ValueError('recipe changed')
    listing = page if board==entry else observe(s,board)
    if (imprint not in listing.links or
            not re.fullmatch(r'(?:[1-9]\d* |alle |aktuelle )?(?:stellenangebote|offene stellen|stellenmarkt|jobs)',listing.title.strip(),re.I)):
        raise ValueError('board identity')
    return recipe,listing


class Fields(HTMLParser):
    """Extract one explicit JobPosting microdata scope, never unrelated page attributes."""
    def __init__(self,body):
        super().__init__()
        self.values = {}
        self.stack = []
        self.found = False
        self.feed(body)
        self.close()
        if self.stack or not self.found:
            raise ValueError('missing posting')

    def handle_starttag(self,tag,attrs):
        a = dict(attrs)
        schema = (a.get('itemtype') or '').removeprefix('https://schema.org/')
        if not self.stack and schema!='JobPosting':
            return
        if len(a)!=len(attrs) or 'itemref' in a or tag not in ('div','span'):
            raise ValueError('ambiguous structure')
        if not self.stack:
            if self.found or 'itemscope' not in a:
                raise ValueError('duplicate posting')
            self.found = True
            self.stack.append((tag,''))
            return
        prop = a['itemprop']
        key = self.stack[-1][1]+prop
        group = {'hiringOrganization':'Organization','jobLocation':'Place','jobLocation.address':'PostalAddress'}
        if schema!=group.get(key,'') or ('itemscope' in a)!=(key in group) or key in self.values:
            raise ValueError('ambiguous field')
        self.values[key] = ''
        self.stack.append((tag,key+('.' if key in group else '')))

    def handle_data(self,data):
        if self.stack and self.stack[-1][1] in self.values:
            self.values[self.stack[-1][1]] += data

    def handle_endtag(self,tag):
        if self.stack and self.stack.pop()[0]!=tag:
            raise ValueError('unbalanced scope')


def cards(board):
    """Visible title anchors followed by a local description paragraph."""
    result = {}
    host = public(board.url)
    for m in re.finditer(r'<a\b[^>]{0,900}\bhref="([^"]{1,320})"[^>]*>([^<>]{6,160})</a>\s*(?:</>\s*)?<p\b[^>]*>([^<>]{1,600})</p>',board.source,re.I):
        raw = urljoin(board.url,unescape(m[1]))
        u = normalize(raw)
        label = ' '.join(unescape(m[2]).split())
        if (not u or raw not in board.links or board.links[raw]!=label or candidate(u)!=host
                or len(endpoint(u).path)<15 or not re.search(r'\([mwd/]+\)',label,re.I)):
            continue
        if u in result:
            raise ValueError('duplicate route')
        result[u]=(label,visible(m[3]))
    return result


def detail(page,name,recipe,title,teaser,today):
    if (page.jobs or page.title.strip()!=title or recipe['imprint'] not in page.links
            or recipe['board'] not in {normalize(k) for k in page.links}):
        raise ValueError('heading or return link')
    data = Fields(page.source).values
    addr = 'jobLocation.address.'
    city,code = data[addr+'addressLocality'].strip(),data[addr+'postalCode'].strip()
    posted = date.fromisoformat(data['datePosted'].strip())
    days = (today-posted).days
    text = visible(page.source)
    starts = set(re.findall(r'\b(?:zum|ab) ('+DATE+r')\b',teaser))
    start, = starts
    # With no explicit closing date require a current full list link, recent
    # publication and independently repeated future start. Never infer a deadline.
    if (data['title'].strip()!=title or data['hiringOrganization.name'].strip()!=name
            or data['hiringOrganization.sameAs'].strip()!='https://'+public(page.url)+'/'
            or data[addr+'addressCountry'].strip() not in ('Deutschland','DE')
            or code not in daily.land.postal_codes(city).split()
            or not re.search(r'\bin '+re.escape(city.casefold())+r'\b',teaser)
            or not re.search(r'\bin '+re.escape(city.casefold())+r'\b',text)
            or not 0<=days<=30 or 'validThrough' in data or DENY.search(text+' '+teaser)
            or datetime.strptime(start,'%d.%m.%Y').date()<=today
            or set(re.findall(r'\b(?:zum|ab) ('+DATE+r')\b',text))!=starts
            or not re.search(r'\b(?:suchen|sucht|gesucht)\b',text) or not ROLE.search(title)):
        raise ValueError('posting conflict')
    number = sha256((page.url+'\n'+posted.isoformat()).encode()).hexdigest()
    return dict(number=number,title=title,city=city,postal=code,posted=posted.isoformat(),start=start,
                url=page.url,hash=sha256((teaser+'\n'+json.dumps(data,sort_keys=True)).encode()).hexdigest())


def prospective(rows):
    # Start in the smaller regional market. Never visit a domain attributed to
    # several organizations or derive an address from an employer name.
    from collections import Counter
    counts = Counter(h.rstrip('/') for h in rows.values())
    result = [(n,p,h) for (n,p),h in rows.items() if ROOT.fullmatch(h) and counts[h.rstrip('/')]==1
              and daily.clean(n) and re.search(r' (?:g?gmbh|e\. ?v\.|stiftung)$',n,re.I)]
    return sorted(result,key=lambda x:(x[1][6:] not in daily.land.SCHAUMBURG,
                                     not x[0].casefold().endswith('gmbh'),x[0]))


def check(session,seed,today,trace,saved=None,only=None):
    recipe,board = routes(session,seed,trace,saved)
    links = cards(board)
    candidates = [u for u,(t,desc) in links.items() if ROLE.search(t) and re.search(DATE,desc)]
    if only:
        if only not in candidates:
            raise ValueError('not listed')
        candidates = [only]
    elif not saved:
        candidates = daily.rank(candidates[:5],[links[u][0].replace(':',' ') for u in candidates[:5]],trace,'Stellenwahl')+candidates[5:]
    proofs = {}
    for u in candidates[:LIMIT]:
        page = observe(session,u)
        try:
            proof = detail(page,seed[0],recipe,*links[u],today)
        except (ValueError,KeyError,TypeError,AttributeError):
            continue
        proofs[proof['number']] = proof
    # A partial list can prove an individual posting, never absence or a delta.
    all_links = {normalize(k) for k,v in board.links.items() if re.search(r'\([mwd/]+\)',v,re.I)}
    count = re.fullmatch(r'([1-9]\d*) (?:offene )?Stellenangebote',board.title.strip(),re.I)
    empty = not links and not all_links and not board.jobs and daily.empty_list(board)
    full = bool(empty or (count and int(count[1])==len(proofs)==len(links)
            and set(links)==all_links and not re.search('rel="next"|mehr laden', board.source,re.I)))
    return recipe if proofs or saved else None,proofs,full,len(links)

from unittest import TestCase
from unittest.mock import Mock, patch
from src.search_intelligence import social_fit as fit

NAME = 'Beispielverein e. V.'
PLACE = '30165 Hannover'
HOME = 'https://www.beispielverein.de/'
PORT = 'https://karriere.beispielverein.de/'
LIST = PORT+'stellenangebote/'
IMPRINT = HOME+'impressum/'
JOB = PORT+'stellen/erzieher-gruppe-abc/'
TITLE = 'Erzieher (m/w/d)'
SEED = (NAME,PLACE,HOME)
TODAY = date(2026,12,31)


def anchor(url,label):
    return f'<a href="{url}">{label}</a>'


def wrap(url,title,content):
    return f'<link rel="canonical" href="{url}"><h1>{title}</h1>'+content


class ReadOnlyObservation(TestCase):
    def setUp(self):
        imprint = anchor(IMPRINT,'Impressum')
        board = anchor(LIST,'Alle Stellenangebote')
        advert = anchor(JOB+'#job',TITLE)+'<p>Für unser Team in Hannover zum 15.02.2027</p>'
        posting = f'''<div itemscope itemtype="https://schema.org/JobPosting">
        <span itemprop="title">{TITLE}</span>
        <span itemprop="hiringOrganization" itemscope itemtype="https://schema.org/Organization">
        <span itemprop="name">{NAME}</span><span itemprop="sameAs">{PORT}</span></span>
        <span itemprop="datePosted">2026-12-21</span>
        <span itemprop="jobLocation" itemscope itemtype="https://schema.org/Place">
        <span itemprop="address" itemscope itemtype="https://schema.org/PostalAddress">
        <span itemprop="addressLocality">Hannover</span><span itemprop="postalCode">30165</span>
        <span itemprop="addressCountry">DE</span></span></span></div>'''
        self.pages = {
            HOME:wrap(HOME,'Verein',imprint+anchor(PORT,'Karriere')+board),
            IMPRINT:wrap(IMPRINT,'Impressum',NAME+' · '+PLACE),
            PORT:wrap(PORT,'Karriere',imprint+board),
            LIST:wrap(LIST,'Alle Stellenangebote',imprint+advert),
            JOB:wrap(JOB,TITLE,imprint+board+posting+' Wir suchen in Hannover zum 15.02.2027.')}
        self.s = Mock()
        self.s.page.side_effect=lambda u:BoardPage(u,self.pages[u])
        self.trace = []
        self.real_choose = daily.research.choose_local
        self.choose = self.enterContext(patch.object(daily.research,'choose_local',return_value=1))

    def read(self,saved=None):
        return check(self.s,SEED,TODAY,self.trace,saved)

    def test_rank_and_replay_without_new_model_or_full_inventory_claim(self):
        recipe,proofs,complete,n=self.read()
        self.assertEqual((recipe['entry'],complete,n),(LIST,False,1))
        self.assertTrue(self.trace[0]['changed'])
        self.assertEqual(next(iter(proofs.values()))['url'],JOB)
        self.assertEqual(self.read(recipe)[1],proofs)
        self.choose.assert_called_once()
        self.assertNotIn(PORT,[x.args[0] for x in self.s.page.call_args_list])

    def test_bad_model_cannot_introduce_destination(self):
        self.choose.return_value='https://bad.invalid/'
        self.assertEqual(self.read()[0]['entry'],PORT)
        self.assertNotIn(self.choose.return_value,[x.args[0] for x in self.s.page.call_args_list])

    def test_changed_delegation_and_unobserved_recipe_stopped_before_request(self):
        recipe=self.read()[0]
        self.s.page.reset_mock()
        for changes in [dict(entry='https://evil.invalid/'),dict(board='https://evil.invalid/'),
                        dict(imprint='https://evil.invalid/'),dict(version=2)]:
            self.assertRaises(ValueError,self.read,dict(recipe,**changes))
        self.assertTrue(all(call.args[0] in self.pages for call in self.s.page.call_args_list))

    def test_disagreeing_employer_town_date_and_duplicate_metadata(self):
        original=self.pages[JOB]
        for old,new in [(NAME,'Fremdverein'),('30165','10115'),('2026-12-21','2026-10-01'),
                        ('2026-12-21','2027-01-01'),('15.02.2027','16.02.2027'),
                        ('Hannover','Lehrte'),('Wir suchen','Bereits besetzt'),
                        ('</div>','<span itemprop="datePosted">2026-12-21</span></div>'),
                        (f'>{PORT}<','>https://karriere.anderer.de/<')]:
            self.pages[JOB]=original.replace(old,new)
            recipe,items,complete,_=self.read()
            self.assertEqual((recipe,items,complete),(None,{},False),old)
        self.pages[JOB]=original
        self.pages[IMPRINT]=self.pages[IMPRINT].replace(PLACE,'30167 Hannover')
        self.assertRaises(ValueError,self.read)

    def test_duplicate_host_and_untrusted_destination(self):
        self.assertFalse(prospective({(NAME,PLACE):HOME,('Zweiter Verein e. V.',PLACE):HOME.rstrip('/')}))
        for url in ['https://127.0.0.1/','https://jobs.beispielverein.de/login/',
                    'http://public.de/','https://jobs.beispielverein.de/bewerben/',
                    'https://jobs.beispielverein.de/jobs/?next=invalid']:
            self.assertFalse(normalize(url))
        self.pages[HOME]=self.pages[HOME].replace(PORT,'https://karriere.beispielverein.de.evil.de/')
        self.assertRaises(ValueError,self.read)
        self.assertEqual(len(self.s.page.call_args_list),2)

    def test_harmless_fragment_and_ambiguous_cards(self):
        self.assertEqual(normalize(JOB+'#job'),JOB)
        self.assertFalse(normalize(JOB+'#https://evil.invalid/'))
        self.pages[LIST]+=anchor(JOB+'#job',TITLE)+'<p>Andere Einrichtung</p>'
        self.assertRaises(ValueError,self.read)

    def test_verified_ad_and_preference_do_not_prove_qualification(self):
        proof,=self.read()[1].values()
        for fact,expected in [('','open'),('missing','missing')]:
            job=dict(title=proof['title'])
            fit.evaluate(job,dict(fit.PROFILE,prefer='Erzieher'),dict(fit.FACTS,qualification=fact))
            self.assertEqual((job['local_qualification'],job['affinity_preview_score']),(expected,2))

    def test_incomplete_list_and_empty_list_are_distinct(self):
        recipe=self.read()[0]
        self.pages[LIST]=wrap(LIST,'Alle Stellenangebote',anchor(IMPRINT,'Impressum'))
        self.assertFalse(self.read(recipe)[2])
        self.pages[LIST]+=' Aktuell keine offenen Stellen.'
        self.assertEqual(self.read(recipe)[1:3],({},True))

    def test_navigation_index_is_restricted_and_never_executes_text(self):
        from src.search_intelligence.social_research import Signal
        with patch.object(daily.research,'HTTPConnection') as client:
            c=client.return_value
            response=c.getresponse.return_value
            response.status=200
            for raw in ['{"index":2}','{"index":true}','{"index":0,"url":"https://evil.invalid"}']:
                response.read.return_value=json.dumps(dict(response=raw)).encode()
                self.assertRaises(ValueError,self.real_choose,Signal('Markt','Fachkraft','Ort'),['Jobs','Karriere'],task='navigation')
            payload=json.loads(c.request.call_args.args[2])
            self.assertEqual(payload['format']['properties']['index']['enum'],[0,1])
            self.assertEqual(client.call_args.args[:2],('127.0.0.1',11434))
