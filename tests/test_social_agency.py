from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.search_intelligence import social_agency as agency
from src.search_intelligence.social_portal import Signal
from src.search_intelligence.social_preview import preview_payload, save_review


class AgencyTests(unittest.TestCase):
    def setUp(self):
        self.target = Signal(agency.COMPANY, 'Test vacancy', 'Hannover')
        self.url = agency.DETAIL + 'test-1234'
        self.index = {'1234': [(agency.SEARCH, self.url, 'test vacancy')]}
        self.external = agency.BROKER+'test-'+'a'*32
        self.sensor = agency.SENSOR+'ref'
        desc = ('Unbefristetes Arbeitsverh\u00e4ltnis GVP-Tarifvertrag folgende Stelle: 1234 Test '
                + ' '.join(f'word{i}' for i in range(150)))
        def job(name, site):
            return dict(title='Test vacancy', description=desc, employmentType='FULL_TIME',
                        hiringOrganization=dict(name=name, sameAs=site),
                        jobLocation=dict(address=dict(addressLocality='Hannover', postalCode='30159')),
                        datePosted='2025-01-01')
        self.a = job(agency.COMPANY, '')
        self.a.update(identifier={'value':'ref'}, url=self.external)
        self.b = job(agency.BRANCH, 'www.perso-plankontor.de')
        self.b.update(validThrough='2099-01-01')
        self.c = job(agency.BRANCH, agency.ROOT+'/')
        self.c.update(datePosted=datetime.now(timezone.utc).date().isoformat())
        self.docs = [SimpleNamespace(jobs=[self.a], canonicals=[self.sensor], links=[self.external]),
                     SimpleNamespace(jobs=[self.b]),
                     SimpleNamespace(jobs=[self.c], title='Test vacancy', source='html',
                                     canonicals=[agency.DETAIL+'1234'])]

    def check(self):
        with patch.object(agency, 'page', side_effect=self.docs):
            return agency.check(self.target, 'ref', self.index)[0]

    def test_conflicts_and_expiry(self):
        for obj, key, value in [
            (self.a, 'url', 'https://other.example/'),
            (self.b, 'description', self.b['description']+' folgende Stelle: 5678 Test'),
            (self.b, 'validThrough', '2025-03-01'),
            (self.c, 'description', self.c['description']+' Direktvermittlung'),
            (self.c['jobLocation']['address'], 'postalCode', '30163'),
            (self.c, 'datePosted', '2020-01-01'),
            (self.b['hiringOrganization'], 'name', 'Other')]:
            with patch.dict(obj, {key:value}):
                self.assertRaises(ValueError, self.check)
        self.index['1234'] *= 2
        self.assertRaises(ValueError, self.check)

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_comparison_is_not_confirmation(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        evidence = self.check()
        save_review(db, 'BA', 'ref', self.target, evidence[-1], 'Open')
        agency.save(db, evidence)
        row, = preview_payload(db)['job_readiness']
        self.assertEqual((row['employer_url'], row['source_url'], row['product_readiness_status']),
                         (self.url, None, 'review'))
        later = (datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat()
        save_review(db, 'BA', 'ref', self.target, later, 'Conflict')
        self.assertNotIn('employer_url', preview_payload(db)['job_readiness'][0])

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_unverified_sources_remain_distinct(self):
        from src.search_intelligence.social_fit import enrich
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        evidence = self.check()
        save_review(db, 'BA', 'ref', self.target, evidence[-1], 'Open')
        agency.save(db, evidence)
        row, = enrich(db, preview_payload(db))['job_readiness']
        self.assertIn('Abweichende', row['source_warning'])
        self.assertEqual(row['source_details']['BA-Hinweis']['Veröffentlichung'], evidence[6])
        self.assertEqual(row['source_details']['Arbeitgebervergleich']['Veröffentlichung'], evidence[8])
        self.assertEqual(row['profile_fit_factors']['Vertrag']['reason'], 'offen')
        self.assertIsNone(row['source_url'])

    def test_ba_unknown_and_stale(self):
        from src.search_intelligence.social_preview import save_ba_fields
        from src.search_intelligence.social_portal import ba_fields
        from dataclasses import replace
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        signal = replace(self.target, sensor_fields=ba_fields(dict(arbeitszeitVollzeit=False,
                         arbeitszeitTeilzeitAbend=True, datumErsteVeroeffentlichung='invalid')))
        for days in [2, 0]:
            stamp = (datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
            save_review(db, 'BA', 'ref', signal, stamp, 'Open')
            save_ba_fields(db, 'ref', stamp, signal)
            row, = preview_payload(db)['job_readiness']
            if days:
                self.assertNotIn('source_details', row)
            else:
                self.assertEqual(row['source_details'], {'BA-Suche': {'Arbeitszeitmodelle':'Teilzeit abends'}})
