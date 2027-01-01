from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import sqlite3

from src.search_intelligence import social_linked as linked
from src.search_intelligence.social_preview import preview_payload, save_review
from src.search_intelligence.social_portal import Signal


class PublicLinkTests(TestCase):
    def setUp(self):
        self.signal = Signal('Test Verein Hannover gGmbH', 'Sozialarbeit', 'Hannover')
        self.home = 'https://test-verein-hannover.de/'
        self.entry = self.home+'jobs/'
        self.detail = self.entry+'beratung/'
        self.legal = self.home+'impressum'
        ref = linked.SENSOR+'ref'
        text = self.signal.employer+' Bewerbung bis zum 01.01.2099 '+' '.join(f'term{i}' for i in range(80))
        self.job = dict(identifier=dict(name=self.signal.employer,value='ref'),title=self.signal.title,
                        hiringOrganization=dict(name=self.signal.employer),url=ref,description=text,
                        jobLocation=dict(address=dict(addressLocality='Hannover')),datePosted='2020-01-01')
        self.pages = {
            ref:SimpleNamespace(jobs=[self.job],links={self.entry:'Jobs'}),
            self.entry:SimpleNamespace(source=self.signal.employer,links={
                self.detail:self.signal.title,self.legal:'Impressum'}),
            self.legal:SimpleNamespace(source=self.signal.employer),
            self.detail:SimpleNamespace(source=text,title=self.signal.title)}
        self.reader = self.enterContext(patch.object(linked,'read',side_effect=self.pages.__getitem__))

    def lookup(self):
        return linked.discover(self.signal, 'ref', {})[0]

    def test_same_host_no_other_urls(self):
        for u in ('http://test-verein-hannover.de/jobs/', 'https://127.0.0.1/jobs/',
                  self.entry+'?token=x', self.entry+'#x', self.home+'login/',
                  'https://test-verein-hannover.de.other.de/jobs/'):
            self.assertFalse(linked.allowed(self.signal,u,'entry'))
        self.pages[self.legal].source='Andere Firma'
        self.assertIsNone(self.lookup())
        self.assertEqual(self.reader.call_count,3)

    def test_ambiguous_or_inconsistent(self):
        self.pages[self.detail].source+=' Bewerbung bis zum 01.01.2098'
        self.assertNotIn('detail',self.lookup())
        self.pages[self.entry].links[self.entry+'other/']=self.signal.title
        self.assertNotIn('detail',self.lookup())
        self.job['identifier']['value']='other'
        self.assertIsNone(self.lookup())

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_review_reopen_and_expiry(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        ev=self.lookup()
        for hours in (25,0):
            stamp=(datetime.now(timezone.utc)-timedelta(hours=hours)).isoformat()
            save_review(db,'BA','ref',self.signal,stamp,'review')
            linked.save(db,'ref',stamp,ev)
            row,=preview_payload(db)['job_readiness']
            self.assertEqual(row.get('linked_candidate'),None if hours else self.detail)
            self.assertIsNone(row['source_url'])
        self.assertTrue(linked.reopen(db,self.detail))
        self.pages[self.legal].source='Andere Firma'
        self.assertIsNone(linked.reopen(db,self.detail))

    def test_access_stop(self):
        cache={}
        def blocked(url):
            if url==self.entry:
                raise linked.Blocked('challenge')
            return self.pages[url]
        self.reader.side_effect=blocked
        for _ in range(2):
            self.assertRaises(linked.Blocked,linked.discover,self.signal,'ref',cache)
        self.assertEqual(self.reader.call_count,3)
