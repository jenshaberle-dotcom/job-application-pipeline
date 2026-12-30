import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src.search_intelligence import social_coverage as coverage
from src.search_intelligence.social_preview import preview_payload


class CoverageTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.site = 'https://verein.example'
        self.home = self.site+'/'
        self.board = self.home+'jobs/'
        self.url = self.board+'beratung/'
        self.row = dict(key='one',employer='Testverein',unverified_sites=[self.site],
                        memberships=[['REGION_HANNOVER','SOCIAL']])
        self.enterContext(patch.dict(coverage.PLANS,{self.site:(self.home,'impressum','jobs/','testverein','jobs/')}))
        self.job = dict(title='Sozialarbeit',hiringOrganization=dict(name='Testverein'),
                        jobLocation=dict(address=dict(addressLocality='Hannover')),
                        datePosted='2020-01-01',validThrough='2099-01-01')
        self.pages = {
            self.home:SimpleNamespace(links={self.board:'Jobs',self.home+'impressum':'Impressum'}),
            self.home+'impressum':SimpleNamespace(source='Testverein'),
            self.board:SimpleNamespace(source='Stellen',links={self.url:'Sozialarbeit',
                'https://other.example/jobs/beratung/':'Sozialarbeit'}),
            self.url:SimpleNamespace(canonicals=[self.url],title='Sozialarbeit',jobs=[self.job])}
        self.fetch = self.enterContext(patch.object(coverage,'fetch',side_effect=lambda _,url:self.pages[url]))
        self.issues=[]

    def scan(self):
        return coverage.scan(self.db,[self.row],lambda _:None,self.issues,set())

    def test_separate_candidate_not_confirmed_and_idempotent(self):
        for _ in range(2):
            self.assertEqual(self.scan(),1)
        data=preview_payload(self.db)
        self.assertEqual(len(data['census_health']),1)
        self.assertEqual(data['census_summary'],dict(details=1,entries=1,excluded=0,originals=0,unresolved=1))
        row,=data['job_readiness']
        self.assertEqual((row['origin'],row['source_url'],row['product_readiness_status']),('Census',None,'review'))

    def test_no_cross_region_or_unapproved_route(self):
        self.row['memberships']=[['OTHER','SOCIAL'],['REGION_HANNOVER','TECH']]
        self.assertEqual(self.scan(),0)
        self.fetch.assert_not_called()

    def test_expired_wrong_employer_and_location(self):
        for update in [dict(validThrough='2020-02-01'),dict(hiringOrganization=dict(name='Other')),
                       dict(jobLocation=dict(address=dict(addressLocality='Bremen')))]:
            with patch.dict(self.job,update):
                self.assertEqual(self.scan(),0)

    def test_access_denied_is_not_empty(self):
        self.pages[self.board].links={}
        self.pages[self.board].source='Aktuell haben wir keine offenen Stellen'
        self.scan()
        self.assertEqual(preview_payload(self.db)['census_health'][0]['status'],'Keine offenen Stellen')
        self.fetch.side_effect=coverage.Blocked('challenge')
        self.scan()
        self.assertTrue(self.issues)
        self.assertEqual(preview_payload(self.db)['census_health'][0]['status'],'Zugriff beschränkt')
        self.assertEqual(preview_payload(self.db)['census_summary'],dict(details=0,entries=0,excluded=0,originals=0,unresolved=1))
