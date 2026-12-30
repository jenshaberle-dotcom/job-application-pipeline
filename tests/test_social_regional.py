from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import sqlite3

from src.search_intelligence import social_regional as state
from src.search_intelligence.social_portal import Signal
from src.search_intelligence.social_preview import preview_payload, save_review


class SchoolTests(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.title='Fachkraft in schulischer Sozialarbeit'
        self.idx=dict(jobLink='/stellenausschreibungen/beratung-123.html',
                      departmentLink='/dienststellen/testschule.html', kurzbezeichnung=self.title,
                      bezeichnung='Testschule', bewerbungBis='01.02.2099', berufTyp='1', lat=52.3, lon=9.8)
        self.item,=state.select({'123__1':self.idx})
        self.job=dict(title=self.title, hiringOrganization=dict(name='Testschule'),
                      jobLocation=[dict(address=dict(addressRegion='Hannover',postalCode='30559',
                                         addressCountry='DE',addressLocality='Hannover'))],
                      datePosted='2020-01-01',validThrough='2099-02-01',employmentType='PART_TIME')
        self.text=('Testschule 30559 Hannover Bewerbungsschluss: 01.02.2099 Stellennummer 123 '
                   'Meldeaktenzeichen: 77 Stellennummer auf dem Portal lautet 77 '
                   '19,9 Wochenstunden Befristung: unbefristet Einstellungsdatum: 01.03.2099')
        def doc(url,link):
            return SimpleNamespace(url=url,links={link:self.title},source=self.text,
                                   challenge=False,canonicals=[url],title=self.title,jobs=[self.job])
        self.office=doc(self.item['office'],self.item['url'])
        self.detail=doc(self.item['url'],self.item['office'])

    def verify(self):
        return state.verify(self.item,self.office,self.detail,date(2027,1,1))

    def test_wrong_location_organization_and_expired(self):
        self.assertIsNotNone(self.verify())
        with patch.dict(self.job['jobLocation'][0]['address'],addressRegion='Celle'):
            self.assertIsNone(self.verify())
        with patch.dict(self.job['hiringOrganization'],name='Others'):
            self.assertIsNone(self.verify())
        self.assertIsNone(state.verify(self.item,self.office,self.detail,date(2099,2,1)))
        self.office.links={}
        self.assertIsNone(self.verify())

    def test_no_cross_origin_or_ambiguous_listings(self):
        for link in ['https://example.org/job','/stellenausschreibungen/beratung-321.html',
                     self.idx['jobLink']+'?next=apply']:
            self.assertFalse(list(state.select({'123__1':dict(self.idx,jobLink=link)})))
        self.assertFalse(list(state.select({'123__1':self.idx,'123__2':self.idx})))
        with self.assertRaises(state.Blocked):
            state.Reader(['https://example.org/']).read('https://example.org/',asset='state-index')

    def test_independent_and_stale(self):
        row=self.verify()
        stamp=datetime.now(timezone.utc)
        for days in (2,0):
            state.persist(self.db,[row],['BA nicht verfügbar'],(stamp-timedelta(days=days)).isoformat(),0)
            job,=preview_payload(self.db)['job_readiness']
            self.assertEqual(job['origin'],'Land')
            self.assertEqual(bool(job['source_url']),days==0)

    def test_no_title_merge(self):
        row=self.verify()
        other=dict(row,number='321',school='Other',file='99',url=row['url'].replace('123','321'))
        signal=Signal('Test Land Niedersachsen',self.title,'Hannover')
        marker=dict(name=signal.employer,value='ref')
        job=dict(identifier=marker,jobLocation=self.job['jobLocation'][0],
                 hiringOrganization=dict(name=signal.employer),title=self.title,
                 description=self.text,url=state.SENSOR+'ref')
        doc=SimpleNamespace(jobs=[job],canonicals=[job['url']])
        with patch.object(state,'fetch',return_value=doc):
            self.assertTrue(state.correlate([row,other],[('ref',signal)]))
            marker['value']='123'
            self.assertFalse(state.correlate([row,other],[('ref',signal)]))
        self.assertNotIn('ba',other)
        stamp=datetime.now(timezone.utc).isoformat()
        save_review(self.db,'BA','ref',signal,stamp,'review')
        state.persist(self.db,[row,other],[],stamp,1)
        jobs=preview_payload(self.db)['job_readiness']
        self.assertEqual(sorted(j['origin'] for j in jobs),['Land','Land + BA'])
        save_review(self.db,'BA','ref',signal,(datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat(),'new')
        jobs=preview_payload(self.db)['job_readiness']
        self.assertEqual(len(jobs),3)
        self.assertNotIn('Land + BA',[j['origin'] for j in jobs])

    def test_new_search_without_ba(self):
        from src.search_intelligence import social_search
        with patch.object(state,'scan',return_value=([self.verify()],[])), \
             patch.object(social_search,'import_preview',return_value=[]), \
             patch.object(social_search,'ba_signals',side_effect=TimeoutError):
            result=social_search.acquire(self.db,None,lambda _:None)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['regional'],1)
        self.assertEqual(result['ba'],0)
        self.assertEqual(preview_payload(self.db)['job_readiness'][0]['origin'],'Land')

    def test_reopen_rejects_changed_deadline(self):
        row=self.verify()
        state.persist(self.db,[row],[],datetime.now(timezone.utc).isoformat(),0)
        with patch.object(state,'index',return_value={'123__1':self.idx}), \
             patch.object(state,'inspect',return_value=(self.verify(),'ok')):
            self.assertEqual(state.reopen(self.db,row['url']),'ok')
        with patch.object(state,'index',return_value={'123__1':self.idx}), \
             patch.object(state,'inspect',return_value=(dict(row,deadline='2020-01-01'),'old')):
            self.assertIsNone(state.reopen(self.db,row['url']))
