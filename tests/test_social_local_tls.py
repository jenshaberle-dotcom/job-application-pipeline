"""Real loopback TLS for synthetic member discovery. No installed Preview or live hosts."""
from contextlib import closing
from datetime import datetime, timedelta
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
from threading import Event, Thread
import time
from types import SimpleNamespace
import unittest
from urllib.parse import quote_plus
from unittest.mock import patch

from scripts.social_preview_server import research_selected, server
from src.search_intelligence import social_discovery as discovery, social_linked
from src.search_intelligence import social_daily as daily, social_members as members
from src.search_intelligence import social_market as market, social_transport as wire
from src.search_intelligence.social_preview import save_ba_fields, save_review


# The product parses .de directory entries. Only .test names appear on the
# isolated TLS connection, including for the fixed directory resource.
INDEX = wire.endpoint(wire.DIRECTORY).hostname
ONE, TWO = 'qa-wiesenhaus.de', 'qa-torwerk.de'
NAMES = {ONE: 'Wiesenhaus Testverein e. V.', TWO: 'Torwerk Testzentrum gGmbH'}
BA = wire.endpoint(discovery.SENSOR+'QA-1').hostname
SEARCH = 'search.test'
WIRE = {BA: 'sensor.test', SEARCH: 'search.test', INDEX: 'directory.test', ONE: 'meadow.test', TWO: 'gate.test'}
PLACE = '30165 Hannover'
ROLE = 'Sozialarbeiter (m/w/d)'
OTHER = 'Haustechniker (m/w/d)'
ROBOTS = 'User-agent: *\nDisallow: /privat/'
START = datetime(2026, 12, 31, 11).astimezone()


def certificates(root):
    exe = shutil.which('openssl')
    git = Path('C:/Program Files/Git/usr/bin/openssl.exe')
    if not exe and git.is_file():
        exe = str(git)
    if not exe:
        raise unittest.SkipTest('OpenSSL CLI required for ephemeral test CA')

    def run(*args):
        subprocess.run([exe, *args], cwd=root, check=True, timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    # Neither CA nor server key leaves this temporary directory.
    (root/'req.cfg').write_text('[req]\ndistinguished_name=dn\n[dn]\n')
    run('req', '-config', 'req.cfg', '-x509', '-newkey', 'ec', '-pkeyopt',
        'ec_paramgen_curve:P-256', '-nodes', '-days', '1', '-subj', '/CN=Local fixture CA',
        '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign',
        '-addext', 'subjectKeyIdentifier=hash', '-keyout', 'issuer.key', '-out', 'issuer.pem')
    run('req', '-config', 'req.cfg', '-new', '-newkey', 'ec', '-pkeyopt',
        'ec_paramgen_curve:P-256', '-nodes', '-subj', '/CN=Fixture',
        '-keyout', 'leaf.key', '-out', 'leaf.csr')
    (root/'ext.cfg').write_text('basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n'
                                'authorityKeyIdentifier=keyid\nsubjectAltName=' +
                                ','.join('DNS:'+name for name in WIRE.values()))
    run('x509', '-req', '-in', 'leaf.csr', '-CA', 'issuer.pem', '-CAkey', 'issuer.key',
        '-set_serial', '2', '-days', '1', '-extfile', 'ext.cfg', '-out', 'leaf.pem')
    host = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    host.load_cert_chain(root/'leaf.pem', root/'leaf.key')
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cafile=str(root/'issuer.pem'))
    return host, client


class LocalServer(HTTPServer):
    def server_bind(self):
        # Avoid HTTPServer's reverse DNS lookup even on the local interface.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()


class Portal(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        host = self.headers.get('Host')
        if (host != self.connection.fixture_sni or self.headers.get('Cookie')
                or self.headers.get('Authorization') or self.headers.get('X-API-Key')):
            self.send_error(403)
            return
        site = self.server.fixture
        site.requests.append((host, self.path))
        status, body, *location = site.pages.get((host, self.path), (404, ''))
        self.send_response(status)
        mime = 'text/html'
        self.send_header('Content-Type', 'text/plain' if self.path == '/robots.txt' else mime)
        for link in getattr(site, 'link_headers', {}).get((host,self.path), ()):
            self.send_header('Link',link)
        if location:
            self.send_header('Location', location[0])
        data = body.encode()
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def html(url, body):
    return f'<html><head><link rel="canonical" href="{url}"></head><body>{body}</body></html>'


def market_hints(conn, summary):
    for i, name in enumerate(NAMES.values()):
        signal = market.Signal(name, 'Beratung', 'Hannover',
                               sensor_fields=(('Angebot', 'Arbeit'), ('Arbeitsort-PLZ', '30165')))
        stamp = daily.now().isoformat()
        ref = f'QA-{i}'
        save_review(conn, 'BA', ref, signal, stamp, market.PENDING)
        save_ba_fields(conn, ref, stamp, signal)
    summary['ba'] = len(NAMES)


class CareerWire(unittest.TestCase):
    dist = None  # Optional local SOCIAL build for a browser check.

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='JAP-Social-QA-')))
        self.db = self.root/'fixture.sqlite3'
        self.db.touch()
        host, self.client = certificates(self.root)
        host.set_servername_callback(lambda sock, name, _: setattr(sock, 'fixture_sni', name))
        tls = self.enterContext(LocalServer(('127.0.0.1', 0), Portal))
        tls.socket = host.wrap_socket(tls.socket, server_side=True)
        tls.fixture = self
        self.address = tls.server_address
        self.pages = {}
        self.requests = []
        self.serve(tls)
        self.clock = self.enterContext(patch.object(daily, 'now', return_value=START))
        self.enterContext(patch.object(daily, 'market', market_hints))
        self.enterContext(patch.object(daily, 'refresh', return_value=None))
        self.advisor = self.enterContext(patch.object(daily.research, 'choose_local', return_value=None))
        self.enterContext(patch.object(wire, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=lambda _: None)))
        self.production_connection = wire.PinnedHTTPS
        self.enterContext(patch.object(wire, 'PinnedHTTPS', self.connection))
        for name in WIRE.values():
            self.pages[name, '/robots.txt'] = (200, ROBOTS)
        rows = ''.join(f'<div class="memberOrg-art-info-name"><li>{name}</li><li>{PLACE}</li></div>'
                       f'<div class="memberOrg-art-info-web"><a href="https://{domain}/">Web</a></div>'
                       for domain, name in NAMES.items())
        self.pages[WIRE[INDEX], wire.endpoint(wire.DIRECTORY).path] = (200, html(wire.DIRECTORY, rows))
        self.listing(ONE, {'a': ROLE})
        self.listing(TWO, {'b': OTHER})
        (self.root/'assets').mkdir()
        self.api = self.enterContext(server(self.dist or self.root, self.db, native=True))
        self.serve(self.api)

    def serve(self, http):
        worker = Thread(target=http.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(http.shutdown)

    def connection(self, logical, *, timeout):
        address = self.address

        class Loopback(HTTPSConnection):
            def connect(inner):
                with socket.create_connection(address, timeout=inner.timeout) as raw:
                    inner.sock = self.client.wrap_socket(raw, server_hostname=inner.host)

        return Loopback(WIRE[logical], timeout=timeout, context=self.client)

    def listing(self, domain, jobs, *, deadline='2027-01-31', identifier=None):
        name, host = NAMES[domain], WIRE[domain]
        base = 'https://'+domain
        board = '/stellenangebote/' if domain == ONE else '/jobs/stellenmarkt/'
        legal = '<a href="/impressum/">Impressum</a>'
        back = f'<a href="{board}">Stellenangebote</a>'
        entry = back if domain == ONE else '<a href="/karriere/">Karriere</a>'

        def page(path, text):
            self.pages[host, path] = (200, html(base+path, text))

        page('/', name+legal+entry)
        page('/impressum/', f'<h1>Impressum</h1><address>{name} · {PLACE}</address>')
        if domain == TWO:
            page('/karriere/', '<h1>Karriere</h1>'+name+legal+back)
        cards = []
        for key, title in jobs.items():
            path = '/stellen/angebot-'+key+'/'
            cards.append(f'<a href="{path}">{title}</a><p>In Hannover</p>')
            posting = dict(url=base+path, title=title, datePosted='2026-12-29', validThrough=deadline,
                           hiringOrganization=dict(name=name, sameAs=base+'/', **{'@type':'Organization'}),
                           jobLocation={'@type':'Place', 'address':{'@type':'PostalAddress', 'postalCode':'30165',
                                        'addressLocality':'Hannover', 'addressCountry':'DE'}},
                           **{'@context':'https://schema.org', '@type':'JobPosting'})
            if identifier is not None:
                posting['identifier'] = identifier
            page(path, f'<h1>{title}</h1>'+legal+back+
                 '<script type="application/ld+json">'+json.dumps(posting)+'</script>'+
                 'Wir suchen in Hannover. Bewerbungsfrist: '+datetime.fromisoformat(deadline).strftime('%d.%m.%Y')+'.')
        title = f'{len(jobs)} Stellenangebote' if jobs else 'Stellenangebote'
        page(board, f'<h1>{title}</h1>'+legal+(''.join(cards) or '<p>Aktuell keine Stellenangebote.</p>'))

    def day(self, offset):
        self.requests.clear()
        self.clock.return_value = START+timedelta(days=offset)
        self.api.daily(Event())
        with closing(HTTPConnection(*self.api.server_address, timeout=4)) as conn:
            conn.request('GET', '/api/v1/product-v1')
            with conn.getresponse() as reply:
                self.assertEqual(reply.status, 200)
                self.payload = json.load(reply)
        with closing(sqlite3.connect(self.db)) as db:
            self.states = members.records(db)
        self.summary = self.payload['daily']
        return {s['employer']:s for s in self.summary['sources']}

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_registration_replay_and_complete_diff(self):
        sources = self.day(0)
        pool = self.payload['source_connector_overview']['research_pool']
        register = self.payload['source_connector_overview']['registry']
        self.assertEqual(register['with_current_job'],2)
        self.assertTrue(all(row['complete'] for row in register['groups']))
        self.assertEqual({s['pool_version'] for s in self.states.values()},{register['version']})
        self.assertEqual(pool['by_origin'], {'BA':2,'Directory':2})
        self.assertEqual((pool['registered_recipes'],pool['complete_today'],pool['repeat_today']),(2,2,0))
        self.assertEqual(len(pool['groups']),2)
        self.assertTrue(all(len(g['observations'])==2 for g in pool['groups']))
        self.assertNotIn('https:',json.dumps(pool))
        self.assertEqual(self.summary['member_overlap'], 2)
        self.assertEqual(len(sources), 2)
        for item in sources.values():
            self.assertTrue(item['registered'], item)
            self.assertTrue(item['delta']['baseline'])
            self.assertEqual(item['count'], 1)
        self.assertEqual(sources[NAMES[TWO]]['social'], 0)
        self.assertIn((WIRE[TWO], '/karriere/'), self.requests)
        jobs = self.payload['job_readiness']
        self.assertEqual([j['title'] for j in jobs if j.get('member_id')], [ROLE])
        member, = [j for j in jobs if j.get('member_id')]
        self.assertEqual((member['local_qualification'], member['profile_fit_decision']), ('open', 'open'))
        hints = [j for j in jobs if j['origin']=='BA']
        self.assertEqual(len(hints), 2)
        self.assertTrue(all(j['product_readiness_status']!='exact_match' for j in hints))
        self.requests.clear()
        self.api.daily(Event())
        self.assertEqual(self.requests, [])  # Reopening on the same day cannot repeat visits.
        recipes = {k:v['recipe'] for k,v in self.states.items()}
        same = self.day(1)
        self.assertEqual(self.payload['source_connector_overview']['research_pool']['repeat_today'],2)
        self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'],2)
        self.assertEqual(len(self.summary['member_runs']), 2)
        self.assertTrue(all(r['reused'] for r in self.summary['member_runs']))
        self.assertEqual({k:v['recipe'] for k,v in self.states.items()}, recipes)
        self.assertEqual(same[NAMES[ONE]]['delta'], dict(baseline=False, added=0, changed=0, missing=0))
        self.listing(ONE, {'a':ROLE, 'c':ROLE}, deadline='2027-02-08')
        self.assertEqual(self.day(2)[NAMES[ONE]]['delta'], dict(baseline=False,added=1,changed=1,missing=0))
        self.listing(ONE, {'c':ROLE}, deadline='2027-02-08')
        last = self.day(3)[NAMES[ONE]]
        self.assertEqual(last['delta'], dict(baseline=False,added=0,changed=0,missing=1))
        snapshot = self.states[last['id']]['snapshot']
        self.listing(ONE, {k:ROLE for k in 'cdefgh'}, deadline='2027-02-08')
        seen = set()
        for offset in (4,5,6):
            partial = self.day(offset)[NAMES[ONE]]
            pool = self.payload['source_connector_overview']['research_pool']
            register = self.payload['source_connector_overview']['registry']
            self.assertEqual(sum(row['complete'] for row in register['groups']),1)
            self.assertEqual(pool['directory_stages']['pending'],1)
            self.assertEqual((pool['registered_recipes'],pool['complete_today']),(2,1))
            self.assertEqual(partial['listed'],6)
            self.assertEqual((partial['status'], partial['seen'], partial['inspected']), ('gelb',6,5))
            self.assertIsNone(partial['delta'])
            self.assertEqual(self.states[last['id']]['snapshot'], snapshot)
            seen.update(path for host,path in self.requests if host==WIRE[ONE] and path.startswith('/stellen/'))
        self.assertEqual(len(seen), 6)
        self.pages[WIRE[ONE], '/robots.txt'] = (200, 'User-agent: *\nDisallow: /')
        blocked = self.day(7)[NAMES[ONE]]
        self.assertEqual(blocked['complete_at'], last['complete_at'])
        self.assertEqual((blocked['status'],blocked['delta']), ('rot',None))
        self.assertEqual(self.states[last['id']]['snapshot'], snapshot)
        self.assertEqual([p for h,p in self.requests if h==WIRE[ONE]], ['/robots.txt'])

    def test_directory_initials_keep_the_complete_seed_on_recheck(self):
        name = 'Verbund regionale Bildung e.V. (VRB)'
        for key,(status,body) in self.pages.items():
            self.pages[key] = status,body.replace(NAMES[ONE],name)
        for offset in (0,1):
            sources = self.day(offset)
            self.assertTrue(self.payload['ba_withheld'])
            self.assertEqual(self.summary['member_usage']['reserved'],2)
            self.assertTrue(sources[name]['registered'])
            self.assertEqual(self.states[sources[name]['id']]['seed'][0],name)
            registry = self.payload['source_connector_overview']['registry']
            self.assertEqual((registry['with_current_job'],registry['complete_repeat']),(2,2*offset))
        key = WIRE[INDEX],wire.endpoint(wire.DIRECTORY).path
        status,body = self.pages[key]
        self.pages[key] = status,body.replace(name,name.split(' (')[0])
        self.day(2)
        self.assertFalse(any(h==WIRE[ONE] for h,_ in self.requests))
        # An unconfirmed due record still counts as an attempt without I/O.
        self.assertEqual(self.summary['member_usage']['reserved'],2)
        self.assertEqual(sum(r['requests']==0 for r in self.summary['member_runs']),1)

    def test_no_ba_grant_directory_registration_and_due_recheck(self):
        with patch.object(daily, 'market', side_effect=AssertionError) as market_call:
            for day in (0, 1):
                sources = self.day(day)
                self.assertTrue(self.payload['ba_withheld'])
                self.assertTrue(self.summary['ba_withheld'])
                self.assertEqual(self.summary['member_usage']['limit'], 20)
                self.assertEqual(self.summary['member_usage']['reserved'], 2)
                self.assertEqual({host for host,_ in self.requests}, {WIRE[INDEX],WIRE[ONE],WIRE[TWO]})
                self.assertEqual(len(sources), 2)
                self.assertTrue(all(src['registered'] and src['delta']['baseline']==(day==0)
                                    for src in sources.values()))
                self.assertEqual(sum(run['reused'] for run in self.summary['member_runs']), 2*day)
                self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'], 2*day)
                self.assertEqual(len(self.payload['job_readiness']), 1)
                self.requests.clear()
                self.api.daily(Event())
                self.assertEqual(self.requests, [])
            market_call.assert_not_called()

    def test_partial_explains_board_detail_and_budget_without_promoting_candidates(self):
        host = WIRE[ONE]
        self.listing(ONE,{str(i):ROLE for i in range(45)})
        for i in range(1,5):
            key = host,f'/stellen/angebot-{i}/'
            status,body = self.pages[key]
            # Two dates explicitly past and two different hiring organizations.
            if i<=2:
                body = body.replace('2027-01-31','2026-12-30').replace('31.01.2027','30.12.2026')
            else:
                body = body.replace(NAMES[ONE],NAMES[TWO])
            self.pages[key] = status,body
        key = host,'/stellenangebote/'
        status,body = self.pages[key]
        self.pages[key] = status,body.replace('</body>','<script></script></body>')
        row = self.day(0)[NAMES[ONE]]
        self.assertEqual(row['last_gaps'],dict(listing='non_static',activity=2,detail=2,outside_window=40))
        self.assertIn('40 weitere Links ungeprüft',row['error'])
        state = self.states[row['id']]
        for change in ({'listing':'untrusted'},{'detail':3},{'extra':True},{'activity':False}):
            self.assertIsNone(members.last_gaps(dict(state,gaps={**state['gaps'],**change})))
        self.assertEqual((row['count'],row['seen'],row['inspected'],row['listed']),(1,45,5,None))
        self.assertEqual((row['status'],row['delta'],row['complete_at']),('gelb',None,None))
        self.assertTrue(row['registered'])
        self.assertEqual(sum(h==host and p.startswith('/stellen/') for h,p in self.requests),5)
        self.assertNotIn(WIRE[BA],{h for h,p in self.requests})
        self.pages[key] = status,body.replace('</body>','<a rel="next" href="/seite/2/">Weiter</a></body>')
        partial = self.day(1)[NAMES[ONE]]
        self.assertEqual(partial['last_gaps']['listing'],'continuation')
        self.assertIsNone(partial['listed'])
        self.assertIsNone(partial['delta'])
        self.assertFalse(any(p=='/seite/2/' for _,p in self.requests))
        self.listing(ONE,{'0':ROLE})
        again = self.day(2)[NAMES[ONE]]
        self.assertIsNone(again['last_gaps'])
        self.assertTrue(again['delta']['baseline'])

    def review(self,**extra):
        guard = dict(directory=lambda body:True, target=lambda key,kind:True,
                     before=lambda url:True, after=lambda url,body:True)
        with closing(sqlite3.connect(self.db)) as db:
            return daily.cycle(db,Event(),member_review=SimpleNamespace(**{**guard,**extra}))

    def test_review_uses_ordinary_reservation_and_stops_at_imprint(self):
        self.day(0)
        self.requests.clear()
        self.clock.return_value = START+timedelta(days=1)
        roles = []
        def target(key,role):
            roles.append(role)
            return len(roles)==1
        checked = []
        def before(url):
            with closing(sqlite3.connect(self.db)) as observer:
                self.assertEqual(members.usage(members.records(observer),'2027-01-01')['reserved'],1)
            checked.append(url)
            return True
        with patch.object(daily,'refresh') as land:
            result = self.review(target=target,before=before,after=lambda url,body: not url.endswith('/impressum/'))
            land.assert_not_called()
        self.assertEqual(roles,['recheck','recheck'])
        self.assertEqual(len(checked),2)
        self.assertEqual([p for h,p in self.requests if h!=WIRE[INDEX]],['/robots.txt','/','/impressum/'])
        self.assertEqual(result['member_usage']['reserved'],1)
        self.assertEqual((result['member_batch'],result['batches'],result['member_due']),(1,1,1))
        self.assertTrue(result['ba_withheld'])
        self.assertEqual(len(result['member_runs']),1)
        with closing(sqlite3.connect(self.db)) as db:
            state = members.records(db)[result['member_runs'][0]['id']]
            self.assertTrue(state['recipe'])
            self.assertTrue(state['snapshot'])
            self.assertFalse(state['current'])
            self.assertIsNone(state['delta'])
            self.assertEqual(state['stop']['code'],'REVIEW_WITHHELD')
        self.requests.clear()
        self.assertIsNone(self.review())
        self.assertFalse(self.requests)

    def test_review_allows_no_override_of_robots_or_reordering(self):
        for domain in (ONE,TWO):
            self.pages[WIRE[domain],'/robots.txt'] = (200,'User-agent: *\nDisallow: /')
        result = self.review()
        self.assertEqual(result['member_usage']['reserved'],2)
        self.assertEqual(result['verified'],0)
        self.assertEqual([p for h,p in self.requests if h!=WIRE[INDEX]],['/robots.txt']*2)
        self.assertIsNone(self.review())

    def test_directory_first_connect_diagnosis_preserves_day_stop(self):
        public = (None, None, None, None, ('93.184.216.34', 443))
        private = (None, None, None, None, ('127.0.0.1', 443))
        cases = [
            (socket.gaierror(socket.EAI_AGAIN, 'private'), None, None, 'DNS_TEMPORARY'),
            (PermissionError('private'), None, None, 'DNS_DENIED'),
            ([public], PermissionError('private'), None, 'PIN_DENIED'),
            ([public], None, PermissionError('private'), 'CONNECT_DENIED'),
            ([public], None, TimeoutError('private'), None),
            ([public, private], None, None, None),
            (socket.gaierror(socket.EAI_NONAME, 'private'), None, None, None),
        ]
        for offset, (answer, veto, failure, expected) in enumerate(cases):
            self.clock.return_value = START + timedelta(days=offset)
            def resolve(*args, **kwargs):
                if isinstance(answer, Exception):
                    raise answer
                return answer
            with self.subTest(day=offset), patch.object(wire, 'PinnedHTTPS', self.production_connection), \
                    patch.object(socket, 'getaddrinfo', side_effect=resolve) as dns, \
                    patch.object(wire, 'audit', side_effect=veto), \
                    patch.object(socket, 'create_connection', side_effect=failure or AssertionError()) as connect, \
                    patch.object(ssl.SSLSocket, 'sendall', side_effect=AssertionError()) as send:
                result = self.review()
                self.assertTrue(result['member_stopped'])
                self.assertEqual(result['member_usage']['reserved'], 0)
                self.assertEqual(result.get('directory_stop'), expected)
                self.assertNotIn('private', json.dumps(result))
                self.assertIsNone(self.review())
                dns.assert_called_once()
                self.assertEqual(connect.call_count, int(failure is not None))
                send.assert_not_called()
                with closing(sqlite3.connect(self.db)) as db:
                    projected = daily.project(db, [])
                    self.assertEqual(projected.get('directory_stop'), expected)
                    self.assertEqual('vor HTTP' in projected['errors'][0], bool(expected))
                    self.assertFalse(members.records(db))
        self.assertFalse(self.requests)
        self.clock.return_value = START + timedelta(days=len(cases))
        next_day = self.review()
        self.assertNotIn('directory_stop', next_day)
        self.assertEqual(next_day['member_usage']['reserved'], 2)
        self.assertTrue(next_day['ba_withheld'])

    def test_directory_tls_veto_is_not_a_resolver_failure(self):
        with patch.object(wire, 'PinnedHTTPS', self.production_connection), \
                patch.object(wire, 'public_address', return_value='93.184.216.34'), \
                patch.object(socket, 'create_connection'), \
                patch.object(ssl.SSLContext, 'wrap_socket', side_effect=PermissionError('private')):
            result = self.review()
        self.assertTrue(result['member_stopped'])
        self.assertNotIn('directory_stop', result)
        self.assertFalse(self.requests)
        self.assertEqual(result['member_usage']['reserved'], 0)
        self.assertIsNone(self.review())

    def test_directory_later_failure_never_claims_zero_http(self):
        with patch.object(wire, 'PinnedHTTPS', side_effect=[
                self.connection(INDEX, timeout=2), PermissionError('private')]):
            result = self.review()
        self.assertEqual(self.requests, [(WIRE[INDEX], '/robots.txt')])
        self.assertTrue(result['member_stopped'])
        self.assertNotIn('directory_stop', result)
        self.assertEqual(result['member_usage']['reserved'], 0)
        self.assertIsNone(self.review())

    def test_review_directory_veto_costs_no_member_or_retry(self):
        result = self.review(directory=lambda body:None)
        self.assertTrue(result['member_stopped'])
        self.assertEqual(result['member_usage']['reserved'],0)
        self.assertEqual(len(self.requests),2)
        self.assertIsNone(self.review())
        self.assertEqual(len(self.requests),2)

    def test_review_positive_truncates_only_from_end(self):
        first = []
        def target(key,role):
            first.append(key)
            return len(first)==1
        result = self.review(target=target)
        self.assertEqual([r['id'] for r in result['member_runs']],first[:1])
        self.assertEqual(result['member_queue'],first[1:])
        self.assertEqual(result['member_usage']['reserved'],1)
        with closing(sqlite3.connect(self.db)) as db:
            state, = members.records(db).values()
            self.assertTrue(state['recipe'])
            self.assertTrue(state['current'])
            self.assertTrue(state['delta']['baseline'])
            self.assertTrue(state['operational_binding'])

    def test_declarations_are_observed_without_fetching_or_replacing_inventory(self):
        # Same production TLS reader and daily API. There is no JSON endpoint.
        key = self.day(0)[NAMES[ONE]]['id']
        baseline = self.states[key]
        board = WIRE[ONE], '/stellenangebote/'
        label = 'https://'+ONE+'/stellen/angebot-a/'
        source = self.pages[board][1]
        data = {'@context':'https://schema.org','@type':'ItemList','itemListElement':[
            {'@type':'ListItem','item':{'@type':'JobPosting','url':label}}]}
        ld = '<script type="application/ld+json">'+json.dumps(data)+'</script>'
        alternate = '<link rel="alternate" href="/list.json" type="application/json">'
        self.link_headers = {board:['<https://'+ONE+'/list.json>; rel="alternate"; type="application/json"']}
        self.pages[board] = 200,source.replace('</head>',alternate+ld+'</head>')
        self.day(1)
        state = self.states[key]
        self.assertEqual(state['board_signals'],['html_json','http_json','job_item_list'])
        self.assertEqual(state['recipe'],baseline['recipe'])
        self.assertEqual(state['snapshot'],baseline['snapshot'])
        self.assertIsNone(state['delta'])
        self.assertNotIn('list.json',json.dumps((state,self.payload)))
        self.assertEqual([p for h,p in self.requests if h==WIRE[ONE]],
                         ['/robots.txt','/','/impressum/',board[1],'/stellen/angebot-a/'])
        # No cards: a declaration alone proves neither jobs nor absence.
        empty = html('https://'+ONE+board[1],'<h1>Stellenangebote</h1><a href="/impressum/">Impressum</a>')
        self.pages[board] = 200,empty
        self.day(2)
        self.assertEqual(self.states[key]['board_signals'],['http_json'])
        self.assertNotIn((WIRE[ONE],'/list.json'),self.requests)
        self.assertIsNone(self.states[key]['delta'])
        self.assertEqual(self.states[key]['snapshot'],baseline['snapshot'])
        for day,headers in enumerate([['<https://'+TWO+'/list.json>; rel=alternate; type="application/json"'],
                                      self.link_headers[board]*2,[]],3):
            self.link_headers[board] = headers
            self.day(day)
            self.assertNotIn('board_signals',self.states[key])
            self.assertFalse(any('list.json' in p for _,p in self.requests))
            self.assertFalse(self.states[key]['current'])
            self.assertNotEqual(self.states[key]['status'],'grün')
            self.assertIsNone(self.states[key]['delta'])
            self.assertEqual(self.states[key]['snapshot'],baseline['snapshot'])

    def alternate_only(self, target, *, wrong_identity=False):
        board = WIRE[ONE], '/stellenangebote/'
        stub = html('https://'+ONE+board[1],'<h1>Stellenangebote</h1><a href="/impressum/">Impressum</a>')
        link = f'<link rel="alternate" type="application/json" href="{target}">'
        self.pages[board] = 200,stub.replace('</head>',link+'</head>')
        if wrong_identity:
            self.pages[WIRE[ONE],'/impressum/'] = self.pages[WIRE[TWO],'/impressum/']
        key = self.day(0)[NAMES[ONE]]['id']
        state = self.states[key]
        self.assertEqual(board in self.requests,not wrong_identity)
        self.assertFalse(state['current'])
        self.assertFalse(state.get('recipe'))
        self.assertIsNone(state['delta'])
        self.assertFalse(any('feed.json' in p for _,p in self.requests))
        return state.get('board_signals')

    def test_alternate_cannot_authorize_new_route_or_recipe(self):
        self.assertEqual(self.alternate_only('/feed.json'),['html_json'])

    def test_alternate_disallow(self):
        self.assertIsNone(self.alternate_only('/privat/feed.json'))

    def test_alternate_cross_member(self):
        self.assertIsNone(self.alternate_only('https://'+TWO+'/feed.json'))

    def test_alternate_wrong_imprint(self):
        self.assertIsNone(self.alternate_only('/feed.json',wrong_identity=True))

    def test_board_census_is_not_a_daily_inventory(self):
        jobs = {f'k{i:03}':ROLE for i in range(52)}
        host = WIRE[ONE]

        def visit(day):
            row = self.day(day)[NAMES[ONE]]
            paths = [p for h,p in self.requests if h==host]
            self.assertEqual(paths.count('/stellenangebote/'),1)
            self.assertLessEqual(len(paths),9)
            self.assertIsNone(row['delta'])
            self.assertIsNone(row['complete_at'])
            self.assertNotEqual(row['status'],'grün')
            self.assertNotIn('snapshot',self.states[row['id']])
            self.assertLessEqual(len([j for j in self.payload['job_readiness']
                                      if j.get('daily_id')==row['id']]),5)
            return row,paths

        self.listing(ONE,jobs)
        row,_ = visit(0)
        self.assertEqual((row['listed'],row['inspected'],row['count']),(52,5,5))
        self.assertEqual(row['last_gaps'],dict(listing=None,activity=0,detail=0,outside_window=47))
        self.assertIsNone(row['listing_changes'])
        self.assertTrue(row['registered'])
        self.assertNotIn('https:',json.dumps(self.states[row['id']]['listing']))
        self.assertNotIn(ROLE,json.dumps(self.states[row['id']]['listing']))
        calls = self.advisor.call_count
        row,_ = visit(1)
        self.assertEqual(row['listing_changes'],dict(new_routes=0,absent_routes=0,changed_labels=0))
        del jobs['k049']
        jobs['k050'] = OTHER
        jobs['z999'] = OTHER
        self.listing(ONE,jobs)
        row,paths = visit(2)
        self.assertEqual(row['listing_changes'],dict(new_routes=1,absent_routes=1,changed_labels=1))
        self.assertIn('/stellen/angebot-z999/',paths)
        self.assertIn('/stellen/angebot-k050/',paths)
        self.assertNotIn('/stellen/angebot-k049/',paths)
        self.assertEqual((row['listed'],row['count'],row['social']),(52,5,3))
        self.assertEqual(self.advisor.call_count,calls)
        jobs['moved'] = jobs.pop('z999')
        self.listing(ONE,jobs)
        row,paths = visit(3)
        self.assertIn('/stellen/angebot-moved/',paths)
        self.assertEqual(row['listing_changes'],dict(new_routes=1,absent_routes=1,changed_labels=0))
        self.assertIsNone(row['delta'])
        before = row['listing_at']
        key = host,'/stellenangebote/'
        status,body = self.pages[key]
        self.pages[key] = (status,body.replace('</body>','<a href="/seite/2/">Weiter</a></body>'))
        row,_ = visit(4)
        self.assertEqual((row['listing_at'],row['listed'],row['listing_changes']),(before,None,None))
        self.assertEqual(row['count'],5)
        self.assertEqual(row['last_gaps']['listing'],'structure')
        self.pages[key] = (500,'')
        row,_ = visit(5)
        self.assertEqual((row['listing_at'],row['listed'],row['count'],row['inspected']),(before,None,None,None))

    def test_fresh_list_does_not_confirm_expired_or_conflicting_details(self):
        row = self.day(0)[NAMES[ONE]]
        old = self.states[row['id']]['snapshot']
        self.listing(ONE,{'a':ROLE},deadline='2027-01-01')
        expired = self.day(1)[NAMES[ONE]]
        self.assertEqual((expired['listed'],expired['count'],expired['delta']),(1,None,None))
        self.assertFalse(any(j.get('member_id') for j in self.payload['job_readiness']))
        self.listing(ONE,{'a':ROLE})
        key = WIRE[ONE],'/stellen/angebot-a/'
        status,body = self.pages[key]
        self.pages[key] = (status,body.replace(NAMES[ONE],NAMES[TWO]))
        mixed = self.day(2)[NAMES[ONE]]
        self.assertIsNone(mixed['listed'])
        self.assertEqual(mixed['last_gaps']['listing'],'detail')
        self.assertIsNone(mixed['delta'])
        self.assertEqual(self.states[row['id']]['snapshot'],old)
        self.listing(ONE,{'a':ROLE,'b':ROLE},identifier='AB-123')
        duplicate = self.day(3)[NAMES[ONE]]
        self.assertIsNone(duplicate['listed'])
        self.assertIsNone(duplicate['delta'])
        self.assertEqual(self.states[row['id']]['snapshot'],old)

    def test_scoped_posting_id_moves_without_moving_notes(self):
        from src.search_intelligence.social_fit import store, FACTS
        code = {'@type':'PropertyValue','name':NAMES[ONE],'value':'S-142'}
        self.listing(ONE,{'a':ROLE},identifier=code)
        self.listing(TWO,{'b':OTHER},identifier='S-142')
        first = self.day(0)
        keys = [next(iter(s['snapshot'])) for s in self.states.values()]
        self.assertEqual(len(set(keys)),2)
        self.assertNotIn('S-142',json.dumps(self.states))
        job, = [j for j in self.payload['job_readiness'] if j.get('member_id')]
        with closing(sqlite3.connect(self.db)) as db:
            store(db,dict(key=job['local_key'],values=dict(FACTS,review='unsure',note='fixture')))
            db.commit()
        self.listing(ONE,{'moved':ROLE},identifier=code)
        again = self.day(1)
        self.assertEqual(again[NAMES[ONE]]['delta'],dict(baseline=False,added=0,changed=1,missing=0))
        moved, = [j for j in self.payload['job_readiness'] if j.get('member_id')]
        self.assertEqual(moved['member_id'],job['member_id'])
        self.assertNotEqual(moved['source_url'],job['source_url'])
        self.assertFalse(moved['local_facts']['note'])
        self.listing(ONE,{'wrong':ROLE},identifier=dict(code,name=NAMES[TWO]))
        self.assertIsNone(self.day(2)[NAMES[ONE]]['delta'])
        self.assertIn(job['member_id'],self.states[first[NAMES[ONE]]['id']]['snapshot'])

    def test_duplicate_posting_id_or_no_proven_alias_preserves_snapshot(self):
        before = self.day(0)[NAMES[ONE]]
        old = self.states[before['id']]['snapshot']
        self.listing(ONE,{'moved':ROLE})
        after = self.day(1)[NAMES[ONE]]
        self.assertEqual(after['status'],'gelb')
        self.assertIsNone(after['delta'])
        self.assertEqual(old,self.states[before['id']]['snapshot'])
        self.listing(ONE,{'c':ROLE,'d':ROLE},identifier='X-99')
        self.assertIsNone(self.day(2)[NAMES[ONE]]['delta'])
        self.assertEqual(old,self.states[before['id']]['snapshot'])

    def test_prior_audit_compared_only_after_fresh_recheck(self):
        from src.search_intelligence import social_registry as registry, social_atlas as atlas
        self.day(0)
        pool = self.payload['source_connector_overview']['research_pool']
        version = registry.pool_version(pool)[0]
        manifest = []
        audits = []
        for index,g in enumerate(pool['groups']):
            one = g['label']==members.legal_key(NAMES[ONE])
            # The second audit is a plausible wrong route. It must never
            # become a navigation target, even on the very same domain.
            url = 'https://'+(ONE+'/stellenangebote/' if one else TWO+'/jobs/')
            audits.append(dict(group_index=index,independent_portal=True,portal_url=url))
            manifest.append(dict(index=index,group_sha256=registry.atlas_key(g),
                independent_portal_proof=url,osm_domain_hashes=[],wikidata_domain_hashes=[],
                overture_domain_hashes=[registry.host_key(url)]))
        stamp = (START-timedelta(days=60)).isoformat()
        report = dict(pool_version=version,created_at=stamp,group_summary=manifest,
            overture={'release':'2026-12-16.0'},
            osm={'source':'https://download.geofabrik.de/europe/germany/niedersachsen/niedersachsen-261231.osm.pbf'},
            independent_audit=dict(results=audits,observed_at=stamp))
        with closing(sqlite3.connect(self.db)) as db:
            atlas.import_atlas(db,pool,report,{})
        self.day(1)
        registry_rows = self.payload['source_connector_overview']['registry']['groups']
        self.assertEqual(sum(row['prior_portal_reobserved'] for row in registry_rows),1)
        self.assertFalse(any(row['audit_portal'] for row in registry_rows))
        self.assertNotIn((WIRE[TWO],'/jobs/'),self.requests)
        self.assertTrue(all(row['repeat'] for row in registry_rows))
        self.pages[WIRE[ONE],'/robots.txt'] = (200,'User-agent: *\nDisallow: /')
        self.day(2)
        self.assertFalse(any(row['prior_portal_reobserved']
            for row in self.payload['source_connector_overview']['registry']['groups']))

    def direct_jobs(self, title, extra=''):
        host = WIRE[ONE]
        for path in ('/', '/stellenangebote/', '/stellen/angebot-a/'):
            status, page = self.pages[host, path]
            page = page.replace('/stellenangebote/', '/jobs/')
            if path == '/stellenangebote/':
                path = '/jobs/'
                page = page.replace('1 Stellenangebote', title).replace('</body>', extra+'</body>')
            self.pages[host, path] = status, page

    def jobs_overview(self, jobs, *, counted=True):
        host, base = WIRE[ONE], 'https://'+ONE
        self.listing(ONE, jobs)
        board = '/jobs/ausschreibungen/'
        legal = '<a href="/impressum/">Impressum</a>'
        self.pages[host,'/'] = (200,html(base+'/',NAMES[ONE]+legal+'<a href="/jobs/">Jobs</a>'))
        self.pages[host,'/jobs/'] = (200,html(base+'/jobs/', '<h1>Jobs</h1>'+NAMES[ONE]+legal+
            f'<a href="{board}">Stellenausschreibungen</a>'))
        for path in ['/stellenangebote/']+[f'/stellen/angebot-{key}/' for key in jobs]:
            _,body = self.pages[host,path]
            body = body.replace('/stellenangebote/',board)
            if not counted and path=='/stellenangebote/':
                body = body.replace(f'{len(jobs)} Stellenangebote','Stellenausschreibungen')
            self.pages[host,path.replace('/stellenangebote/',board)] = (200,body)
        return host, board

    def inline_board(self, domain=ONE):
        # Synthetic, self-canonical JobPosting on a normal bound board.
        root = 'https://'+domain+'/'
        path = '/stellenangebote/' if domain==ONE else '/jobs/stellenmarkt/'
        url = root[:-1]+path
        title = ROLE if domain==ONE else 'Erzieherin (w/m/d)'
        scope = 'article' if domain==ONE else 'section'
        city, postal = ('Hannover','30165') if domain==ONE else ('Langenhagen','30853')
        post = {'@context':'https://schema.org','@type':'JobPosting','url':url,'title':title,
                'identifier':{'@type':'PropertyValue','name':NAMES[domain],'value':'V-721'},
                'hiringOrganization':{'@type':'Organization','name':NAMES[domain],'sameAs':root},
                'jobLocation':{'@type':'Place','address':{'@type':'PostalAddress','addressCountry':'DE',
                               'addressLocality':city,'postalCode':postal}},
                'datePosted':'2026-12-29','validThrough':'2027-01-31'}
        paragraphs = [NAMES[domain],f'Wir suchen in {postal} {city} Verstärkung für unser Team.',
                      'Veröffentlicht am 29.12.2026','Bewerbungsfrist: 31.01.2027']
        if domain==TWO:
            post['identifier'] = 'V-721'
            post['description'] = 'Ihre Aufgaben: Sie beraten Familien und begleiten Jugendliche.'
            paragraphs = ['Arbeitgeber: '+NAMES[domain], 'Wir suchen in '+city+' eine '+title+'.',
                          'Arbeitsort: '+postal+' '+city, 'Kennziffer: V-721',
                          post['description'], 'Veröffentlicht: 29.12.2026',
                          'Bewerbungsschluss: 31.01.2027']
        body = ('<h1>Stellenangebote</h1><a href="/impressum/">Impressum</a>'
                f'<main><{scope}><h2>{title}</h2>'+''.join('<p>'+x+'</p>' for x in paragraphs)
                +f'</{scope}></main><script type="application/ld+json">'+json.dumps(post)+'</script>')
        key = WIRE[domain],path
        self.pages[key] = 200,html(url,body)
        return key,url

    def test_inline_two_employers_one_board_each_recheck_and_reopen(self):
        from scripts.social_desktop import original
        first,url = self.inline_board()
        second,other = self.inline_board(TWO)
        sources = self.day(0)
        self.assertTrue(self.payload['ba_withheld'])
        ids = set()
        for domain,board,location in [(ONE,url,'Hannover'),(TWO,other,'Langenhagen')]:
            item = sources[NAMES[domain]]
            self.assertTrue(item['registered'],item.get('stop'))
            self.assertEqual((item['status'],item['social'],item['listed'],item['delta']),('gelb',1,None,None))
            state = self.states[item['id']]
            self.assertNotIn('snapshot',state)
            self.assertEqual(state['recipe']['board'],board)
            self.assertTrue(state['operational_binding'])
            posting, = state['current'].values()
            self.assertEqual((posting['city'],posting['url']),(location,board))
            self.assertNotIn('V-721',json.dumps(state))
            ids.add(posting['number'])
        self.assertEqual(len(ids),2)
        self.assertEqual(self.summary['member_usage']['reserved'],2)
        self.assertEqual(self.requests.count(first),1)
        self.assertEqual(self.requests.count(second),1)
        self.assertFalse(any('/stellen/' in path for _,path in self.requests))
        self.assertEqual({j['source_url'] for j in self.payload['job_readiness'] if j.get('member_id')},{url,other})
        self.requests.clear()
        self.api.daily(Event())
        self.assertFalse(self.requests)
        self.assertEqual(original(self.db,url),self.pages[first][1])
        self.assertEqual(self.requests.count(first),1)
        self.pages[first] = 200,self.pages[first][1].replace('V-721','V-722')
        self.assertIsNone(original(self.db,url))
        self.inline_board()
        again = self.day(1)
        self.assertTrue(all(x['reused'] for x in self.summary['member_runs']))
        self.assertEqual(again[NAMES[ONE]]['social'],1)
        self.assertEqual({s['delta'] for s in self.states.values()},{None})
        self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'],0)

    def test_inline_partial_does_not_erase_or_compare_snapshot(self):
        key = self.day(0)[NAMES[ONE]]['id']
        snapshot = self.states[key]['snapshot']
        board,_ = self.inline_board()
        self.day(1)
        self.assertEqual(self.states[key]['snapshot'],snapshot)
        self.assertIsNone(self.states[key]['delta'])
        self.assertEqual(len(self.states[key]['current']),1)
        self.assertEqual(self.states[key]['current'].keys() & snapshot.keys(),set())
        self.assertEqual(members.last_gaps(self.states[key])['listing'],'inline')
        self.pages[board] = 200,self.pages[board][1].replace('31.01.2027','31.12.2026')
        self.day(2)
        self.assertFalse(self.states[key]['current'])
        self.assertEqual(self.states[key]['snapshot'],snapshot)
        self.assertIsNone(self.states[key]['delta'])
        self.pages[board] = 403,''
        self.day(3)
        self.assertFalse(self.states[key]['current'])
        self.assertEqual(self.states[key]['status'],'rot')
        self.assertIsNone(self.states[key]['delta'])

    def test_inline_mixed_visibility_identity_and_status_stay_unresolved(self):
        board,url = self.inline_board()
        _,body = self.pages[board]
        prefix,raw = body.split('<script type="application/ld+json">')
        post = json.loads(raw.split('</script>')[0])
        seed = NAMES[ONE], PLACE, 'https://'+ONE+'/'
        recipe = dict(version=1,imprint=seed[2]+'impressum/',entry=url,board=url)
        variants = {
            'expired':body.replace('31.01.2027','30.12.2026').replace('2027-01-31','2026-12-30'),
            'unknown identifier':body.replace(json.dumps(post),json.dumps({k:v for k,v in post.items() if k!='identifier'})),
            'hidden':body.replace('<article>','<article hidden>'),
            'invisible ancestor':body.replace('<main>','<main style="display:none">'),
            'contradictory reference':body.replace('</article>','<p>Kennziffer: V-723</p></article>'),
            'conflicting head':body.replace('</head>','<title>Archiv</title></head>'),
            'two scopes':body.replace('</main>','<article></article></main>'),
            'mixed titles':body.replace('</article>','<h2>Erzieher (m/w/d)</h2></article>'),
            'profile title':body.replace(ROLE,'Sozialarbeiter Kontakt Test (m/w/d)'),
            'no local identity':body.replace(NAMES[ONE],NAMES[TWO],1),
            'no visible postal':body.replace('in 30165','in',1),
            'wrong workplace':body.replace('30165 Hannover','30853 Langenhagen',1),
            'competing workplace':body.replace('Verstärkung','auch in Berlin'),
            'competing employer':body.replace('Verstärkung','für Anderer Verein e.V.'),
            'initiative':body.replace('Verstärkung','Initiativbewerbungen'),
            'volunteer':body.replace('Verstärkung','Freiwillige'),
            'archive':body.replace('Verstärkung','Verstärkung – Stelle vergeben'),
            'missing visible date':body.replace('29.12.2026',''),
            'wrong date':body.replace('31.01.2027','30.01.2027'),
            'empty claim':body.replace('</main>','<p>Aktuell keine Stellenangebote.</p></main>'),
            'dynamic':body.replace('</main>','<script></script></main>'),
            'application':body.replace('</article>','<form><button>Bewerben</button></form></article>'),
            'photo':body.replace('</h2>','</h2><img src="/bild.jpg">'),
            'tender':body.replace('Verstärkung','Angebote für eine Ausschreibung'),
            'pdf':body.replace('</article>','<a href="/stelle.pdf">Stelle</a></article>'),
            'foreign':body.replace('</article>','<a href="https://extern.test/">Weiter</a></article>'),
            'two postings':body.replace('</body>',body[body.index('<script'):]),
            'no metadata':prefix+'</body></html>',
        }
        for field,value in [('url',url+'anderes/'),('identifier',''),('datePosted','2027-01-29'),
                            ('employmentUnit',{}),('status','closed'),('title',OTHER),
                            ('hiringOrganization',dict(post['hiringOrganization'],name=NAMES[TWO]))]:
            variants[field] = body.replace(json.dumps(post),json.dumps(dict(post,**{field:value})))
        for label,source in variants.items():
            with self.subTest(case=label):
                self.assertNotEqual(source,body)
                with self.assertRaises((ValueError,KeyError)):
                    members.inline_detail(members.MemberBoard(url,source),recipe,seed,START.date())

    def test_inline_failed_first_checks_do_not_register_or_follow(self):
        board,_ = self.inline_board()
        second,_ = self.inline_board(TWO)
        self.pages[board] = 200,self.pages[board][1].replace('</article>',
            '<a href="/stellen/weitere-stelle/">Erzieher (m/w/d)</a><p>In Hannover</p></article>')
        self.pages[second] = 200,self.pages[second][1].replace('30853 Langenhagen','30165 Hannover',1)
        rows = self.day(0)
        for name in NAMES.values():
            self.assertFalse(rows[name]['registered'])
            self.assertFalse(rows[name]['count'])
            self.assertIsNone(rows[name]['delta'])
        self.assertFalse(any('weitere-stelle' in p for _,p in self.requests))
        self.assertEqual(self.summary['member_usage']['reserved'],2)

    def test_inline_review_can_still_veto_received_document(self):
        self.inline_board()
        self.inline_board(TWO)
        result = self.review(after=lambda url,body: 'JobPosting' not in body)
        self.assertEqual(result['member_usage']['reserved'],2)
        self.assertIsNone(self.review())
        with closing(sqlite3.connect(self.db)) as db:
            for row in members.records(db).values():
                self.assertEqual(row['stop']['code'],'REVIEW_WITHHELD')
                self.assertFalse(row.get('recipe'))
                self.assertFalse(row['current'])

    def test_review_matches_only_independently_bound_member_results(self):
        from scripts import social_recipe_review as review
        from src.search_intelligence import social_registry as registry

        _, board = self.jobs_overview({'a':ROLE,'b':OTHER})
        self.day(0)
        self.assertTrue(self.payload['ba_withheld'])
        pool = self.payload['source_connector_overview']['research_pool']
        keys = {g['label']:registry.lineage(g) for g in pool['groups']}
        roots = {keys[members.legal_key(name)]:['https://'+host+'/',False] for host,name in NAMES.items()}
        key = keys[members.legal_key(NAMES[ONE])]
        rows = [[key,'https://'+ONE+path,'own','index',str(START.date()),False]
                for path in (board,'/jobs/','/stellenangebote/')]
        packet = dict(schema='route-review.v1', version=registry.pool_version(pool)[0],roots=roots,rows=rows)
        review_plan = review.compile_review(pool,packet,START.date(),{})
        self.assertEqual(len(review_plan['drafts']),3)

        def measure():
            requests = self.requests.copy()
            jobs = []
            with closing(sqlite3.connect(self.db)) as db:
                db.execute('PRAGMA query_only=ON')
                db.execute('BEGIN')
                now = daily.now()
                summary = daily.project(db,jobs)
                live = market.research_pool(db,summary,now)
                projection = registry.projection(db,live,summary,now)
                result = review.compare(review_plan,live,projection,members.records(db),jobs)
            self.assertEqual(self.requests,requests)
            return result

        initial = measure()
        self.assertEqual(initial.pop('outcomes')[registry.digest('https://'+ONE+board)],'complete')
        self.assertEqual(initial,dict(routes={'complete':2,'different_route':1},
                                      matched_groups=1,projected_social=1))
        self.clock.return_value = START+timedelta(days=1)
        self.assertEqual(measure()['matched_groups'],0)
        self.day(1)
        self.assertEqual(measure()['routes'],{'repeat':2,'different_route':1})
        self.jobs_overview({'a':ROLE},counted=False)
        self.day(2)
        self.assertEqual(measure()['routes'],{'partial':2,'different_route':1})
        self.pages[WIRE[ONE],board] = (403,'')
        self.day(3)
        self.assertEqual(measure()['projected_social'],0)
        self.assertEqual(measure()['matched_groups'],0)

    def test_jobs_overview_rebinds_and_compares_only_full_inventories(self):
        host, board = self.jobs_overview({'a':ROLE,'b':OTHER})
        first = self.day(0)[NAMES[ONE]]
        self.assertTrue(first['registered'],first.get('stop'))
        self.assertTrue(self.payload['ba_withheld'])
        self.assertEqual([p for h,p in self.requests if h==host],
                         ['/robots.txt','/','/impressum/','/jobs/',board,
                          '/stellen/angebot-a/','/stellen/angebot-b/'])
        record = self.states[first['id']]
        self.assertEqual(record['recipe']['board'],'https://'+ONE+board)
        self.assertEqual((first['count'],first['social']),(2,1))
        same = self.day(1)[NAMES[ONE]]
        self.assertEqual(same['delta'],dict(baseline=False,added=0,changed=0,missing=0))
        self.assertEqual(self.states[first['id']]['recipe'],record['recipe'])
        self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'],2)
        self.jobs_overview({'a':ROLE},counted=False)
        partial = self.day(2)[NAMES[ONE]]
        self.assertEqual((partial['count'],partial['listed'],partial['delta']),(1,None,None))
        self.assertEqual(self.states[first['id']]['snapshot'],record['snapshot'])
        self.assertNotIn((host,'/stellen/angebot-b/'),self.requests)
        self.jobs_overview({'a':ROLE})
        self.assertEqual(self.day(3)[NAMES[ONE]]['delta'],dict(baseline=False,added=0,changed=0,missing=1))
        self.assertEqual(self.summary['member_usage']['limit'],20)
        self.assertEqual(self.summary['member_usage']['reserved'],2)

    def test_jobs_overview_missing_detail_preserves_previous_snapshot(self):
        host, board = self.jobs_overview({'a':ROLE})
        first = self.day(0)[NAMES[ONE]]
        key = first['id']
        snapshot = self.states[key]['snapshot']
        self.pages[host,'/stellen/angebot-a/'] = (404,'')
        failed = self.day(1)[NAMES[ONE]]
        self.assertIn((host,board),self.requests)
        self.assertEqual(failed['stop']['http'],404)
        self.assertEqual(self.states[key]['snapshot'],snapshot)
        self.assertFalse(self.states[key]['current'])
        self.assertIsNone(failed['delta'])

    def test_jobs_overview_saved_link_must_remain_visible(self):
        host, board = self.jobs_overview({'a':ROLE})
        first = self.day(0)[NAMES[ONE]]
        self.assertTrue(first['registered'])
        _,page = self.pages[host,'/jobs/']
        self.pages[host,'/jobs/'] = (200,page.replace('>Stellenausschreibungen<','>Ausschreibungen<'))
        held = self.day(1)[NAMES[ONE]]
        self.assertNotIn((host,board),self.requests)
        self.assertEqual((held['delta'],held['complete_at']),(None,first['complete_at']))
        self.assertEqual(held['previous'],1)

    def check_jobs_stop(self, status):
        host, board = self.jobs_overview({'a':ROLE})
        first = self.day(0)[NAMES[ONE]]
        self.assertTrue(first['registered'])
        if status:
            self.pages[host,board] = (status,'')
        else:
            self.pages[host,'/robots.txt'] = (200,'User-agent: *\nDisallow: '+board)
        held = self.day(1)[NAMES[ONE]]
        self.assertEqual(held['stop'].get('http'),status)
        if status is None:
            self.assertEqual(held['stop']['code'],'DISALLOWED')
        self.assertEqual(self.requests.count((host,board)),int(status is not None))
        self.assertNotIn((host,'/stellen/angebot-a/'),self.requests)
        self.assertEqual((held['status'],held['delta'],held['complete_at']),('rot',None,first['complete_at']))
        self.assertEqual(self.summary['member_usage']['limit'],20)
        self.requests.clear()
        self.api.daily(Event())
        self.assertEqual(self.requests,[])
        self.day(2)
        self.assertFalse(any(h==host for h,_ in self.requests))

    def test_jobs_overview_robots(self):
        self.check_jobs_stop(None)

    def test_jobs_overview_forbidden(self):
        self.check_jobs_stop(403)

    def test_jobs_overview_rate_limit(self):
        self.check_jobs_stop(429)

    def test_jobs_overview_no_inheritance_on_changed_imprint(self):
        host, board = self.jobs_overview({'a':ROLE})
        first = self.day(0)[NAMES[ONE]]
        self.assertTrue(first['registered'])
        _,legal = self.pages[host,'/impressum/']
        self.pages[host,'/impressum/'] = (200,legal.replace(NAMES[ONE],NAMES[TWO]+' / '+NAMES[ONE]))
        failed = self.day(1)[NAMES[ONE]]
        self.assertNotIn((host,board),self.requests)
        self.assertEqual((failed['stop']['code'],failed['delta']),('IMPRINT_MISMATCH',None))

    def test_jobs_overview_subdomain_cannot_take_over_saved_list(self):
        host, board = self.jobs_overview({'a':ROLE})
        first = self.day(0)[NAMES[ONE]]
        self.assertTrue(first['registered'])
        _,page = self.pages[host,'/jobs/']
        self.pages[host,'/jobs/'] = (200,page.replace(board,'https://jobs.'+ONE+board))
        held = self.day(1)[NAMES[ONE]]
        self.assertIsNone(held['delta'])
        self.assertNotIn((host,board),self.requests)
        self.assertEqual(held['stop']['code'],'NO_BOARD')

    def test_jobs_overview_foreign_posting_cannot_prove_identity(self):
        host, board = self.jobs_overview({'a':ROLE})
        path = '/stellen/angebot-a/'
        _,body = self.pages[host,path]
        self.pages[host,path] = (200,body.replace(NAMES[ONE],NAMES[TWO]))
        row = self.day(0)[NAMES[ONE]]
        self.assertIn((host,board),self.requests)
        self.assertIn((host,path),self.requests)
        self.assertFalse(row['registered'])
        self.assertIsNone(row['delta'])

    def work_section(self, keys):
        host = WIRE[ONE]
        for path in ('/', '/stellenangebote/', *(f'/stellen/angebot-{k}/' for k in keys)):
            status, body = self.pages[host,path]
            body = body.replace('/stellenangebote/','/mitarbeit/')
            if path=='/':
                body = body.replace('>Stellenangebote<','>Mitarbeit<')
            self.pages[host,path.replace('/stellenangebote/','/mitarbeit/')] = status, body

    def test_uncounted_recheck_preserves_snapshot_and_never_reports_a_departure(self):
        host = WIRE[ONE]
        self.listing(ONE,{'a':ROLE,'b':OTHER})
        self.work_section('ab')
        baseline = self.day(0)[NAMES[ONE]]
        self.assertEqual(baseline['listed'],2)
        self.assertTrue(baseline['delta']['baseline'])
        self.listing(ONE,{'a':ROLE})
        self.work_section('a')
        _,body = self.pages[host,'/mitarbeit/']
        self.pages[host,'/mitarbeit/'] = (200,body.replace('1 Stellenangebote','Mitarbeit'))
        row = self.day(1)[NAMES[ONE]]
        self.assertTrue(row['registered'])
        self.assertEqual((row['status'],row['count'],row['previous']),('gelb',1,2))
        self.assertEqual(row['complete_at'],baseline['complete_at'])
        self.assertEqual(row['last_gaps']['listing'],'count')
        self.assertIsNone(row['delta'])
        self.assertIsNone(row['listed'])
        self.assertIsNone(row['listing_changes'])
        registry = self.payload['source_connector_overview']['registry']
        self.assertEqual(registry['complete_repeat'],1)  # Only the other employer.
        self.assertEqual(registry['operational_complete_repeat'],1)
        self.assertNotIn((host,'/stellen/angebot-b/'),self.requests)
        self.pages[host,'/robots.txt'] = (200,'User-agent: *\nDisallow: /stellen/angebot-a/')
        blocked = self.day(2)[NAMES[ONE]]
        self.assertEqual(blocked['stop']['code'],'DISALLOWED')
        self.assertIsNone(blocked['delta'])
        self.assertNotIn((host,'/stellen/angebot-a/'),self.requests)

    def test_counted_member_anchor_rebinds_before_review_and_respects_robots(self):
        host = WIRE[ONE]
        self.work_section('a')
        for offset in (0,1):
            row = self.day(offset)[NAMES[ONE]]
            self.assertTrue(row['registered'])
            self.assertEqual(row['delta']['baseline'],offset==0)
            self.assertEqual(self.requests.count((host,'/mitarbeit/')),1)
            self.assertEqual(self.requests.count((host,'/stellen/angebot-a/')),1)
        self.pages[host,'/robots.txt'] = (200,'User-agent: *\nDisallow: /mitarbeit/')
        stopped = self.day(2)[NAMES[ONE]]
        self.assertEqual(stopped['stop']['code'],'DISALLOWED')
        self.assertNotIn((host,'/mitarbeit/'),self.requests)
        self.assertNotIn((host,'/stellen/angebot-a/'),self.requests)

    def test_direct_jobs_observed_cards_only(self):
        self.direct_jobs('Jobs')
        for offset in (0, 1):
            item = self.day(offset)[NAMES[ONE]]
            self.assertTrue(item['registered'], item)
            self.assertEqual(item['count'], 1)
            self.assertFalse(item.get('delta'))
            self.assertEqual(self.requests.count((WIRE[ONE], '/jobs/')), 1)
            self.assertEqual(self.requests.count((WIRE[ONE], '/stellen/angebot-a/')), 1)
        self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'], 1)

    def test_direct_counted_jobs_and_replay(self):
        self.direct_jobs('1 offene Stellenangebote')
        self.assertTrue(self.day(0)[NAMES[ONE]]['delta']['baseline'])
        self.assertFalse(self.day(1)[NAMES[ONE]]['delta']['baseline'])
        self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'], 2)

    def test_direct_jobs_without_static_evidence_stops_before_any_detail(self):
        self.direct_jobs('Jobs', '<script src="/widget.js"></script>')
        row = self.day(0)[NAMES[ONE]]
        self.assertEqual(row['stop']['listing'],'non_static')
        self.assertEqual(row['stop']['code'],'NO_BOARD')
        self.assertIn('Statische Liste nicht belegt',row['error'])
        self.assertFalse(row['registered'])
        self.assertIsNone(row['listed'])
        self.assertIsNone(row['last_gaps'])
        self.assertEqual([path for h,path in self.requests if h==WIRE[ONE]],
                         ['/robots.txt','/','/impressum/','/jobs/'])

    def test_direct_jobs_no_foreign_alias_or_unaccounted_board(self):
        self.direct_jobs('Jobs', '<a href="https://other.invalid/jobs/">Jobs</a>')
        self.assertFalse(self.day(0)[NAMES[ONE]]['registered'])
        self.assertNotIn((WIRE[ONE], '/stellen/angebot-a/'), self.requests)

    def test_direct_jobs_changed_authority_cannot_reuse_previous_registration(self):
        self.direct_jobs('Jobs')
        self.assertTrue(self.day(0)[NAMES[ONE]]['registered'])
        key = WIRE[ONE], '/'
        status, body = self.pages[key]
        self.pages[key] = status, body.replace('href="/jobs/"', f'href="https://www.{ONE}/jobs/"')
        self.day(1)
        self.assertEqual([p for host,p in self.requests if host==WIRE[ONE]], ['/robots.txt','/','/impressum/'])
        self.assertEqual(self.payload['source_connector_overview']['registry']['with_current_job'], 1)
        state, = [s for s in self.states.values() if s['seed'][0]==NAMES[ONE]]
        self.assertFalse(state['current'])
        self.assertTrue(state['recipe'])

    def test_direct_count_conflict_withholds_details(self):
        self.direct_jobs('2 offene Stellenangebote')
        self.assertFalse(self.day(0)[NAMES[ONE]]['registered'])
        self.assertNotIn((WIRE[ONE], '/stellen/angebot-a/'), self.requests)

    def test_rank_observed_navigation_only(self):
        self.advisor.return_value = 1
        status,page = self.pages[WIRE[ONE],'/']
        self.pages[WIRE[ONE],'/'] = status,page.replace(
            '<a href="/stellenangebote/">Stellenangebote</a>',
            '<a href="/karriere/">Jobs</a><a href="/stellenangebote/">Jobs</a>')
        self.day(0)
        self.assertEqual(self.advisor.call_count,1)
        self.assertEqual(self.advisor.call_args.args[1],
            ['Jobs / Karrierebereich / Hauptseite','Jobs / Stellenliste / Hauptseite'])
        self.assertNotIn((WIRE[ONE],'/karriere/'),self.requests)
        self.assertEqual(self.payload['source_connector_overview']['registry']['with_current_job'],2)

    def test_checked_imprint_corroborates_only_fresh_list_and_reuses_recipe(self):
        direct = '<a href="/stellenangebote/">Stellenangebote</a>'
        for path in ('/','/impressum/'):
            status,page = self.pages[WIRE[ONE],path]
            if path=='/':
                page = page.replace(direct,'<a href="/karriere/">Karriere</a>'+direct)
            else:
                page = page.replace('</body>',direct+'</body>')
            self.pages[WIRE[ONE],path] = status,page
        self.day(0)
        self.assertEqual(self.summary['model'][0]['corroborated_list'],1)
        self.assertIsNone(self.summary['model'][0]['choice'])
        self.assertNotIn((WIRE[ONE],'/karriere/'),self.requests)
        self.assertEqual(self.payload['source_connector_overview']['registry']['with_current_job'],2)
        self.day(1)
        self.assertEqual(self.payload['source_connector_overview']['registry']['complete_repeat'],2)
        self.assertEqual(self.advisor.call_count,1)

    def test_swapped_member_proofs_do_not_bind(self):
        from src.search_intelligence import social_registry as registry
        self.day(0)
        overview = self.payload['source_connector_overview']
        first,second = self.states.values()
        seed = first['seed']
        group, = [g for g in overview['research_pool']['groups'] if g['label']==members.legal_key(seed[0])]
        version = overview['registry']['version']
        self.assertEqual(registry.member_binding(seed,first,version,group),first['binding'])
        self.assertNotEqual(registry.member_binding(seed,first,'0'*64,group),first['binding'])
        self.assertIsNone(registry.member_binding(seed,dict(first,current=second['current']),version,group))
        self.assertIsNone(registry.member_binding(seed,dict(first,recipe=second['recipe']),version,group))

    def test_read_board_survives_detail_stop_but_cannot_refresh_jobs(self):
        first = self.day(0)[NAMES[ONE]]
        previous = self.states[first['id']]['snapshot']
        self.listing(ONE,{k:ROLE for k in 'abcdef'})
        self.pages[WIRE[ONE],'/stellen/angebot-b/'] = (429,'')
        failed = self.day(1)[NAMES[ONE]]
        self.assertEqual((failed['listed'],failed['inspected'],failed['count']),(6,1,None))
        self.assertEqual((failed['status'],failed['delta']),('rot',None))
        self.assertEqual(failed['complete_at'],first['complete_at'])
        self.assertEqual(previous,self.states[first['id']]['snapshot'])
        self.assertEqual([p for h,p in self.requests if h==WIRE[ONE] and p.startswith('/stellen/')],
                         ['/stellen/angebot-a/','/stellen/angebot-b/'])
        self.clock.return_value=START+timedelta(days=2)
        with closing(sqlite3.connect(self.db)) as db:
            jobs = []
            view = daily.project(db,jobs)
        stale, = [s for s in view['sources'] if s['id']==first['id']]
        self.assertEqual(stale['listing_at'],failed['listing_at'])
        self.assertIsNone(stale['listed'])
        self.assertIsNone(stale['listing_changes'])
        self.assertFalse(any(j.get('member_id') for j in jobs))

    def test_oversize_or_uncounted_board_never_replaces_last_census(self):
        self.listing(ONE,{k:ROLE for k in 'abcdef'})
        first = self.day(0)[NAMES[ONE]]
        self.assertEqual(first['listed'],6)
        original = self.states[first['id']]['listing']
        self.listing(ONE,{str(i):ROLE for i in range(members.MAX_LISTED+1)})
        large = self.day(1)[NAMES[ONE]]
        self.assertIsNone(large['listed'])
        self.assertIsNone(large['delta'])
        self.assertEqual(large['inspected'],5)
        self.assertEqual(large['last_gaps']['listing'],'size')
        self.assertEqual(self.states[first['id']]['listing'],original)
        self.listing(ONE,{k:ROLE for k in 'abcde'})
        key = WIRE[ONE],'/stellenangebote/'
        status,source = self.pages[key]
        self.pages[key] = (status,source.replace('5 Stellenangebote','Alle Stellenangebote'))
        short = self.day(2)[NAMES[ONE]]
        self.assertIsNone(short['listed'])
        self.assertIsNone(short['delta'])
        self.assertIsNone(short['complete_at'])
        self.assertEqual(short['last_gaps']['listing'],'count')
        self.assertEqual(self.states[first['id']]['listing'],original)
        self.pages[key] = (status,source)
        confirmed = self.day(3)[NAMES[ONE]]
        self.assertEqual(confirmed['listed'],5)
        self.assertEqual(confirmed['listing_changes']['absent_routes'],1)
        self.assertEqual(confirmed['delta'],dict(baseline=True,added=0,changed=0,missing=0))

    def registry_view(self):
        with closing(HTTPConnection(*self.api.server_address,timeout=4)) as conn:
            conn.request('GET','/api/v1/product-v1')
            with conn.getresponse() as reply:
                self.assertEqual(reply.status,200)
                return json.load(reply)['source_connector_overview']['registry']

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_operational_proof_is_local_but_audit_remains_frozen(self):
        self.day(0)
        self.day(1)
        self.requests.clear()
        base = self.registry_view()
        self.assertEqual((base['operational_with_current_job'],base['operational_complete_repeat']),(2,2))
        with closing(sqlite3.connect(self.db)) as db:
            with db:
                for table in ('social_reviews','ba_fields'):
                    changed = db.execute(f"UPDATE {table} SET checked=? WHERE ref='QA-1'",
                                         ((self.clock.return_value-timedelta(seconds=1)).isoformat(),))
                    self.assertEqual(changed.rowcount,1)
            now = self.registry_view()
            self.assertNotEqual(now['version'],base['version'])
            self.assertEqual((now['with_current_job'],now['complete_repeat']),(0,0))
            self.assertEqual((now['operational_with_current_job'],now['operational_complete_repeat']),(1,1))
            # A new user-visible source locator may not inherit the recipe.
            with db:
                db.execute("UPDATE directory_hint SET home='https://qa-anders.de/' WHERE employer=?",
                           (NAMES[ONE],))
            moved = self.registry_view()
            self.assertEqual((moved['operational_with_current_job'],moved['operational_complete_repeat']),(0,0))
        self.assertEqual(self.requests,[])

    def test_operational_empty_repeat_and_stale_or_tampered_proof(self):
        self.day(0)
        self.listing(TWO,{})
        sources = self.day(1)
        view = self.registry_view()
        self.assertEqual((view['operational_with_current_job'],view['operational_complete_repeat']),(1,2))
        key = sources[NAMES[ONE]]['id']
        state = self.states[key]
        state['delta']['missing'] += 1
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE preview_member SET data=? WHERE id=?',(json.dumps(state),key))
        view = self.registry_view()
        self.assertEqual((view['operational_with_current_job'],view['operational_complete_repeat']),(0,1))
        self.clock.return_value += timedelta(days=1)
        view = self.registry_view()
        self.assertEqual((view['operational_with_current_job'],view['operational_complete_repeat']),(0,0))

    def test_failed_board_preserves_last_job(self):
        first = self.day(0)[NAMES[TWO]]
        self.pages[WIRE[TWO], '/jobs/stellenmarkt/'] = (500, '')
        failed = self.day(1)[NAMES[TWO]]
        self.assertEqual(self.payload['source_connector_overview']['registry']['with_current_job'],1)
        self.assertIsNone(failed['delta'])
        self.assertEqual((failed['previous'], failed['complete_at']), (1, first['complete_at']))
        self.assertNotEqual(failed['status'], 'grün')

    def test_empty_board_and_conflicting_identity(self):
        self.listing(TWO, {})
        self.pages[WIRE[ONE], '/impressum/'] = (200, html('https://'+ONE+'/impressum/',
            f'<h1>Impressum</h1><address>{NAMES[TWO]} · {PLACE}</address>'))
        sources = self.day(0)
        registry = self.payload['source_connector_overview']['registry']
        self.assertEqual(registry['with_current_job'],0)
        self.assertEqual(sum(row['complete'] for row in registry['groups']),1)
        empty = sources[NAMES[TWO]]
        self.assertEqual((empty['registered'],empty['status'],empty['count']), (False,'grün',0))
        self.assertFalse(sources[NAMES[ONE]]['registered'])
        self.assertEqual(self.summary['coverage']['checked'], 1)
        self.assertFalse(any(j.get('member_id') for j in self.payload['job_readiness']))

    def search_fixture(self, competing=False):
        from social_fixture_search import search
        self.enterContext(patch.object(discovery.Session,'search',search))
        # No homepage, portal or detail in the input signal or BA document.
        ref = 'QA-1'
        name = NAMES[TWO]
        signal = market.Signal(name, 'Beratung', 'Hannover')
        sensor = discovery.SENSOR+ref
        job = dict(url=sensor, title=signal.title, identifier=dict(value=ref, name=name),
                   hiringOrganization=dict(name=name), jobLocation=dict(address=dict(addressLocality=signal.town)),
                   **{'@type':'JobPosting'})
        self.pages[WIRE[BA],wire.endpoint(sensor).path] = (200, html(sensor,
            '<script type="application/ld+json">'+json.dumps(job)+'</script>'))
        label = name+' Hannover'
        noise = [dict(URL='https://qa-sammelmarkt.de/anzeigen/123/', Title=label+' Jobs'),
                 dict(URL='https://'+ONE+'/', Title=NAMES[ONE]+' Hannover'),
                 dict(URL='https://127.0.0.1/', Title=label)]
        hits = [dict(URL='https://'+TWO+'/', Title=label),
                dict(URL='https://'+TWO+'/karriere/', Title=label+' Karriere Stellenangebote Beratung')]
        if competing:
            noise[0] = dict(URL='https://qa-sammelmarkt.de/jobs/', Title=label+' Jobs')
        for terms, results in [(name+' Beratung Hannover', noise if not competing else []),
                               (name+' Jobs Hannover', noise+hits),
                               (name+' Karriere Hannover', noise+hits)]:
            self.pages[WIRE[SEARCH],'/json/?q='+quote_plus(terms)] = (200, json.dumps(results))
        return ref,signal

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_query_escalation_is_not_domain_authority(self):
        ref,signal = self.search_fixture()
        proof = research_selected(ref,signal,[])[2]
        self.assertEqual((proof['variants'],proof['results'],proof['ranked']), ([0,2],8,2))
        self.assertEqual(proof['disposition'], discovery.REVIEW)
        self.assertIsNone(proof['verification'])
        self.assertEqual(proof['query_steps'], ['role','career'])
        self.assertEqual([h['position'] for h in proof['search_order']], [5,4])
        self.assertIn('unbound_site', proof)
        self.assertEqual({h for h,_ in self.requests}, {WIRE[BA],WIRE[SEARCH],WIRE[TWO]})
        self.assertIn((WIRE[TWO],'/impressum/'),self.requests)
        self.assertIn((WIRE[TWO],'/karriere/'),self.requests)
        self.assertFalse(self.db.stat().st_size)
        self.requests.clear()
        ref,signal = self.search_fixture(competing=True)
        proof = research_selected(ref,signal,[])[2]
        self.assertEqual(proof['obstacle'],'AMBIGUOUS')
        self.assertIsNone(proof['verification'])
        self.assertEqual({h for h,_ in self.requests}, {WIRE[BA],WIRE[SEARCH]})

    def test_named_prospect_without_title_and_noisy_lookalikes(self):
        self.search_fixture()
        # Derive the two fields from the authorized directory response. Do
        # not attach its homepage to the signal or pass a blank title as BA.
        rows = daily.members(daily.directory(discovery.Session(advisor=False,member_guard=True)))
        (org,place), = [pair for pair in rows if pair[0]==NAMES[TWO]]
        signal = market.Signal(org, '', place[6:])
        plan = daily.research.public_plan(signal)
        self.assertEqual(plan[1], [org+' Jobs Hannover',org+' Karriere Hannover'])
        false = [dict(URL='https://'+TWO+'/jobs/', Title=label) for label in
                 ('Vor'+org+' Hannover',org+' Hannover-Land',org+' Hamburg')]
        self.pages[WIRE[SEARCH],'/json/?q='+quote_plus(plan[1][0])] = (200,json.dumps(false))
        ev = dict(results=None)
        hits = discovery.unbound_search(discovery.Session(advisor=False),signal,ev)
        self.assertEqual(ev['query_steps'], ['jobs','career'])
        self.assertEqual([x.url for x in hits], ['https://'+TWO+'/karriere/','https://'+TWO+'/'])
        self.assertEqual(ev['candidate_hosts'], 1)
        self.assertEqual({h for h,_ in self.requests}, {WIRE[INDEX],WIRE[SEARCH]})

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_ranked_competition_then_independent_directory_check(self):
        ref,signal = self.search_fixture(competing=True)
        self.advisor.side_effect = [0, {'index':0,'url':'https://invented.test/'}]
        _,_,proof,reason = research_selected(ref,signal,[],session=discovery.Session(advisor=True))
        self.assertEqual([h['position'] for h in proof['search_order']], [5,1,4])
        self.assertEqual(proof['advice'][-1]['status'],'fallback')
        self.assertEqual(proof['obstacle'],'AMBIGUOUS')
        self.assertIsNone(proof['verification'])
        self.assertNotIn('invented',json.dumps(proof))
        self.assertEqual({h for h,_ in self.requests}, {WIRE[BA],WIRE[SEARCH]})
        self.advisor.side_effect = None
        def observed(conn,summary):
            market_hints(conn,summary)
            save_review(conn,'BA',ref,signal,START.isoformat(),reason)
            social_linked.save(conn,ref,START.isoformat(),proof)
        with patch.object(daily,'market',observed):
            sources = self.day(0)
        self.assertEqual(self.summary['member_overlap'],1)  # Compared, never prioritized.
        self.assertEqual([r['portal_comparison'] for r in self.summary['member_runs']
                          if 'portal_comparison' in r], [[dict(ref=ref,rank=1)]])
        self.assertEqual({h for h,_ in self.requests}, {WIRE[INDEX],WIRE[ONE],WIRE[TWO]})
        self.assertTrue(sources[NAMES[TWO]]['registered'])
        self.assertEqual(sources[NAMES[TWO]]['social'],0)
        self.assertEqual([j['title'] for j in self.payload['job_readiness'] if j.get('member_id')],[ROLE])
        key,state = next((k,v) for k,v in self.states.items() if v['seed'][0]==signal.employer)
        with closing(sqlite3.connect(self.db)) as db:
            rows = {(n,p):h for n,p,h in db.execute('SELECT employer,place,home FROM directory_hint')}
            def compare(stamp=START, current=state):
                return members.search_agreement(db,rows,key,current,stamp)
            self.assertEqual(compare(),[dict(ref=ref,rank=1)])
            self.assertFalse(compare(START+timedelta(days=1)))
            self.assertFalse(compare(current=dict(state,status='gelb')))
            self.assertFalse(compare(current=dict(state,current={})))
            self.assertFalse(compare(current=dict(state,complete_at=None)))
            self.assertFalse(compare(current=dict(state,attempt=(START-timedelta(days=1)).isoformat())))
            for wrong in [dict(ba_until='2026-12-31'),dict(ba_until='invalid'),dict(sensor=discovery.SENSOR+'other'),dict(search_identity='changed'),
                          dict(search_order=[dict(route='other')]),dict(location_list=True),
                          dict(ba_check='employer'),dict(search_order=[None])]:
                social_linked.save(db,ref,START.isoformat(),dict(proof,**wrong))
                self.assertFalse(compare(),wrong)
            social_linked.save(db,ref,START.isoformat(),proof)
            db.execute("UPDATE ba_fields SET data=? WHERE ref=?",
                       (json.dumps({'Angebot':'Arbeit','Arbeitsort-PLZ':'30159'}),ref))
            self.assertFalse(compare())
            self.assertEqual(db.execute('SELECT status FROM social_reviews WHERE ref=?',(ref,)).fetchone(),('review',))
        self.day(1)
        self.assertTrue(all(r['reused'] and 'portal_comparison' not in r for r in self.summary['member_runs']))

    def test_tls_rejection_before_http(self):
        for context, name in [(self.client,'wrong.test'), (ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),WIRE[ONE])]:
            with self.assertRaises(ssl.SSLCertVerificationError) as error:
                with socket.create_connection(self.address, timeout=3) as raw:
                    context.wrap_socket(raw, server_hostname=name)
            self.assertEqual(error.exception.verify_code == 62, name == 'wrong.test')
        self.assertEqual(self.requests, [])
        with closing(self.production_connection('127.0.0.1', timeout=1)) as conn:
            with self.assertRaisesRegex(wire.Blocked, 'non-public address'):
                conn.connect()

    def test_unchanged_member_reader_holds_base_and_redirects(self):
        for response in [(301, '', '/de/'), (301, '', 'https://'+TWO+'/'),
                         (200, html('https://'+ONE+'/', '<base href="https://'+ONE+'/">'))]:
            with self.subTest(response=response):
                self.requests.clear()
                self.pages[WIRE[ONE], '/'] = response
                with self.assertRaises(wire.Blocked):
                    members.observe(members.Session(member_guard=True), 'https://'+ONE+'/')
                self.assertEqual(self.requests, [(WIRE[ONE], '/robots.txt'), (WIRE[ONE], '/')])

    def test_access_stops(self):
        from src.search_intelligence.social_discovery import Session
        for status, body in [(401,''),(403,''),(429,''),(404,''),(200,'ambiguous')]:
            with self.subTest(status=status):
                self.requests.clear()
                self.pages[WIRE[ONE],'/robots.txt'] = (status,body)
                with self.assertRaises(wire.Blocked):
                    Session(member_guard=True).page('https://'+ONE+'/')
                self.assertEqual(self.requests, [(WIRE[ONE],'/robots.txt')])
