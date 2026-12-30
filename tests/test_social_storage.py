import gc
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from scripts.social_preview_server import preview_connection, server
from src.search_intelligence import social_portal as portal


class StorageTests(unittest.TestCase):
    def test_shared_capacity_exact_boundary_and_release(self):
        budget = portal.SourceBudget(4)
        with patch.object(portal, '_SOURCE_BUDGET', budget):
            first = portal.Document('a', 'aa')
            second = portal.Document('b', 'bb')
            self.assertRaises(portal.Blocked, portal.Document, 'c', 'x')
            self.assertEqual(first.source, 'aa')
            del second
            gc.collect()
            self.assertEqual(budget.used, 2)
            self.assertRaises(portal.Blocked, portal.Document, 'c', 'abc')
            del first
            gc.collect()
            self.assertEqual(budget.used, 0)

    def test_scratch_ends_with_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'test.db'
            sqlite3.connect(db).close()
            for mode in ('rw', 'ro'):
                with closing(preview_connection(db, mode)) as conn:
                    self.assertEqual(conn.execute('PRAGMA temp_store').fetchone(), (2,))
                    self.assertFalse(conn.execute('SELECT * FROM sqlite_temp_master').fetchall())
                    conn.execute('CREATE TEMP TABLE scratch(value)')
                    conn.execute('INSERT INTO scratch VALUES (zeroblob(100000))')
            self.assertEqual(list(db.parent.iterdir()), [db])

    def test_no_disk_logs_or_disposable_directory_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            outside = base/'outside'
            root = base/'Preview'
            outside.mkdir()
            root.mkdir()
            (root/'assets').mkdir()
            alias = root/'Cache'
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(outside), str(alias))
                import msvcrt
            else:
                alias.symlink_to(outside, target_is_directory=True)
            sentinel = outside/'foreign.tmp'
            sentinel.write_bytes(b'keep')
            old = root/'old.log'
            old.write_bytes(b'older than policy')
            aged = time.time() - 15*86400
            os.utime(old, (aged, aged))
            before = set(root.iterdir())
            with sentinel.open('r+b') as held:
                if os.name == 'nt':
                    msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with server(root, root/'test.db') as http:
                    thread = Thread(target=http.serve_forever)
                    thread.start()
                    try:
                        with closing(HTTPConnection('127.0.0.1', http.server_port, timeout=3)) as client:
                            client.request('GET', '/missing')
                            self.assertEqual(client.getresponse().status, 404)
                    finally:
                        http.shutdown()
                        thread.join()
            self.assertEqual(set(root.iterdir()), before)
            self.assertEqual(old.read_bytes(), b'older than policy')
            self.assertEqual(sentinel.read_bytes(), b'keep')

    def test_preview_does_not_claim_foreign_quota_or_cache_local_responses(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            dist = base/'app'
            (dist/'assets').mkdir(parents=True)
            (dist/'index.html').write_bytes(b'local')
            root = base/'Runtime'/'Preview'
            root.mkdir(parents=True)
            db = root/'social.sqlite3'
            sqlite3.connect(db).close()
            expired = time.time() - 15*86400
            for folder, limit in [('Logs', 500_000_000), ('Cache', 2_000_000_000)]:
                area = root/folder
                area.mkdir()
                for i, size in enumerate((limit//2, limit//2+1)):
                    path = area/('unknown'+str(i)+'.log')
                    with path.open('xb') as out:
                        # On Linux use sparse extents. Never allocate GB on Windows.
                        if os.name == 'nt':
                            import ctypes
                            import msvcrt
                            handle = ctypes.c_void_p(msvcrt.get_osfhandle(out.fileno()))
                            kernel = ctypes.windll.kernel32
                            returned = ctypes.c_ulong()
                            if not kernel.DeviceIoControl(
                                    handle,  # FSCTL_SET_SPARSE
                                    0x900C4, None, 0, None, 0, ctypes.byref(returned), None):
                                self.skipTest('Synthetic volume lacks sparse files')
                            self.assertTrue(kernel.SetFilePointerEx(handle, ctypes.c_longlong(size), None, 0))
                            self.assertTrue(kernel.SetEndOfFile(handle))
                        else:
                            out.truncate(size)
                    os.utime(path, (expired, expired))
                self.assertEqual(sum(p.stat().st_size for p in area.iterdir()), limit+1)

            def snapshot():
                return {p: (p.stat().st_size, p.stat().st_mtime_ns)
                        for p in root.rglob('*') if p.is_file()}

            before = snapshot()
            with server(dist, db, native=True) as http:
                thread = Thread(target=http.serve_forever)
                thread.start()
                try:
                    for path in ('/', '/api/v1/product-v1/search', '/api/v1/product-v1'):
                        with closing(HTTPConnection('127.0.0.1', http.server_port, timeout=3)) as client:
                            client.request('GET', path)
                            response = client.getresponse()
                            self.assertEqual(response.status, 200)
                            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                            response.read()
                finally:
                    http.shutdown()
                    thread.join()
            self.assertEqual(snapshot(), before)
