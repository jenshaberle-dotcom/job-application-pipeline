"""Offline Preview contract. Only an isolated fixture database and loopback."""
from contextlib import closing
from http.client import HTTPResponse
from io import StringIO
import json
from hashlib import sha256
from src.search_intelligence import social_atlas as atlas
from pathlib import Path
import socket
import sqlite3
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from scripts import social_desktop as desktop, social_preview_server as api
from src.search_intelligence import social_daily as daily
from src.search_intelligence.social_preview import save_review
from src.search_intelligence.social_research import Signal


def sample_publications():
    row = dict(channel='association', publisher='Musterverband', employer='Nordwerk e.V.',
               place='Nordstadt', format='pdf', pattern='single', observed='2025-01-02', proof='index')
    return dict(schema='publication-review.v1', rows=[
        row, dict(row, employer='Südwerk e.V.', place='Südstadt', pattern='repeated', format='web'),
        dict(row, channel='board', publisher='Stadt Musterort', employer='Stadt Musterort',
             place='', pattern='empty_notice', format='web'),
        dict(row, channel='site', publisher='Ostwerk e.V.', employer='Ostwerk e.V.',
             place='', pattern='historical', format='web'),
        dict(row, channel='unknown', publisher='Testverein', employer='', place='', format='caption',
             proof='conflicting_notice', pattern='unknown')])


class OfflineTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='JAP-Social-QA-')))
        self.db = root/'fixture.sqlite3'
        self.dist = root/'app'/'ui'
        (self.dist/'assets').mkdir(parents=True)
        self.conn = self.enterContext(closing(sqlite3.connect(self.db)))
        daily.setup(self.conn)
        with self.conn:
            self.conn.execute("""INSERT INTO daily_cycle VALUES(1,'2025-01-01','{"batches":1}')""")
            save_review(self.conn,'BA','QA-1',Signal('Testwerk GmbH','Beratung','Hannover'),
                        daily.now().isoformat(),'offen')
        self.guards = [self.enterContext(patch.object(module,name,side_effect=AssertionError))
                       for module,name in [(daily,'cycle'),(desktop,'native_handoff'),(desktop,'due_loop'),
                                           (api,'acquire'),(api,'refresh_one'),(api,'store'),(api,'handoff'),
                                           (api,'check_observation'),(api.social_handoff,'issue')]]

    def tearDown(self):
        for guard in self.guards:
            guard.assert_not_called()
        self.assertEqual(self.conn.execute('SELECT * FROM daily_cycle').fetchall(),
                         [(1,'2025-01-01','{"batches":1}')])

    def test_desktop_stdin_and_no_worker(self):
        with patch('sys.stdin',StringIO('/open/original/x\n/observe/y\n')),patch('sys.stdout',StringIO()) as out:
            desktop.run(self.db,self.dist,registry_review=True)
        self.assertRegex(out.getvalue(),r'^review:[0-9]+\n-\n-\n$')

    def test_arguments_fail_closed(self):
        with patch.object(desktop,'ROOT',self.dist.parent),patch.object(desktop,'run') as run:
            with patch('sys.argv',['app','--registry-review','--smoke']):
                desktop.main()
                run.assert_called_once_with(self.db,self.dist,registry_review=True)
            for args in [['--registry-review','extra'], ['--registry-reveiw'],['--smoke']]:
                with patch('sys.argv',['app',*args]):
                    self.assertRaises(SystemExit,desktop.main)
            self.assertEqual(run.call_count,1)

    def install_sample(self, packet):
        data = json.dumps(packet).encode()
        folder = self.db.parent/'Registry-v1'
        folder.mkdir(exist_ok=True)
        path = folder/'publications.json'
        path.write_bytes(data)
        self.enterContext(patch.object(atlas,'PUBLICATIONS_SHA256',sha256(data).hexdigest()))
        return path

    def test_atomic_projection_no_import(self):
        self.assertEqual(atlas.publications(self.conn)['status'],'missing')
        with patch.object(atlas, 'PUBLICATIONS_SHA256', None):
            self.assertEqual(atlas.publications(self.conn)['status'],'unavailable')
        before = self.conn.total_changes
        packet = sample_publications()
        path = self.install_sample(packet)
        self.assertEqual(atlas.publications(self.conn)['rows'],packet['rows'])
        path.write_bytes(b'{}')
        self.assertEqual(atlas.publications(self.conn),dict(status='invalid',rows=[]))
        for change in (dict(url='https://example.test/'), dict(publisher='x@example.test'),
                       dict(pattern='closed'), dict(observed='2999-01-01'), dict(proof='verified'),
                       dict(channel='board',proof='identity_hold'), dict(proof='navigation_hint'),
                       dict(channel='unknown'), dict(channel='unknown',employer=''),
                       dict(pattern='repeated',employer='')):
            packet = sample_publications()
            packet['rows'][0].update(change)
            self.install_sample(packet)
            self.assertEqual(atlas.publications(self.conn),dict(status='invalid',rows=[]))
        self.assertEqual(self.conn.total_changes,before)

    def test_regular_payload_does_not_read_projection(self):
        from http.client import HTTPConnection
        self.install_sample(sample_publications())
        with patch.object(atlas, 'publications', side_effect=AssertionError) as read, \
                patch.object(api.social_handoff, 'issue', side_effect=lambda view, token: view), \
                api.server(self.dist, self.db, native=True) as http:
            thread = Thread(target=http.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                with closing(HTTPConnection(*http.server_address, timeout=3)) as client:
                    client.request('GET', '/api/v1/product-v1')
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    view = json.loads(response.read())
                    self.assertNotIn('publications', view['source_connector_overview']['registry'])
                read.assert_not_called()
            finally:
                http.shutdown()
                thread.join()

    def test_direct_mutations_rejected_before_dispatch(self):
        self.install_sample(sample_publications())
        http = self.enterContext(api.server(self.dist,self.db,native=True,registry_review=True))
        thread = Thread(target=http.serve_forever,args=(.02,),daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        host = '127.0.0.1:'+str(http.server_port)
        def request(path, action='', body=''):
            method = 'POST' if action else 'GET'
            raw = (f'{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\n'
                   f'X-JAP-Action: {action}\r\nContent-Type: application/json\r\n'
                   f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}')
            with socket.create_connection(http.server_address,timeout=3) as sock:
                sock.sendall(raw.encode())
                with HTTPResponse(sock) as response:
                    response.begin()
                    return response.status,response.read()
        path = '/api/v1/product-v1'
        code,data = request(path)
        self.assertEqual(code,200)
        view = json.loads(data)
        self.assertTrue(view['registry_review'])
        result = view['source_connector_overview']['registry']['publications']
        self.assertEqual(result,dict(status='loaded',rows=sample_publications()['rows']))
        self.assertNotIn('https:',str(result))
        self.assertTrue(view['job_readiness'])
        for job in view['job_readiness']:
            self.assertFalse(job['actions'])
            self.assertNotIn('recheck',job)
        for action in ('search','continue','profile','recheck'):
            self.assertEqual(request(path+'/'+action,action,'{}' if action in ('profile','recheck') else '')[0],403)
        self.assertEqual(request('/open/original/x')[0],403)
        self.assertIsNone(http.daily(None))
        self.assertEqual(http.observe('/observe/'+'a'*64+'/'+'b'*64+' https://example.test/jobs/'),'invalid')
