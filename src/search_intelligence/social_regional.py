"""Local school social work sensor. Only the public state's observed map links."""
from datetime import datetime, timezone, timedelta
import json
import re
from .social_state import LAND, DETAIL, fetch
from .social_transport import STATE_INDEX, Reader, Blocked
from .social_routes import SENSOR, visible

LIST = LAND + 'Stellenangebote.html'
OFFICE = re.compile(re.escape(LAND)+r'dienststellen/[a-z0-9-]+\.html')
ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError)


def index():
    board = fetch(Reader([LIST]), LIST)
    if board.canonicals != [LIST] or 'JobOfferSearch' not in board.source:
        raise ValueError('listing unavailable')
    _, body = Reader([STATE_INDEX]).read(STATE_INDEX, asset='state-index')
    data = json.loads(body)
    if not isinstance(data,dict) or not any(re.fullmatch(r'[1-9]\d{1,8}__\d+',key)
                                            and isinstance(row,dict) and row.get('jobLink')
                                            for key,row in data.items()):
        raise ValueError('state index unavailable')
    return data


def select(data):
    grouped = {}
    for key, row in data.items():
        if not re.fullmatch(r'[1-9]\d{1,8}__\d+', key):
            continue
        grouped.setdefault(key.split('__')[0], []).append(row)
    candidates = []
    for number, rows in grouped.items():
        if len(rows) != 1:
            continue
        r, = rows
        if not isinstance(r,dict) or not all(isinstance(r.get(k),str) for k in
                ('jobLink','departmentLink','kurzbezeichnung','bezeichnung','bewerbungBis')):
            continue
        link, office = LAND[:-1]+r['jobLink'], LAND[:-1]+r['departmentLink']
        match = DETAIL.fullmatch(link)
        if (not match or match[1] != number or not OFFICE.fullmatch(office)
                or not re.search(r'\bschulischer sozialarbeit\b', r['kurzbezeichnung'], re.I)
                or not r['bezeichnung'].strip() or r.get('berufTyp') != '1'):
            continue
        try:
            lat, lon = float(r['lat']), float(r['lon'])
            if 52.05 < lat < 52.8 and 9.15 < lon < 10.4:
                item = dict(number=number, url=link, office=office, title=r['kurzbezeichnung'].strip(),
                            school=r['bezeichnung'].strip(), limit=r['bewerbungBis'])
                candidates.append((int(number), item))
        except (KeyError, TypeError, ValueError):
            continue
    for _, item in sorted(candidates):
        yield item


# Conservative preselection only. Both official documents must corroborate the pair.
REGION = {
    'Hannover': '30159 30161 30163 30165 30167 30169 30171 30173 30175 30177 30179 '
                '30419 30449 30451 30453 30455 30457 30459 30519 30521 30539 30559 '
                '30625 30627 30629 30655 30657 30659',
    'Barsinghausen':'30890', 'Burgdorf':'31303', 'Burgwedel':'30938',
    'Garbsen':'30823 30826 30827', 'Gehrden':'30989', 'Hemmingen':'30966',
    'Isernhagen':'30916', 'Laatzen':'30880', 'Langenhagen':'30851 30853 30855',
    'Lehrte':'31275', 'Neustadt am Rübenberge':'31535', 'Pattensen':'30982',
    'Ronnenberg':'30952', 'Seelze':'30926', 'Sehnde':'31319', 'Springe':'31832',
    'Uetze':'31311', 'Wedemark':'30900', 'Wennigsen (Deister)':'30974',
    'Wennigsen':'30974', 'Wunstorf':'31515',
}


# Only locations with a known municipality are included. A radius alone
# also returns neighbouring districts and even another federal state.
SCHAUMBURG = {
    'Stadthagen':'31655', 'Bückeburg':'31675', 'Rinteln':'31737', 'Bad Nenndorf':'31542',
    'Obernkirchen':'31683', 'Bad Eilsen':'31707', 'Nienstädt':'31688',
    'Seggebruch':'31691', 'Helpsen':'31691', 'Lindhorst':'31698', 'Rodenberg':'31552',
    'Sachsenhagen':'31553', 'Hagenburg':'31558', 'Lauenau':'31867', 'Auetal':'31749',
    'Niedernwöhren':'31712', 'Lauenhagen':'31714', 'Pollhagen':'31718', 'Wölpinghausen':'31556',
}


ALIASES = {
    'Gehrden, Han':'Gehrden','Lehrte bei Hannover':'Lehrte','Laatzen bei Hannover':'Laatzen',
    'Langenhagen, Han':'Langenhagen', 'Hemmingen, Han':'Hemmingen',
    'Burgdorf, Kreis Hannover':'Burgdorf','Gehrden / Hannover':'Gehrden',
    'Lindhorst bei Stadthagen':'Lindhorst','Nienstädt bei Stadthagen':'Nienstädt',
    'Lauenhagen bei Stadthagen':'Lauenhagen','Hagenburg bei Wunstorf':'Hagenburg',
    'Rodenberg, Deister':'Rodenberg','Bückeburg, Niedersachsen':'Bückeburg',
}


def postal_codes(town):
    return REGION.get(town) or SCHAUMBURG.get(town,'')


def verify(item, agency, detail, today):
    url, office, title = item['url'], item['office'], item['title']
    if (agency.challenge or detail.challenge or agency.url != office or detail.url != url
            or agency.canonicals != [office] or detail.canonicals != [url]
            or agency.links.get(url,'').strip() != title or office not in detail.links
            or detail.title.strip() != title or len(detail.jobs) != 1):
        return None
    job, = detail.jobs
    location, = job['jobLocation']
    addr = location['address']
    town, postal = addr['addressRegion'], addr['postalCode']
    place = (postal+' '+town).casefold()
    school = item['school']
    posted, end = (datetime.fromisoformat(job[k]).date() for k in ('datePosted','validThrough'))
    text, directory = visible(detail.source), visible(agency.source)
    if (job['title'].strip() != title or job.get('url',url) != url
            or job['hiringOrganization']['name'] != school or addr['addressCountry'] != 'DE'
            or addr['addressLocality'] not in (town,'Niedersachsen')
            or postal not in postal_codes(town).split()
            or any(school.casefold() not in s or not re.search(r'(?<!\w)'+re.escape(place)+r'(?!\w)',s)
                    for s in (text,directory))
            or not posted <= today < end or end.strftime('%d.%m.%Y') != item['limit']
            or set(re.findall(r'bewerbungsschluss:\s*([\d.]+)',text)) != {item['limit']}
            or re.findall(r'stellennummer\s+(\d+)',text) != [item['number']]
            or re.search('abgelaufen|bereits besetzt|nicht mehr verfügbar',text)):
        return None
    file_id, = re.findall(r'meldeaktenzeichen:\s*(\d+)\b',text)
    if set(re.findall(r'stellennummer auf dem portal lautet (\d+)',text)) != {file_id}:
        return None
    hours, = set(re.findall(r'\b(\d{1,2}(?:,\d{1,3})?) wochenstunden',text))
    contract, = re.findall(r'befristung:\s*(unbefristet|befristet)\b',text)
    start, = re.findall(r'einstellungsdatum:\s*([\d.]+)',text)
    modes = set(re.findall(r'arbeitsplatz in (teilzeit|vollzeit)\b', text))
    schedule = dict(advertised=next(iter(modes)).capitalize() if len(modes)==1 else 'offen',
                    holiday='zuzüglich ferienzeitregelung' in text,
                    optional=bool(re.search(r'\bder arbeitsplatz ist teilzeitgeeignet[.\s]', text))
                    and not re.search(r'\bnicht teilzeitgeeignet\b', text))
    return dict(item, schedule=schedule, city=town, postal=postal, file=file_id, hours=hours, contract=contract,
                posted=str(posted), deadline=str(end), start=start,
                tariff='S 11b TV-L' if 'entgeltgruppe s 11b tv-l' in text else 'offen',
                mode=job.get('employmentType','offen'))


def inspect(item):
    reader = Reader([item['office'],item['url']])
    agency = fetch(reader,item['office'])
    if item['url'] not in agency.links:
        return None, None
    detail = fetch(reader,item['url'])
    return verify(item,agency,detail,datetime.now(timezone.utc).date()), detail.source


LIMIT = 8


def last_attempt(conn):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='regional_health'").fetchone():
        row = conn.execute('SELECT data FROM regional_health WHERE id=1').fetchone()
        if row:
            return json.loads(row[0]).get('cursor', 0)
    return 0


def scan(report, progress=None):
    rows, errors = [], []
    report('Land · Schulsozialarbeit')
    items = list(select(index()))
    # Resume after the last attempted public ID, even if it has since disappeared.
    cursor = progress.get('cursor', 0) if progress is not None else 0
    cut = next((i for i, r in enumerate(items) if int(r['number']) > cursor), len(items))
    items = items[cut:] + items[:cut]
    attempted = 0
    for item in items[:LIMIT]:
        attempted += 1
        number = item['number']
        if progress is not None:
            progress['cursor'] = int(number)
        report('Land · '+item['school'][:32])
        try:
            verified, _ = inspect(item)
            if verified:
                rows.append(verified)
            else:
                errors.append(number+' · Zuordnung offen')
        except Blocked:
            errors.append(number+' · Abruf gestoppt')
            break
        except ERRORS:
            errors.append(number+' · Detail nicht prüfbar')
    if attempted < len(items):
        reason = 'Abrufgrenze' if attempted == LIMIT else 'Abrufstopp'
        pending = items[attempted:]
        ids = ', '.join(r['number'] for r in pending[:LIMIT])
        errors.append(f'{reason} · {len(pending)} ungeprüft ({ids}' +
                      (' …)' if len(pending) > LIMIT else ')'))
    return rows, errors


def correlate(rows, signals):
    """Match only this run. Never collapse by title or by the BA reference."""
    errors = []
    budget = 5
    for ref, signal in signals:
        matches = [r for r in rows if signal.town == r['city'] and
                   ('schulischer sozialarbeit' in signal.title.casefold() or
                    r['school'].casefold() in (signal.title+' '+signal.employer).casefold())]
        if not matches:
            continue
        if budget == 0:
            errors.append('BA-Abgleich begrenzt')
            break
        budget -= 1
        if not re.fullmatch('[A-Za-z0-9_-]+',ref):
            errors.append('BA-Abgleich offen')
            continue
        try:
            url = SENSOR+ref
            doc = fetch(Reader([url]),url)
            job, = doc.jobs
            marker = job['identifier']
            address = job['jobLocation']['address']
            text = visible(job['description'])
            locality = address['addressLocality']
            candidates = [r for r in matches if doc.canonicals == [url] and job['url']==url
                          and marker['name']==job['hiringOrganization']['name']==signal.employer
                          and 'land niedersachsen' in signal.employer.casefold()
                          and marker['value']==r['number'] != ref and r['title']==job['title']==signal.title
                          and ALIASES.get(locality,locality)==signal.town
                          and address['postalCode']==r['postal'] and r['postal'] in postal_codes(signal.town).split()
                          and re.findall(r'portal lautet (\d+)',text)==[r['file']]
                          and r['hours']+' wochenstunden' in text]
            candidate, = candidates
            candidate.setdefault('ba',[]).append(ref)
        except ERRORS as exc:
            errors.append('BA-Abgleich offen')
            if isinstance(exc,Blocked):
                break
    return errors


def persist(conn, rows, errors, checked, compared, cursor=0):
    from .social_preview import save_review
    from .social_portal import Signal
    for row in rows:
        row['stamps'] = {}
        for ref in row.get('ba',[]):
            prior = conn.execute("SELECT checked FROM social_reviews WHERE origin='BA' AND ref=?", (ref,)).fetchone()
            if prior:
                row['stamps'][ref] = prior[0]
        save_review(conn,'Land',row['url'],Signal(row['school'],row['title'],row['city']),
                    checked,'Landesportal · erneut prüfen')
    with conn:
        conn.execute('CREATE TABLE IF NOT EXISTS regional_jobs(url TEXT PRIMARY KEY,checked TEXT,data TEXT)')
        conn.execute('CREATE TABLE IF NOT EXISTS regional_health(id INTEGER PRIMARY KEY,checked TEXT,data TEXT)')
        conn.executemany('INSERT OR REPLACE INTO regional_jobs VALUES(?,?,?)',
                         [(r['url'], checked, json.dumps(r)) for r in rows])
        health = dict(cursor=cursor, checked=checked, count=len(rows), errors=errors, compared=compared,
                      overlap=sum(bool(r.get('ba')) for r in rows))
        conn.execute('INSERT OR REPLACE INTO regional_health VALUES(1,?,?)',(checked,json.dumps(health)))


def project(conn, reviews, jobs):
    stamp, data = conn.execute('SELECT checked,data FROM regional_health WHERE id=1').fetchone()
    health = json.loads(data)
    health['overlap'] = 0
    protected = set()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='social_fit'").fetchone():
        protected = {key for key, in conn.execute("SELECT stamp FROM social_fit WHERE stamp LIKE '-%@%'")}
    now = datetime.now(timezone.utc)
    for key, url, checked, raw in conn.execute("""SELECT r.id,j.url,r.checked,j.data
            FROM social_reviews r JOIN regional_jobs j ON r.ref=j.url AND j.checked=r.checked
            WHERE r.origin='Land' AND r.status='review'"""):
        row = reviews[1-2*key]
        item = json.loads(raw)
        match = DETAIL.fullmatch(url)
        if (item['postal'] not in postal_codes(item['city']).split()
                or not match or match[1]!=item['number'] or url!=item['url'] or not OFFICE.fullmatch(item['office'])
                or (row['company_name'],row['title'],row['city'])!=(item['school'],item['title'],item['city'])
                or not timedelta(0) <= now-datetime.fromisoformat(checked) < timedelta(hours=24)
                or not item['posted'] <= str(now.date()) < item['deadline']
                or (stamp!=checked and 'Abruf fehlgeschlagen' not in health['errors'])):
            continue
        fields = {'Region':'Schaumburg' if item['city'] in SCHAUMBURG else 'Region Hannover',
                  'Stellennummer':item['number'], 'Meldeaktenzeichen':item['file'], 'PLZ':item['postal'],
                  'Beginn':item['start'], 'Tarif':item['tariff'], 'Veröffentlichung':item['posted'],
                  'Dienststelle':item['office'], 'Stellenliste':LIST}
        schedule = item.get('schedule', {})
        metadata = {'FULL_TIME':'Vollzeit','PART_TIME':'Teilzeit'}.get(str(item['mode']),'offen')
        advertised = schedule.get('advertised','offen')
        fields.update({'Wochenstunden':item['hours'], 'Vertrag':item['contract'], 'Frist':item['limit'],
                       'Arbeitszeit laut Text':advertised,
                       'Arbeitszeit laut Metadaten':metadata,
                       'Ferienzeitregelung':'zusätzlich' if schedule.get('holiday') else 'offen',
                       'Teilzeitoption':'geeignet · Umfang offen' if schedule.get('optional') else 'offen'})
        refs = item.get('ba',[])
        for ref in refs:
            saved = conn.execute("SELECT id,checked FROM social_reviews WHERE origin='BA' AND ref=? AND status='review'",
                                 (ref,)).fetchone()
            if saved and checked == stamp and item.get('stamps',{}).get(ref) == saved[1]:
                other = reviews[1-2*saved[0]]
                if not other.get('ba_historical') and other in jobs and other['title']==item['title'] and other['city']==item['city'] and not other['source_url']:
                    # Private BA observations retain their own key and remain visible.
                    if f"{other['silver_job_id']}@{saved[1]}" not in protected:
                        jobs.remove(other)
                    row['origin'] = 'Land + BA'
                    row.setdefault('source_details',{})['BA '+ref] = {
                        'Sensor':SENSOR+ref, 'Arbeitgeber':other['company_name'], 'Geprüft':saved[1]}
        health['overlap'] += int(row['origin']=='Land + BA')
        row.setdefault('source_details',{})['Land Niedersachsen'] = fields
        if advertised != 'offen' and metadata not in ('offen', advertised):
            row['source_warning'] = 'Arbeitszeit prüfen · Text und Metadaten widersprechen sich'
        elif item['mode']=='FULL_TIME' and float(item['hours'].replace(',','.')) < 35:
            row['source_warning'] = 'Wochenstunden prüfen · Metadaten nennen Vollzeit'
        else:
            row['source_warning'] = 'Dienststelle und Landesanzeige geprüft'
        row.update(source_url=url, product_readiness_status='exact_match', contract=item['contract'],
                   vacancy_identity=(url,item['number'],item['file'],item['deadline']),
                   review_reason=f"{item['hours']} Wochenstunden · {item['contract']} · Frist {item['limit']}")
    return health


def reopen(conn, url):
    stored = conn.execute('SELECT data FROM regional_jobs WHERE url=?',(url,)).fetchone()
    if not stored:
        return None
    previous = json.loads(stored[0])
    previous.pop('ba',None)
    previous.pop('stamps',None)
    for item in select(index()):
        if item['url']==url:
            current, html = inspect(item)
            # Pre-schedule records must still match every original evidence field.
            if current and 'schedule' not in previous:
                current = {k:v for k,v in current.items() if k != 'schedule'}
            return html if current == previous else None
    return None
