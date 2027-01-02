"""Read-only public member observations for the isolated Classic Preview."""
from collections import Counter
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
from src.search_intelligence.social_discovery import MEMBER_SECTION, Session, candidate, member_listing_hint, public
from src.search_intelligence.social_documents import BoardPage, MemberBoard, board_signals
from src.search_intelligence.social_routes import visible
from src.search_intelligence.social_transport import Blocked, DIRECTORY, endpoint

ROOT = re.compile(r'https://(?:www\.)?[a-z0-9][a-z0-9-]{1,60}\.de/?')
PORTAL = re.compile(r'/(?:(?:ueber-uns|unternehmen|verein)/)?(?:karriere|jobs|arbeiten-bei-uns)/?')
BOARD = re.compile(r'/(?:[a-z-]+/)?(?:alle-)?(?:stellenangebote|stellenausschreibungen|jobs|stellenmarkt|offene-stellen)/?')
# Second step only. "Ausschreibungen" alone could mean tenders.
JOBS_LIST = re.compile(r'/jobs/ausschreibungen/?')
LEGAL = re.compile(r'/(?:impressum|imprint)/?')
DATE = r'\d\d\.\d\d\.20\d\d'
ROLE = re.compile(r'erzieher|sozialarbeit|sozialpädagog|jugendhilfe|pädagogische fachkraft',re.I)
LIMIT = 5


def normalize(link):
    base, sep, fragment = link.partition('#')
    if sep and not re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,32}',fragment):
        return ''
    return base if candidate(base) and len(base)<254 else ''


def observe(s,url):
    public(url)
    review = vars(s).get('member_review')
    if review is not None and review.before(url) is not True:
        raise ReviewStop()
    page = s.page(url)
    guarded = getattr(s,'member_vetoes',None) is not None
    path = endpoint(url).path
    listing = BOARD.fullmatch(path) or MEMBER_SECTION.fullmatch(path) or JOBS_LIST.fullmatch(path)
    parser = MemberBoard if guarded and listing else BoardPage
    parsed = parser(url,page.source)
    if parsed.challenge or parsed.frames or parsed.canonical_refs!=[url] or parsed.og not in ([],[url],[url.rstrip('/')]):
        fact = ('CHALLENGE' if parsed.challenge else 'EMBEDDED_FRAME' if parsed.frames else
                'CANONICAL_MARKUP' if parsed.canonical_refs!=[url] else 'OG_CONFLICT')
        raise Blocked('ambiguous page',fact=fact)
    if review is not None and review.after(url,parsed.source) is not True:
        raise ReviewStop()
    return parsed


class ReviewStop(ValueError):
    def __init__(self):
        super().__init__('additional review withheld')
        self.fact = 'REVIEW_WITHHELD'


class PortalOnly(ValueError):
    # Informational only. Never authorize a subsequent read from this field.
    def __init__(self,entry,gap=None):
        super().__init__('no unambiguous board')
        self.entry = entry
        self.gap = gap


def corroborated_list(root, choices, imprint_links):
    """Index evidence only, after imprint validation. No URL from the imprint can enter choices."""
    if len(choices)<2 or any(candidate(u)!=root for u in choices):
        return None
    matches = [i for i,(u,label) in enumerate(choices.items())
               if BOARD.fullmatch(endpoint(u).path)
               and re.fullmatch(r'(?:alle |aktuelle )?(?:stellenangebote|stellenausschreibungen|stellenmarkt|offene stellen)',label,re.I)
               and imprint_links.get(u)==label]
    return matches[0] if len(matches)==1 else None


class SectionAnchor(HTMLParser):
    """Corroborate the parsed anchor without accepting an alias or duplicate href."""
    def __init__(self,page,target):
        super().__init__()
        self.page,self.target = page,target
        self.found = 0
        self.excluded = []
        self.feed(page.source)
        self.close()
        if self.found!=1:
            raise ValueError('no route')

    def handle_starttag(self,tag,attrs):
        fields = dict(attrs)
        if (tag in ('form','template','noscript','button','select') or 'hidden' in fields
                or 'inert' in fields or (fields.get('aria-hidden') or '').casefold()=='true'
                or tag in self.excluded):
            if tag not in ('input','link','meta','br','img','hr','source','area','embed','wbr'):
                if len(self.excluded)>=32:
                    raise ValueError('no route')
                self.excluded.append(tag)
        if tag!='a':
            return
        for key,value in attrs:
            if key!='href' or not value or urljoin(self.page.url,value)!=self.target:
                continue
            if (self.excluded or len(attrs)!=len(fields) or set(fields)-{'href','class','id','title'}
                    or (value!=self.target and (public(self.page.url)!=public(self.target)
                                               or value!=endpoint(self.target).path))):
                raise ValueError('no route')
            self.found += 1

    def handle_endtag(self,tag):
        if self.excluded and tag==self.excluded[-1]:
            self.excluded.pop()


def section_shape(host,url):
    path = endpoint(url).path
    return bool(MEMBER_SECTION.fullmatch(path) and
                (public(url)==host or path.rstrip('/')=='/fachkraefte'))


def observed_section(first,legal,hosts):
    """Fallback only. No ranking or choice between competing section links."""
    options = [(u,label) for u,label in first.links.items()
               if candidate(u) in hosts and MEMBER_SECTION.fullmatch(endpoint(u).path)]
    if len(options)!=1:
        raise ValueError('no route')
    url,label = options[0]
    root = public(first.url)
    if normalize(url)!=url or not section_shape(root,url) or not member_listing_hint(endpoint(url).path,label):
        raise ValueError('no route')
    SectionAnchor(first,url)
    if public(url)!=root:
        if legal.links.get(url)!=label:
            raise ValueError('missing delegation')
        SectionAnchor(legal,url)
    return url


NON_VACANCY = re.compile(r'ehrenamt|freiwillig|bundesfreiwilligen|initiativ|bewerbungsformular|'
                         r'praktikum|praktikant|\b(?:fsj|bfd|föj)\b',re.I)


def section_board(page,imprint):
    """Require a closed static list. Only listing_census can prove completeness."""
    title = page.title.strip()
    if NON_VACANCY.search(visible(page.source)):
        raise ValueError('no unambiguous board')
    if denies_vacancies(page):
        raise ValueError('vacancy conflict' if cards(page) else 'no unambiguous board')
    count = re.fullmatch(r'([1-9][0-9]*) (?:offene )?Stellenangebote',title,re.I)
    path = endpoint(page.url).path.rstrip('/')
    # An exact section heading can support individual cards, never a total.
    # A number in the heading must pass the normal count check without fallback.
    if not count and (path,title.casefold()) not in {
            ('/mitarbeit','mitarbeit'),('/fachkraefte','stellenangebote für fachkräfte')}:
        if path=='/mitarbeit' and title.casefold()=='karriere':
            raise PortalOnly(page.url)
        raise ValueError('board identity')
    links = cards(page)
    gap = direct_gap(page,imprint,count[1] if count else None,links=links)
    if gap and not count and path=='/mitarbeit':
        raise PortalOnly(page.url,gap)
    if gap or any(NON_VACANCY.search(endpoint(u).path) or re.search(r'\bbewerbung\b',label,re.I)
                  for u,(label,_) in links.items()):
        raise ValueError('board identity')


def jobs_pair(root,entry,board):
    return (endpoint(entry).path=='/jobs/' and bool(JOBS_LIST.fullmatch(endpoint(board).path))
            and public(entry)==public(board)==root)


def jobs_list_link(first,legal,page,seed,choices):
    """A visible first-party child of one jobs entry, never a root or redirect."""
    links = [u for u in page.links if candidate(u) and JOBS_LIST.fullmatch(endpoint(u).path)]
    if not links:
        return None
    if len(links)!=1 or len(choices)!=1:
        raise PortalOnly(page.url)
    board, = links
    if (not jobs_pair(public(first.url),page.url,board) or normalize(board)!=board
            or set(page.links)!={legal.url,board} or page.title.strip().casefold() not in ('jobs','jobs & karriere')
            or not re.fullmatch(r'(?:alle |aktuelle )?(?:stellenangebote|stellenausschreibungen|offene stellen)',
                                page.links[board],re.I)
            or cards(page) or denies_vacancies(page) or NON_VACANCY.search(visible(page.source))):
        raise PortalOnly(page.url)
    for doc in (first,legal,page):
        if re.search(r'<!--|<\s*(?:script|style|form|template|noscript|details|dialog|svg|textarea)\b|'
                     r'\b(?:hidden|inert|invisible|style|stylesheet|aria-hidden|onclick|sr-only)\b',doc.source,re.I):
            raise ValueError('no route')
    for doc,target in ((first,page.url),(first,legal.url),(page,legal.url),(page,board)):
        SectionAnchor(doc,target)
    # The normal substring check cannot distinguish a subsidiary or two legal entities.
    name,place,_ = seed
    fields = re.findall(r'<address\b[^>]*>(.{1,900}?)</address\s*>',legal.source,re.I|re.S)
    labels = [visible(node) for node in re.split(r'<[^>]*>',page.source)]
    other = r'\b(?:g?gmbh|e\. ?v\.|stiftung\b|kgaa\b|ag\b)'
    if (len(fields)!=1 or visible(fields[0]).replace(' · ',' ')!=(name+' '+place).casefold()
            or labels.count(name.casefold())!=1 or visible(page.source).count(name.casefold())!=1
            or any(re.search(other,visible(doc.source).replace(name.casefold(),''))
                   for doc in (first,legal,page))):
        raise ValueError('imprint mismatch')
    return board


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
    legal_links = [u for u,v in first.links.items() if candidate(u)==root and LEGAL.fullmatch(endpoint(u).path)
                and v.casefold() in ('impressum','imprint')]
    if len(legal_links)!=1:
        raise ValueError('imprint link')
    imprint, = legal_links
    if saved and imprint!=saved['imprint']:
        raise ValueError('imprint changed')
    legal = observe(s,imprint)
    # Only spaced typographic dashes vary. Keep every word and legal suffix.
    info = visible(legal.source).replace(' – ',' - ')
    if (legal.title.strip().casefold() not in ('impressum','imprint')
            or not re.search(r'(?<!\w)'+re.escape(name.casefold().replace(' – ',' - '))+r'(?!\w)',info)
            or not re.search(r'(?<!\w)'+re.escape(place.casefold())+r'(?!\w)',info)):
        raise ValueError('imprint mismatch')
    if association_initials(name):
        # Check a distinct full name field, including the abbreviation.
        # Retain block boundaries even when the notice also contains a street.
        lines = visible(re.sub(r'<(?:br|/(?:address|div|p|li|h[1-6]))\b[^>]*>',
                               r' \g<0> · ',legal.source,flags=re.I))
        fields = [s.strip() for s in lines.split('·')]
        if (fields.count(name.casefold())!=1 or info.count(name.casefold())!=1
                or re.search(r'\b(?:g?gmbh|e\. ?v\.|stiftung\b|kgaa\b|ag\b)',info.replace(name.casefold(),''))):
            raise ValueError('imprint mismatch')
    choices = {}
    for raw,label in first.links.items():
        u = normalize(raw)
        if not u or endpoint(u).hostname not in hosts:
            continue
        path = endpoint(u).path
        if ((PORTAL.fullmatch(path) or BOARD.fullmatch(path) or path=='/' and public(u)!=root)
                and re.fullmatch(r'(?:alle |aktuelle )?(?:jobs(?: & karriere)?|karriere|stellenangebote|stellenausschreibungen|stellenmarkt|offene stellen)',label,re.I)):
            choices[u] = label
    if len(choices)>5:
        raise ValueError('no route')
    if not choices:
        entry = observed_section(first,legal,hosts)
        if saved and entry!=saved['entry']:
            raise ValueError('route changed')
    elif saved:
        entry = saved['entry']
        if entry not in choices:
            raise ValueError('route changed')
    else:
        # The advisor sees a closed vocabulary derived from allowed anchors.
        # A shared label such as "Jobs" may describe two very different paths.
        labels = []
        for url,label in choices.items():
            kind = 'Stellenliste' if BOARD.fullmatch(endpoint(url).path) else 'Karrierebereich'
            scope = 'Hauptseite' if public(url)==root else 'Unterdomain'
            labels.append(f"{label.replace('&','und')} / {kind} / {scope}")
        # A second observation on the already checked legal page can break
        # a tie only within the same fresh first-party set. Saved routes win.
        direct = corroborated_list(root,choices,legal.links)
        before = len(trace)
        ordered = list(choices)
        entry = daily.rank(ordered,labels,trace,'Karriere')[0]
        step = trace[-1] if len(trace)>before else None
        if direct is not None:
            if step is not None:
                step['corroborated_list'] = direct
            if step is None or step['choice'] is None:
                entry = ordered[direct]
    page = observe(s,entry)
    if imprint not in page.links:
        raise ValueError('missing delegation')
    board = entry
    section = MEMBER_SECTION.fullmatch(endpoint(entry).path)
    if section:
        section_board(page,imprint)
    elif not BOARD.fullmatch(endpoint(entry).path) or not re.search(r'stellenangebote|stellenausschreibungen|offene stellen|stellenmarkt',page.title,re.I):
        boards = {normalize(u) for u,t in page.links.items()
                  if normalize(u) and candidate(normalize(u))==public(entry)
                  and BOARD.fullmatch(endpoint(normalize(u)).path)
                  and re.search(r'stellenangebote|stellenausschreibungen|offene stellen|alle jobs',t,re.I)}
        if not boards and endpoint(entry).path=='/jobs/':
            observed = jobs_list_link(first,legal,page,seed,choices)
            if observed:
                boards.add(observed)
        # A first-party /jobs/ may itself be the board. A label alone is
        # never enough. Do not fall back when another board was observed.
        if (not boards and public(entry)==root and BOARD.fullmatch(endpoint(entry).path)
                and page.title.strip().casefold()=='jobs'):
            gap = direct_gap(page,imprint)
            if gap:
                raise PortalOnly(entry,gap)
            boards = {entry}
        if len(boards)!=1:
            if PORTAL.fullmatch(endpoint(entry).path) and re.search(r'\b(?:karriere|jobs)\b',page.title,re.I):
                raise PortalOnly(entry)
            raise ValueError('no unambiguous board')
        board, = boards
    recipe = dict(version=1,imprint=imprint,entry=entry,board=board)
    if saved and recipe!=saved:
        raise ValueError('recipe changed')
    if section:
        return recipe,page
    listing = page if board==entry else observe(s,board)
    if jobs_pair(root,entry,board):
        heading = re.fullmatch(r'(?:([1-9][0-9]*) (?:offene )?Stellenangebote|Stellenausschreibungen|Stellenangebote)',
                               listing.title.strip(),re.I)
        if (not heading or direct_gap(listing,imprint,heading[1])
                or NON_VACANCY.search(visible(listing.source))):
            raise ValueError('board identity')
    counted = re.fullmatch(r'([1-9]\d*) offene stellenangebote',listing.title.strip(),re.I)
    if counted:
        if public(board)!=root or direct_gap(listing,imprint,counted[1]):
            raise ValueError('board identity')
    elif (imprint not in listing.links or
            not re.fullmatch(r'(?:[1-9]\d* |alle |aktuelle )?(?:stellenangebote|stellenausschreibungen|offene stellen|stellenmarkt|jobs)',listing.title.strip(),re.I)):
        raise ValueError('board identity')
    # Even a partial board can normally prove an individual job. An explicit
    # contradiction on either observed page invalidates that evidence too.
    if (denies_vacancies(page) or (listing is not page and denies_vacancies(listing))) and (listing.jobs or cards(listing)):
        raise ValueError('vacancy conflict')
    return recipe,listing


def denies_vacancies(page):
    """Negative evidence only. Never infer an empty snapshot from this test."""
    # Preserve sentence ends on short notices even when punctuation is omitted.
    blocks = r'<(?:/a\s*|/?(?:p|div|li|h[1-6]|section|article|br)\b[^>]*)>'
    text = visible(re.sub(blocks, '. ', page.source, flags=re.I))
    return bool(re.search(r'(?:^|[.!:]\s*)(?:leider )?(?:(?:derzeit|aktuell|zur ?zeit|momentan) )?'
                          r'(?:(?:haben wir|wir haben|sind|gibt es|es gibt|liegen) )?'
                          r'(?:(?:derzeit|aktuell|zur ?zeit|momentan|leider) )?'
                          r'keine (?:offenen |aktuellen |freien )?'
                          r'(?:stellenangebote|stellenausschreibung(?:en)?|stellen|jobs)'
                          r'(?: zu besetzen| vorhanden| verfügbar| ausgeschrieben)?\s*(?:[.!]|$)',text))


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
    for m in re.finditer(r'<a\b[^>]{0,900}\bhref="([^"]{1,320})"[^>]*>([^<>]{6,160})</a>\s*(?:</>\s*)?<(p|span)\b[^>]*>([^<>]{1,600})</\3>',board.source,re.I):
        raw = urljoin(board.url,unescape(m[1]))
        u = normalize(raw)
        label = ' '.join(unescape(m[2]).split())
        if (not u or raw not in board.links or board.links[raw]!=label or candidate(u)!=host
                or len(endpoint(u).path)<15 or not re.search(r'\([mwd/]+\)',label,re.I)):
            continue
        if u in result:
            raise ValueError('duplicate route')
        result[u]=(label,visible(m[4]))
    return result


def metadata(page):
    # One explicit source, never combine unrelated/mixed JobPostings.
    if not page.jobs:
        if page.source.count('JobPosting')!=1:
            raise ValueError('ambiguous structured posting')
        return Fields(page.source).values
    if (len(page.jobs)!=1 or page.source.count('JobPosting')!=1
            or re.search(r'(?i)\bitem(?:type|prop)\s*=',page.source)):
        raise ValueError('mixed posting')
    def unique(pairs):
        result = dict(pairs)
        if len(result)!=len(pairs):
            raise ValueError('duplicate metadata')
        return result
    raw, = re.findall(r'''(?is)<script\s+type=["']application/ld\+json["']\s*>(.*?)</script>''',page.source)
    try:
        job = json.loads(raw,object_pairs_hook=unique)
    except RecursionError as exc:
        raise ValueError('deep metadata') from exc
    if (job!=page.jobs[0] or job.get('@context')!='https://schema.org' or job['url']!=page.url
            or 'jobStartDate' in job or 'jobLocationType' in job or 'applicantLocationRequirements' in job
            or job['hiringOrganization']['@type']!='Organization' or job['jobLocation']['@type']!='Place'):
        raise ValueError('ambiguous job identity')
    org,addr = job['hiringOrganization'],job['jobLocation']['address']
    if (addr['@type']!='PostalAddress' or job['jobLocation'].get('name',addr['addressLocality'])!=addr['addressLocality']
            or 'validFrom' in job or 'expires' in job or 'employmentUnit' in job
            or 'startDate' in job or 'endDate' in job):
        raise ValueError('unresolved posting constraints')
    if 'description' in job:
        text = visible(job['description'])
        if (INACTIVE.search(text) or CLOSING.search(text) or not text or text not in visible(page.source)):
            raise ValueError('conflicting structured description')
    result = {'hiringOrganization.name':org['name'],'hiringOrganization.sameAs':org['sameAs'],
              'title':job['title'],'datePosted':job['datePosted'],'validThrough':job['validThrough']}
    if 'identifier' in job:
        value = job['identifier']
        if isinstance(value,dict):
            if (value.get('@type')!='PropertyValue' or set(value)-{'@type','name','value'}
                    or value.get('name',org['name'])!=org['name']):
                raise ValueError('ambiguous identifier issuer')
            value = value['value']
        result['identifier'] = value
    result.update({'jobLocation.address.'+k:addr[k] for k in ('addressCountry','addressLocality','postalCode')})
    if any(not isinstance(v,str) or not v.strip() for v in result.values()):
        raise ValueError('invalid structured values')
    return result


CLOSING = re.compile(r'\b(?:bewerbungsschluss|bewerbungsfrist|bewerben sie sich bis)\b')
CLOSE_DATE = re.compile(CLOSING.pattern+r'\s*:?\s*(?:zum )?('+DATE+r')\b')
INACTIVE = re.compile(r'abgelaufen|bereits besetzt|nicht mehr (?:verfügbar|aktuell|vakant|ausgeschrieben)|'
                      r'initiativbewerbung|zurückgezogen|keine bewerbungen|frist abgelaufen',re.I)


def freshness(data,teaser,text,today,days):
    starts = set(re.findall(r'\b(?:zum|ab) ('+DATE+r')\b',CLOSE_DATE.sub('',teaser)))
    repeated = set(re.findall(r'\b(?:zum|ab) ('+DATE+r')\b',CLOSE_DATE.sub('',text)))
    if (days<0 or starts!=repeated or len(starts)>1 or INACTIVE.search(text+' '+teaser)
            or 'jobStartDate' in data):
        raise ValueError('contradictory activity')
    start = next(iter(starts),'')
    if start and datetime.strptime(start,'%d.%m.%Y').date()<=today:
        raise ValueError('start needs review')
    if 'validThrough' in data:
        limit = date.fromisoformat(data['validThrough'].strip())
        dates = CLOSE_DATE.findall(text)
        if (not dates or limit<=today or CLOSING.search(CLOSE_DATE.sub('',text+' '+teaser))
                or set(dates+CLOSE_DATE.findall(teaser))!={limit.strftime('%d.%m.%Y')}):
            raise ValueError('closing date not corroborated')
        return start,limit.isoformat()
    if not start or days>30 or CLOSING.search(text+' '+teaser):
        raise ValueError('insufficient activity')
    return start,''


def id_digest(identifier):
    if (not isinstance(identifier,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}',identifier)
            or not re.search('[0-9]',identifier)):
        raise ValueError('ambiguous posting identifier')
    return sha256(identifier.encode()).hexdigest()


def scoped_number(member,recipe,identifier):
    if not isinstance(identifier,str) or not re.fullmatch('[a-f0-9]{64}',identifier):
        raise ValueError('invalid source digest')
    scope = ['posting-v1',member,recipe['imprint'],recipe['board'],identifier]
    return sha256(json.dumps(scope).encode()).hexdigest()


class DuplicatePosting(ValueError):
    pass


class ActivityUnconfirmed(ValueError):
    """An identifiable posting can still lack evidence of current availability."""


def detail(page,name,recipe,title,teaser,today,*,identifiers=None):
    if (not daily.clean(title.replace(':',' ')) or page.title.strip()!=title or recipe['imprint'] not in page.links
            or recipe['board'] not in {normalize(k) for k in page.links}):
        raise ValueError('heading or return link')
    path = endpoint(recipe['board']).path
    if (MEMBER_SECTION.fullmatch(path) or JOBS_LIST.fullmatch(path)) and (
            denies_vacancies(page) or NON_VACANCY.search(visible(page.source))
            or re.search(r'<\s*(?:form|input|button)\b',page.source,re.I)):
        raise ValueError('posting conflict')
    return posting(page,name,title,teaser,today,metadata(page),identifiers)


def posting(page,name,title,teaser,today,data,identifiers,*,inline=False):
    """The same legal, geographic, identifier and activity proof on either document."""
    addr = 'jobLocation.address.'
    city,code = data[addr+'addressLocality'].strip(),data[addr+'postalCode'].strip()
    posted = date.fromisoformat(data['datePosted'].strip())
    text = visible(page.source)
    location = r'\bin '+(r'(?:'+re.escape(code)+' )?' if inline else '')+re.escape(city.casefold())+r'\b'
    if (data['title'].strip()!=title or data['hiringOrganization.name'].strip()!=name
            or data['hiringOrganization.sameAs'].strip()!='https://'+public(page.url)+'/'
            or data[addr+'addressCountry'].strip() not in ('Deutschland','DE')
            or code not in daily.land.postal_codes(city).split()
            or not re.search(location,teaser)
            or not re.search(location,text)
            or not re.search(r'\b(?:suchen|sucht|gesucht)\b',text)):
        raise ValueError('posting conflict')
    source_id = id_digest(data['identifier']) if 'identifier' in data else None
    if identifiers is not None and source_id:
        if source_id in identifiers:
            raise DuplicatePosting('duplicate source posting')
        identifiers.add(source_id)
    try:
        start,deadline = freshness(data,teaser,text,today,(today-posted).days)
    except ValueError as exc:
        raise ActivityUnconfirmed('not confirmed current') from exc
    number = sha256(page.url.encode()).hexdigest()
    proof = dict(number=number,title=title,city=city,postal=code,posted=posted.isoformat(),start=start,
                 url=page.url,hash=sha256((teaser+'\n'+json.dumps(data,sort_keys=True)).encode()).hexdigest())
    if source_id:
        proof['source_id'] = source_id
    if deadline:
        proof['deadline'] = deadline
    return proof


class InlineArticle(HTMLParser):
    """One visible editorial block. Account for the entire static page, not a regex slice."""
    containers = {'body','main','div','article','section'}
    blocks = {'article','section'}

    def __init__(self,board,recipe):
        super().__init__()
        self.board,self.recipe = board,recipe
        self.stack,self.words,self.lines = [],[],[]
        self.seen = set()
        self.feed(board.source)
        self.close()
        if self.stack or self.seen != {'html','head','body','h1','h2','imprint','script','block','canonical'}:
            raise ValueError('incomplete inline page')

    def once(self,part):
        if part in self.seen:
            raise ValueError('multiple inline scopes')
        self.seen.add(part)

    def handle_starttag(self,tag,attrs):
        a = dict(attrs)
        parent = self.stack[-1] if self.stack else None
        inside = bool(self.blocks.intersection(self.stack))
        if len(self.stack)>20 or len(a)!=len(attrs):
            raise ValueError('uncertain inline scope')
        if tag=='link' and parent=='head' and a=={'rel':'canonical','href':self.board.url}:
            return self.once('canonical')
        if tag=='meta' and parent=='head' and a=={'charset':'utf-8'}:
            return
        if tag=='html' and parent is None and a in ({},{'lang':'de'}):
            self.once(tag)
        elif tag in ('head','body') and parent=='html' and not a:
            self.once(tag)
        elif tag=='title' and parent=='head' and not a:
            pass
        elif tag=='script' and parent in ('head','body') and a=={'type':'application/ld+json'}:
            self.once(tag)
        elif parent in self.containers and tag=='a' and set(a)=={'href'} and a['href'] and not inside:
            if urljoin(self.board.url,a['href']) != self.recipe['imprint']:
                raise ValueError('mixed inline destination')
            self.once('imprint')
        elif parent in self.containers and not a:
            if tag in self.blocks:
                self.once('block')
            elif tag==('h2' if inside else 'h1'):
                self.once(tag)
            elif tag not in ('div','main') and not (inside and tag=='p'):
                raise ValueError('unsupported inline content')
        else:
            raise ValueError('uncertain inline visibility')
        self.stack.append(tag)
        self.words = []

    def handle_startendtag(self,tag,attrs):
        if tag not in ('link','meta'):
            raise ValueError('unclosed inline element')
        self.handle_starttag(tag,attrs)

    def handle_data(self,text):
        if self.stack and self.stack[-1] in ('h1','h2','p','a','title','script'):
            self.words.append(text)
        elif text.strip():
            raise ValueError('unattributed inline text')

    def handle_endtag(self,tag):
        if not self.stack or self.stack.pop()!=tag:
            raise ValueError('unbalanced inline markup')
        line = ' '.join(''.join(self.words).split())
        if tag=='a' and line.casefold() not in ('impressum','imprint'):
            raise ValueError('inline legal label')
        if tag in ('title','h1') and line!=self.board.title.strip():
            raise ValueError('inline board heading')
        if tag=='h2':
            self.title = line
        if tag=='p':
            self.lines.append(line)


def inline_detail(board,recipe,seed,today):
    """The canonical list itself must be the publisher's single identified original."""
    name,_,home = seed
    if (not isinstance(board,MemberBoard) or board.url!=recipe['board']
            or public(board.url)!=public(home.rstrip('/')+'/')
            or not BOARD.fullmatch(endpoint(board.url).path)
            or not re.fullmatch(r'(?:1 |aktuelle )?(?:stellenangebote|stellenausschreibungen|offene stellen|stellenmarkt)',
                                board.title.strip(),re.I)
            or set(board.links)!={recipe['imprint']} or denies_vacancies(board)):
        raise ValueError('ambiguous inline board')
    article = InlineArticle(board,recipe)
    data = metadata(board)
    job, = board.jobs
    if (set(job)-{'@context','@type','url','identifier','title','description','hiringOrganization',
                  'jobLocation','datePosted','validThrough'}
            or set(job['hiringOrganization'])!={'@type','name','sameAs'}
            or set(job['jobLocation'])!={'@type','address'}
            or set(job['jobLocation']['address'])!={'@type','addressCountry','addressLocality','postalCode'}):
        raise ValueError('unreviewed inline metadata')
    title = article.title
    lines = article.lines
    text = ' '.join(lines).casefold()
    if ('identifier' not in data or not daily.clean(title) or not ROLE.search(title)
            or not re.fullmatch(r'(?:(?:Sozialarbeiter|Erzieher)(?:in)?|Sozialpädagog(?:e|in)|'
                                r'Pädagogische Fachkraft) \([mwd]/[mwd]/[mwd]\)',title,re.I)
            or set(title.casefold()[-6:-1].split('/'))!={'m','w','d'}
            or NON_VACANCY.search(title+' '+text)
            or re.search(r'\b(?:nicht|kein\w*|besetzt|geschlossen|archiv|beendet|zurückgezogen|'
                         r'ausbildung|bewerbung|bewerben|foto\w*|vergeb\w*|vergabe\w*|ausschreibung\w*)\b',text)):
        raise ValueError('unconfirmed inline role')
    city = data['jobLocation.address.addressLocality']
    postal = data['jobLocation.address.postalCode']
    if not re.fullmatch('[0-9]{5}',postal) or postal not in daily.land.postal_codes(city).split():
        raise ValueError('unresolved inline location')
    address = postal+' '+city
    # The hiring sentence may repeat the exact heading. Free prose cannot
    # introduce a second employer or qualify an unlocated job.
    recruitment = r'Wir suchen in (?:'+postal+' )?'+re.escape(city)
    recruitment += r'(?: Verstärkung(?: für unser Team)?| (?:eine |einen )?'+re.escape(title)+r')?[.!]?'
    posted = date.fromisoformat(data['datePosted']).strftime('%d.%m.%Y')
    deadline = date.fromisoformat(data['validThrough']).strftime('%d.%m.%Y')
    # Every line belongs to exactly one role. Never borrow evidence from page chrome.
    fields = set()
    for line in lines:
        if line in (name,'Arbeitgeber: '+name):
            fields.add('employer')
        elif line in ('Veröffentlicht am '+posted,'Veröffentlicht: '+posted):
            fields.add('posted')
        elif CLOSE_DATE.fullmatch(line.casefold()) and line.endswith(deadline):
            fields.add('deadline')
        elif line in ('Arbeitsort: '+address,'Einsatzort: '+address):
            fields.add('place')
        elif line=='Kennziffer: '+data['identifier']:
            fields.add('reference')
        elif re.fullmatch(recruitment,line):
            fields.add('recruitment')
        elif (line==job.get('description') and re.fullmatch(r'(?:Ihre )?Aufgaben: [a-zäöüß ,.-]{12,500}',line,re.I)
              and not re.search(r'\b(?:in|bei|für|gmbh|ggmbh|e\.\s*v|ag|kg|gesucht|suchen|sucht)\b',line,re.I)):
            fields.add('description')
        else:
            raise ValueError('unresolved inline statement')
    if (('description' in job and 'description' not in fields)
            or len(fields)!=len(lines) or not {'employer','posted','deadline','recruitment'}<=fields
            or text.count(address.casefold())!=1 or len(re.findall(r'\b\d{5}\b',text))!=1
            or len(re.findall(DATE,text))!=2):
        raise ValueError('ambiguous inline evidence')
    return posting(board,name,title,text,today,data,None,inline=True)


def association_initials(name):
    """A trailing initialism is part of the observed name, never a substitute."""
    match = re.fullmatch(r'((?:Verein|Verband|Verbund) [A-Za-zÄÖÜäöüß]{3,} [A-Za-zÄÖÜäöüß]{3,})'
                         r' e\. ?V\. \(([A-Z]{3})\)',name)
    if not match or re.search(r'\b(?:g?gmbh|g?ug|stiftung|kgaa|tochter|filiale|niederlassung)\b',match[1],re.I):
        return False
    return match[2]==''.join(word[0].upper() for word in match[1].split())


def association_veto(name):
    # Collision detection only. Never use this to join identities or carry state.
    return legal_key(re.sub(r'( e\. ?v\.) \(.*$',r'\1',name,flags=re.I))


def member_label(name):
    if re.search(r' e\. ?v\. \(',name,re.I):
        return association_initials(name)
    return bool(re.search(r' (?:g?gmbh|e\. ?v\.|stiftung)$',name,re.I))


def prospective(rows):
    # Start in the smaller regional market. Never visit a domain attributed to
    # several organizations or derive an address from an employer name.
    counts = Counter(h.rstrip('/').removeprefix('https://').removeprefix('www.') for h in rows.values())
    names = Counter(association_veto(n) for n,p in rows)
    result = [(n,p,h) for (n,p),h in rows.items() if ROOT.fullmatch(h) and counts[h.rstrip('/').removeprefix('https://').removeprefix('www.')]==1
              and daily.clean(n) and names[association_veto(n)]==1
              and member_label(n)]
    return sorted(result,key=lambda x:(x[1][6:] not in daily.land.SCHAUMBURG,
                                     not x[0].casefold().endswith('gmbh'),x[0]))


def vacant_board(board):
    # A separate support/donation appeal is not a vacancy. Ignore prose
    # there only with one positively empty article and no competing job cues.
    text = visible(board.source)
    def absent(value):
        return re.search(r'\bzur zeit haben wir keine stellenausschreibung\.(?: |$)',value)
    if not (daily.empty_list(board) or absent(text)):
        return False
    if (re.search(r'\b(?:gesucht|bewerbungsfrist|wartung|fehler|suchergebnis|filter aktiv|nächste seite)\b',text)
            or re.search(r'\([mwd/]+\)',text,re.I) or ROLE.search(text)
            or any(ROLE.search(label) or re.search(r'\.pdf(?:[#?]|$)|/stellen/|/jobs?/[^#?]+',link,re.I)
                   for link,label in board.links.items())):
        return False
    if re.search(r'\b(?:wir bieten eine stelle|offene positionen|jetzt bewerben|stellenanzeige|jobangebot)\b',text):
        return False
    if 'wir suchen' not in text:
        return True
    articles = re.findall(r'<article\b[^>]*>(.*?)</article>',board.source,re.S|re.I)
    appeals = re.findall(r'<aside\b[^>]*>(.*?)</aside>',board.source,re.S|re.I)
    return (len(articles)==len(appeals)==1 and bool(absent(visible(articles[0])))
            and 'wir suchen' not in visible(articles[0]) and text.count('wir suchen')==1
            and 'wir suchen' in visible(appeals[0]) and 'spenden' in visible(appeals[0])
            and not re.search(r'\b(?:stelle\w*|job\w*|bewerb\w*|fachkraft|teilzeit|vollzeit)\b',visible(appeals[0])))


# This is a census of published links, never a set of verified posting IDs.
MAX_LISTED = 256


class StaticList(HTMLParser):
    """Require one closed, fully enumerated board. Unknown markup stays partial."""
    containers = {'html','head','body','main','article','section','div','ul','ol','li','header','footer','aside'}
    leaves = {'h1','a','span','p','title'}

    def __init__(self,board,recipe,links):
        super().__init__()
        self.board,self.recipe,self.links = board,recipe,links
        self.stack,self.routes,self.ids = [],set(),set()
        self.title = self.legal = self.self_link = False
        self.pending = None
        self.feed(board.source)
        self.close()
        if (self.stack or self.pending or not self.title or not self.legal
                or len(self.routes)!=len(links)):
            raise ValueError('unaccounted list content')

    def handle_starttag(self,tag,attrs):
        a = dict(attrs)
        if len(a)!=len(attrs) or len(self.stack)>=32 or self.stack and self.stack[-1] in self.leaves:
            raise ValueError('ambiguous list markup')
        if 'id' in a:
            if a['id'] in self.ids:
                raise ValueError('duplicate list identifier')
            self.ids.add(a['id'])
        if tag=='link' and a=={'rel':'canonical','href':self.board.url}:
            return
        if tag=='meta' and (a=={'charset':'utf-8'} or a=={'property':'og:url','content':self.board.url}):
            return
        if tag not in self.containers | self.leaves:
            raise ValueError('unsupported list markup')
        self.target = urljoin(self.board.url,a.pop('href','')) if tag=='a' else None
        if any(k not in ('class','id','lang') or not v or re.search(
                r'page|pagin|filter|hidden|load|next|more|lazy|scroll|search|skeleton|disabled',v,re.I)
                for k,v in a.items()):
            raise ValueError('uncertain visibility or continuation')
        self.stack.append(tag)
        self.text = ''

    def handle_startendtag(self,tag,attrs):
        if tag not in ('link','meta'):
            raise ValueError('unclosed tag')
        self.handle_starttag(tag,attrs)

    def handle_data(self,text):
        if self.stack and self.stack[-1] in self.leaves:
            self.text += text
        elif text.strip():
            raise ValueError('unattributed list text')

    def handle_endtag(self,tag):
        if not self.stack or self.stack.pop()!=tag:
            raise ValueError('unbalanced list')
        label = ' '.join(self.text.split())
        if tag=='h1':
            if self.title or label!=self.board.title.strip():
                raise ValueError('ambiguous list heading')
            self.title = True
        if tag=='a':
            if self.pending:
                raise ValueError('missing card description')
            if self.target==self.recipe['imprint'] and not self.legal and label.casefold() in ('impressum','imprint'):
                self.legal = True
                return
            if (self.target==self.board.url and not self.self_link
                    and label.casefold() in ('stellenangebote','stellenmarkt','stellenausschreibungen','jobs')):
                self.self_link = True
                return
            u = normalize(self.target)
            if (u not in self.links or self.links[u][0]!=label or u in self.routes
                    or not daily.clean(label.replace(':',' ')) or re.search(
                        r'\b(?:g?gmbh|stiftung|verein|e\. ?v\.|ag\b|arbeitgeber|für firma|bei )',label,re.I)):
                raise ValueError('ambiguous listing or employer')
            self.routes.add(u)
            self.pending = u
        if tag in ('p','span'):
            # Keep unknown or mixed operator descriptions out of census evidence.
            if (not self.pending or visible(label)!=self.links[self.pending][1]
                    or not re.fullmatch(r'(?:in |standort: )[a-zäöüß .()-]{2,70}',label,re.I)
                    or not daily.land.postal_codes(label.split(' ',1)[1])):
                raise ValueError('unbound location')
            self.pending = None


# First failed board gate only. Neither scripts nor controls alone prove
# that a site requires JS. Never execute them or retry through another path.
LIST_GAPS = {
    'board_identity':'Listenzuordnung offen',
    'size':'Liste über der Erfassungsgrenze',
    'cards':'Keine eindeutig erkennbaren Anzeigenlinks',
    'continuation':'Filter, Fortsetzung oder Fehlerhinweis',
    'non_static':'Statische Liste nicht belegt',
    'empty':'Keine eindeutige Leermeldung',
    'count':'Gesamtzahl fehlt oder weicht ab',
    'structure':'Listenstruktur nicht eindeutig',
    'inline':'Einzelanzeige auf der Liste · Gesamtbestand offen',
    'detail':'Einzelbeleg widersprüchlich oder unvollständig',
}


def last_gaps(state):
    # This historical diagnostic must describe exactly one finished window.
    gaps = state.get('gaps')
    if (not isinstance(gaps,dict) or set(gaps)!={'listing','activity','detail','outside_window'}
            or gaps['listing'] not in (None,*LIST_GAPS)
            or any(type(gaps[k])!=int or gaps[k]<0 for k in ('activity','detail','outside_window'))
            or type(state.get('inspected'))!=int or not 0<=state['inspected']<=LIMIT
            or state.get('seen')!=state['inspected']+gaps['outside_window']
            or state['inspected']!=len(state['current'])+gaps['activity']+gaps['detail']):
        return None
    return gaps


def gap_reason(gaps):
    reasons = [LIST_GAPS[gaps['listing']]] if gaps['listing'] else []
    if gaps['outside_window']:
        reasons.append(f"{gaps['outside_window']} weitere Links ungeprüft")
    if gaps['activity']:
        reasons.append(f"Aktualität offen: {gaps['activity']}")
    if gaps['detail']:
        reasons.append(f"Detailbelege offen: {gaps['detail']}")
    return ' · '.join(reasons)


def static_gap(board,links):
    if len(links)>MAX_LISTED:
        return 'size'
    if board.canonical_refs!=[board.url] or board.frames or board.challenge:
        return 'board_identity'
    if re.search(r'\b(?:mehr laden|weitere stellen|nächste seite|filter aktiv|suchergebnis|wartung|fehler)\b'
                 r'|\brel\s*=\s*["\x27]?\s*(?:next|prev)\b|[?&](?:page|offset)=',board.source,re.I):
        return 'continuation'
    if board.jobs or re.search(r'<\s*(?:script|template|iframe|noscript|form|button|select|style)\b|\bdata-',board.source,re.I):
        return 'non_static'
    return None


def direct_gap(page,imprint,count=None,*,links=None):
    # Same bounded structure as the list census. No census or absence
    # claim from an uncounted Jobs heading, even on a successful recheck.
    if links is None:
        links = cards(page)
    gap = static_gap(page,links)
    if gap:
        return gap
    if not links:
        return 'cards'
    if count not in (None,str(len(links))):
        return 'count'
    try:
        StaticList(page,{'imprint':imprint},links)
    except (ValueError,TypeError):
        return 'structure'
    return None


def listing_census(seed,recipe,board,links,today):
    """After routes(): persist only scoped fingerprints from the one current document."""
    gap = 'board_identity' if board.url!=recipe['board'] else static_gap(board,links)
    if gap:
        return None,gap
    if not links:
        if (re.match(r'[0-9]',board.title.strip()) or not vacant_board(board)
                or any(u!=recipe['imprint'] for u in board.links)
                or re.search(r'\b(?:hidden|pagination|loading|aria-busy|onload|onclick|filter)\b',board.source,re.I)):
            return None,'empty'
    else:
        if not re.fullmatch(str(len(links))+r' (?:offene )?Stellenangebote',board.title.strip(),re.I):
            return None,'count'
        try:
            StaticList(board,recipe,links)
        except (ValueError,TypeError):
            return None,'structure'
    scope = sha256(json.dumps(['list-v1',key_for(seed),recipe],sort_keys=True).encode()).hexdigest()
    return dict(scope=scope,day=str(today),routes={
        sha256(url.encode()).hexdigest():sha256(label.encode()).hexdigest()
        for url,(label,_) in links.items()}),None


def listing_priority(current,previous,candidates):
    """Never turn a stored key into a URL. Keep pending changes within this board only."""
    old = previous.get('listing')
    if not current or not isinstance(old,dict) or current['scope']!=old.get('scope'):
        return []
    before,after = old.get('routes'),current['routes']
    if (not isinstance(before,dict) or len(before)>MAX_LISTED or not isinstance(old.get('day'),str)
            or old['day']>=current['day']):
        return []
    new = after.keys()-before.keys()
    changed = {k for k in before.keys() & after.keys() if before[k]!=after[k]}
    current['comparison'] = dict(new_routes=len(new),absent_routes=len(before.keys()-after.keys()),
                                 changed_labels=len(changed))
    pending = old.get('pending',[])
    if not isinstance(pending,list) or len(pending)>MAX_LISTED:
        pending = []
    keys = {sha256(u.encode()).hexdigest():u for u in candidates}
    priority = dict.fromkeys(k for k in pending if isinstance(k,str) and k in keys)
    priority.update((k,None) for k in keys if k in new or k in changed)
    return [keys[k] for k in priority]


def window(candidates,previous,progress,priority=()):
    """Keep two proven SOCIAL identities in view and rotate the remaining slots.
    SQLite provides hashes/offsets only. Fetch exclusively from today's board.
    """
    known = previous.get('inventory',{})
    seen = {item.get('url') for item in known.values() if ROLE.search(item.get('title',''))}
    preferred = [u for u in candidates if u in seen or ROLE.search(
        known.get(sha256(u.encode()).hexdigest(),{}).get('title',''))][:2]
    # At most two changes alongside two retained SOCIAL routes. Keep a rotation slot.
    urgent = [u for u in priority if u not in preferred and u in candidates][:2]
    preferred.extend(urgent)
    rest = [u for u in candidates if u not in preferred]
    offset = previous.get('offset',0)%len(rest) if rest else 0
    selected = (rest[offset:]+rest[:offset])[:LIMIT-len(preferred)]
    progress.update(offset=(offset+len(selected))%len(rest) if rest else 0,
                    inspected=len(preferred)+len(selected))
    return preferred+selected


def check(session,seed,today,trace,saved=None,only=None,*,previous=None,progress=None):
    recipe,board = routes(session,seed,trace,saved)
    links = cards(board)
    if progress is not None and only is None and isinstance(board, MemberBoard):
        # routes() has already checked the directory, legal page and current
        # board binding. No permit() call: it could initiate a network request.
        host = public(board.url)
        if (host == public(seed[2].rstrip('/')+'/') and board.url == recipe['board']
                and session.member_vetoes is not None and host in session.member_vetoes
                and host in session.rules and host not in session.stopped
                and session.reader.member_guard and board.url in session.reader.member_links):
            def allowed(url):
                return (session.rules[host].can_fetch('JAP-Classic',url)
                        and not endpoint(url).path.startswith(session.member_vetoes[host]))
            flags = board_signals(board,session.reader.member_links[board.url],allowed)
            if flags:
                progress['board_signals'] = flags
    if board.jobs:
        if links or (only and only!=board.url):
            raise ValueError('mixed or changed inline posting')
        proof = inline_detail(board,recipe,seed,today)
        proof['member_key'] = key_for(seed)
        proof['number'] = scoped_number(proof['member_key'],recipe,proof['source_id'])
        if progress is not None and not only:
            progress.update(inspected=1,gaps=dict(listing='inline',activity=0,detail=0,outside_window=0))
        return recipe,{proof['number']:proof},False,1
    # Rank SOCIAL first. Other corroborated adverts can establish a
    # first-party source but cannot enter the SOCIAL shortlist.
    candidates = sorted(links,key=lambda u:(not ROLE.search(links[u][0]),not re.search(DATE,links[u][1])))
    census,gap = (None,None) if only else listing_census(seed,recipe,board,links,today)
    activity_open = detail_open = 0
    if only:
        if only not in candidates or not ROLE.search(links[only][0]):
            raise ValueError('not listed')
        candidates = [only]
    elif not saved:
        candidates = daily.rank(candidates[:5],[links[u][0].replace(':',' ') for u in candidates[:5]],trace,'Stellenwahl')+candidates[5:]
    if not only and progress is not None:
        priority = listing_priority(census,previous or {},candidates)
        candidates = window(candidates,previous or {},progress,priority)
        if census is not None:
            census['pending'] = [sha256(u.encode()).hexdigest() for u in priority if u not in candidates]
    proofs,identifiers = {},set()
    for index,u in enumerate(candidates[:LIMIT]):
        try:
            page = observe(session,u)
        except OSError:
            # A failed detail transfer cannot undo the already received board.
            # Keep the pending work, never the failed attempt's detail proofs.
            if progress is not None and census is not None:
                census['pending'] = [sha256(v.encode()).hexdigest() for v in priority]
                progress['board_before_stop'] = (census,index)
            raise
        try:
            proof = detail(page,seed[0],recipe,*links[u],today,identifiers=identifiers)
        except ActivityUnconfirmed:
            activity_open += 1
            continue
        except DuplicatePosting:
            raise
        except (ValueError,KeyError,TypeError,AttributeError):
            detail_open += 1
            gap = gap or 'detail'
            census = None
            continue
        proof['member_key'] = key_for(seed)
        if 'source_id' in proof:
            proof['number'] = scoped_number(proof['member_key'],recipe,proof['source_id'])
        if proof['number'] in proofs:
            raise ValueError('duplicate source posting')
        proofs[proof['number']] = proof
    # A partial list can prove an individual posting, never absence or a delta.
    if census is not None and progress is not None:
        progress['listing'] = census
    full = not only and census is not None and len(proofs)==len(links)
    if not only and not full and progress is not None:
        progress['gaps'] = dict(listing=gap,activity=activity_open,detail=detail_open,
                                outside_window=len(links)-min(len(candidates),LIMIT))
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


def merge(seed,last,stamp,result=None,error='',blocked=False,*,inventory_scope=None):
    state = dict(last,seed=seed,attempt=stamp,error=error,current={},delta=None,
                 status='rot' if blocked else 'gelb')
    state.pop('seen',None)
    state.pop('inspected',None)
    state.pop('gaps',None)
    state.pop('binding',None)
    state.pop('operational_binding',None)
    state.pop('pool_version',None)
    state.pop('portal_hint',None)
    state.pop('board_signals',None)
    state.pop('stop',None)
    if result is None or error or blocked:
        return state
    route,observed,complete,seen = result
    state['seen'] = seen
    if observed:
        if not valid_recipe(seed,route) or (last.get('recipe') and last['recipe']!=route):
            raise ValueError('invalid recipe')
        state.update(recipe=route,success=stamp,current=observed)
    old = last.get('snapshot')
    if complete is True and inventory_scope:
        # An empty board can predate the first recipe. Never compare a new
        # route against a different or unattributable zero-job observation.
        prior_scope = last.get('inventory_scope')
        if prior_scope!=inventory_scope and (prior_scope or not last.get('recipe')):
            old = None
    if complete is True and old is not None:
        gone = old.keys()-observed.keys()
        new = observed.keys()-old.keys()
        # Simultaneous unmatched changes with locator-only keys can be a
        # move, not a closing. Keep the last comparable snapshot intact.
        if gone and new and (any(not old[k].get('source_id') for k in gone)
                             or any(not observed[k].get('source_id') for k in new)):
            state.update(error='Stellenkennung oder Adresswechsel ungeklärt',
                         inventory={**last.get('inventory',{}),**observed})
            return state
    if complete is True:
        delta = dict(baseline=old is None,added=0,changed=0,missing=0)
        if old is not None:
            delta.update(added=len(observed.keys()-old.keys()),missing=len(old.keys()-observed.keys()),
                changed=sum({**old[i],'member_key':key_for(seed)}!={**observed[i],'member_key':key_for(seed)}
                            for i in observed.keys() & old.keys()))
        if inventory_scope:
            state['inventory_scope'] = inventory_scope
        state.update(snapshot=observed,complete_at=stamp,delta=delta,inventory=observed,status='grün')
    else:
        state.update(error='Teilprüfung · kein vollständiger Bestandsvergleich',
                     inventory={**state.get('inventory',{}),**observed})
    return state


def due(states,today):
    return sorted((k for k,v in states.items() if v.get('recipe') and v['status']!='rot'
                   and v['attempt'][:10]<today),key=lambda k:states[k]['attempt'])


def domain(seed):
    return seed[2].removeprefix('https://').removeprefix('www.').rstrip('/')


def next_day(state):
    if state['status']=='rot':
        return None
    # Daily for recipes and proven empty lists. Avoid polling inconclusive
    # unregistered sites every day at the expense of new employers.
    delay = 1 if state.get('recipe') or state['status']=='grün' else 7
    return str(date.fromisoformat(state['attempt'][:10])+timedelta(days=delay))


def legal_key(name):
    # Preserve every word, punctuation and the legal form. Do not fold ß to ss.
    return re.sub(r'\be\. v\.$','e.v.',' '.join(name.lower().split()).replace(' – ',' - '))


def _sensor_matches(conn,rows,stamp,*,pending):
    """Match a fresh legal name, town and postal code. Never join two vacancies."""
    from .social_market import PENDING
    if not permitted(conn) or conn.execute("""SELECT count(*) FROM sqlite_master WHERE
            type='table' AND name IN ('social_reviews','ba_fields')""").fetchone()[0]!=2:
        return
    unique = Counter(legal_key(n) for n,p in rows)
    keys = {(legal_key(n),p):key_for((n,p,h)) for n,p,h in prospective(rows) if unique[legal_key(n)]==1}
    for name,town,ref,checked,raw,title,reason in conn.execute("""
            SELECT r.employer,r.city,r.ref,r.checked,b.data,r.title,r.reason
            FROM social_reviews r JOIN ba_fields b ON r.ref=b.ref AND b.checked=r.checked
            WHERE r.origin='BA' AND r.status='review' AND substr(r.checked,1,10)=?
            ORDER BY r.ref""",(str(stamp.date()),)):
        if not reason or (reason==PENDING)!=pending:
            continue
        try:
            fields = json.loads(raw)
            if (not isinstance(fields,dict) or fields.get('Angebot')!='Arbeit'
                    or 'Mehrere Arbeitsorte' in fields or 'Sensorabgleich' in fields
                    or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}',ref)
                    or datetime.fromisoformat(checked)>stamp):
                continue
            if 'Anzeigenende' in fields and date.fromisoformat(fields['Anzeigenende'])<stamp.date():
                continue
            if 'Erstveröffentlichung' in fields and date.fromisoformat(fields['Erstveröffentlichung'])>stamp.date():
                continue
            postal = fields['Arbeitsort-PLZ']
            if not isinstance(postal,str) or postal not in daily.land.postal_codes(town).split():
                continue
            key = keys.get((legal_key(name),postal+' '+town))
            if key:
                yield key,ref,checked,name,title,town
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            continue


def sensor_links(conn,rows,stamp):
    """Only pending observations can affect the existing discovery queue."""
    result = {}
    for key,ref,*_ in _sensor_matches(conn,rows,stamp,pending=True):
        result.setdefault(key,[]).append(ref)
    return result


def search_agreement(conn,rows,key,state,stamp):
    """After independent verification only. No stored hit enters a request,
    scheduler decision, vacancy proof, or connector recipe.
    """
    from . import social_discovery as discovery
    from .social_market import _same_day
    if (state['status']!='grün' or not state['current']
            or not _same_day(state.get('attempt'),stamp) or state.get('complete_at')!=state['attempt']
            or key_for(state['seed'])!=key or not valid_recipe(state['seed'],state['recipe'])
            or not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='linked_routes'").fetchone()):
        return []
    recipe = state['recipe']
    routes = {sha256(recipe[k].encode()).hexdigest() for k in ('entry','board')}
    matches = []
    for member,ref,checked,name,title,town in _sensor_matches(conn,rows,stamp,pending=False):
        if member!=key:
            continue
        row = conn.execute('SELECT data FROM linked_routes WHERE ref=? AND checked=? AND length(data)<=65536',
                           (ref,checked)).fetchone()
        if not row:
            continue
        try:
            proof = json.loads(row[0])
            if (not _same_day(checked,stamp) or
                    (proof['ba_until'] is not None and datetime.fromisoformat(proof['ba_until']).date()<=stamp.date())):
                continue
            if (proof['kind']!='BA' or proof['sensor']!=discovery.SENSOR+ref
                    or proof['ba_check']!='exact' or proof.get('location_list')
                    or proof.get('provider') is not None or not proof.get('provider_pages') or proof['verification'] is not None
                    or proof['disposition']!=discovery.REVIEW or 'original' in proof
                    or proof['obstacle'] not in ('NO_BOUND_ROUTE','AMBIGUOUS')
                    or proof['search_identity']!=discovery.search_identity(name,title,town)):
                continue
            order = proof['search_order']
            if not isinstance(order,list) or not 1<=len(order)<=5:
                continue
            rank = next((i for i,hit in enumerate(order,1) if hit['route'] in routes),None)
            if rank:
                matches.append(dict(ref=ref,rank=rank))
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            continue
    return matches


# Fixed local Preview ceilings. No configuration or caller-provided increase.
MEMBER_BATCHES = 10
MEMBERS_PER_BATCH = 2
DAY_LIMIT = MEMBER_BATCHES * MEMBERS_PER_BATCH


def usage(states,day):
    today = [v for v in states.values() if v['attempt'][:10]==day]
    return dict(reserved=len(today), discovery=sum(v.get('visit')=='discovery' for v in today),
                recheck=sum(v.get('visit')=='recheck' for v in today),
                remaining=max(0,DAY_LIMIT-len(today)),limit=DAY_LIMIT)


def allocation(remaining,known):
    # No lane may spend the other lane's reserved slot. Rechecks go first.
    slots = min(MEMBERS_PER_BATCH,max(0,remaining))
    rechecks = min(slots,len(known))
    return slots-rechecks,rechecks


def schedule(known,fresh,retry,links,batch,limits):
    discovery,rechecks = limits
    # Keep the third turn for ordinary discovery and delayed retries.
    # Otherwise mix both provenances before any I/O, so a blocked BA lead
    # cannot consume the second slot as well. Rotate the first slot when
    # a due recipe leaves only one place for discovery.
    # Rank only existing sensor_links matches. Stable ties keep queue age.
    linked = sorted((k for k in fresh if k in links),
                    key=lambda k: -len(set(links[k])))
    ordinary = [k for k in fresh if k not in links]
    if batch==3 or batch%2==0 and not linked:
        ranked = retry[:1]+ordinary+linked+retry[1:]
    elif linked and ordinary:
        pair = [linked[0],ordinary[0]]
        ranked = (pair if batch%2 else pair[::-1])+linked[1:]+ordinary[1:]+retry
    else:
        ranked = linked+ordinary+retry
    due_now = known[:rechecks]
    additions = ranked[:discovery]
    # Both slots go to due recipes before any discovery. A third source
    # remains due and keeps its old timestamp for the next rotation.
    return (due_now+additions)[:MEMBERS_PER_BATCH]


def diversify(targets,fresh,links,eligible,states,status):
    """After blocked discovery, leave slot one and all due recipes in order.
    Spend at most the first unused choice on the second directory-only slot.
    """
    runs = status.get('member_runs',[])
    if (len(targets)!=2 or status['model'] or len(runs)<4 or
            any(r['reused'] or states.get(r['id'],{}).get('status')!='rot' for r in runs[-4:])):
        return
    pool = [k for k in fresh if k!=targets[0] and k not in links][:4]
    if len(pool)<2 or targets[1]!=pool[0]:
        return
    targets[1] = daily.rank(pool,[eligible[k][0] for k in pool],status['model'],'Verzeichnisauswahl')[0]
    if status['model']:
        status['model'][0]['member'] = targets[1]


def plan(rows,states,day,prior=()):
    """Persist order only. No stored address or queue id authorizes a request."""
    from itertools import zip_longest
    eligible = {key_for(seed):seed for seed in prospective(rows)}
    held = {domain(s['seed']) for s in states.values() if s['status']=='rot'}
    # A new directory spelling, host alias or address cannot silently create
    # a second connector for an existing identity.
    registered = {legal_key(v['seed'][0]):k for k,v in states.items() if v.get('recipe')}
    domains = {domain(v['seed']):k for k,v in states.items() if v.get('recipe')}
    unique = Counter(legal_key(n) for n,p in rows)
    # Even an unsuccessful attempt under a different spelling must not be
    # retried as a new employer via a parenthesized abbreviation.
    prior_names = {}
    for k,state in states.items():
        name = state['seed'][0]
        prior_names.setdefault(association_veto(name),set()).add((legal_key(name),k))

    def unambiguous(k,name):
        stem = association_veto(name)
        prior = prior_names.get(stem,())
        return all(key==k or stem==label==legal_key(name) for label,key in prior)

    eligible = {k:v for k,v in eligible.items() if unique[legal_key(v[0])]==1
                and unambiguous(k,v[0])
                and registered.get(legal_key(v[0]),k)==k and domains.get(domain(v),k)==k}
    visited = {domain(v['seed']) for v in states.values() if v['attempt'][:10]==day}
    unavailable = held | visited
    fresh = [k for k,v in eligible.items() if k not in states and domain(v) not in unavailable]
    small = [k for k in fresh if eligible[k][1][6:] in daily.land.SCHAUMBURG]
    other = sorted(set(fresh)-set(small))
    order = dict.fromkeys(k for k in prior if k in fresh)
    order.update((k,None) for pair in zip_longest(small,other) for k in pair if k)
    known = due(states,day)
    retry = sorted((k for k,s in states.items() if not s.get('recipe') and k in eligible
                    and domain(eligible[k]) not in unavailable and next_day(s) and next_day(s)<=day),
                   key=lambda k:states[k]['attempt'])
    return eligible,held,list(order),known,retry


def backlog(conn,day,status):
    if not permitted(conn):
        return 0
    rows = {(n,p):h for n,p,h in conn.execute("""SELECT employer,place,home FROM directory_hint
            WHERE checked=(SELECT max(checked) FROM directory_hint)""")}
    states = records(conn)
    _,_,fresh,known,retry = plan(rows,states,day,status.get('member_queue',()))
    status.update(member_due=len(known),member_waiting=len(fresh)+len(retry),
                  member_usage=usage(states,day))
    status['member_queue'] = fresh
    return len(fresh)+len(known)+len(retry)


# Descriptive facts never authorize another request. Store closed vocabulary
# only, with no raw headers, redirect targets, snippets or exception text.
STOP_LABELS = {
    'RESPONSE_CONTROL':'Zusätzliche Antwortvorgaben oder uneindeutige Header',
    'POLICY_UNCERTAIN':'Unklare Zugriffsregeln',
    'POLICY_NO_AGENT':'Keine auswertbare User-Agent-Gruppe',
    'POLICY_PATTERN':'Disallow-Muster nicht sicher auswertbar',
    'POLICY_DELAY':'Crawl-Delay wird nicht unterstützt',
    'POLICY_RATE':'Request-Rate wird nicht unterstützt',
    'REDIRECT_SAME_HOST':'Weiterleitung auf demselben Host nicht freigegeben',
    'REDIRECT_SLASH':'Weiterleitung mit Schrägstrich nicht freigegeben',
    'REDIRECT_OTHER_HOST':'Hostwechsel nicht freigegeben',
    'REDIRECT_UNCLASSIFIED':'Weiterleitungsziel nicht klassifiziert',
    'REDIRECT_UNBOUND':'Weiterleitungsziel fehlt oder ist mehrdeutig',
    'CANONICAL_MISSING':'Kanonische Adresse fehlt',
    'CANONICAL_MULTIPLE':'Mehrere kanonische Adressen',
    'CANONICAL_CONFLICT':'Kanonische Adresse weicht ab',
    'CANONICAL_MARKUP':'Uneindeutige kanonische Auszeichnung',
    'OG_CONFLICT':'Abweichende Open-Graph-Adresse',
    'EMBEDDED_FRAME':'Eingebettete Quelle nicht freigegeben',
    'HTML_SELF_BASE':'HTML-Basis entspricht der Seitenadresse, Prüfung gestoppt',
    'HTML_BASE':'Abweichende oder uneindeutige HTML-Basis',
    'HTML_REFRESH':'Automatische HTML-Weiterleitung',
    'DISALLOWED':'Automatischer Zugriff untersagt',
    'CHALLENGE':'Zugangsschranke erkannt',
    'HTTP_STOP':'Abruf gestoppt',
    'HTTP_STATUS':'HTTP-Antwort nicht akzeptiert',
    'CONTENT_TYPE':'unzulässiger Inhaltstyp',
    'REDIRECT':'Weiterleitung nicht freigegeben',
    'IMPRINT_LINK':'Kein eindeutiger Impressumslink',
    'DELEGATION':'Karriereseite ohne bestätigten Impressumsverweis',
    'BOARD_IDENTITY':'Stellenliste nicht eindeutig zugeordnet',
    'VACANCY_CONFLICT':'Stellenhinweis trotz ausdrücklicher Leermeldung',
    'IMPRINT_MISMATCH':'Impressum und Verzeichnis nicht eindeutig',
    'NO_ROUTE':'Kein eindeutiger Karriereweg',
    'NO_BOARD':'Keine eindeutige Stellenliste',
    'REVIEW_WITHHELD':'Weitere Nutzung nicht freigegeben',
    'POLICY_SIZE':'Zugriffsregeln zu umfangreich',
    'RESPONSE_INVALID':'Antwort nicht lesbar',
    'BUDGET':'Abrufgrenze erreicht',
    'TIMEOUT':'Zeitüberschreitung',
    'TRANSPORT':'Abruf fehlgeschlagen',
    'UNCONFIRMED':'Zuordnung nicht bestätigt',
    'UNCLASSIFIED':'Zugriff oder Seitenidentität nicht bestätigt',
}


def stop_report(exc,attempts):
    message = str(exc)
    code = getattr(exc,'fact',None)
    status = getattr(exc,'status',None)
    if code not in STOP_LABELS:
        code = {
            'robots disallow':'DISALLOWED','challenge':'CHALLENGE',
            'redirect denied':'REDIRECT','permanent redirect':'REDIRECT',
            'ambiguous redirect':'REDIRECT_UNBOUND','access restriction':'HTTP_STOP',
            'invalid response':'RESPONSE_INVALID','policy too large':'POLICY_SIZE',
            'time budget':'BUDGET','response budget':'BUDGET','total byte budget':'BUDGET',
            'imprint link':'IMPRINT_LINK','missing delegation':'DELEGATION',
            'board identity':'BOARD_IDENTITY','imprint mismatch':'IMPRINT_MISMATCH',
            'no route':'NO_ROUTE','no unambiguous board':'NO_BOARD',
            'vacancy conflict':'VACANCY_CONFLICT',
        }.get(message)
    if re.fullmatch(r'unexpected response [1-5][0-9]{2}',message):
        status = int(message[-3:])
        code = 'CONTENT_TYPE' if status==200 else 'HTTP_STATUS'
    if not code:
        code = ('UNCLASSIFIED' if isinstance(exc,Blocked) else 'TIMEOUT' if isinstance(exc,TimeoutError)
                else 'TRANSPORT' if isinstance(exc,OSError) else 'UNCONFIRMED')
    stage = 'identity'
    if isinstance(exc,OSError) and attempts:
        stage = 'robots' if attempts[-1][1]=='robots' or code=='DISALLOWED' else 'page'
    stop = dict(stage=stage,code=code)
    if isinstance(exc,PortalOnly) and exc.gap in LIST_GAPS:
        stop['listing'] = exc.gap
    parts = {'robots':['Robots-Prüfung'],'page':['Seitenprüfung'],'identity':[]}[stage]
    if type(status)==int and 100<=status<=599:
        stop['http'] = status
        parts.append('HTTP '+str(status))
    if code!='HTTP_STATUS':
        parts.append(STOP_LABELS[code])
    if 'listing' in stop:
        parts.append(LIST_GAPS[stop['listing']])
    return stop,' · '.join(parts)


def refresh(conn,rows,status,*,follow=False,member_review=None):
    if not permitted(conn):
        raise Blocked('not a local preview')
    with conn:
        conn.execute('CREATE TABLE IF NOT EXISTS preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
    states = records(conn)
    day = str(daily.now().date())
    eligible,held,fresh,known,retry = plan(rows,states,day,status.get('member_queue',()))
    from . import social_transport
    links = sensor_links(conn,rows,daily.now()) if social_transport.ba_authorized() else {}
    remaining = usage(states,day)['remaining']
    if not remaining or type(status.get('batches',1))!=int or not 1<=status.get('batches',1)<=MEMBER_BATCHES:
        status['member_batch'] = 0
        return
    visited = {domain(v['seed']) for v in states.values() if v['attempt'][:10]==day}
    known = [k for k in known if domain(states[k]['seed']) not in visited]
    targets = schedule(known,fresh,retry,links,status.get('batches',1),allocation(remaining,known))
    diversify(targets,fresh,links,eligible,states,status)
    status['member_overlap'] = len(links)
    status['member_refs'] = sum(map(len,links.values()))
    status.update(member_eligible=len(eligible),member_queue=fresh,member_batch=len(targets))
    runs = status.setdefault('member_runs',[])
    if member_review is not None:
        status['member_batch'] = 0
    for k in targets:
        previous = states.get(k,{})
        visit = 'recheck' if previous.get('recipe') else 'discovery'
        refs = links.get(k,[]) if k in eligible else []
        seed = eligible.get(k)
        if str(daily.now().date())!=day:
            break
        if member_review is not None:
            # Stop, never skip ahead to a different identity on a veto.
            if not seed or member_review.target(k,visit) is not True:
                break
            status['member_batch'] += 1
        if seed and domain(seed) in visited:
            continue
        if not seed or domain(seed) in held:
            seed = previous['seed']
            state = merge(seed,previous,daily.now().isoformat(),error='Verzeichniseintrag nicht erneut bestätigt',
                          blocked=domain(seed) in held)
            requests = 0
        else:
            visited.add(domain(seed))
            # Reserve before I/O. An interrupted visit must not become a retry loop.
            reserved = merge(seed,previous,daily.now().isoformat(),error='Prüfung unterbrochen')
            reserved.update(visit=visit,ba_refs=refs)
            with conn:
                conn.execute('INSERT OR REPLACE INTO preview_member VALUES (?,?)',(k,json.dumps(reserved)))
            s = Session(member_guard=True)
            if member_review is not None:
                s.member_review = member_review
            before = len(status['model'])
            try:
                progress = {}
                result = check(s,seed,daily.now().date(),status['model'],previous.get('recipe'),
                               previous=previous,progress=progress)
                state = merge(seed,previous,daily.now().isoformat(),result,
                              inventory_scope=progress.get('listing',{}).get('scope'))
                if 'listing' in progress:
                    progress['listing']['checked'] = state['attempt']
                state.update(progress)
                if 'gaps' in progress:
                    state['error'] += ' · '+gap_reason(progress['gaps'])
                status['verified'] += sum(bool(ROLE.search(i['title'])) for i in result[1].values())
            except daily.land.ERRORS as exc:
                restricted = isinstance(exc,Blocked) and str(exc) not in ('time budget','response budget','total byte budget')
                stop,reason = stop_report(exc,s.attempts)
                state = merge(seed,previous,daily.now().isoformat(),error=reason,blocked=restricted)
                state['stop'] = stop
                if 'board_before_stop' in progress:
                    census,inspected = progress['board_before_stop']
                    census.update(checked=state['attempt'],detail_stopped=True)
                    state.update(listing=census,seen=len(census['routes']),inspected=inspected)
                if isinstance(exc,PortalOnly):
                    state['portal_hint'] = exc.entry
                if restricted:
                    held.add(domain(seed))
            for step in status['model'][before:]:
                step['member'] = k
            requests = s.reader.requests
        if state['error']:
            status['errors'].append(seed[0]+' · '+state['error'])
        state.update(visit=visit,ba_refs=refs)
        runs.append(dict(requests=requests,reused=visit=='recheck',id=k,ba_refs=refs))
        agreement = search_agreement(conn,rows,k,state,daily.now()) if social_transport.ba_authorized() else []
        if agreement:
            runs[-1]['portal_comparison'] = agreement
        with conn:
            conn.execute('INSERT OR REPLACE INTO preview_member VALUES (?,?)',(k,json.dumps(state)))
    if member_review is not None:
        targets = {run['id'] for run in runs}
    status['member_queue'] = [k for k in fresh if k not in targets]


def coverage(hints,states,day):
    latest = max((h['checked'] for h in hints),default='')
    rows = {(h['employer'],h['place']):h['homepage'] for h in hints if h['checked']==latest}
    eligible,held,_,_,_ = plan(rows,states,day)
    totals = dict(unseen=0,open=0,checked=0,blocked=0,registered=0,excluded=0)
    for h in hints:
        seed = h['employer'],h['place'],h['homepage']
        k = key_for(seed)
        state = states.get(k)
        if k not in eligible:
            label = 'excluded'
        elif domain(seed) in held:
            label = 'blocked'
        elif not state:
            label = 'unseen'
        elif state.get('recipe'):
            label = 'registered'
        else:
            label = 'checked' if state['status']=='grün' else 'open'
        totals[label] += 1
        h.update(stage=label,due=None if label in ('excluded','blocked') else next_day(state) if state else day)
    return totals


def valid_recipe(seed,recipe):
    if (not isinstance(recipe,dict) or set(recipe)!={'version','imprint','entry','board'}
            or type(recipe['version'])!=int or recipe['version']!=1):
        return False
    host = public(seed[2].rstrip('/')+'/')
    legal,entry,board = (recipe[x] for x in ('imprint','entry','board'))
    if not all(isinstance(u,str) and u and normalize(u)==u for u in (legal,entry,board)):
        return False
    path = endpoint(entry).path
    if (public(legal)!=host or not LEGAL.fullmatch(endpoint(legal).path)
            or public(entry) not in {host,'jobs.'+host.removeprefix('www.'),'karriere.'+host.removeprefix('www.')}):
        return False
    if MEMBER_SECTION.fullmatch(path):
        return board==entry and section_shape(host,entry)
    if JOBS_LIST.fullmatch(endpoint(board).path):
        return jobs_pair(host,entry,board)
    return ((PORTAL.fullmatch(path) or BOARD.fullmatch(path) or path=='/' and public(entry)!=host)
            and public(board)==public(entry) and bool(BOARD.fullmatch(endpoint(board).path)))


def current_item(item,number,recipe,today):
    url = item['url']
    expected = sha256(url.encode()).hexdigest()
    if 'source_id' in item:
        try:
            expected = scoped_number(item['member_key'],recipe,item['source_id'])
        except (ValueError,KeyError,TypeError):
            return False
    age = (today-date.fromisoformat(item['posted'])).days
    start = item['start']
    valid = (not start or datetime.strptime(start,'%d.%m.%Y').date()>today)
    fresh = (date.fromisoformat(item['deadline'])>today if item.get('deadline') else bool(start) and age<=30)
    return (recipe.get('version')==1 and normalize(url)==url and candidate(recipe['board'])==public(url)
            and item['postal'] in daily.land.postal_codes(item['city']).split()
            and number==item['number']==expected
            and age>=0 and valid and fresh)


def project(conn,result,jobs,now):
    used = {j.get('source_url') for j in jobs}
    ids = {j['silver_job_id'] for j in jobs}
    states = records(conn)
    hints = result.get('hints',[])
    result['coverage'] = coverage(hints,states,str(now.date()))
    current = {(h['employer'],h['place']):h['homepage'] for h in hints
               if h['stage']!='excluded' and h['checked'][:10]==str(now.date())}
    matches = sensor_links(conn,current,now) if current else {}
    for h in hints:
        h['ba_refs'] = matches.get(key_for((h['employer'],h['place'],h['homepage'])),[])
    bound = {key_for((h['employer'],h['place'],h['homepage'])) for h in hints
             if h['stage'] not in ('blocked','excluded')}
    result.pop('member_queue',None)
    for key,state in states.items():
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
            if status!='rot' and next_day(state)<=str(now.date()):
                status,error = 'gelb','Prüfung fällig'
        if hints and (key not in bound or current.get((name,place))!=home) and status!='rot':
            active,status,error = {},'gelb','Verzeichniseintrag nicht erneut bestätigt'
        if recipe and not valid_recipe(seed,recipe):
            active,status,error,recipe = {},'rot','Prüfweg ungültig',None
        if active and (not recipe or not all(v.get('member_key',key)==key and
                current_item(v,k,recipe,now.date()) for k,v in active.items())):
            active,status,error = {},'gelb','Erneute Bestätigung erforderlich'
        inventory = state.get('inventory',{})
        listing = state.get('listing',{})
        if not isinstance(listing,dict):
            listing = {}
        listed = (isinstance(listing.get('routes'),dict) and len(listing['routes'])<=MAX_LISTED
                  and listing.get('checked')==state['attempt'] and listing.get('day')==str(now.date())
                  and checked<=now and (status!='rot' or listing.get('detail_stopped'))
                  and (not hints or current.get((name,place))==home))
        result['sources'].append(dict(id=key,version=1,employer=name,attempt=state['attempt'],
            kind='Verzeichnis',stop=state.get('stop'),ba_refs=state.get('ba_refs',[]),portal_hint=state.get('portal_hint'),office=recipe['board'] if recipe else home,registered=bool(recipe),
            status=status,error=error,success=state.get('success'),complete_at=state.get('complete_at'),
            count=len(active) if active or status=='grün' else None,previous=len(inventory),
            social=sum(bool(ROLE.search(i['title'])) for i in active.values()),
            listing_at=listing.get('checked'),listed=len(listing['routes']) if listed else None,
            listing_changes=listing.get('comparison') if listed else None,
            inspected=state.get('inspected'),seen=state.get('seen'),last_gaps=last_gaps(state),
            delta=state['delta'] if status=='grün' else None,
            last_items=[dict(number=k[:10],title=i['title'],city=i['city']) for k,i in inventory.items()
                        if k not in active],
            due=None if status=='rot' else next_day(state)))
        for number,item in active.items():
            if not ROLE.search(item['title']):
                continue
            url = item['url']
            row_id = 4_000_000_000+int(number[:12],16)
            if url in used or row_id in ids:
                continue
            used.add(url)
            ids.add(row_id)
            proof = {'Verzeichnis':DIRECTORY,'Webseite':home,'Impressum':recipe['imprint'],
                     'Karriere':recipe['entry'],'Liste':recipe['board'],'Veröffentlicht':item['posted'],
                     'Beginn':item['start'] or 'offen','Frist':item.get('deadline','offen'),'PLZ':item['postal'],
                     'Anforderungen':'Abschluss und Gleichwertigkeit offen'}
            jobs.append(dict(silver_job_id=row_id,origin='Mitglied',daily_id=key,member_id=number,
                company_name=name,title=item['title'],city=item['city'],last_checked=state['attempt'],
                source_url=url,product_readiness_status='exact_match',
                vacancy_identity=(key,number,url,item['hash']),source_details={'Arbeitgeber':proof},
                review_reason='Aktuell gelistet · Beginn '+proof['Beginn']+' · Bewerbungsfrist '+proof['Frist']))


def reopen(conn,url,key):
    states = records(conn)
    state = states.get(key)
    if (not state or not state.get('recipe') or state.get('status')=='rot'
            or state['attempt'][:10]!=str(daily.now().date())):
        return
    seed = tuple(state['seed'])
    if key_for(seed)!=key or not valid_recipe(seed,state['recipe']) or not any(item['url']==url for item in state['current'].values()):
        return
    rows = daily.members(daily.directory(Session(advisor=False,member_guard=True)))
    eligible,held,_,_,_ = plan(rows,states,str(daily.now().date()))
    if eligible.get(key)!=seed or domain(seed) in held:
        return
    session = Session(advisor=False,member_guard=True)
    _,proofs,_,_ = check(session,seed,daily.now().date(),[],state['recipe'],url)
    if len(proofs)==1 and all(ROLE.search(v['title']) and state['current'].get(k)==v for k,v in proofs.items()):
        return session.pages[url].source
