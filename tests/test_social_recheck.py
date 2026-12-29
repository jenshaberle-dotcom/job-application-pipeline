from datetime import datetime, timezone, timedelta
from http.client import HTTPConnection
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from scripts.social_preview_server import refresh_one, server
from src.search_intelligence.social_direct import Evidence
from src.search_intelligence.social_preview import preview_payload, save_direct
from src.search_intelligence.social_research import Signal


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

    @patch('scripts.social_preview_server.find_direct')
    def test_timeout_preserves_snapshot_and_conflict_withholds_link(self, find):
        before = preview_payload(self.conn)
        find.side_effect = TimeoutError()
        self.assertRaises(TimeoutError, refresh_one, self.db)
        self.assertEqual(before, preview_payload(self.conn))
        find.side_effect = None
        find.return_value = (None, [])
        self.assertEqual(refresh_one(self.db), 'review')
        self.assertIsNone(preview_payload(self.conn)['job_readiness'][0]['source_url'])

    @patch('scripts.social_preview_server.refresh_one', return_value='verified')
    def test_post_is_local_only_and_rate_limited(self, refresh):
        (self.db.parent/'assets').mkdir()
        with server(self.db.parent, self.db) as http:
            worker = Thread(target=http.serve_forever, daemon=True)
            worker.start()
            def post(origin, data=b''):
                conn = HTTPConnection('127.0.0.1', http.server_port, timeout=3)
                try:
                    conn.request('POST', '/api/v1/product-v1/recheck', data,
                                 {'Origin': origin, 'X-JAP-Action': 'recheck'})
                    return conn.getresponse().status
                finally:
                    conn.close()
            try:
                origin = 'http://127.0.0.1:' + str(http.server_port)
                self.assertEqual(post('https://other.example'), 403)
                self.assertEqual(post(origin, b'url=arbitrary'), 403)
                self.assertEqual(post(origin), 200)
                self.assertEqual(post(origin), 429)
                refresh.assert_called_once_with(self.db)
            finally:
                http.shutdown()
                worker.join()
