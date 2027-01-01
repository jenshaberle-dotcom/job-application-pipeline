from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.search_intelligence import social_routes as routes
from src.search_intelligence.social_preview import preview_payload, save_review
from src.search_intelligence.social_portal import Signal
from src.search_intelligence.social_transport import Blocked


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.signal = Signal('Testverein', 'Sozialarbeit', 'Hannover')
        root = 'https://verein.example/'
        listing = root+'jobs/'
        self.url = listing+'stelle/'
        self.other = root+'andere/'
        sensor = routes.SENSOR+'ref'
        text = 'Hannover zum 01.01.2099 mit 24 Wochenstunden @verein.example ' + ' '.join(
            'test'+str(i) for i in range(60))
        self.job = dict(url=sensor, identifier=dict(name='Testverein',value='ref'),
                        title='Sozialarbeit',hiringOrganization=dict(name='Testverein'),
                        jobLocation=dict(address=dict(addressLocality='Hannover')),
                        description=text,datePosted='2020-01-01')
        self.board = SimpleNamespace(links={self.url:'Zum Stellenangebot',self.other:'Zum Stellenangebot'})
        self.pages = {sensor:SimpleNamespace(jobs=[self.job]),root:SimpleNamespace(links={listing:'Jobs'}),
                      listing:self.board, self.url:SimpleNamespace(title='Sozialarbeit',source=text,links=[listing]),
                      self.other:SimpleNamespace(title='Sozialarbeit',source=text.replace('24 Wochen','30 Wochen'),links=[listing])}
        self.enterContext(patch.dict(routes.ROOTS, {'Testverein':root}))
        self.reader = self.enterContext(patch.object(routes,'read',side_effect=self.pages.__getitem__))

    def find(self):
        return routes.discover(self.signal,'ref')

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_review_only_and_expiry(self):
        evidence, _ = self.find()
        self.assertEqual(evidence[3],self.url)
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        for days in (2,0):
            stamp = (datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
            save_review(db,'BA','ref',self.signal,stamp,'Review')
            routes.save(db,(*evidence[:-1],stamp))
            row, = preview_payload(db)['job_readiness']
            self.assertEqual(row.get('comparison_url'), None if days else self.url)
            self.assertIsNone(row['source_url'])

    def test_untrusted_and_duplicate(self):
        self.board.links['https://verein.example.other/jobs/']='Zum Stellenangebot'
        self.board.links['https://verein.example/apply/']='Zum Stellenangebot'
        self.pages[self.other]=self.pages[self.url]
        self.assertIsNone(self.find())
        self.assertEqual(self.reader.call_count,5)

    def test_challenge_stops(self):
        self.reader.side_effect=Blocked('challenge')
        self.assertRaises(Blocked,self.find)
        self.assertEqual(self.reader.call_count,1)

    def test_binding_and_date(self):
        self.job['validThrough']='2020-02-01'
        self.assertIsNone(self.find())
        self.job['description']+=' test'
        self.job['description']=self.job['description'].replace('@verein.example','@verein.example.other')
        self.assertRaises(ValueError,self.find)


class RegionalBoardTests(unittest.TestCase):
    def setUp(self):
        self.signal = Signal(routes.BETHEL, 'Teststelle', 'Hannover')
        self.url = 'https://karriere.bethel.de/bin/job/Hannover-Test-30111/123/'
        self.job = dict(url=routes.SENSOR+'ref', title='Teststelle',
                        identifier=dict(name=routes.BETHEL, value='4567'),
                        hiringOrganization=dict(name=routes.BETHEL),
                        jobLocation=dict(address=dict(addressLocality='Hannover', addressCountry='DE',
                                                      postalCode='30111')),
                        datePosted=datetime.now(timezone.utc).date().isoformat())
        self.detail = SimpleNamespace(title='Teststelle', links=[routes.BOARD],
            source='Stellen ID: 4567 Standort: Hannover, DE, 30111 Bethel im Norden')
        self.links = {self.url:'Teststelle',self.url.replace('123','888'):'Anderer Beruf'}

    def find(self):
        with patch.object(routes,'read',side_effect=[SimpleNamespace(jobs=[self.job]),
                          SimpleNamespace(links=self.links),self.detail]):
            return routes.bethel(self.signal,'ref')

    def test_identifier_and_ambiguity(self):
        self.assertEqual(self.find()[0][1], self.url)
        self.job['identifier']['value']='1234'
        self.assertIsNone(self.find())
        self.job['identifier']['value']='4567'
        self.links[self.url.replace('123','888')]='Teststelle'
        self.assertIsNone(self.find())

    def test_host_and_expiry(self):
        self.links = {self.url.replace('bethel.de','bethel.de.example'):'Teststelle'}
        self.assertIsNone(self.find())
        self.links = {self.url:'Teststelle'}
        self.job['validThrough']='2020-01-01'
        self.assertIsNone(self.find())
