"""Review public Census listings separately from BA. Never follow arbitrary archive URLs."""
from datetime import datetime, timezone
import re
from .social_portal import Document, Reader, Signal
from .social_routes import visible
from .social_transport import Blocked, endpoint
from .social_preview import save_review

# Verified archive site -> independently checked home, legal notice, career listing.
# Both links must still be observed. No external ATS or consent widgets.
PLANS = {
    'https://htf-online.de': ('https://htf-online.de/', 'impressum/', 'stellenangebote/',
                              'htf gesellschaft für begleitende hilfen', ''),
    'https://kvn.de': ('https://www.kvn.de/', 'Impressum.html', 'Karriere/Stellenangebote.html',
                       'kassenärztliche vereinigung niedersachsen', 'Karriere/Stellenangebote/'),
    'https://aok.de': ('https://www.aok.de/karriere/', 'impressum/', 'stellenangebote/',
                       'gesundheitskasse für niedersachsen', 'stellenangebote/'),
    'https://dzhw.eu': ('https://www.dzhw.eu/', 'impressum', 'gmbh/karriere',
                        'hochschul- und wissenschaftsforschung gmbh', ''),
    'https://exundjob.de': ('https://exundjob.de/', 'impressum/', 'karriere/',
                            'ex + job arbeit und freizeit gmbh', ''),
    'https://krh.eu': ('https://karriere.krh.de/', 'https://www.krh.de/impressum', 'offene-stellen',
                       'klinikum region hannover gmbh', ''),
}
ROLE = re.compile(r'\b(?:sozialarbeit|sozialp(?:ä|ae)dagog|sozialdienst|schulsozial|jugendhilfe|familienhilfe)', re.I)


def record(conn, row, status, message, url='', count=0):
    if not row.get('key'):
        return
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS census_health(
            company_key TEXT PRIMARY KEY, employer TEXT, state TEXT, message TEXT, url TEXT,
            checked TEXT, inspected INTEGER)''')
        conn.execute('INSERT OR REPLACE INTO census_health VALUES(?,?,?,?,?,?,?)',
                     (row['key'], row['employer'], status, message, url,
                      datetime.now(timezone.utc).isoformat(), count))


def failure(error):
    if isinstance(error, Blocked):
        if str(error) in ('access restriction', 'challenge', 'sensor challenge'):
            return 'Zugriff beschränkt'
        return 'Abruf gestoppt'
    return 'Nicht erreichbar' if isinstance(error, OSError) else 'Unklar'


def fetch(reader, url):
    final, body = reader.read(url)
    page = Document(final, body)
    if page.challenge:
        raise Blocked('challenge')
    if final != url or page.canonicals not in ([], [url]):
        raise ValueError('page conflict')
    return page


def candidates(board, home, prefix):
    if not prefix:
        return []
    return [(url, label.strip()) for url, label in board.links.items()
            if ROLE.search(label) and url.startswith(home+prefix)
            and re.fullmatch(r'[a-zA-Z0-9%+_.-]+/?', url[len(home+prefix):])
            and not re.search('apply|bewerb|login|kontakt',url,re.I)
            and endpoint(url).hostname == endpoint(home).hostname][:5]


def inspect(conn, row, site):
    home, legal, path, marker, prefix = PLANS[site]
    notice = legal if legal.startswith('https://') else home+legal
    listing = home+path
    reader = Reader([home, notice, listing, notice.rstrip('/')])
    root = fetch(reader, home)
    if listing not in root.links or notice.rstrip('/') not in {u.rstrip('/') for u in root.links}:
        raise ValueError('links missing')
    imprint = fetch(reader, notice)
    if marker not in visible(imprint.source):
        raise ValueError('employer mismatch')
    board = fetch(reader, listing)
    text = visible(board.source)
    if 'aktuell haben wir keine offenen stellen' in text and not ROLE.search(text):
        record(conn,row,'Keine offenen Stellen','Ausdrücklich auf der Stellenliste angegeben',listing)
        return 0
    if site == 'https://exundjob.de':
        record(conn,row,'Unklar','Gemeinsamer Auftritt mehrerer Träger · Einbettung nicht geöffnet',listing)
        return 0
    if site == 'https://krh.eu':
        record(conn,row,'Zugriff beschränkt','Öffentliche Liste geprüft · externe SAP-Details ausgenommen',listing)
        return 0
    links = candidates(board, home, prefix)
    matched = 0
    details = Reader([url for url, _ in links])
    for url, title in links:
        doc = fetch(details,url)
        if doc.canonicals != [url] or doc.title.strip() != title or len(doc.jobs) != 1:
            continue
        job, = doc.jobs
        if (job.get('title') != title or job.get('hiringOrganization',{}).get('name') != row['employer']
                or job.get('url',url) != url or job.get('jobLocation',{}).get('address',{}).get('addressLocality') != 'Hannover'):
            continue
        now = datetime.now(timezone.utc)
        if not datetime.fromisoformat(job['datePosted']).date() <= now.date() < datetime.fromisoformat(job['validThrough']).date():
            continue
        save_review(conn,'Census',url,Signal(row['employer'], title, 'Hannover'),now.isoformat(),
                    'Census · aktuelle Detailseite · Identität und BA-Überschneidung offen')
        matched += 1
    if matched:
        record(conn,row,'Prüfen',f'{matched} Hinweise · kein bestätigter zusätzlicher Ertrag',listing,len(links))
    elif links or ROLE.search(text):
        record(conn,row,'Unklar','Rollenhinweis ohne belastbare Zuordnung',listing,len(links))
    else:
        record(conn,row,'Liste geprüft','Kein passender Titel im sichtbaren Ausschnitt',listing)
    return matched


def scan(conn, rows, report, issues, delegated):
    total = 0
    for row in rows:
        if ('REGION_HANNOVER','SOCIAL') not in map(tuple,row['memberships']) or row['employer'] in delegated:
            continue
        report('Census · '+row['employer'][:34])
        sites = row.get('unverified_sites', [])
        site = sites[0] if len(sites) == 1 else ''
        if site not in PLANS:
            record(conn,row,'Unklar','Kein freigegebener HTTPS-Einstieg',site if site == 'https://acendis.eu' else '')
            continue
        try:
            total += inspect(conn,row,site)
        except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError) as exc:
            record(conn,row,failure(exc),'Abruf oder Arbeitgeberzuordnung nicht abgeschlossen',PLANS[site][0])
            issues.append('Census · '+row['employer'][:15])
    return total
