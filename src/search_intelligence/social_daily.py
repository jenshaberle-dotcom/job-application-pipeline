"""App-local public directory observations, never a generic activation grant."""
import re
import json
from datetime import date, datetime, timedelta
from time import monotonic
from html import unescape
from hashlib import sha256
from http.client import HTTPException
from . import social_regional as land, social_research as research, social_transport
from .social_routes import visible
from .social_discovery import Session
from .social_portal import Document
from .social_transport import Blocked, endpoint, DIRECTORY


def directory_allowed(policy):
    path = endpoint(DIRECTORY).path
    # Only the fixed query-free path and one wildcard group. Treat every
    # matching disallow as final, even in the presence of an Allow.
    group = False
    for raw in policy.splitlines():
        line = raw.partition('#')[0].strip()
        if not line:
            continue
        name, sep, value = line.partition(':')
        name, value = name.strip().lower(), value.strip()
        if not sep:
            return False
        if name == 'user-agent' and not group and value == '*':
            group = True
        elif not group:
            return False
        elif name == 'disallow':
            if not re.fullmatch(r'(?:/|\*)[a-zA-Z0-9_.~:/?&=*\-]*', value) or value.count('*')>2:
                return False
            if re.match(re.escape(value).replace(r'\*','.*'),path):
                return False
        elif name not in ('allow','sitemap'):
            return False
    return group


def directory(session):
    url = DIRECTORY
    rules = session.request('https://'+endpoint(url).hostname+'/robots.txt','robots')
    if not directory_allowed(rules):
        raise Blocked('directory policy')
    doc = Document(url,session.request(url,'directory'))
    if doc.challenge or doc.canonicals != [url]:
        raise Blocked('directory identity')
    return doc


def members(doc):
    """Only keep public organization, postal area and observed HTTPS homepage."""
    result = {}
    conflicts = set()
    for block in doc.source.split('class="memberOrg-art-info-name">')[1:]:
        parts = block.split('class="memberOrg-art-info-web">')
        if len(parts)!=2:
            continue
        names = re.findall(r'<li>([^<>]+)</li>',parts[0].split('class="memberOrg-art-info-number"')[0])
        if len(names)<2:
            continue
        name = ' '.join(unescape(names[0]).split())
        address = re.fullmatch(r'([0-9]{5}) (.+)',names[-1].strip())
        links = re.findall(r'href="(https://[a-z0-9.-]+\.de/?)"',parts[1].split('</ul>')[0])
        if (not address or address[1] not in land.postal_codes(address[2]).split()
                or len(links)!=1 or links[0] not in doc.links or len(name)>160
                or not re.search(r'\b(?:g?gmbh|verein|stiftung|e\.\s*v\.|verband)',name,re.I)):
            continue
        key = (name,address[0])
        if key in result and result[key]!=links[0]:
            conflicts.add(key)
        result[key] = links[0]
    for key in conflicts:
        del result[key]
    return result


def index(session):
    # Existing reviewed public map, refreshed before every reuse.
    board = session.page(land.LIST)
    if 'JobOfferSearch' not in board.source:
        raise ValueError('Landesliste unvollständig')
    session.permit(land.STATE_INDEX)
    data = json.loads(session.request(land.STATE_INDEX,'state-index'))
    if not isinstance(data,dict) or not data:
        raise ValueError('Landesindex leer')
    return data


def social_role(title):
    return bool(re.search(r'sozialarbeit|sozialpädagog|erzieher|jugendhilfe',title,re.I))


def options(data):
    result = {}
    for key,v in sorted(data.items()):
        try:
            name = v['bezeichnung'].strip()
            role = v['kurzbezeichnung'].strip()
            office = land.LAND[:-1]+v['departmentLink']
            if (not land.OFFICE.fullmatch(office) or not re.fullmatch(r'[1-9]\d{0,8}__\d+',key)
                    or v['berufTyp']!='1' or not 52.05<float(v['lat'])<52.8 or not 9.15<float(v['lon'])<10.4
                    or not social_role(role)
                    or re.search(r'schulischer sozialarbeit',role,re.I)
                    or not clean(name) or not clean(role)):
                continue
            result.setdefault(office,(name,role))
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
    return result


def clean(label):
    return (isinstance(label,str) and re.fullmatch(r'[\wäöüÄÖÜß.,/() –\-]{3,150}',label)
            and not re.search(r'http|login|ignore|system prompt|\d{5}',label,re.I))


def rank(values, labels, trace, stage):
    if len(values)<2 or len(trace)>=2 or not all(clean(x) for x in labels):
        return values
    step = dict(stage=stage,choices=len(values),choice=None)
    trace.append(step)
    start = monotonic()
    try:
        goal = ('Aktuelle Stellenliste des Arbeitgebers vor allgemeiner Karriereübersicht'
                if stage=='Karriere' else 'Sozialarbeit Sozialpädagogik Beratung')
        pos = research.choose_local(research.Signal('Öffentlicher Stellenmarkt',goal,
            'Region Hannover und Schaumburg'), labels, task='navigation')
        if type(pos)==int and 0<=pos<len(values):
            step.update(choice=pos,changed=pos!=0)
            return [values[pos],*values[:pos],*values[pos+1:]]
    except (OSError,ValueError,TypeError,HTTPException,KeyError):
        pass
    finally:
        step["ms"] = round((monotonic()-start)*1000)
    return values


def item_proof(doc, office, name, url, row, today):
    job, = doc.jobs
    place, = job['jobLocation']
    addr = place['address']
    city, postal = addr['addressRegion'],addr['postalCode']
    title = row['kurzbezeichnung'].strip()
    number = land.DETAIL.fullmatch(url)[1]
    start, end = (date.fromisoformat(job[k]) for k in ('datePosted','validThrough'))
    text = visible(doc.source)
    limit = end.strftime('%d.%m.%Y')
    if (doc.challenge or doc.url!=url or doc.canonicals!=[url] or office.url not in doc.links
            or job.get('url',url)!=url or not clean(title) or job['title'].strip()!=title
            or doc.title.strip()!=title or office.links.get(url,'').strip()!=title
            or job['hiringOrganization']['name'].strip()!=name or name.casefold() not in text
            or name.casefold() not in visible(office.source)
            or addr['addressCountry']!='DE' or addr['addressLocality'] not in (city,'Niedersachsen')
            or postal not in land.postal_codes(city).split() or city.casefold() not in text
            or (postal+' '+city).casefold() not in visible(office.source)
            or not start<=today<end or limit!=row['bewerbungBis']
            or set(re.findall(r'bewerbungsschluss:\s*([\d.]+)',text))!={limit}
            or re.findall(r'stellennummer:?\s+(\d+)',text)!=[number]
            or re.search('abgelaufen|bereits besetzt|nicht mehr verfügbar',text)):
        raise ValueError('Identität, Ort oder Frist offen')
    requirement = ('Staatliche Anerkennung erforderlich · Gleichwertigkeit offen'
                   if re.search(r'ist die staatliche anerkennung',text)
                   else 'Abgeschlossene Ausbildung erforderlich · Gleichwertigkeit offen' if 'abgeschlossene ausbildung' in text else 'Abschluss und Gleichwertigkeit offen')
    return dict(number=number,title=title,city=city,postal=postal,url=url,deadline=end.isoformat(),
                posted=start.isoformat(),requirement=requirement,hash=sha256(text.encode()).hexdigest())


def empty_list(page):
    """Require a positive assertion of absence on a complete, unfiltered listing."""
    text = visible(page.source)
    return (not page.frames and not page.jobs and not page.challenge
            and not re.search(r'weitere stellen|mehr laden|nächste seite|suchergebnis|fehler|wartung|filter aktiv',text)
            and not re.search(r'(?i)rel=["\x27]next|\bdata-(?:page|offset|load-more)\b',page.source)
            and bool(re.search(r'\b(?:derzeit|aktuell|zurzeit|momentan) (?:haben wir |sind |gibt es |liegen )?'
                               r'keine (?:offenen |aktuellen )?(?:stellenangebote|stellenausschreibungen|stellen)\b'
                               r'(?: zu besetzen| vorhanden| verfügbar| ausgeschrieben)?(?:[.!]|$)',text)))


def inspect(session, data, office_url, name, trace, today, reuse=False):
    """No persisted address may cause a request without fresh index binding."""
    if not land.OFFICE.fullmatch(office_url) or not clean(name):
        raise ValueError('Dienststelle ungültig')
    rows = {}
    for key,v in data.items():
        if (not isinstance(v,dict) or not isinstance(v.get('departmentLink'),str)
                or not isinstance(v.get('jobLink'),str)):
            raise ValueError('Index unvollständig')
        if land.LAND[:-1]+v['departmentLink']!=office_url:
            continue
        url = land.LAND[:-1]+v['jobLink']
        match = land.DETAIL.fullmatch(url)
        if (not match or not re.fullmatch(match[1]+r'__\d+',key) or url in rows
                or v['bezeichnung'].strip()!=name or not clean(v['kurzbezeichnung'].strip())):
            raise ValueError('Mehrdeutige Dienststelle')
        rows[url] = v
    if len({land.DETAIL.fullmatch(u)[1] for u in rows})!=len(rows):
        raise ValueError('Mehrdeutige Stellenkennung')
    # Empty and mixed lists need a second, independent coverage check.
    if not rows and (not reuse or not data or land.LIST not in session.pages
                     or session.pages[land.LIST].links.get(office_url,'').strip()!=name):
        raise ValueError('Leere Dienststelle nicht erneut verknüpft')
    office = session.page(office_url)
    listed = {url for url in office.links if url.startswith(land.LAND+'stellenausschreibungen/')}
    ids = re.findall(r'stellennummer:\s*(\d+)',visible(office.source))
    if (office.challenge or office.canonicals!=[office_url] or listed!=set(rows)
            or sorted(ids)!=sorted(land.DETAIL.fullmatch(url)[1] for url in listed)):
        raise ValueError('Dienststellenliste unvollständig')
    if (name.casefold() not in visible(office.source) or getattr(office,'frames',[])
            or re.search(r'(?i)rel=["\x27]next|\bdata-load-more\b',office.source)):
        raise ValueError('Dienststelle nicht vollständig bestätigt')
    if not rows:
        if not reuse or not empty_list(office):
            raise ValueError('Leere Liste unbestätigt')
        return {}
    if any(office.links[u].strip()!=v['kurzbezeichnung'].strip() for u,v in rows.items()):
        raise ValueError('Abweichender Titel in der Liste')
    order = [u for u,v in rows.items() if social_role(v['kurzbezeichnung'])]
    if not order or len(order)>4:
        raise ValueError('SOCIAL-Umfang ungeklärt oder Prüflimit erreicht')
    if not reuse:
        order = rank(order,[rows[u]['kurzbezeichnung'].strip() for u in order],trace,'Anzeige')
    proofs = {}
    for url in order:
        proof = item_proof(session.page(url),office,name,url,rows[url],today)
        if proof['number'] in proofs:
            raise ValueError('Doppelte Stellenkennung')
        proofs[proof['number']] = proof
    return proofs


def now():
    return datetime.now().astimezone()


def identity(office, name):
    return sha256(('land-v1\n'+office+'\n'+name).encode()).hexdigest()


def setup(conn):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS daily_source(
            id TEXT PRIMARY KEY, employer TEXT, office TEXT, attempted TEXT,
            success TEXT, status TEXT, error TEXT, jobs TEXT, delta TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS daily_cycle(
            id INTEGER PRIMARY KEY CHECK(id=1), day TEXT, summary TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS directory_hint(
            employer TEXT, place TEXT, home TEXT, checked TEXT, PRIMARY KEY(employer,place))''')


def save(conn, office, name, proofs, stamp, error='', restricted=False, *, complete=False):
    key = identity(office,name)
    with conn:
        if complete is not True or not isinstance(proofs,dict) or error or restricted:
            # No error, missing feed or empty index can erase an older snapshot.
            conn.execute("""INSERT INTO daily_source VALUES(?,?,?,?,NULL,?,?,'{}',NULL)
              ON CONFLICT(id) DO UPDATE SET attempted=excluded.attempted,
              error=excluded.error,status=excluded.status,delta=NULL""",
              (key,name,office,stamp,'rot' if restricted else 'gelb',error or 'Keine vollständige Liste'))
            return
        previous = conn.execute('SELECT jobs FROM daily_source WHERE id=?',(key,)).fetchone()
        old = json.loads(previous[0]) if previous else {}
        baseline = not conn.execute('SELECT success FROM daily_source WHERE id=? AND success IS NOT NULL',(key,)).fetchone()
        delta = (dict(baseline=True,added=0,changed=0,missing=0) if baseline else
                 dict(added=len(proofs.keys()-old.keys()),missing=len(old.keys()-proofs.keys()),
                     changed=sum(old[k]!=proofs[k] for k in old.keys() & proofs.keys())))
        conn.execute('INSERT OR REPLACE INTO daily_source VALUES(?,?,?,?,?,?,?,?,?)',
                     (key,name,office,stamp,stamp,'grün','',json.dumps(proofs),json.dumps(delta)))


def due_land(conn):
    return conn.execute('''SELECT office,employer FROM daily_source WHERE success IS NOT NULL
        AND status!='rot' AND substr(attempted,1,10)<? ORDER BY attempted,id''',
        (now().date().isoformat(),)).fetchall()


def refresh(conn, summary, session=None, *, catchup=False):
    from .social_state import OFFICE
    s = session or Session()
    trace = summary['model']
    known = due_land(conn)
    data = index(s)
    candidates = options(data)
    tried = {o for o, in conn.execute('SELECT office FROM daily_source')}
    available = [o for o in candidates if o not in tried and o!=OFFICE]
    if not available:
        available = [o for o,n in conn.execute('''SELECT office,employer FROM daily_source
                        WHERE success IS NULL AND status='gelb' ORDER BY attempted,id''')
                     if o in candidates and o!=OFFICE and candidates[o][0]==n]
    if catchup:
        available = []
    fresh = available[:5]
    summary['portal_candidates'] = len(available)
    order = rank(fresh,[candidates[o][1] for o in fresh],trace,'Portal') if fresh else []
    # Oldest verified routes rotate. Keep one discovery opportunity even at capacity.
    new = [(o,candidates[o][0]) for o in order]
    targets = list(known[:2])+new[:1]+list(known[2:])+new[1:]
    summary['deferred'] = len(available)+len(known)
    summary.setdefault('reused',0)
    slots = max(0,4-summary.get('member_batch',0))
    for office,name in targets[:slots]:
        required = 1 + sum(isinstance(r,dict) and r.get('departmentLink')==endpoint(office).path
                           and social_role(str(r.get('kurzbezeichnung')))
                           for r in data.values())
        if (s.reader.stopped or s.reader.requests+required>14
                or s.reader.deadline and monotonic()+required>=s.reader.deadline):
            summary['errors'].append('Land · Abrufgrenze')
            break
        summary['deferred'] -= 1
        summary['reused'] += int((office,name) in known)
        try:
            proofs = inspect(s,data,office,name,trace,now().date(),(office,name) in known)
        except land.ERRORS as exc:
            restricted = isinstance(exc,Blocked) and str(exc) in (
                'robots disallow','policy unclear','challenge','access restriction','canonical mismatch')
            reason = ('Zugriff oder Seitenidentität gesperrt' if restricted else
                      'Abruf fehlgeschlagen' if isinstance(exc,OSError) else 'Liste oder Zuordnung unvollständig')
            save(conn,office,name,None,now().isoformat(),reason,restricted)
            summary['errors'].append(name+' · '+reason)
            if s.blocked or s.failed or isinstance(exc,Blocked):
                summary['land_stopped'] = True
                break
            continue
        save(conn,office,name,proofs,now().isoformat(),complete=True)
        summary['verified'] += len(proofs)
    summary['http'] = summary.get('http',0)+s.reader.requests


DIRECTORY_STOPS = {
    'DNS_TEMPORARY': 'Namensauflösung vorübergehend fehlgeschlagen',
    'DNS_DENIED': 'Namensauflösung verweigert',
    'PIN_DENIED': 'Prüfung der Zieladresse verweigert',
    'CONNECT_DENIED': 'Verbindungsaufbau verweigert',
}


def collect_members(conn, summary, *, catchup=False, member_review=None):
    summary.pop('directory_stop', None)  # Never diagnose a new attempt from persisted state.
    session = Session(advisor=False,member_guard=True)
    try:
        doc = directory(session)
    except OSError:
        code = session.reader.first_connect_stop
        if code in DIRECTORY_STOPS:
            summary['directory_stop'] = code
        raise
    if member_review is not None and member_review.directory(doc.source) is not True:
        raise Blocked('directory review withheld')
    rows = members(doc)
    if not rows:
        raise ValueError('no members')
    stamp = now().isoformat()
    previous = set(conn.execute('SELECT employer,place FROM directory_hint'))
    with conn:
        conn.executemany('INSERT OR REPLACE INTO directory_hint VALUES(?,?,?,?)',
                         [(n,t,u,stamp) for (n,t),u in rows.items()])
    summary['members'] = len(rows)
    summary.setdefault('member_baseline',not previous)
    summary['new_members'] = summary.get('new_members',0)+(len(rows.keys()-previous) if previous else 0)
    from . import social_members
    if social_members.permitted(conn):
        if member_review is None:
            social_members.refresh(conn,rows,summary,follow=catchup)
        else:
            social_members.refresh(conn,rows,summary,member_review=member_review)


def market(conn, summary):
    social_transport.require_ba()
    from . import social_market as ba
    import os
    first = not conn.execute("SELECT 1 FROM sqlite_master WHERE name='ba_market'").fetchone()
    cursor = ba.resume(conn)
    stats = {}
    signals = ba.collect(os.getenv('BA_API_KEY','jobboerse-jobsuche'),cursor=cursor,
                         stats=stats,progress=lambda *_:None)
    stamp = now().isoformat()
    ba.store(conn,signals,stamp,stats)
    stats.update(unique=len(signals),attempted=0)
    ba.checkpoint(conn,cursor,stats,stamp)
    summary.update(ba=len(signals),ba_baseline=first,new_ba=0 if first else stats['inserted'])
    if stats['errors']:
        summary['errors'].append('BA · Teilabruf')


def cycle(conn, stop, *, member_review=None):
    # Internal one-shot review may only shorten the first normal batch.
    # No URL input, forced target, continuation or second budget.
    if member_review is not None:
        from . import social_members
        if (not social_members.permitted(conn) or social_transport.ba_authorized()
                or conn.in_transaction or stop.is_set()):
            return
    setup(conn)
    day = now().date().isoformat()
    old = conn.execute('SELECT day,summary FROM daily_cycle').fetchone()
    if member_review is not None and (
            (old and old[0]>=day) or social_members.usage(social_members.records(conn),day)['reserved']):
        return
    previous = json.loads(old[1]) if old else {}
    status = previous if old and old[0]==day else {}
    from . import social_members
    if status and (type(status.get('batches',1))!=int
                   or not 1<=status.get('batches',1)<=social_members.MEMBER_BATCHES):
        return
    def pending_members():
        return social_members.backlog(conn,day,status)
    def member_work():
        return (not status.get('member_stopped') and pending_members()
                and status['member_usage']['remaining']>0)
    def land_work():
        return status.get('batches',1)<4 and not status.get('land_stopped') and due_land(conn)
    # A close during a continuation consumes that batch. Resume from
    # persisted per-source reservations, never restart the whole day.
    follow = bool(status.get('end') or status.get('follow'))
    if follow:
        if (status.get('batches',1)>=social_members.MEMBER_BATCHES or not status.get('resume_at') or now()<datetime.fromisoformat(status['resume_at'])
                or stop.is_set() or not (land_work() or member_work())):
            return
        status.update(end=None,follow=True,batches=status.get('batches',1)+1,
                      resume_at=(now()+timedelta(minutes=5)).isoformat())
    else:
        if not status:
            status = dict(start=now().isoformat(),end=None,errors=[],verified=0,model=[],batches=1,
                          member_queue=previous.get('member_queue',[]))
        elif status.get('phase') in ('Mitglieder','Land','BA'):
            status['errors'].append(status['phase']+' · unterbrochen')
            status['interrupted'] = status['phase']
    def publish():
        with conn:
            conn.execute('INSERT OR REPLACE INTO daily_cycle VALUES(1,?,?)',(day,json.dumps(status)))
    status['member_batch'] = 0
    first_run = len(status.get('member_runs',[]))
    status['ba_withheld'] = not social_transport.ba_authorized()
    phases = [] if follow or status['ba_withheld'] else [('BA',market)]
    if not follow or member_work():
        phases.append(('Mitglieder',collect_members))
    if member_review is None and (not follow or status['batches']<=4 and due_land(conn) and not status.get('land_stopped')):
        phases.append(('Land',refresh))
    interrupted = status.pop('interrupted',None)
    # A shutdown in the former first phase must not skip both independent phases.
    if interrupted=='BA' and status['ba_withheld']:
        interrupted = None
    for phase,run in phases:
        if interrupted:
            if phase==interrupted:
                interrupted = None
            continue
        if stop.is_set() or now().date().isoformat()!=day:
            return
        status['phase'] = phase
        publish()
        try:
            if member_review is not None:
                if phase!='Mitglieder':
                    raise Blocked('members only')
                run(conn,status,member_review=member_review)
            elif follow:
                run(conn,status,catchup=True)
            else:
                run(conn,status)
        except land.ERRORS as exc:
            reason = 'Zugriff eingeschränkt' if isinstance(exc,Blocked) else 'Abruf oder Prüfung fehlgeschlagen'
            if phase=='Mitglieder':
                status['member_stopped'] = True
                if status.get('directory_stop') in DIRECTORY_STOPS:
                    reason = 'Verzeichnis vor HTTP gestoppt · '+DIRECTORY_STOPS[status['directory_stop']]
            status['errors'].append(phase+' · '+reason)
            if phase=='Land':
                status['land_stopped'] = True
                with conn:
                    conn.execute("""UPDATE daily_source SET status='gelb',error='Index nicht bestätigt',
                        delta=NULL WHERE status='grün' AND (?=0 OR substr(attempted,1,10)<?)""",(follow,day))
    from .social_registry import bind_run
    bind_run(conn,status.get('member_runs',[])[first_run:])
    pending = len(due_land(conn))
    members_left = pending_members()
    again = (status['batches']<social_members.MEMBER_BATCHES and
             (land_work() or (members_left and not status.get('member_stopped')
                              and status['member_usage']['remaining']>0)))
    pending += members_left
    status.update(end=now().isoformat(),phase='Ende',pending=pending,
                  resume_at=(now()+timedelta(minutes=5)).isoformat() if again else None)
    publish()
    return status


def project(conn, jobs):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='daily_cycle'").fetchone():
        return None
    last = conn.execute('SELECT day,summary FROM daily_cycle').fetchone()
    result = json.loads(last[1]) if last else {}
    current = now()
    today = current.date()
    result['due'] = str(date.fromisoformat(last[0])+timedelta(days=1)) if last else str(today)
    result['sources'] = []
    result['hints'] = [dict(employer=n,place=p,homepage=h,checked=t)
        for n,p,h,t in conn.execute('SELECT * FROM directory_hint ORDER BY employer')]
    seen = {j.get('source_url') for j in jobs}
    numbers = set()
    for key,name,office,attempt,stamp,color,error,raw,delta in conn.execute('SELECT * FROM daily_source ORDER BY employer'):
        if key!=identity(office,name) or not land.OFFICE.fullmatch(office):
            continue
        records = json.loads(raw)
        active = []
        if stamp and color=='grün':
            checked = datetime.fromisoformat(stamp)
            if checked.date()!=today or checked>current:
                color,error='gelb','Prüfung fällig'
            else:
                for number,item in records.items():
                    url = item['url']
                    m = land.DETAIL.fullmatch(url)
                    if (not social_role(item['title']) or not m or m[1]!=number or number!=item['number']
                            or item['postal'] not in land.postal_codes(item['city']).split()
                            or not item['posted']<=str(today)<item['deadline']):
                        color,error='gelb','Identität oder Frist erneut prüfen'
                        active = []
                        break
                    active.append(item)
        result['sources'].append(dict(id=key,version=1,employer=name,office=office,attempt=attempt,
            success=stamp,status=color,error=error,count=len(active) if color=='grün' else None,
            last_items=[dict(number=i['number'],title=i['title'],city=i['city']) for i in records.values()]
                       if color!='grün' else [],
            previous=len(records),delta=json.loads(delta) if color=='grün' and delta else None,
            due=str(datetime.fromisoformat(attempt).date()+timedelta(days=1))))
        for item in active:
            url = item['url']
            if url in seen or item['number'] in numbers:
                continue
            seen.add(url)
            numbers.add(item['number'])
            jobs.append(dict(silver_job_id=2_000_000_000+int(item['number']),origin='Dienststelle',
                title=item['title'],company_name=name,city=item['city'],last_checked=stamp,
                source_url=url,product_readiness_status='exact_match',daily_id=key,
                vacancy_identity=(url,key,item['number'],item['hash']),
                source_details={'Dienststelle':{'Quelle':office,'Stellennummer':item['number'],
                    'Frist':item['deadline'],'Anforderungen':item['requirement'],'PLZ':item['postal']}},
                review_reason='Frist '+item['deadline']+' · '+item['requirement']))
    from . import social_members
    social_members.project(conn,result,jobs,current)
    return result


def reopen(conn,url,key):
    name,office,raw = conn.execute('SELECT employer,office,jobs FROM daily_source WHERE id=?',(key,)).fetchone()
    if key!=identity(office,name):
        return None
    session = Session(advisor=False)
    proofs = inspect(session,index(session),office,name,[],now().date(),True)
    if proofs==json.loads(raw) and any(x['url']==url for x in proofs.values()):
        return session.pages[url].source
