import sqlite3
import unittest

from src.search_intelligence.social_fit import PROFILE, FACTS, store, enrich, evaluate


class LocalFit(unittest.TestCase):
    def setUp(self):
        self.p = dict(PROFILE, prefer='Musik, Kunst', exclude='Nacht', lower='Museum',
                      ideal='16:40', latest='17:00', salary='2200', permanent='ja', flexible='ja')
        self.job = dict(silver_job_id=7, last_checked='2026-11-04T10:00:00', title='Musik',
                        product_readiness_status='exact_match', source_url='https://verein.example/jobs/42')
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)

    def fit(self, **facts):
        evaluate(self.job, self.p, dict(FACTS, **facts))
        return self.job['profile_fit_decision'], self.job['affinity_preview_score']

    def test_time(self):
        self.assertEqual(self.fit(end='16:40', travel='0'), ('preferred', 3))
        self.assertEqual(self.fit(end='16:40', travel='20'), ('preferred', 1))
        self.assertEqual(self.fit(end='16:40', travel='21'), ('excluded', None))
        self.assertEqual(self.fit(end='17:01'), ('excluded', None))
        self.assertEqual(self.fit(end='16:30'), ('preferred', 2))
        self.assertEqual(self.job['profile_fit_factors']['Ankunft']['reason'], 'offen')

    def test_hard_overrides_soft_without_changing_source(self):
        self.assertEqual(self.fit(activity='Nachtwache', pay='3000', flexible='ja'), ('excluded', None))
        self.assertEqual(self.job['product_readiness_status'], 'exact_match')
        self.job['product_readiness_status'] = 'review'
        self.assertEqual(self.fit(), ('open', 2))
        self.job['product_readiness_status'] = 'excluded'
        self.assertEqual(self.fit(), ('excluded', None))

    def test_soft_and_missing(self):
        self.job['contract'] = 'befristet'
        self.assertEqual(self.fit(activity='Museum', pay='2100'), ('open', 0))
        self.job['contract'] = 'unbefristet'
        self.assertEqual(self.fit(activity='Museum', flexible='ja', pay='2200'), ('preferred', 4))
        self.fit()
        self.assertEqual(self.job['profile_fit_factors']['Brutto/Monat']['reason'], 'offen')

    def test_persist_and_invalidate(self):
        data = dict(job_readiness=[self.job])
        store(self.conn, dict(key='profile', values=self.p))
        enrich(self.conn, data)
        store(self.conn, dict(key=self.job['local_key'], values=dict(FACTS, end='18:00')))
        enrich(self.conn, data)
        self.assertEqual(self.job['profile_fit_decision'], 'excluded')
        self.job['last_checked'] = '2026-11-04T10:01:00'
        enrich(self.conn, data)
        self.assertEqual(self.job['local_facts'], FACTS)

    def test_invalid_input_preserves_profile(self):
        store(self.conn, dict(key='profile', values=self.p))
        for change in [dict(latest='16:00'), dict(ideal='24:00'), dict(salary=-1), dict(url='x')]:
            with self.assertRaises(ValueError):
                store(self.conn, dict(key='profile', values=dict(self.p, **change)))
        self.assertEqual(enrich(self.conn, dict(job_readiness=[]))['local_profile'], self.p)
