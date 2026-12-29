import unittest
from dataclasses import replace
from unittest.mock import Mock

from src.search_intelligence.social_benchmark import Reference, compare, grade
from src.search_intelligence.social_research import Result, Signal, Page
from src.search_intelligence.product_e2e_origin_url_bridge import OriginUrlBridgeCandidate

URL = 'https://employer.example/jobs/42'
JOB = Signal('Employer', 'Role', 'Town', 'ID42')
CANDIDATE = OriginUrlBridgeCandidate(1, 'employer', 'Employer', 'discovery', URL,
                                     None, 'public_job_api_discovery')


class Benchmark(unittest.TestCase):
    def test_no_self_grading(self):
        result = Result('exact_match', URL, ())
        label = Reference('a', 'Employer', 'direct', '42', True, URL, 'manual', '2026-12-29')
        self.assertEqual(grade('a', None, result), 'unlabelled')
        self.assertEqual(grade('b', label, result), 'unlabelled')
        self.assertEqual(grade('a', label, result), 'correct')
        for bad in [replace(label, active=False), replace(label, url=URL+'0')]:
            self.assertEqual(grade('a', bad, result), 'false_confirmation')

    def test_arms(self):
        a, b, c = Mock(), Mock(), Mock()
        b.lookup.return_value = c.lookup.return_value = Result('review', None, ())
        a.observe.return_value = Page(URL, employer_bound=True, detail=JOB, active=True)
        results = compare(CANDIDATE, JOB, Mock(side_effect=[a, b, c]))
        self.assertEqual(results['A']['result'].status, 'exact_match')
        a.lookup.assert_not_called()
        b.lookup.assert_called_once_with(JOB)
        c.lookup.assert_called_once_with(replace(JOB, portal=URL))
        missing = compare(replace(CANDIDATE, candidate_url=None), JOB, Mock(return_value=b))
        self.assertEqual(missing['A']['result'].status, 'unavailable')

    def test_preview_keeps_references_and_removes_unverified_links(self):
        import sqlite3
        from src.search_intelligence.social_preview import record, classic_rows
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        verified = Result('exact_match', URL, ())
        for ref in ['a', 'a', 'b']:
            record(db, ref, JOB, verified, '2026-12-01')
        record(db, 'a', JOB, Result('review', URL, ()), '2026-12-02')
        record(db, 'a', JOB, verified, '2026-12-01')
        self.assertEqual([r['source_url'] for r in classic_rows(db)], [None, URL])


class MissingRouteTests(unittest.TestCase):
    def test_unavailable_arms_remain_in_denominator(self):
        legacy = Mock(return_value=None)
        arms = compare(replace(CANDIDATE, candidate_url=None), JOB, lambda: None, legacy)
        legacy.assert_called_once()
        self.assertEqual(set(arms), set('ABC'))
        for arm in arms.values():
            self.assertEqual(arm['result'].status, 'unavailable')
            self.assertEqual((arm['actions'], arm['requests'], arm['model_calls']), (0, 0, 0))
