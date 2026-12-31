"""Read-only public member observations for the isolated Classic Preview."""
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin
import json
import re

from src.search_intelligence import social_daily as daily
from src.search_intelligence.social_discovery import Session, candidate, public
from src.search_intelligence.social_documents import BoardPage
from src.search_intelligence.social_routes import visible
from src.search_intelligence.social_transport import Blocked, DIRECTORY, endpoint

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
    if parsed.challenge or parsed.frames or parsed.canonical_refs!=[url] or parsed.og not in ([],[url],[url.rstrip('/')]):
        raise Blocked('ambiguous page')
    return parsed


def routes(s,seed,trace,saved):
    name,place,home = seed
    if (not ROOT.fullmatch(home) or not daily.clean(name) or place[:5] not in daily.land.postal_codes(place[6:]).split()):
        raise ValueError('directory')
    home = home.rstrip('/')+'/'
    root = public(home)
    hosts = {root,'jobs.'+root.removeprefix('www.'),'karriere.'+root.removeprefix('www.')}
    if saved and not valid_recipe(seed,saved):
        raise ValueError('invalid stored route')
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
    if (not daily.clean(title.replace(':',' ')) or page.jobs or page.title.strip()!=title or recipe['imprint'] not in page.links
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
    number = sha256(page.url.encode()).hexdigest()
    return dict(number=number,title=title,city=city,postal=code,posted=posted.isoformat(),start=start,
                url=page.url,hash=sha256((teaser+'\n'+json.dumps(data,sort_keys=True)).encode()).hexdigest())


def prospective(rows):
    # Start in the smaller regional market. Never visit a domain attributed to
    # several organizations or derive an address from an employer name.
    from collections import Counter
    counts = Counter(h.rstrip('/').removeprefix('https://').removeprefix('www.') for h in rows.values())
    result = [(n,p,h) for (n,p),h in rows.items() if ROOT.fullmatch(h) and counts[h.rstrip('/').removeprefix('https://').removeprefix('www.')]==1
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
    uncertain = bool(re.search(r'''(?i)\brel\s*=\s*["']next|mehr laden|weitere (?:anzeigen|stellen)|'''
                               r'''\bdata-(?:page|offset|load-more)\b''',board.source))
    empty = (not links and not all_links and not board.jobs and not uncertain and daily.empty_list(board)
             and not any(ROLE.search(label) for label in board.links.values()))
    full = bool(not only and (empty or (count and int(count[1])==len(proofs)==len(links)
            and set(links)==all_links and not uncertain)))
    return recipe if proofs or saved else None,proofs,full,len(links)


def key_for(seed):
    return sha256(json.dumps(['member-v1',*seed]).encode()).hexdigest()


def permitted(conn):
    # No configuration, client path or stored channel flag can widen this scope.
    databases = [r for r in conn.execute('PRAGMA database_list') if r[1]!='temp']
    if len(databases)!=1 or not databases[0][2]:
        return False
    db = Path(databases[0][2])
    if not db.is_file() or db.resolve()!=db or db.stat().st_nlink!=1:
        return False
    return (db==Path('C:/Development/Runtime/JAP/Preview/social.sqlite3') or
            db.name=='fixture.sqlite3' and db.parent.parent==Path(tempfile.gettempdir()).resolve()
            and re.fullmatch('JAP-Social-QA-[a-z0-9_]{8}',db.parent.name) is not None)


def records(conn):
    if not permitted(conn) or not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='preview_member'").fetchone():
        return {}
    return {k:json.loads(v) for k,v in conn.execute('SELECT id,data FROM preview_member')}


def merge(seed,last,stamp,result=None,error='',blocked=False):
    state = dict(last,seed=seed,attempt=stamp,error=error,current={},delta=None,
                 status='rot' if blocked else 'gelb')
    if result is None or error or blocked:
        return state
    route,observed,complete,seen = result
    state['seen'] = seen
    if observed:
        if not valid_recipe(seed,route) or (last.get('recipe') and last['recipe']!=route):
            raise ValueError('invalid recipe')
        state.update(recipe=route,success=stamp,current=observed)
    if complete is True:
        old = last.get('snapshot')
        delta = dict(baseline=old is None,added=0,changed=0,missing=0)
        if old is not None:
            delta.update(added=len(observed.keys()-old.keys()),missing=len(old.keys()-observed.keys()),
                changed=sum(old[i]!=observed[i] for i in observed.keys() & old.keys()))
        state.update(snapshot=observed,complete_at=stamp,delta=delta,inventory=observed,status='grün')
    else:
        state.update(error='Teilprüfung · kein vollständiger Bestandsvergleich',
                     inventory={**state.get('inventory',{}),**observed})
    return state


def due(states,today):
    return sorted((k for k,v in states.items() if v.get('recipe') and v['status']!='rot'
                   and v['attempt'][:10]<today),key=lambda k:states[k]['attempt'])


def refresh(conn,rows,status,*,follow=False):
    if not permitted(conn):
        raise Blocked('not a local preview')
    with conn:
        conn.execute('CREATE TABLE IF NOT EXISTS preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
    states = records(conn)
    eligible = {key_for(seed):seed for seed in prospective(rows)}
    stamp = daily.now()
    known = due(states,str(stamp.date()))
    fresh = [k for k in eligible if k not in states]
    pending = [k for k in eligible if k in states and not states[k].get('recipe')
               and states[k]['status']!='rot' and states[k]['attempt'][:10]<str(stamp.date())]
    # A bounded batch of previously confirmed routes and one new public candidate.
    targets = known[:2]
    if not follow:
        if len(targets)<2:
            targets += (fresh or pending)[:1]
        status.update(member_eligible=len(eligible),member_fresh=len(fresh))
    status['member_batch'] = len(targets)
    runs = status.setdefault('member_runs',[])
    for k in targets:
        previous = states.get(k,{})
        seed = eligible.get(k)
        if not seed:
            seed = previous['seed']
            state = merge(seed,previous,daily.now().isoformat(),error='Verzeichniseintrag nicht erneut bestätigt')
            requests = 0
        else:
            s = Session()
            try:
                result = check(s,seed,daily.now().date(),status['model'],previous.get('recipe'))
                state = merge(seed,previous,daily.now().isoformat(),result)
                status['verified'] += len(result[1])
            except daily.land.ERRORS as exc:
                restricted = isinstance(exc,Blocked) and str(exc) not in ('time budget','response budget','total byte budget')
                reason = ('Zugriff oder Seitenidentität gesperrt' if restricted else
                          'Abruf fehlgeschlagen' if isinstance(exc,OSError) else 'Zuordnung nicht bestätigt')
                state = merge(seed,previous,daily.now().isoformat(),error=reason,blocked=restricted)
            requests = s.reader.requests
        if state['error']:
            status['errors'].append(seed[0]+' · '+state['error'])
        runs.append(dict(requests=requests,reused=bool(previous.get('recipe')),id=k))
        with conn:
            conn.execute('INSERT OR REPLACE INTO preview_member VALUES (?,?)',(k,json.dumps(state)))


def valid_recipe(seed,recipe):
    if (not isinstance(recipe,dict) or set(recipe)!={'version','imprint','entry','board'}
            or type(recipe['version'])!=int or recipe['version']!=1):
        return False
    host = public(seed[2].rstrip('/')+'/')
    legal,entry,board = (recipe[x] for x in ('imprint','entry','board'))
    if not all(isinstance(u,str) and u and normalize(u)==u for u in (legal,entry,board)):
        return False
    path = endpoint(entry).path
    return (public(legal)==host and LEGAL.fullmatch(endpoint(legal).path)
            and public(entry) in {host,'jobs.'+host.removeprefix('www.'),'karriere.'+host.removeprefix('www.')}
            and (PORTAL.fullmatch(path) or BOARD.fullmatch(path) or path=='/' and public(entry)!=host)
            and public(board)==public(entry) and bool(BOARD.fullmatch(endpoint(board).path)))


def current_item(item,number,recipe,today):
    url = item['url']
    return (recipe.get('version')==1 and normalize(url)==url and candidate(recipe['board'])==public(url)
            and ROLE.search(item['title']) and item['postal'] in daily.land.postal_codes(item['city']).split()
            and number==item['number']==sha256(url.encode()).hexdigest()
            and 0<=(today-date.fromisoformat(item['posted'])).days<=30
            and datetime.strptime(item['start'],'%d.%m.%Y').date()>today)


def project(conn,result,jobs,now):
    used = {j.get('source_url') for j in jobs}
    ids = {j['silver_job_id'] for j in jobs}
    for key,state in records(conn).items():
        seed = state['seed']
        name,place,home = seed
        if key_for(seed)!=key or not ROOT.fullmatch(home):
            continue
        recipe = state.get('recipe')
        checked = datetime.fromisoformat(state['attempt'])
        active = state['current']
        status,error = state['status'],state['error']
        if checked.date()!=now.date() or checked>now:
            active = {}
            if status!='rot':
                status,error = 'gelb','Prüfung fällig'
        if recipe and not valid_recipe(seed,recipe):
            active,status,error,recipe = {},'rot','Prüfweg ungültig',None
        if active and (not recipe or not all(current_item(v,k,recipe,now.date()) for k,v in active.items())):
            active,status,error = {},'gelb','Erneute Bestätigung erforderlich'
        inventory = state.get('inventory',{})
        result['sources'].append(dict(id=key,version=1,employer=name,attempt=state['attempt'],
            kind='Verzeichnis',office=recipe['board'] if recipe else home,registered=bool(recipe),
            status=status,error=error,success=state.get('success'),complete_at=state.get('complete_at'),
            count=len(active) if active or status=='grün' else None,previous=len(inventory),
            seen=state.get('seen'),delta=state['delta'] if status=='grün' else None,
            last_items=[dict(number=k[:10],title=i['title'],city=i['city']) for k,i in inventory.items()
                        if k not in active],
            due=None if status=='rot' else str(checked.date()+timedelta(days=1))))
        for number,item in active.items():
            url = item['url']
            row_id = 4_000_000_000+int(number[:12],16)
            if url in used or row_id in ids:
                continue
            used.add(url)
            ids.add(row_id)
            proof = {'Verzeichnis':DIRECTORY,'Webseite':home,'Impressum':recipe['imprint'],
                     'Karriere':recipe['entry'],'Liste':recipe['board'],'Veröffentlicht':item['posted'],
                     'Beginn':item['start'],'Frist':'offen','PLZ':item['postal'],
                     'Anforderungen':'Abschluss und Gleichwertigkeit offen'}
            jobs.append(dict(silver_job_id=row_id,origin='Mitglied',daily_id=key,member_id=number,
                company_name=name,title=item['title'],city=item['city'],last_checked=state['attempt'],
                source_url=url,product_readiness_status='exact_match',
                vacancy_identity=(key,number,url,item['hash']),source_details={'Arbeitgeber':proof},
                review_reason='Aktuell gelistet · Beginn '+item['start']+' · Bewerbungsfrist offen'))


def reopen(conn,url,key):
    state = records(conn).get(key)
    if not state or not state.get('recipe'):
        return
    seed = tuple(state['seed'])
    if key_for(seed)!=key or not valid_recipe(seed,state['recipe']) or not any(item['url']==url for item in state['current'].values()):
        return
    rows = daily.members(daily.directory(Session(advisor=False)))
    if seed not in prospective(rows):
        return
    session = Session(advisor=False)
    _,proofs,_,_ = check(session,seed,daily.now().date(),[],state['recipe'],url)
    if len(proofs)==1 and all(state['current'].get(k)==v for k,v in proofs.items()):
        return session.pages[url].source
