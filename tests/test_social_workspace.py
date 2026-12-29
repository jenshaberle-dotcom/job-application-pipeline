import sqlite3
import unittest

from src.search_intelligence.social_preview import preview_payload, record, save_review
from src.search_intelligence.social_research import Signal, Result


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.job = Signal('Verein', 'Beratung', 'Hannover')

    def test_origin_collision_and_replay(self):
        for origin in ['Census', 'BA', 'BA']:
            save_review(self.db, origin, '42', self.job, '2026-12-01', 'unknown')
        rows = preview_payload(self.db)['job_readiness']
        self.assertEqual({r['origin'] for r in rows}, {'Census', 'BA'})
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r['source_url'] is None for r in rows))

    def test_exclusion_supersedes_legacy_link(self):
        record(self.db, '42', self.job, Result('exact_match', 'https://jobs.example/42', ()), '2026-11-01')
        save_review(self.db, 'BA', '42', self.job, '2026-12-01', 'outside region', excluded=True)
        save_review(self.db, 'BA', '42', self.job, '2026-10-01', 'older')
        row, = preview_payload(self.db)['job_readiness']
        self.assertEqual(row['product_readiness_status'], 'excluded')
        self.assertIsNone(row['source_url'])
        self.assertEqual(row['review_reason'], 'outside region')

    def test_empty_and_unknown(self):
        self.assertFalse(preview_payload(self.db)['job_readiness'])
        self.assertRaises(ValueError, save_review, self.db, 'unknown', '42', self.job,
                          '2026-12-01', 'unknown')
