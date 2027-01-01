from datetime import datetime, timezone, timedelta
from http.client import HTTPResponse
from socket import create_connection
from pathlib import Path
import sqlite3
import json
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from scripts.social_preview_server import refresh_one, server, selectable, SelectionConflict
from src.search_intelligence.social_direct import Evidence
from src.search_intelligence.social_preview import preview_payload, save_direct, save_review
from src.search_intelligence.social_research import Signal


@patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
class RecheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'test.sqlite3'
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        now = datetime.now(timezone.utc)
        listing = 'https://verein.example/jobs'
        evidence = Evidence(listing+'/42', '42', now.date(), now.date()+timedelta(days=3),
                            '18-20', 'unbefristet', now-timedelta(minutes=1))
        save_direct(self.conn, 'BA1', Signal('Verein', 'Titel', 'Ort'), listing, evidence)

    def selection(self, title='Titel'):
        return next(j['recheck'] for j in selectable(self.conn)[0]['job_readiness'] if j['title']==title)

    @patch('scripts.social_preview_server.find_direct')
    def test_timeout_preserves_snapshot_and_conflict_withholds_link(self, find):
        before = preview_payload(self.conn)
        find.side_effect = TimeoutError()
        self.assertRaises(TimeoutError, refresh_one, self.db, self.selection())
        self.assertEqual(before, preview_payload(self.conn))
        find.side_effect = None
        find.return_value = (None, [])
        self.assertEqual(refresh_one(self.db, self.selection()), 'review')
        self.assertIsNone(preview_payload(self.conn)['job_readiness'][0]['source_url'])

    def post(self, http, data, *, origin=None):
        host = f'127.0.0.1:{http.server_port}'
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        headers = (f'POST /api/v1/product-v1/recheck HTTP/1.1\r\nHost: {host}\r\n'
                   f'Origin: {origin or "http://" + host}\r\nX-JAP-Action: recheck\r\n'
                   f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n'
                   'Connection: close\r\n\r\n')
        # A header-only rejection can close before HTTPConnection's second
        # write reaches Windows. Send the small fixture in one loopback write.
        with create_connection(('127.0.0.1', http.server_port), timeout=3) as sock:
            sock.sendall(headers.encode('ascii') + body)
            with HTTPResponse(sock) as response:
                response.begin()
                response.read()
                # An error status can precede release of the mutation lock.
                # Wait for server EOF before issuing the next serial request.
                self.assertEqual(sock.recv(1), b'')
                return response.status

    @patch('scripts.social_preview_server.find_direct', return_value=(None, []))
    def test_post_is_local_only_and_rate_limited(self, find):
        self.seed()
        second = self.selection('Second')
        before = list(self.conn.iterdump())
        (self.db.parent/'assets').mkdir()
        with server(self.db.parent, self.db) as http:
            worker = Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                self.assertEqual(self.post(http, second, origin='https://other.example'), 403)
                for invalid in (b'', b'url=arbitrary', b'{}', b'{"key":1}', b'x'*257):
                    with self.subTest(length=len(invalid)):
                        self.assertEqual(self.post(http, invalid), 400)
                find.assert_not_called()
                self.assertEqual(list(self.conn.iterdump()), before)
                self.assertEqual(self.post(http, second), 200)
                self.assertEqual(self.post(http, self.selection('Titel')), 429)
                self.assertEqual(find.call_count, 1)
                self.assertEqual(find.call_args.args[2], 'BA2')
            finally:
                http.shutdown()
                worker.join()

    def seed(self):
        t = datetime.now(timezone.utc)-timedelta(seconds=20)
        listing = 'https://verein.example/jobs'
        save_direct(self.conn, 'BA2', Signal('Verein','Second','Ort'), listing,
                    Evidence(listing+'/43','43',t.date(),t.date()+timedelta(days=3),'18','unknown',t))
        save_review(self.conn,'BA','BA3',Signal('Club','Third','Ort'),t.isoformat(),'open')

    @patch('scripts.social_preview_server.find_direct')
    def test_three_rows_and_exact_ba_request(self, find):
        self.seed()
        first = self.conn.execute('SELECT * FROM social_direct WHERE ref="BA1"').fetchone()
        find.return_value = None, []
        self.assertEqual(refresh_one(self.db,self.selection('Second')),'review')
        self.assertEqual(find.call_args.args[2],'BA2')
        from types import SimpleNamespace
        url = 'https://www.arbeitsagentur.de/jobsuche/jobdetail/BA3'
        job = dict(url=url,identifier=dict(value='BA3',name='Club'),title='Third',
                   hiringOrganization=dict(name='Club'),jobLocation=dict(address=dict(addressLocality='Ort')))
        with patch('src.search_intelligence.social_discovery.Session.page',return_value=SimpleNamespace(jobs=[job],links={})) as read:
            self.assertEqual(refresh_one(self.db,self.selection('Third')),'review')
            read.assert_called_once_with(url)
        self.assertEqual(first,self.conn.execute('SELECT * FROM social_direct WHERE ref="BA1"').fetchone())
        self.assertIn('Original offen',self.conn.execute("SELECT reason FROM social_reviews WHERE ref='BA3'").fetchone()[0])

    @patch('scripts.social_preview_server.research_selected')
    def test_forged_and_midflight_conflict(self, lookup):
        self.seed()
        second = self.selection('Second')
        mixed = dict(second,version=self.selection('Third')['version'])
        for invalid in (mixed,dict(second,key='0'*64)):
            self.assertRaises(SelectionConflict,refresh_one,self.db,invalid)
        lookup.assert_not_called()
        def race(*args):
            self.conn.execute("UPDATE social_direct SET checked=? WHERE ref='BA2'",(datetime.now(timezone.utc).isoformat(),))
            self.conn.commit()
            return None,None,None,'wrong'
        lookup.side_effect = race
        self.assertRaises(SelectionConflict,refresh_one,self.db,second)
        self.assertRaises(SelectionConflict,refresh_one,self.db,second)
        lookup.assert_called_once()
        self.assertFalse(self.conn.execute("SELECT 1 FROM social_reviews WHERE ref='BA2'").fetchone())

    @patch('scripts.social_preview_server.research_selected')
    def test_http_stale_reordered_and_mixed_before_transport(self, lookup):
        self.seed()
        second = self.selection('Second')
        third = self.selection('Third')
        (self.db.parent/'assets').mkdir()
        with server(self.db.parent,self.db) as http:
            worker = Thread(target=http.serve_forever,daemon=True)
            worker.start()
            try:
                self.assertEqual(self.post(http, dict(second,url='https://example.org')),400)
                self.assertEqual(self.post(http, dict(second,version=third['version'])),409)
                with patch('scripts.social_preview_server.preview_payload',
                           return_value={'job_readiness':preview_payload(self.conn)['job_readiness'][::-1]}):
                    self.assertEqual(self.post(http, second),409)
                self.conn.execute("UPDATE social_reviews SET reason='changed' WHERE ref='BA3'")
                self.conn.commit()
                self.assertEqual(self.post(http, third),409)
                lookup.assert_not_called()
            finally:
                http.shutdown()
                worker.join()

    def test_private_decision_stays_with_its_observation(self):
        from src.search_intelligence.social_fit import enrich, store
        self.seed()
        def jobs():
            return {j['title']:j for j in enrich(self.conn,preview_payload(self.conn))['job_readiness']}
        for title in ('Titel','Third'):
            row = jobs()[title]
            store(self.conn,dict(key=row['local_key'],values=dict(row['local_facts'],review='unsure',note=title)))
        with patch('scripts.social_preview_server.research_selected',return_value=(None,None,None,'updated')):
            refresh_one(self.db,self.selection('Third'))
        after = jobs()
        self.assertEqual(after['Titel']['local_facts']['note'],'Titel')
        for title in ('Second','Third'):
            self.assertEqual(after[title]['local_facts']['note'],'')
            self.assertEqual(after[title]['local_facts']['review'],'')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM social_fit").fetchone()[0],2)
