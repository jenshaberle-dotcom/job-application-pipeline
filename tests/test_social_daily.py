"""K1–K5: no live endpoints or real employer cases."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import sqlite3

from scripts import social_preview_server as server, social_desktop
from src.search_intelligence import social_daily as d, social_fit as fit
from src.search_intelligence.social_transport import Reader

STAMP = datetime(2026,12,31,10,tzinfo=timezone.utc)
NAME = 'Musterschule'
TITLE = 'Erzieher in Teilzeit'
OFFICE = d.land.LAND+'dienststellen/musterschule.html'
URL = d.land.LAND+'stellenausschreibungen/erzieher-1234.html'


class DailyTests(TestCase):
    def setUp(self):
        self.db=self.enterContext(closing(sqlite3.connect(':memory:')))
        self.enterContext(patch.object(d,'now',return_value=STAMP))
        d.setup(self.db)
        self.data={'1234__1':dict(jobLink=d.endpoint(URL).path,departmentLink=d.endpoint(OFFICE).path,
                     bezeichnung=NAME,kurzbezeichnung=TITLE,bewerbungBis='15.01.2027',
                     lat=52.4,lon=9.7,berufTyp='1')}
        self.office=SimpleNamespace(url=OFFICE,source=NAME+' 30165 Hannover Stellennummer: 1234',
                        challenge=False,links={URL:TITLE},canonicals=[OFFICE])
        self.detail=SimpleNamespace(url=URL,title=TITLE,source=NAME+' Hannover Bewerbungsschluss: 15.01.2027 '
                    'Stellennummer 1234 Erwartet wird eine abgeschlossene Ausbildung.',links={OFFICE:NAME},
                    challenge=False,canonicals=[URL],jobs=[dict(title=TITLE,hiringOrganization=dict(name=NAME),
                    jobLocation=[dict(address=dict(addressRegion='Hannover',postalCode='30165',
                    addressCountry='DE',addressLocality='Hannover'))],datePosted='2026-12-01',validThrough='2027-01-15')])
        self.s=Mock()
        self.s.page.side_effect={OFFICE:self.office,URL:self.detail}.__getitem__

    def proofs(self):
        return d.inspect(self.s,self.data,OFFICE,NAME,[],STAMP.date(),True)

    def save(self,proofs):
        d.save(self.db,OFFICE,NAME,proofs,STAMP.isoformat(),complete=bool(proofs))

    def test_exact_identity_and_no_unbound_navigation(self):
        self.assertEqual(self.proofs()['1234']['title'],TITLE)
        self.s.page.reset_mock()
        for url in ['https://evil.invalid/office',d.land.LAND+'dienststellen/other.html']:
            self.assertRaises(ValueError,d.inspect,self.s,self.data,url,NAME,[],STAMP.date())
        self.s.page.assert_not_called()
        self.office.links[URL]='Andere Tätigkeit'
        self.assertRaises(ValueError,self.proofs)

    def test_partial_ambiguous_restricted_expired(self):
        proof=self.detail.jobs[0]
        for obj,key,value in [(self.detail,'challenge',True),(self.detail,'canonicals',[]),
                (self.office,'links',{}),(self.office,'source',NAME+' 30165 Hannover Stellennummer: 5678')]:
            with patch.object(obj,key,value):
                self.assertRaises(ValueError,self.proofs)
        for fields in [dict(hiringOrganization=dict(name=NAME+' Ost')),dict(jobLocation=[]),
                       dict(validThrough='2026-12-30'),dict(url='https://evil.invalid')]:
            with patch.dict(proof,fields):
                self.assertRaises(ValueError,self.proofs)
        self.data['1234__2']=self.data['1234__1']
        self.assertRaises(ValueError,self.proofs)

    def test_atomic_delta_failure_preserves_recovery_baseline(self):
        first=self.proofs()
        self.save(first)
        def status():
            return d.project(self.db,[])['sources'][0]
        self.assertEqual(status()['delta'],dict(baseline=True,added=0,changed=0,missing=0))
        self.save(first)
        self.assertEqual(sum(status()['delta'].values()),0)
        d.save(self.db,OFFICE,NAME,None,STAMP.isoformat(),'gesperrt',True)
        self.assertEqual(status()['status'],'rot')
        self.assertEqual(status()['previous'],1)
        self.assertIsNone(status()['delta'])
        self.assertIsNone(status()['count'])
        self.save({})
        self.assertEqual(status()['previous'],1)
        second=dict(first['1234'],number='4567',url=URL.replace('1234','4567'))
        self.save({'1234':dict(first['1234'],hash='changed'),'4567':second})
        self.assertEqual(status()['delta'],dict(changed=1,added=1,missing=0))
        self.save(first)
        self.assertEqual(status()['delta'],dict(changed=1,added=0,missing=1))
        with patch.object(d,'now',return_value=STAMP+timedelta(days=1)):
            self.assertEqual(status()['status'],'gelb')
            self.assertIsNone(status()['delta'])

    def test_original_and_preference_do_not_prove_degree(self):
        self.save(self.proofs())
        with patch.object(server.social_handoff,'datetime',wraps=datetime) as clock:
            clock.now.return_value=STAMP
            payload=server.social_handoff.issue(server.selectable(self.db)[0],server.token)
        row,=fit.enrich(self.db,payload)['job_readiness']
        self.assertIn('original',row['actions'])
        for qualification,expected in [('', 'open'),('missing','missing'),('met','open')]:
            fit.evaluate(row,dict(fit.PROFILE,prefer='Erzieher'),dict(fit.FACTS,qualification=qualification))
            self.assertEqual(row['local_qualification'],expected)
            self.assertGreater(row['affinity_preview_score'],0)
            self.assertIn('Gleichwertigkeit offen',row['formal_reason'])

    def test_explicit_last_vacancy_disappears_only_with_two_empty_witnesses(self):
        self.save(self.proofs())
        other={'4567__1':dict(self.data['1234__1'],departmentLink='/dienststellen/andere.html')}
        self.s.pages={d.land.LIST:SimpleNamespace(links={OFFICE:NAME})}
        self.office.links={}
        self.office.source=NAME+' Derzeit haben wir keine offenen Stellen.'
        self.office.frames=[]
        self.office.jobs=[]
        for text in [NAME, NAME+' Fehler. Aktuell keine Stellen.',NAME+' Aktuell keine Stellen für diese Auswahl.']:
            with patch.object(self.office,'source',text):
                self.assertRaises(ValueError,d.inspect,self.s,other,OFFICE,NAME,[],STAMP.date(),True)
        self.assertRaises(ValueError,d.inspect,self.s,self.data,OFFICE,NAME,[],STAMP.date(),True)
        self.assertRaises(ValueError,d.inspect,self.s,other,OFFICE,NAME,[],STAMP.date())
        result=d.inspect(self.s,other,OFFICE,NAME,[],STAMP.date(),True)
        self.assertEqual(result,{})
        d.save(self.db,OFFICE,NAME,result,STAMP.isoformat(),complete=True)
        src=d.project(self.db,[])['sources'][0]
        self.assertEqual((src['status'],src['count'],src['delta']['missing']),('grün',0,1))

    def test_mixed_list_checks_all_ids_and_only_opens_social(self):
        second=URL.replace('1234','4567')
        self.office.links[second]='Verwaltung'
        self.office.source+=' Stellennummer: 4567'
        self.data['4567__1']=dict(self.data['1234__1'],jobLink=d.endpoint(second).path,kurzbezeichnung='Verwaltung')
        self.assertEqual(list(self.proofs()),['1234'])
        self.office.links.pop(second)
        self.assertRaises(ValueError,self.proofs)

    def test_no_unrelated_scope(self):
        self.data['1234__1']['kurzbezeichnung']='Hausmeister'
        self.assertRaises(ValueError,self.proofs)

    def test_discovery_and_reuse_share_bounded_rotation(self):
        for n in range(4):
            d.save(self.db,OFFICE.replace('muster',f'muster{n}'),NAME,self.proofs(),(STAMP-timedelta(days=1)).isoformat(),complete=True)
        summary=dict(model=[],verified=0,errors=[])
        session=SimpleNamespace(reader=SimpleNamespace(stopped=False,requests=3,deadline=None))
        with patch.object(d,'index',return_value=self.data),patch.object(d,'inspect',return_value=self.proofs()) as inspect:
            d.refresh(self.db,summary,session)
        self.assertEqual(inspect.call_count,4)
        self.assertEqual(summary['reused'],3)
        self.assertEqual(summary['deferred'],1)
        self.assertIn(OFFICE,[call.args[2] for call in inspect.call_args_list])

    def test_partial_observation_cannot_replace_full_inventory(self):
        first=self.proofs()
        b=dict(first['1234'],number='4567',url=URL.replace('1234','4567'))
        original={**first,'4567':b}
        self.save(original)
        d.save(self.db,OFFICE,NAME,first,(STAMP+timedelta(minutes=1)).isoformat(),complete=False)
        stamp,color,raw,delta=self.db.execute('SELECT success,status,jobs,delta FROM daily_source').fetchone()
        self.assertEqual((stamp,color,json.loads(raw),delta),(STAMP.isoformat(),'gelb',original,None))
        self.save(first)
        self.assertEqual(d.project(self.db,[])['sources'][0]['delta']['missing'],1)

    def test_fifth_source_due_after_cycle_and_restart(self):
        for n in range(5):
            d.save(self.db,OFFICE.replace('muster',f'muster{n}'),NAME,self.proofs(),
                   (STAMP-timedelta(days=1)).isoformat(),complete=True)
        session=SimpleNamespace(reader=SimpleNamespace(stopped=False,requests=3,deadline=None))
        with patch.object(d,'Session',return_value=session),patch.object(d,'index',return_value={}),patch.object(
                d,'inspect',return_value=self.proofs()) as inspect,patch.object(d,'market') as ba,patch.object(d,'collect_members'):
            status=d.cycle(self.db,Event())
            self.assertEqual((status['pending'],inspect.call_count),(1,4))
            self.assertIsNone(d.cycle(self.db,Event()))
            with patch.object(d,'now',return_value=STAMP+timedelta(minutes=6)):
                status=d.cycle(self.db,Event())
                self.assertEqual((status['pending'],status['resume_at'],inspect.call_count),(0,None,5))
                self.assertEqual(len({x.args[2] for x in inspect.call_args_list}),5)
                self.assertIsNone(d.cycle(self.db,Event()))
            ba.assert_called_once()

    def test_index_failure_does_not_mark_missing(self):
        self.save(self.proofs())
        with patch.object(d,'index',side_effect=OSError),patch.object(d,'market'),patch.object(d,'collect_members'):
            result=d.cycle(self.db,Event())
        self.assertTrue(result['errors'])
        src=d.project(self.db,[])['sources'][0]
        self.assertEqual(src['previous'],1)
        self.assertEqual(src['last_items'],[dict(number='1234',title=TITLE,city='Hannover')])
        jobs=[]
        d.project(self.db,jobs)
        self.assertFalse(jobs)
        self.assertIsNone(src['delta'])

    def test_catchup_and_no_duplicate_after_restart(self):
        with TemporaryDirectory() as tmp,patch.object(d,'refresh') as run,patch.object(d,'market'),patch.object(d,'collect_members'):
            root=Path(tmp)
            (root/'assets').mkdir()
            path=root/'test.sqlite3'
            sqlite3.connect(path).close()
            for offset in (0,0,3,3):
                with patch.object(d,'now',return_value=STAMP+timedelta(days=offset)),server.server(root,path,native=True) as app:
                    app.daily(Event())
            self.assertEqual(run.call_count,2)
            stop=Event()
            stop.set()
            social_desktop.due_loop(app,stop)
            self.assertEqual(run.call_count,2)

    def test_model_return_cannot_inject_destination(self):
        for answer in ['https://evil.invalid',True,-1,2,0,1]:
            with patch.object(d.research,'choose_local',return_value=answer):
                ordered=d.rank(['x','y'],['Erziehung','Beratung'],[],'Portal')
                self.assertEqual(ordered,['y','x'] if type(answer)==int and answer==1 else ['x','y'])

    def test_directory_policy_is_restricted_to_fixed_scope(self):
        self.assertTrue(d.directory_allowed('User-agent: *\nDisallow: /*?id=*\nDisallow: /internal/*'))
        for line in ['Disallow: /','Disallow: /mitgl*','Disallow: /*sorg*',
                     'Disallow: /%6d','Crawl-delay: 5','User-agent: Other']:
            self.assertFalse(d.directory_allowed('User-agent: *\n'+line))
        self.assertRaises(d.Blocked,Reader([URL]).read,URL,asset='directory')

    def test_only_observed_regional_https_homepages(self):
        def doc(url):
            return d.Document(d.DIRECTORY,'<ul class="memberOrg-art-info-name"><li>Verein Muster</li></ul>'
                '<li>30165 Hannover</li><ul class="memberOrg-art-info-web"><a href="'+url+'">Web</a></ul>')
        self.assertEqual(len(d.members(doc('https://verein.de'))),1)
        for link in ['http://verein.de','https://127.0.0.1/','https://verein.de/jobs']:
            self.assertFalse(d.members(doc(link)))

    def test_four_slots_shared_with_directory_and_no_fictitious_green(self):
        for n in range(5):
            d.save(self.db,OFFICE.replace('muster',f'muster{n}'),NAME,self.proofs(),
                   (STAMP-timedelta(days=1)).isoformat(),complete=True)
        summary=dict(model=[],errors=[],verified=0,member_batch=2)
        session=SimpleNamespace(reader=SimpleNamespace(stopped=False,requests=3,deadline=None))
        with patch.object(d,'index',return_value={}),patch.object(d,'inspect',return_value=self.proofs()) as inspect:
            d.refresh(self.db,summary,session)
            self.assertEqual(inspect.call_count,2)
            self.assertEqual(sum(s['status']=='gelb' for s in d.project(self.db,[])['sources']),3)
            summary['member_batch']=0
            d.refresh(self.db,summary,session,catchup=True)
            self.assertEqual(inspect.call_count,5)
            self.assertEqual(d.due_land(self.db),[])
