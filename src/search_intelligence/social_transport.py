"""Read-only HTTPS for individually reviewed public research routes."""
import http.client
import ipaddress
import re
import socket
import time
from sys import audit
from urllib.parse import quote_plus, urljoin, urlsplit


DIRECTORY = 'https://www.paritaetischer.de/mitgliedsorganisationen/unsere-mitgliedsorganisationen/'


class Blocked(OSError):
    """Optional diagnostics. The exception type and message still determine the stop."""
    def __init__(self, *args, fact=None, status=None):
        super().__init__(*args)
        self.fact = fact
        self.status = status


def ba_authorized():
    """No documented machine-use grant. Never infer one from a key or a client flag."""
    return False


def require_ba():
    if not ba_authorized():
        raise Blocked('BA automation withheld', fact='BA_NO_GRANT')


def check_publisher(host):
    name = host.lower().rstrip('.')
    if name == 'arbeitsagentur.de' or name.endswith('.arbeitsagentur.de'):
        require_ba()


def redirect_fact(origin, locations):
    """Describe a rejected Location without resolving, logging or authorizing it."""
    if not isinstance(locations,list) or len(locations)!=1:
        return 'REDIRECT_UNBOUND'
    target = locations[0]
    if not isinstance(target,str) or len(target)>400:
        return 'REDIRECT_UNCLASSIFIED'
    # Only simple absolute paths or exact HTTPS origins. This does not prove
    # public reachability, equivalence, robots permission or employer identity.
    m = re.fullmatch(r'(?:https://([a-z0-9.-]+))?(/(?:[a-zA-Z0-9_-]+/)*(?:[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*)?)',target)
    if not m:
        return 'REDIRECT_UNCLASSIFIED'
    if m[1] and m[1]!=origin.hostname:
        return 'REDIRECT_OTHER_HOST'
    if not origin.query and not origin.path.endswith('/') and m[2]==origin.path+'/':
        return 'REDIRECT_SLASH'
    return 'REDIRECT_SAME_HOST'


class PermanentRedirect(Blocked):
    """Report one Location without granting permission for a second GET."""
    def __init__(self, location, *, fact=None, status=None):
        super().__init__('permanent redirect',fact=fact,status=status)
        self.location = location


def endpoint(url):
    if not url.isascii() or re.search(r'[\\\s\x00-\x1f\x7f#]|%(?![a-fA-F0-9]{2})', url):
        raise Blocked("invalid URL")
    try:
        u = urlsplit(url)
        if (u.scheme != 'https' or not u.hostname or u.netloc != u.hostname
                or not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}', u.hostname)
                or u.hostname.endswith(('.local', '.localhost', '.internal'))
                or u.path.startswith('//')):
            raise Blocked("invalid origin")
    except ValueError as exc:
        raise Blocked("invalid URL") from exc
    return u


def vacancy_path(target):
    return (not target.query and len(target.path)<=200
            and re.fullmatch(r'/(?:wp-content/uploads|uploads|jobs|stellenangebote)/'
                             r'(?:20\d\d/(?:0[1-9]|1[0-2])/)?[A-Za-z0-9_-]+\.pdf',target.path,re.ASCII)
            and not re.search('bewerb|apply|login|admin|register|anmeld|datenschutz',target.path,re.I))


def public_address(host):
    check_publisher(host)
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not answers:
        raise Blocked("no address")
    for answer in answers:
        ip = ipaddress.ip_address(answer[4][0])
        if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local
                or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
            raise Blocked("non-public address")
    return answers[0][4][0]


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Connect only to the reviewed numeric answer. Keep TLS and Host on the DNS name.
        self.connect_stage = "DNS"
        ip = public_address(self.host)
        # A local observer can veto the numeric lookup by create_connection.
        # Announce the validated selection, never accept a replacement.
        self.connect_stage = "PIN"
        audit('jap.classic.https_pin',self.host,ip,443)
        self.connect_stage = "CONNECT"
        with socket.create_connection((ip, 443), timeout=self.timeout) as raw:
            self.connect_stage = None  # No inference once the TLS handshake starts.
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _member_length(headers):
    """Additional stops for directory research. No response grants a route."""
    lengths = headers.get_all('Content-Length') or []
    transfers = headers.get_all('Transfer-Encoding') or []
    if (headers.defects or len(headers.get_all('Content-Type') or []) != 1
            or any(field in headers for field in ('Content-Encoding','Retry-After',
                   'WWW-Authenticate','Proxy-Authenticate','X-Robots-Tag','Refresh','Location','Trailer'))):
        raise Blocked('member response controls',fact='RESPONSE_CONTROL')
    if not lengths and len(transfers)==1 and transfers[0].lower()=='chunked':
        return None
    if transfers or len(lengths)!=1 or not re.fullmatch('[0-9]{1,7}',lengths[0]):
        raise Blocked('uncertain framing',fact='RESPONSE_INVALID')
    return int(lengths[0])


class Reader:
    def __init__(self, allowed, *, report_redirects=False, member_guard=False):
        self.member_guard = member_guard
        self.member_links = {}
        self.report_redirects = report_redirects
        self.allowed = frozenset(allowed)
        self.stopped = False
        self.requests = 0
        self.first_connect_stop = None
        self.last = 0
        self.deadline = None
        self.bytes_read = 0
        self.byte_limit = None

    def read(self, url, *, api_key=None, asset=None):
        if asset == 'directory' and (api_key or url!=DIRECTORY or self.allowed!={url} or self.byte_limit!=4_000_000):
            raise Blocked('invalid directory scope')
        if asset == 'vacancy-pdf':
            target = endpoint(url)
            if (self.allowed != {url} or api_key or not target.hostname.endswith('.de')
                    or not vacancy_path(target) or self.byte_limit is None):
                raise Blocked('invalid document scope')
        if asset not in (None,'directory','vacancy-pdf','robots','state-index','script','stylesheet'):
            raise Blocked('unsupported resource')
        if asset == 'robots':
            target = endpoint(url)
            if api_key or self.allowed != {url}:
                raise Blocked('invalid scope')
            if asset == 'robots' and (target.path != '/robots.txt' or target.query):
                raise Blocked('invalid policy route')
        if asset == "state-index" and (url != STATE_INDEX or self.allowed != {STATE_INDEX} or api_key):
            raise Blocked("invalid index route")
        if api_key and (self.allowed != {url} or not ba_endpoint(url)):
            raise Blocked("invalid credential destination")
        if self.deadline is None:
            self.deadline = time.monotonic() + 40
        for hop in range(4):
            if self.stopped or url not in self.allowed or self.requests >= 14:
                raise Blocked("outside authorization or budget")
            u = endpoint(url)
            check_publisher(u.hostname)
            time.sleep(max(0, self.last + 1 - time.monotonic()))
            self.last = time.monotonic()
            remaining = self.deadline - self.last
            if remaining <= 0:
                raise Blocked("time budget")
            self.requests += 1
            conn = PinnedHTTPS(u.hostname, timeout=min(4, remaining))
            try:
                headers = {'User-Agent': 'JAP-Classic/1.0 (public job research)'}
                if api_key:
                    headers['X-API-Key'] = api_key
                conn.request('GET', (u.path or '/') + ('?' + u.query if u.query else ''), headers=headers)
                r = conn.getresponse()
                if r.status in (401, 403, 407, 429, 503):
                    self.stopped = True
                    raise Blocked("access restriction",status=r.status)
                if r.status in (301, 302, 303, 307, 308):
                    if asset=='vacancy-pdf' or api_key or not r.getheader('Location'):
                        raise Blocked("redirect denied",status=r.status)
                    if self.report_redirects and self.allowed == {url}:
                        locations = r.headers.get_all('Location')
                        fact = redirect_fact(u,locations)
                        if asset is not None or r.status not in (301, 308):
                            raise Blocked('redirect denied',fact=fact,status=r.status)
                        if not locations or len(locations) != 1:
                            raise Blocked('ambiguous redirect',fact=fact,status=r.status)
                        raise PermanentRedirect(locations[0],fact=fact,status=r.status)
                    url = urljoin(url, r.getheader('Location'))
                    continue
                types = {"directory": ("text/html",), "vacancy-pdf": ("application/pdf",), "robots": ("text/plain",),
                         "script": ("application/javascript", "text/javascript"),
                         "state-index": ("application/json",),
                         "stylesheet": ("text/css",),
                         None: ("application/json" if api_key else "text/html",)}[asset]
                if r.status != 200 or r.headers.get_content_type() not in types:
                    raise Blocked(f"unexpected response {r.status}",status=r.status)
                if asset=='vacancy-pdf':
                    lengths = r.headers.get_all('Content-Length') or []
                    if (r.getheader('Content-Encoding') or len(r.headers.get_all('Content-Type') or [])!=1
                            or len(lengths)>1 or lengths and (r.getheader('Transfer-Encoding')
                            or not re.fullmatch('[0-9]{1,7}',lengths[0]) or int(lengths[0])>1_000_000)):
                        raise Blocked('ambiguous document')
                expected = _member_length(r.headers) if self.member_guard else None
                data = bytearray()
                while chunk := r.read1(16384):
                    data.extend(chunk)
                    self.bytes_read += len(chunk)
                    if self.byte_limit and self.bytes_read > self.byte_limit:
                        raise Blocked('total byte budget')
                    if asset == 'robots' and len(data)>256000:
                        raise Blocked('policy too large')
                    if len(data) > (3_900_000 if asset=="directory" else 1_000_000) or time.monotonic() > self.deadline:
                        raise Blocked("response budget")
                if expected is not None and len(data)!=expected:
                    raise Blocked('incomplete response',fact='RESPONSE_INVALID')
                if asset=='vacancy-pdf':
                    if ((lengths and int(lengths[0])!=len(data))
                            or not data.startswith(b'%PDF-') or not data.rstrip().endswith(b'%%EOF')
                            or re.search(rb'/(?:Encrypt|JavaScript|JS|OpenAction|Launch|EmbeddedFile)\b',data)):
                        raise Blocked('unsupported PDF')
                    return url, bytes(data)
                encoding = 'iso-8859-15' if u.hostname == 'www.dzhw.eu' and r.headers.get_content_charset() == 'iso-8859-15' else 'utf-8'
                body = data.decode(encoding)
                if self.member_guard and asset is None and not api_key:
                    # Bind a bounded declaration to this exact completed response.
                    fields = r.headers.get_all('Link') or []
                    self.member_links[url] = (None if not fields else fields[0]
                        if len(fields)==1 and len(fields[0])<=512 and fields[0].isascii()
                        and not re.search(r'[\x00-\x1f\x7f]',fields[0]) else '')
                return url, body
            except (PermissionError, socket.gaierror) as exc:
                # Charge the attempt as before. Only the first guarded robots
                # connection can prove a pre-HTTP stop for this reader.
                stage = getattr(conn, 'connect_stage', None)
                if self.member_guard and self.requests == 1 and asset == 'robots':
                    if isinstance(exc, PermissionError) and stage in ('DNS', 'PIN', 'CONNECT'):
                        self.first_connect_stop = stage + '_DENIED'
                    elif stage == 'DNS' and exc.errno == socket.EAI_AGAIN:
                        self.first_connect_stop = 'DNS_TEMPORARY'
                raise
            except (http.client.HTTPException, UnicodeError, ValueError) as exc:
                raise Blocked("invalid response") from exc
            finally:
                conn.close()
        raise Blocked("redirect limit")


BA = ('https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs'
      '?was=Sozialarbeit&wo=Hannover&umkreis=10&page=1&size=5&angebotsart=1')
BA_SAMPLE = BA.replace('size=5&', 'size=100&')
STATE_INDEX = "https://karriere.niedersachsen.de/api/job-links"


# Closed public BA search vocabulary. No host, path, free text or profile
# fields supplied by a user, a model, a response or a stored cursor.
BA_AREAS = (('Hannover',50), ('Neustadt am Rübenberge',25), ('Stadthagen',25))
BA_TERMS = ('Sozialarbeit','Sozialpädagogik','Schulsozialarbeit','Jugendhilfe',
            'Familienberatung','Elternberatung','Erziehungsberatung','Pflegekinderdienst',
            'Psychosoziale Beratung','Jugendberatung','Sozialdienst','Kinder- und Jugendhilfe')
BA_SIZE = 100
BA_BASE = BA.partition('?')[0]
BA_ROUTES = {(term,town):BA_BASE+'?was='+quote_plus(term)+'&wo='+quote_plus(town)+'&umkreis='+str(radius)
             for term in BA_TERMS for town,radius in BA_AREAS}
BA_PREFIXES = frozenset(BA_ROUTES.values())


def ba_url(term,town,page):
    if type(page)!=int or not 1<=page<=999:
        raise Blocked('BA page')
    return BA_ROUTES[term,town]+f'&page={page}&size={BA_SIZE}&angebotsart=1'


def ba_endpoint(url):
    if url in (BA,BA_SAMPLE):
        return True
    prefix, sep, tail = url.partition('&page=')
    return bool(sep and prefix in BA_PREFIXES and re.fullmatch('[1-9][0-9]{0,2}&size=100&angebotsart=1',tail))
