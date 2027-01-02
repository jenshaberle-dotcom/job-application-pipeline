"""Public board observations. No client-provided URL or direct PDF action."""
from hashlib import sha256
from time import monotonic
import re
import json
from urllib.parse import urljoin

from .social_portal import Document
from .social_routes import visible, phrases
from .social_transport import Blocked, endpoint, vacancy_path


class BoardPage(Document):
    """Keep heading scopes. Ignore script/template text and unlabeled assets."""
    def __init__(self, url, body):
        self.og = []
        self.canonical_refs = []
        self.sections = []
        super().__init__(url,body)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag,attrs)
        if self.skip:
            return
        a = dict(attrs)
        if tag=='base' or (tag=='meta' and (a.get('http-equiv') or '').lower()=='refresh'):
            # Only the first observed barrier. Never infer the rest of the document.
            fact = ('HTML_REFRESH' if tag=='meta' else
                    'HTML_SELF_BASE' if attrs==[('href',self.url)] else 'HTML_BASE')
            raise Blocked('indirect page',fact=fact)
        if tag=='meta' and (a.get('property') or '').casefold()=='og:url':
            self.og.append(a.get('content') if len(a)==len(attrs) else None)
        if tag=='link' and 'canonical' in (a.get('rel') or '').casefold().split():
            self.canonical_refs.append(a.get('href') if len(a)==len(attrs) else None)
        if tag=='h2':
            self.sections.append(([],[]))
        if tag=='a' and self.sections and self.anchor and self.anchor.endswith('.pdf'):
            if self.anchor==a.get('href') and len(a)==len(attrs):
                self.sections[-1][1].append(self.anchor)

    def handle_data(self, data):
        super().handle_data(data)
        if self.sections and not self.skip:
            self.sections[-1][0].append(data)


class MemberBoard(BoardPage):
    """Transient metadata from an already received member document, never routes."""
    def __init__(self, url, body):
        self.in_head = False
        self.alternates = []
        self.item_lists = []
        super().__init__(url, body)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.skip:
            return
        if tag in ('head', 'body'):
            self.in_head = tag == 'head'
        if tag == 'link' and len(self.alternates) < 2:
            a = dict(attrs)
            if any(k == 'rel' and 'alternate' in (v or '').lower().split() for k,v in attrs):
                if not any(k == 'type' and 'json' in (v or '').lower() for k,v in attrs):
                    return
                exact = (self.in_head and len(a) == len(attrs)
                         and (a.get('rel') or '').lower() == 'alternate'
                         and (a.get('type') or '').lower() == 'application/json'
                         and not set(a) - {'rel','type','href','title'})
                self.alternates.append(a.get('href') if exact else None)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == 'head':
            self.in_head = False

    def handle_data(self, data):
        super().handle_data(data)
        if self.ld and 'ItemList' in data and len(self.item_lists)<2:
            def unique(pairs):
                if len(dict(pairs)) != len(pairs):
                    raise ValueError
                return dict(pairs)
            value = None
            if len(data)<=65536:
                try:
                    value = json.loads(data, object_pairs_hook=unique)
                except (RecursionError, ValueError):
                    pass
            self.item_lists.append(value)


def board_signals(board, header, allowed):
    """Only format indicators leave this function. No feed parsing or fetching."""
    def target(raw):
        if not isinstance(raw,str) or len(raw)>320 or not re.fullmatch(
                r'(?:https://[a-z0-9.-]+)?/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*/?', raw):
            raise ValueError
        url = urljoin(board.url,raw)
        if (endpoint(url).hostname != endpoint(board.url).hostname or url == board.url
                or re.search('apply|bewerb|login|admin|account|logout|register|delete',endpoint(url).path,re.I)
                or not allowed(url)):
            raise ValueError
        return url

    try:
        if board.frames or board.challenge or board.canonical_refs != [board.url]:
            return []
        declarations = {}
        if board.alternates:
            raw, = board.alternates
            declarations['html_json'] = target(raw)
        if header is not None:
            # Deliberately small single-link RFC 8288 subset, no anchor override.
            match = re.fullmatch(r'<([^<> ,]+)>\s*;\s*rel=(?:"alternate"|alternate)'
                                 r'\s*;\s*type="application/json"',header,re.I|re.ASCII)
            if not match:
                return []
            declarations['http_json'] = target(match[1])
        if len(set(declarations.values()))>1:
            return []
        flags = sorted(declarations)
        if board.item_lists:
            obj, = board.item_lists
            if (not isinstance(obj,dict) or obj.get('@context')!='https://schema.org'
                    or obj.get('@type')!='ItemList'):
                return []
            entries = obj.get('itemListElement')
            if not isinstance(entries,list) or not 1<=len(entries)<=256:
                return []
            if 'numberOfItems' in obj and (type(obj['numberOfItems']) is not int
                                            or obj['numberOfItems'] != len(entries)):
                return []
            items = set()
            for entry in entries:
                if isinstance(entry,dict) and entry.get('@type')=='ListItem':
                    entry = entry.get('item')
                if not isinstance(entry,dict) or entry.get('@type')!='JobPosting':
                    return []
                url = target(entry.get('url'))
                if url not in board.links or url in items:
                    return []
                items.add(url)
            flags.append('job_item_list')
        return flags
    except (ValueError, Blocked):
        return []


def observed_page(session, url):
    # Deliberately outside the canonical page cache. An absent canonical
    # requires both a self-link and one consistent Open Graph declaration.
    session.permit(url)
    page = BoardPage(url,session.request(url))
    if page.challenge:
        host = endpoint(url).hostname
        session.stopped.add(host)
        session.denied.add(host)
        session.blocked = True
        raise Blocked('challenge')
    if (page.frames or url not in page.links or page.canonical_refs not in ([],[url])
            or page.og not in ([url],[url.rstrip('/')])):
        raise Blocked('missing reciprocal identity')
    return page


def board_host(board):
    """Operator observation syntax. This alone never permits a request."""
    if not isinstance(board,str) or not re.fullmatch(
            r'https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.de/(?:stellenangebote|karriere|jobs|jobs-karriere)/',board):
        raise Blocked('unsupported public board')
    host = endpoint(board).hostname
    if host.startswith('xn--'):
        raise Blocked('ambiguous domain')
    return host


def observe(session, signal, sensor, ev, board, homepage, profile_url):
    """The external observation may supply a board, never a PDF or new host."""
    from . import social_discovery as d
    host = board_host(board)
    roots = {u.rstrip('/') for u in sensor.links if re.fullmatch(r'http://[a-zA-Z0-9.-]+/?',u)}
    if (d.public(board)!=host or homepage not in sensor.links or roots!={homepage.rstrip('/')}
            or homepage not in ('http://'+host,'http://'+host+'/', 'http://www.'+host,'http://www.'+host+'/')):
        raise Blocked('unbound observation')
    page = observed_page(session,board)
    roots = [u for u in page.links if d.candidate(u)==host and endpoint(u).path=='/']
    legal = [u for u in page.links if d.candidate(u)==host and d.LEGAL.fullmatch(endpoint(u).path)]
    root, = roots
    imprint, = legal
    if root!='https://'+host+'/' or imprint!='https://'+host+endpoint(imprint).path:
        raise Blocked('ambiguous links')
    home = observed_page(session,root)
    operator = observed_page(session,imprint)
    name = r'(?<!\w)'+re.escape(signal.employer.casefold())+r'(?!\w)'
    for doc in (page,home,operator):
        if (not {board,root,imprint}.issubset(doc.links)
                or not re.search(name,visible(doc.source))
                or [u for u in doc.links if d.candidate(u)==host and d.LEGAL.fullmatch(endpoint(u).path)]!=[imprint]
                or [u for u in doc.links if d.candidate(u)==host and d.CAREER.fullmatch(endpoint(u).path)]!=[board]):
            raise Blocked('inconsistent portal')
    if (operator.title.strip().casefold()!='impressum' or d.named_provider(operator,signal.employer) is not True
            or not re.search(r'\b\d{5} '+re.escape(signal.town.casefold())+r'\b',visible(operator.source))
            or not re.search(r'\b(?:stellen|stellenangebote|karriere|jobs)\b',page.title,re.I)):
        raise Blocked('provider not proven')
    if not any(eligible(host,u,label) for u,label in page.links.items()):
        raise Blocked('no listing documents')
    ev.update(kind='portal',verification=d.PORTAL,entry=board,legal=imprint,
              document_route=dict(home=root,binding=sha256(profile_url.encode()).hexdigest()))
    if not session.parent_only:
        compare(session,signal,sensor,ev,page)


def eligible(host,url,label):
    try:
        u = endpoint(url)
        return (u.hostname==host and url=='https://'+host+u.path and vacancy_path(u)
                and label.strip().casefold() in ('zum stellenangebot','stellenausschreibung','stellenangebot','anzeige als pdf'))
    except (ValueError,Blocked):
        return False


def facts(text):
    kind = r'\b(?:oberschule|grundschule|gesamtschule|realschule|gymnasium|igs|kgs)\b'
    if (len(re.findall(kind,text))!=1
            or re.search(r'\d\s*(?:[-–—/]|bis|oder)\s*\d+(?:[,.]\d+)?\s*wochenstunden',text)):
        return None
    schools = re.findall(kind+r' [a-zäöüß-]{3,60}(?= ihre aufgaben\b|[.,:;]|$)',text)
    hours = set(re.findall(r'(?<![\d,.])([1-9]\d?(?:[,.]\d{1,2})?)\s*wochenstunden\b',text))
    if len(schools)==len(hours)==1:
        return schools[0],hours.pop()


def contract(text):
    fixed = bool(re.search(r'\b(?:vorerst|zunächst|ist|wird) befristet\b',text))
    permanent = bool(re.search(r'\bunbefristet\b',text))
    return 'offen' if fixed==permanent else 'befristet' if fixed else 'unbefristet'


def role(text):
    return ' '.join(re.findall(r'\w+',text.casefold()))


def compare(session,signal,sensor,ev,board):
    job, = sensor.jobs
    desc = visible(job.get('description',''))
    target = facts(desc)
    if not target or ev.get('location_list'):
        return
    headers = set(re.findall(r'\bbefristung (unbefristet|befristet)\b',visible(sensor.source)))
    data = dict(heading=headers.pop() if len(headers)==1 else 'offen',description=contract(desc),status='unclear')
    ev['document_check'] = data
    matches = []
    for parts,links in board.sections:
        section = ' '.join(' '.join(parts).casefold().split())
        if (facts(section)==target and role(signal.title) in role(section)
                and signal.employer.casefold() in section):
            matches.append(links)
    if len(matches)!=1 or len(matches[0])!=1:
        return
    url = matches[0][0]
    if not eligible(endpoint(board.url).hostname,url,board.links.get(url,'')):
        return
    data.update(status='manual',school=target[0],hours=target[1],url=url)
    if not session.extract_pdf:
        return
    session.permit(url)
    raw = session.request(url,'vacancy-pdf')
    remaining = session.reader.deadline - monotonic()
    if remaining<=0:
        raise Blocked('document budget')
    try:
        text = session.extract_pdf(raw,min(remaining,3))
    except (OSError,ValueError):
        return  # Leave a manual candidate. Never retry a failed extraction.
    if not isinstance(text,str):
        return
    if monotonic()>session.reader.deadline or len(text)>65536:
        raise Blocked('document budget')
    text = ' '.join(text.casefold().split())
    shared = len(phrases(text) & phrases(desc))
    data.update(sha256=sha256(raw).hexdigest(),status='mismatch')
    if (re.search('abgelaufen|bereits besetzt|nicht mehr verfügbar',text)
            or facts(text)!=target or signal.employer.casefold() not in text
            or role(signal.title) not in role(text) or shared<60):
        return
    data.update(status='matched',pdf=contract(text),shared=shared)


def projection(ev):
    data = ev.get('document_check',{})
    fields = {'BA-Kopf':data.get('heading','offen'),'BA-Text':data.get('description','offen'),
              'PDF-Vertrag':data.get('pdf','offen'),'Aktualität':'Kein gesicherter Nachweis'}
    fields['Vergleich'] = {'unclear':'Keine eindeutige Zuordnung','manual':'PDF auf Karriereseite manuell prüfen',
                           'matched':'Schule, Stunden und Aufgaben stimmen überein',
                           'mismatch':'Dokument nicht eindeutig passend'}[data.get('status','unclear')]
    if not set(fields[k] for k in ('BA-Kopf','BA-Text','PDF-Vertrag')) <= {'offen','unbefristet','befristet'}:
        raise ValueError
    if data.get('status')=='matched' and (not re.fullmatch('[0-9a-f]{64}',data['sha256'])
            or data['shared']<60 or 'url' not in data):
        raise ValueError
    if 'url' in data:
        if (not eligible(endpoint(ev['entry']).hostname,data['url'],'stellenangebot')
                or not re.fullmatch('[a-z]+ [a-zäöüß-]{3,60}',data['school'])
                or not re.fullmatch(r'[1-9]\d?(?:[,.]\d{1,2})?',data['hours'])):
            raise ValueError
        fields['Übersicht · Schule'] = data['school']
        fields['Übersicht · Wochenstunden'] = data['hours']
    values = {fields[k] for k in ('BA-Kopf','BA-Text','PDF-Vertrag')} - {'offen'}
    return fields,'Vertragswiderspruch · Original offen' if len(values)>1 else 'PDF-Hinweis · Original offen'


def local_text(raw, budget):
    """Optional Windows Xpdf adapter for an explicitly authorized local run."""
    import os
    import subprocess
    import tempfile
    from pathlib import Path
    from threading import Timer

    # Never resolve an executable from PATH, a link, the web client or a PDF.
    tool = Path('C:/Program Files/Git/mingw64/bin/pdftotext.exe')
    cache = Path('C:/Development/Runtime/Cache')
    if (os.name!='nt' or tool.resolve(strict=True)!=tool or cache.resolve(strict=True)!=cache
            or not 0 < len(raw) <= 1_000_000 or not 0 < budget <= 3):
        raise ValueError('local extraction unavailable')
    until = monotonic()+budget
    # This CLI requires a seekable input file. Only a bounded private scratch
    # copy exists during the call. All text goes to stdout, never to a file.
    with tempfile.TemporaryDirectory(dir=cache,prefix='JAP-document-') as tmp:
        path = Path(tmp)/'listing.pdf'
        with path.open('xb') as out:
            out.write(raw)
        env = {'SystemRoot':os.environ['SystemRoot'],'USERPROFILE':tmp,'TEMP':tmp,'TMP':tmp}
        with subprocess.Popen([str(tool),'-f','1','-l','2','-enc','UTF-8','-nopgbrk',str(path),'-'],
                              cwd=tmp,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            timer = Timer(max(0,until-monotonic()),proc.kill)
            timer.start()
            try:
                text = proc.stdout.read(65537)
                if len(text)>65536:
                    proc.kill()
                    raise ValueError('text limit')
                if proc.wait()!=0 or monotonic()>until:
                    raise ValueError('text unavailable')
            finally:
                timer.cancel()
    return text.decode('utf-8')


def comparison_host(url):
    """Only explicit, public-looking vacancy slugs, never a navigation grant."""
    if (not isinstance(url,str) or len(url)>240 or not re.fullmatch(
            r'https://(?:www\.)?[a-z][a-z0-9-]{1,60}[a-z0-9]\.de/'
            r'(?:stellenleser|stellenangebote|jobs|karriere)/[a-z][a-z0-9-]{12,175}\.html',url)
            or re.search('xn--|bewerb|apply|login|kontakt|account|auth|redirect|upload|admin|passwort|token',url)):
        raise Blocked('unsupported comparison')
    return endpoint(url).hostname


class ComparisonPage(Document):
    """Resolve only an observed imprint, including a site's explicit root base."""
    def __init__(self, url, body):
        self.bases, self.imprints = [], []
        super().__init__(url,body)
        if (self.challenge or self.frames or self.canonicals not in ([],[url])
                or self.bases not in ([],['https://'+endpoint(url).hostname+'/'])):
            raise Blocked('ambiguous comparison page')

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag,attrs)
        if self.skip:
            return
        a = dict(attrs)
        if tag in ('base','a','link') and len(a)!=len(attrs):
            raise Blocked('duplicate attributes')
        if tag=='base':
            self.bases.append(a.get('href'))
        if tag=='a' and 'impressum' in (a.get('href') or '').lower():
            self.imprints.append(a['href'])
        if tag=='meta' and (a.get('http-equiv') or '').lower()=='refresh':
            raise Blocked('refresh')


def compare_manual(session, signal, ref, url):
    """Transient operator comparison. No URL, page content or trust escapes."""
    from datetime import datetime, timezone
    from html import unescape
    from urllib.parse import urljoin
    from . import social_discovery as d
    host = comparison_host(url)
    sensor = session.page(d.SENSOR+ref)
    today = datetime.now(timezone.utc).date()
    if d.ba_check(signal,sensor,d.SENSOR+ref,ref,today)!='exact':
        return False
    job, = sensor.jobs
    profile = {}
    d.profile_entry(session,job['hiringOrganization'],profile)
    if profile.get('profile_status')!='missing' or not isinstance(job['jobLocation'],dict):
        return False
    addr = job['jobLocation']['address']
    street, code = addr['streetAddress'], addr['postalCode']
    if (addr.get('addressCountry')!='DE' or addr['addressLocality']!=signal.town
            or not re.fullmatch(r'[A-Za-zÄÖÜäöüß .-]{3,65} [1-9]\d{0,3}[a-z]?',street)
            or not re.fullmatch('[0-9]{5}',code)):
        return False

    def read(link):
        session.permit(link)
        page = ComparisonPage(link,session.request(link))
        title, = re.findall(r'<title>([^<>]+)</title>',page.source,re.I)
        return page, ' '.join(unescape(title).casefold().split()), visible(page.source)

    page,title,text = read(url)
    role = ' '.join(signal.title.casefold().split())
    if (len(role)<12 or not re.fullmatch(re.escape(role)+r'(?: \((?:un)?befristet\))?(?: - [a-z0-9.-]+)?',title)
            or role not in text.removeprefix(title)
            or len(phrases(text) & phrases(visible(job['description'])))<60
            or re.search('abgelaufen|bereits besetzt|nicht mehr verfügbar',text)):
        return False
    raw, = set(page.imprints)
    if raw not in ('impressum.html','/impressum.html','https://'+host+'/impressum.html'):
        return False
    legal = urljoin(page.bases[0] if page.bases else url,raw)
    if legal!='https://'+host+'/impressum.html':
        return False
    _,heading,info = read(legal)
    if not re.fullmatch(r'impressum(?: - [a-z0-9.-]+)?',heading):
        return False
    def norm(value):
        return re.sub(r'\be\.\s*v\.', 'e.v.',value.casefold())
    identity = (re.escape(norm(signal.employer))+r',? '+re.escape(street.casefold())+
                r',? '+code+' '+re.escape(signal.town.casefold())+r'(?!\w)')
    return bool(re.search(r'\bimpressum '+identity,norm(info))
                and re.search(r'(?<!\w)'+identity,norm(text))
                and re.search(r'\b(?:vereinsregister|handelsregister)\b',info))
