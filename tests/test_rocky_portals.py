from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts.rocky_portals import review, claim


class RockyTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-'))
        path = Path(folder) / 'fixture.sqlite3'
        self.history = path.with_name("history.json")
        self.history.write_text("{}")
        self.db = sqlite3.connect(path)
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE social_reviews(origin,ref,employer,city,checked,status)')
        self.read = sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)
        self.addCleanup(self.read.close)
        self.read.execute('PRAGMA query_only=ON')
        self.url = 'https://tenant.example.org/stellen?tenant=1'
        self.add('Census', '1', 'Alpha')

    def add(self, origin, ref, employer):
        with self.db:
            self.db.execute("INSERT INTO social_reviews VALUES(?,?,?,'Hannover','','')",
                            (origin, ref, employer))

    def test_once_and_delta(self):
        self.add('Land', '2', 'ALPHA')
        self.add('BA', '3', 'Withheld')
        with patch('socket.socket.connect', side_effect=AssertionError):
            self.assertEqual(review(self.read, {})['counts'], {'search': 1, 'ba_withheld_groups': 1})
            self.add('Census', '4', 'Beta')
            for state in ('active', 'hold', 'claimed'):
                result = review(self.read, {'alpha': dict(state=state, url=self.url)})
                self.assertEqual([x['label'] for x in result['tasks']], ['beta'])

    def test_build_without_search_and_confirmed_move(self):
        entry = dict(state='found', url=self.url)
        task, = review(self.read, {'alpha': entry})['tasks']
        self.assertEqual((task['action'], task['url']), ('build', self.url))
        entry.update(state='moved')
        with self.assertRaises(ValueError):
            review(self.read, {'alpha': entry})
        entry.update(evidence='official replacement notice')
        self.assertEqual(review(self.read, {'alpha': entry})['counts'], {'relocate': 1})

    def test_registered_and_writable(self):
        with self.assertRaises(ValueError):
            review(self.db, {})
        with patch('scripts.rocky_portals.social_daily.project',
                   return_value={'sources': [dict(employer='Alpha', registered=True,
                                                 id='a', attempt='', status='ok')]}):
            self.assertEqual(review(self.read, {})['counts'], {'known': 1})

    def test_claim_survives_restart(self):
        self.assertEqual(claim(self.read, self.history, 'alpha')['query'], 'alpha Jobs')
        with self.assertRaises(ValueError):
            claim(self.read, self.history, 'alpha')

    def test_prior_audit_never_searches(self):
        from src.search_intelligence.social_registry import atlas_key
        key = atlas_key(dict(label='alpha', town='Hannover', postal=''))
        with self.db:
            self.db.execute('CREATE TABLE registry_audit(version,placement,lineage,domain,url,grade,relation,observed)')
            self.db.execute("INSERT INTO registry_audit VALUES('old',?,'','',?,'','','')", (key, self.url))
        self.assertEqual(review(self.read, {})['counts'], {'reuse_audit': 1})
        with self.assertRaises(ValueError):
            claim(self.read, self.history, 'alpha')
