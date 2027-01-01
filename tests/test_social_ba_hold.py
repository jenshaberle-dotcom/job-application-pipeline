"""Default source hold. Real loopback API, synthetic data, no external I/O."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPResponse
import json
import os
from pathlib import Path
from socket import create_connection
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import patch

from scripts import social_ba_publisher as publisher, social_preview_server as api
from scripts.social_desktop import native_handoff
from src.search_intelligence import social_daily as daily, social_fit as fit
from src.search_intelligence import social_market as market, social_search as search, social_transport as wire
from src.search_intelligence.social_direct import Evidence
from src.search_intelligence.social_preview import save_direct, save_review


class SourceHold(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BA_API_KEY='fixture', BA_AUTHORIZED='true'))
        self.https = self.enterContext(patch.object(wire, 'PinnedHTTPS', side_effect=AssertionError))
        self.root = Path(self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-')))
        self.db = self.root/'fixture.sqlite3'
        self.conn = self.enterContext(closing(sqlite3.connect(self.db)))
        self.signal = market.Signal('Musterverein e.V.', 'Beratung', 'Hannover')
        self.ref = '10000-FIXTURE-S'
        self.now = datetime.now(timezone.utc)

    def test_no_ba_dns_http_cursor_or_credential_attempt(self):
        self.assertFalse(wire.ba_authorized())
        with patch.object(wire.socket, 'getaddrinfo', side_effect=AssertionError) as dns:
            for url, options in [(wire.BA, dict(api_key='fixture')),
                                 ('https://www.arbeitsagentur.de/jobsuche/jobdetail/'+self.ref, {}),
                                 ('https://web.arbeitsagentur.de/robots.txt', dict(asset='robots')),
                                 ('https://arbeitsagentur.de/', {}),
                                 ('https://other.arbeitsagentur.de/', {})]:
                reader = wire.Reader([url])
                with self.assertRaises(wire.Blocked) as blocked:
                    reader.read(url, **options)
                self.assertEqual(blocked.exception.fact, 'BA_NO_GRANT')
                self.assertEqual(reader.requests, 0)
            self.assertRaises(wire.Blocked, wire.public_address, 'WWW.Arbeitsagentur.de.')
            dns.assert_not_called()
        stats = {}
        with patch.object(market, 'read_page', side_effect=AssertionError):
            self.assertRaises(wire.Blocked, market.collect, 'key', cursor={}, stats=stats, progress=None)
            self.assertRaises(wire.Blocked, daily.market, self.conn, stats)
            hint = publisher.Hint(1, self.ref, self.signal, '30159', 'single')
            self.assertRaises(wire.Blocked, publisher.measure, (hint,))
        self.assertEqual(stats, {})
        self.https.assert_not_called()

    def test_redirect_cannot_turn_an_independent_reader_into_a_ba_reader(self):
        source = 'https://source.example/'
        target = 'https://web.arbeitsagentur.de/'
        with patch.object(wire, 'PinnedHTTPS') as https:
            reply = https.return_value.getresponse.return_value
            reply.status = 302
            reply.getheader.return_value = target
            reader = wire.Reader([source, target])
            with self.assertRaises(wire.Blocked) as blocked:
                reader.read(source)
            self.assertEqual(blocked.exception.fact, 'BA_NO_GRANT')
            self.assertEqual(reader.requests, 1)
            self.assertEqual(https.call_count, 1)
            self.assertEqual(https.call_args.args[0], 'source.example')

    def start(self):
        (self.root/'assets').mkdir()
        self.http = self.enterContext(api.server(self.root, self.db, native=True))
        worker = Thread(target=self.http.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.http.shutdown)

    def request(self, action='', body=b''):
        host = f'127.0.0.1:{self.http.server_port}'
        route = '/api/v1/product-v1'
        request = ('POST '+route+'/'+action if action else 'GET '+route)
        headers = (f'{request} HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n'
                   f'X-JAP-Action: {action}\r\nContent-Type: application/json\r\n'
                   f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n')
        with create_connection(self.http.server_address, timeout=5) as sock:
            sock.sendall(headers.encode()+body)
            with HTTPResponse(sock) as reply:
                reply.begin()
                data = reply.read()
                return reply.status, json.loads(data) if reply.status == 200 else None

    def test_private_facts_readable_but_old_capabilities_revoked(self):
        board = 'https://verein.example/jobs'
        item = Evidence(board+'/42','42',self.now.date(),self.now.date()+timedelta(days=2),
                        '20','unbefristet',self.now)
        save_direct(self.conn, self.ref, self.signal, board, item)
        with patch.object(wire, 'ba_authorized', return_value=True):  # Simulate earlier release, no I/O
            view, _ = api.selectable(self.conn)
            row, = fit.enrich(self.conn,api.social_handoff.issue(view,api.token))['job_readiness']
        fit.store(self.conn, dict(key=row['local_key'], values=dict(fit.FACTS, review='interesting',note='fixture')))
        save_review(self.conn,'BA','excluded',self.signal,self.now.isoformat(),'excluded',excluded=True)
        self.start()
        before = list(self.conn.iterdump())
        status, data = self.request()
        self.assertEqual(status,200)
        self.assertTrue(data['ba_withheld'])
        self.assertFalse(any(r.get('actions') or r.get('recheck') or r.get('public_brief') or r['source_url']
                             for r in data['job_readiness']))
        self.assertEqual({r['product_readiness_status'] for r in data['job_readiness']},{'excluded','review'})
        saved, = [r for r in data['job_readiness'] if r['product_readiness_status']=='review']
        self.assertTrue(saved['ba_historical'])
        self.assertEqual(saved['local_key'], row['local_key'])
        self.assertEqual((saved['local_facts']['note'],saved['local_facts']['review']),('fixture','interesting'))
        choice = row['recheck']
        with patch.object(api,'research_selected',side_effect=AssertionError):
            self.assertEqual(self.request('recheck',json.dumps(choice).encode())[0],403)
            self.assertEqual(self.request('continue')[0],403)
            self.assertRaises(api.SelectionConflict, api.refresh_one, self.db, choice)
            self.assertRaises(ValueError, native_handoff, self.db, row['actions']['original'])
            self.assertEqual(self.http.observe('/observe/'+choice['key']+'/'+choice['version']+' '+board),'invalid')
        self.assertEqual(list(self.conn.iterdump()),before)
        self.https.assert_not_called()

    def test_search_preserves_rotation_and_runs_only_independent_sources(self):
        market.resume(self.conn)
        market.checkpoint(self.conn,dict(offset=1,next={'Sozialarbeit|Hannover':2}),{},self.now.isoformat())
        save_review(self.conn,'BA',self.ref,self.signal,self.now.isoformat(),'fixture')
        self.start()
        def stored():
            return [list(self.conn.execute('SELECT * FROM '+name)) for name in ('ba_market','social_reviews')]
        before = stored()
        with patch.object(search,'ba_signals',side_effect=AssertionError), patch.object(
                search,'import_preview',return_value=[]) as census, patch(
                'src.search_intelligence.social_regional.scan',return_value=([],[])) as land:
            status, data = self.request('search')
            self.assertEqual(status,200)
            self.assertTrue(data['ba_withheld'])
            census.assert_called_once()
            land.assert_called_once()
        self.assertEqual(stored(),before)
        self.https.assert_not_called()

    def test_interrupted_old_ba_phase_does_not_skip_members_or_land(self):
        daily.setup(self.conn)
        prior = dict(phase='BA', start=daily.now().isoformat(), errors=[], batches=1, member_runs=[])
        with self.conn:
            self.conn.execute('INSERT INTO daily_cycle VALUES(1,?,?)',(str(daily.now().date()),json.dumps(prior)))
        with patch.object(daily,'market',side_effect=AssertionError), patch.object(
                daily,'collect_members') as members, patch.object(daily,'refresh') as land:
            result = daily.cycle(self.conn,Event())
            self.assertTrue(result['ba_withheld'])
            members.assert_called_once()
            land.assert_called_once()
        self.https.assert_not_called()
