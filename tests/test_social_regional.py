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

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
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

    def test_schedule_evidence(self):
        self.assertEqual(self.verify()['schedule']['advertised'], 'offen')
        self.detail.source += ' Arbeitsplatz in Vollzeit zuzüglich Ferienzeitregelung. Der Arbeitsplatz ist teilzeitgeeignet.'
        self.assertEqual(self.verify()['schedule'], dict(advertised='Vollzeit',holiday=True,optional=True))
        self.detail.source += ' Arbeitsplatz in Teilzeit. Nicht teilzeitgeeignet.'
        self.assertEqual(self.verify()['schedule'], dict(advertised='offen',holiday=True,optional=False))

    def test_legacy_schedule_and_conflict(self):
        row = self.verify()
        del row['schedule']
        stamp = datetime.now(timezone.utc).isoformat()
        state.persist(self.db,[row],[],stamp,0)
        with patch.object(state,'index',return_value={'123__1':self.idx}), patch.object(state,'inspect',return_value=(self.verify(),'ok')):
            self.assertEqual(state.reopen(self.db,row['url']),'ok')
        self.detail.source += ' Arbeitsplatz in Vollzeit.'
        state.persist(self.db,[self.verify()],[],stamp,0)
        job = preview_payload(self.db)['job_readiness'][0]
        self.assertIn('widersprechen',job['source_warning'])
        self.detail.source = self.text
        with patch.object(state,'index',return_value={'123__1':self.idx}), patch.object(state,'inspect',return_value=(self.verify(),'ok')):
            self.assertIsNone(state.reopen(self.db,row['url']))

    def test_reopen_rejects_changed_deadline(self):
        row=self.verify()
        state.persist(self.db,[row],[],datetime.now(timezone.utc).isoformat(),0)
        with patch.object(state,'index',return_value={'123__1':self.idx}), \
             patch.object(state,'inspect',return_value=(self.verify(),'ok')):
            self.assertEqual(state.reopen(self.db,row['url']),'ok')
        with patch.object(state,'index',return_value={'123__1':self.idx}), \
             patch.object(state,'inspect',return_value=(dict(row,deadline='2020-01-01'),'old')):
            self.assertIsNone(state.reopen(self.db,row['url']))

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_multiple_ba_observations_and_private_notes(self):
        from src.search_intelligence.social_fit import enrich, store
        stamp=datetime.now(timezone.utc)-timedelta(minutes=1)
        refs=['first','second','changed']
        row=dict(self.verify(),ba=refs)
        for i,ref in enumerate(refs):
            signal=Signal('Office '+ref,self.title,'Hannover')
            save_review(self.db,'BA',ref,signal,(stamp-timedelta(minutes=i+1)).isoformat(),'review')
        state.persist(self.db,[row],[],stamp.isoformat(),3)
        save_review(self.db,'BA','changed',signal,(stamp+timedelta(seconds=1)).isoformat(),'new')
        def jobs():
            return enrich(self.db,preview_payload(self.db))['job_readiness']
        merged=next(j for j in jobs() if j['origin']=='Land + BA')
        sources=merged['source_details']
        self.assertNotIn('BA changed',sources)
        for i,ref in enumerate(refs[:2]):
            self.assertEqual(sources['BA '+ref]['Arbeitgeber'],'Office '+ref)
            self.assertEqual(sources['BA '+ref]['Geprüft'],(stamp-timedelta(minutes=i+1)).isoformat())
        store(self.db,dict(key=merged['local_key'],values=dict(merged['local_facts'],note='state note')))
        newer=next(j for j in jobs() if j['origin']=='BA')
        self.assertEqual(newer['local_facts']['note'],'')
        store(self.db,dict(key=newer['local_key'],values=dict(newer['local_facts'],note='sensor note')))
        state.persist(self.db,[dict(self.verify(),ba=['changed'])],[],(stamp+timedelta(seconds=2)).isoformat(),1)
        self.assertEqual({j['local_facts']['note'] for j in jobs()},{'','state note','sensor note'})

    def test_region_pair_must_be_confirmed_on_both_pages(self):
        for town,code,valid in [('Garbsen','30823',True),('Lehrte','31275',True),
                                ('Bückeburg','31675',True),('Stadthagen','31655',True),
                                ('Stadthagen','31675',False),('Rinteln','31655',False),
                                ('Celle','29221',False),('Hannover','30111',False),
                                ('Lehrte','30823',False),('Neustadt','31535',False)]:
            with self.subTest(town=town,code=code):
                self.job['jobLocation'][0]['address'].update(addressLocality=town,addressRegion=town,postalCode=code)
                self.detail.source=self.office.source=self.text.replace('30559 Hannover',code+' '+town)
                self.assertEqual(bool(self.verify()),valid)
                self.office.source=self.text
                self.assertIsNone(self.verify())

    def test_candidate_order_is_independent_of_distance(self):
        outer=dict(self.idx,lat=52.37,lon=9.74,jobLink='/stellenausschreibungen/beratung-999.html')
        items=list(state.select({'999__1':outer,'123__1':self.idx}))
        self.assertEqual([r['number'] for r in items],['123','999'])

    def test_rotation_survives_restart_and_missing_cursor(self):
        items=[dict(number=str(n),school='School') for n in range(101,111)]
        progress={}
        with patch.object(state,'index',return_value={}), patch.object(state,'select',return_value=items),              patch.object(state,'inspect',return_value=(None,None)) as inspect:
            rows,errors=state.scan(str,progress)
            self.assertEqual(rows,[])
            self.assertEqual(inspect.call_count,8)
            self.assertIn('2 ungeprüft (109, 110)',errors[-1])
            self.assertEqual(len(errors),9)
            state.persist(self.db,rows,errors,datetime.now(timezone.utc).isoformat(),0,progress['cursor'])
            items.pop(7)
            inspect.reset_mock()
            state.scan(str,dict(cursor=state.last_attempt(self.db)))
            ids=[c.args[0]['number'] for c in inspect.call_args_list]
            self.assertEqual(ids[:2],['109','110'])
            self.assertEqual(len(set(ids)),8)

    def test_stop_without_retry_or_silent_omission(self):
        items=[dict(number=str(n),school='School') for n in range(101,104)]
        with patch.object(state,'index',return_value={}), patch.object(state,'select',return_value=items),              patch.object(state,'inspect',side_effect=state.Blocked('challenge')) as inspect:
            rows,errors=state.scan(str)
            self.assertEqual(rows,[])
            self.assertEqual(inspect.call_count,1)
            self.assertIn('101',errors[0])
            self.assertIn('2 ungeprüft (102, 103)',errors[-1])

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_schaumburg_alias_requires_exact_codes_and_vacancy_evidence(self):
        town='Rodenberg'
        self.job['jobLocation'][0]['address'].update(addressLocality=town,addressRegion=town,postalCode='31552')
        self.detail.source=self.office.source=self.text.replace('30559 Hannover','31552 '+town)
        item=self.verify()
        signal=Signal('Test Land Niedersachsen',self.title,town)
        address=dict(addressLocality='Rodenberg, Deister',postalCode='31552')
        job=dict(identifier=dict(name=signal.employer,value='123'),jobLocation=dict(address=address),
                 hiringOrganization=dict(name=signal.employer),title=self.title,
                 description=self.detail.source,url=state.SENSOR+'ref')
        doc=SimpleNamespace(jobs=[job],canonicals=[job['url']])
        with patch.object(state,'fetch',return_value=doc):
            for changes in [dict(postalCode='31655'),dict(addressLocality='Rodenberg West'),
                            dict(addressLocality='Lindhorst bei Stadthagen')]:
                with patch.dict(address,changes):
                    self.assertTrue(state.correlate([item],[('ref',signal)]))
                    self.assertNotIn('ba',item)
            with patch.dict(job['identifier'],value='456'):
                self.assertTrue(state.correlate([item],[('ref',signal)]))
                self.assertNotIn('ba',item)
            self.assertFalse(state.correlate([item],[('ref',signal)]))
        stamp=datetime.now(timezone.utc).isoformat()
        save_review(self.db,'BA','ref',signal,stamp,'review')
        state.persist(self.db,[item],[],stamp,1)
        for _ in range(2):
            result=preview_payload(self.db)
            row,=result['job_readiness']
            self.assertEqual((row['origin'],row['source_url']),('Land + BA',item['url']))
            self.assertEqual(row['source_details']['Land Niedersachsen']['Region'],'Schaumburg')
            self.assertEqual(result['regional_health']['overlap'],1)

    def test_empty_or_unrecognized_state_index_is_not_a_zero_result(self):
        board=SimpleNamespace(canonicals=[state.LIST],source='JobOfferSearch')
        with patch.object(state,'fetch',return_value=board), patch.object(state,'Reader') as reader:
            for body in (b'[]',b'{}',b'{"message":"unavailable"}',b'{"123__1":{}}'):
                reader.return_value.read.return_value=(state.STATE_INDEX,body)
                with self.subTest(body=body), self.assertRaises(ValueError):
                    state.index()
            reader.return_value.read.return_value=(state.STATE_INDEX,b'{"123__1":{"jobLink":"/test"}}')
            self.assertIn('123__1',state.index())
