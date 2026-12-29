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
