import unittest
from tempfile import NamedTemporaryFile

from src.search_intelligence.social_census import read_population, select


class CensusTests(unittest.TestCase):
    def test_memberships_are_pairs(self):
        def row(key, *pairs):
            return dict(company_key=key, company_name='Verein', websites=[],
                        scope_memberships=[dict(geography=g, cohort=c) for g, c in pairs])
        local = ('REGION_HANNOVER', 'SOCIAL')
        tech = ('REGION_HANNOVER', 'TECH')
        a = row('a', local, tech)
        b = row('b', local)
        rows = select([a, b, a, row('c', tech, ('BERLIN', 'SOCIAL'))])
        self.assertEqual([r['key'] for r in rows], ['a', 'b'])
        self.assertEqual(rows[0]['memberships'], [local, tech])
        self.assertEqual(rows[0]['origin'], 'census')
        self.assertRaises(ValueError, select, [a, dict(a, company_name='Other')])

    def test_reject_unknown_bytes_before_opening_zip(self):
        with NamedTemporaryFile() as source:
            source.write(b'x' * 32319)
            source.flush()
            self.assertRaises(ValueError, read_population, source.name)
