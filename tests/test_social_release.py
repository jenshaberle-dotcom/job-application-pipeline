from pathlib import Path
import hashlib
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts.social_desktop import original
from scripts.update_social_preview import update


class ReleaseTests(unittest.TestCase):
    def test_unverified_click_never_goes_online(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'preview.db'
            sqlite3.connect(db).close()
            with patch('scripts.social_desktop.find_direct') as find:
                for url in ('file:///tmp/private', 'https://127.0.0.1/', 'https://unknown.example/'):
                    self.assertIsNone(original(db, url))
                find.assert_not_called()

    def test_protect_changed_installation_and_reject_wrong_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root/'Preview'
            dest.mkdir()
            hashes = []
            for i, name in enumerate(('previous.zip', 'JAP-Classic-Preview.zip')):
                with zipfile.ZipFile(root/name, 'w') as archive:
                    archive.writestr('app.dll', str(i))
                hashes.append(hashlib.sha256((root/name).read_bytes()).hexdigest())
            target = dest/'app.dll'
            target.write_text('foreign')
            self.assertRaises(ValueError, update, root, dest, *hashes)
            self.assertEqual(target.read_text(), 'foreign')
            target.write_text('0')
            self.assertRaises(ValueError, update, root, dest, hashes[0], 'bad')
            self.assertEqual(target.read_text(), '0')
            update(root, dest, *hashes)
            self.assertEqual(target.read_text(), '1')

    def test_last_snapshot_without_external_network(self):
        from src.search_intelligence.social_preview import save_review, preview_payload
        from src.search_intelligence.social_research import Signal
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'preview.db'
            conn = sqlite3.connect(db)
            save_review(conn, 'BA', 'A', Signal('Verein', 'Beratung', 'Ort'),
                        '2026-12-29', 'offen')
            conn.close()
            with patch('socket.getaddrinfo', side_effect=OSError('offline')), \
                    patch('socket.create_connection', side_effect=OSError('offline')):
                conn = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)
                try:
                    job, = preview_payload(conn)['job_readiness']
                    self.assertEqual(job['title'], 'Beratung')
                    self.assertIsNone(job['source_url'])
                finally:
                    conn.close()
