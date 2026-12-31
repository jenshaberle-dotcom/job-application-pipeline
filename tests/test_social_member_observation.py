"""Negative evidence and identity tests for local Preview only."""
from datetime import date
import json
from src.search_intelligence.social_members import (BoardPage, daily, check, normalize, prospective)
from unittest import TestCase
from unittest.mock import Mock, patch
from src.search_intelligence import social_fit as fit

NAME = 'Beispielverein e. V.'
PLACE = '30165 Hannover'
HOME = 'https://www.beispielverein.de/'
PORT = 'https://karriere.beispielverein.de/'
LIST = PORT+'stellenangebote/'
IMPRINT = HOME+'impressum/'
JOB = PORT+'stellen/erzieher-gruppe-abc/'
TITLE = 'Erzieher (m/w/d)'
SEED = (NAME,PLACE,HOME)
TODAY = date(2026,12,31)


def anchor(url,label):
    return f'<a href="{url}">{label}</a>'


def wrap(url,title,content):
    return f'<link rel="canonical" href="{url}"><h1>{title}</h1>'+content


class ReadOnlyObservation(TestCase):
    def setUp(self):
        imprint = anchor(IMPRINT,'Impressum')
        board = anchor(LIST,'Alle Stellenangebote')
        advert = anchor(JOB+'#job',TITLE)+'<p>Für unser Team in Hannover zum 15.02.2027</p>'
        posting = f'''<div itemscope itemtype="https://schema.org/JobPosting">
        <span itemprop="title">{TITLE}</span>
        <span itemprop="hiringOrganization" itemscope itemtype="https://schema.org/Organization">
        <span itemprop="name">{NAME}</span><span itemprop="sameAs">{PORT}</span></span>
        <span itemprop="datePosted">2026-12-21</span>
        <span itemprop="jobLocation" itemscope itemtype="https://schema.org/Place">
        <span itemprop="address" itemscope itemtype="https://schema.org/PostalAddress">
        <span itemprop="addressLocality">Hannover</span><span itemprop="postalCode">30165</span>
        <span itemprop="addressCountry">DE</span></span></span></div>'''
        self.pages = {
            HOME:wrap(HOME,'Verein',imprint+anchor(PORT,'Karriere')+board),
            IMPRINT:wrap(IMPRINT,'Impressum',NAME+' · '+PLACE),
            PORT:wrap(PORT,'Karriere',imprint+board),
            LIST:wrap(LIST,'Alle Stellenangebote',imprint+advert),
            JOB:wrap(JOB,TITLE,imprint+board+posting+' Wir suchen in Hannover zum 15.02.2027.')}
        self.s = Mock()
        self.s.page.side_effect=lambda u:BoardPage(u,self.pages[u])
        self.trace = []
        self.real_choose = daily.research.choose_local
        self.choose = self.enterContext(patch.object(daily.research,'choose_local',return_value=1))

    def read(self,saved=None):
        return check(self.s,SEED,TODAY,self.trace,saved)

    def test_rank_and_replay_without_new_model_or_full_inventory_claim(self):
        recipe,proofs,complete,n=self.read()
        self.assertEqual((recipe['entry'],complete,n),(LIST,False,1))
        self.assertTrue(self.trace[0]['changed'])
        self.assertEqual(next(iter(proofs.values()))['url'],JOB)
        self.assertEqual(self.read(recipe)[1],proofs)
        self.choose.assert_called_once()
        self.assertNotIn(PORT,[x.args[0] for x in self.s.page.call_args_list])

    def test_bad_model_cannot_introduce_destination(self):
        self.choose.return_value='https://bad.invalid/'
        self.assertEqual(self.read()[0]['entry'],PORT)
        self.assertNotIn(self.choose.return_value,[x.args[0] for x in self.s.page.call_args_list])

    def test_changed_delegation_and_unobserved_recipe_stopped_before_request(self):
        recipe=self.read()[0]
        self.s.page.reset_mock()
        for changes in [dict(entry='https://evil.invalid/'),dict(board='https://evil.invalid/'),
                        dict(imprint='https://evil.invalid/'),dict(version=2)]:
            self.assertRaises(ValueError,self.read,dict(recipe,**changes))
        self.assertTrue(all(call.args[0] in self.pages for call in self.s.page.call_args_list))

    def test_disagreeing_employer_town_date_and_duplicate_metadata(self):
        original=self.pages[JOB]
        for old,new in [(NAME,'Fremdverein'),('30165','10115'),('2026-12-21','2026-10-01'),
                        ('2026-12-21','2027-01-01'),('15.02.2027','16.02.2027'),
                        ('Hannover','Lehrte'),('Wir suchen','Bereits besetzt'),
                        ('</div>','<span itemprop="datePosted">2026-12-21</span></div>'),
                        (f'>{PORT}<','>https://karriere.anderer.de/<')]:
            self.pages[JOB]=original.replace(old,new)
            recipe,items,complete,_=self.read()
            self.assertEqual((recipe,items,complete),(None,{},False),old)
        self.pages[JOB]=original
        self.pages[IMPRINT]=self.pages[IMPRINT].replace(PLACE,'30167 Hannover')
        self.assertRaises(ValueError,self.read)

    def test_duplicate_host_and_untrusted_destination(self):
        self.assertFalse(prospective({(NAME,PLACE):HOME,('Zweiter Verein e. V.',PLACE):HOME.rstrip('/')}))
        for url in ['https://127.0.0.1/','https://jobs.beispielverein.de/login/',
                    'http://public.de/','https://jobs.beispielverein.de/bewerben/',
                    'https://jobs.beispielverein.de/jobs/?next=invalid']:
            self.assertFalse(normalize(url))
        self.pages[HOME]=self.pages[HOME].replace(PORT,'https://karriere.beispielverein.de.evil.de/')
        self.assertRaises(ValueError,self.read)
        self.assertEqual(len(self.s.page.call_args_list),2)

    def test_harmless_fragment_and_ambiguous_cards(self):
        self.assertEqual(normalize(JOB+'#job'),JOB)
        self.assertFalse(normalize(JOB+'#https://evil.invalid/'))
        self.pages[LIST]+=anchor(JOB+'#job',TITLE)+'<p>Andere Einrichtung</p>'
        self.assertRaises(ValueError,self.read)

    def test_verified_ad_and_preference_do_not_prove_qualification(self):
        proof,=self.read()[1].values()
        for fact,expected in [('','open'),('missing','missing')]:
            job=dict(title=proof['title'])
            fit.evaluate(job,dict(fit.PROFILE,prefer='Erzieher'),dict(fit.FACTS,qualification=fact))
            self.assertEqual((job['local_qualification'],job['affinity_preview_score']),(expected,2))

    def test_incomplete_list_and_empty_list_are_distinct(self):
        recipe=self.read()[0]
        self.pages[LIST]=wrap(LIST,'Alle Stellenangebote',anchor(IMPRINT,'Impressum'))
        self.assertFalse(self.read(recipe)[2])
        self.pages[LIST]+=' Aktuell keine offenen Stellen.'
        self.assertEqual(self.read(recipe)[1:3],({},True))

    def test_navigation_index_is_restricted_and_never_executes_text(self):
        from src.search_intelligence.social_research import Signal
        with patch.object(daily.research,'HTTPConnection') as client:
            c=client.return_value
            response=c.getresponse.return_value
            response.status=200
            for raw in ['{"index":2}','{"index":true}','{"index":0,"url":"https://evil.invalid"}']:
                response.read.return_value=json.dumps(dict(response=raw)).encode()
                self.assertRaises(ValueError,self.real_choose,Signal('Markt','Fachkraft','Ort'),['Jobs','Karriere'],task='navigation')
            payload=json.loads(c.request.call_args.args[2])
            self.assertEqual(payload['format']['properties']['index']['enum'],[0,1])
            self.assertEqual(client.call_args.args[:2],('127.0.0.1',11434))

    def test_channel_and_hardlink_denial_before_network(self):
        import sqlite3
        from contextlib import closing
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from src.search_intelligence import social_members as m
        with TemporaryDirectory(prefix='JAP-Social-QA-') as root,patch.object(m,'Session') as session:
            path=Path(root)/'fixture.sqlite3'
            for db in [':memory:',Path(root)/'production.sqlite3']:
                with closing(sqlite3.connect(db)) as c:
                    self.assertRaises(m.Blocked,m.refresh,c,{},{})
            with closing(sqlite3.connect(path)) as c:
                c.execute('CREATE TABLE fixture(id INTEGER)')
                self.assertTrue(m.permitted(c))
                (path.parent/'other').hardlink_to(path)
                self.assertFalse(m.permitted(c))
            session.assert_not_called()

    def test_partial_and_reuse_render_and_click(self):
        import sqlite3
        from contextlib import closing
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from src.search_intelligence import social_members as m
        from scripts import social_preview_server as server
        rows={(NAME,PLACE):HOME}
        with TemporaryDirectory(prefix='JAP-Social-QA-') as tmp,closing(
                sqlite3.connect(Path(tmp)/'fixture.sqlite3')) as c,patch.object(
                daily,'now',return_value=m.datetime(2026,12,31,9).astimezone()),patch.object(m,'Session',return_value=self.s):
            daily.setup(c)
            self.s.reader.requests=5
            self.s.pages={k:BoardPage(k,v) for k,v in self.pages.items()}
            status=dict(model=[],verified=0,errors=[])
            m.refresh(c,rows,status)
            data=fit.enrich(c,server.selectable(c)[0])
            src,=data['daily']['sources']
            job,=data['job_readiness']
            self.assertTrue(src['registered'])
            self.assertEqual((src['status'],src['count'],src['delta']),('gelb',1,None))
            self.assertEqual(job['local_qualification'],'open')
            with patch.object(daily,'directory'),patch.object(daily,'members',return_value=rows):
                self.assertTrue(m.reopen(c,JOB,job['daily_id']))
            with patch.object(daily,'directory'),patch.object(daily,'members',return_value={}):
                self.assertIsNone(m.reopen(c,JOB,job['daily_id']))
            with patch.object(daily,'now',return_value=m.datetime(2027,1,1,9).astimezone()):
                self.assertEqual(server.selectable(c)[0]['job_readiness'],[])
                m.refresh(c,rows,status,follow=True)
                self.assertTrue(status['member_runs'][-1]['reused'])
                self.assertEqual(len(server.selectable(c)[0]['job_readiness']),1)

    def test_stable_id_full_partial_full_and_restriction(self):
        from src.search_intelligence import social_members as m
        recipe,items,_,_=self.read()
        self.pages[JOB]=self.pages[JOB].replace('2026-12-21','2026-12-22')
        revised=self.read()[1]
        self.assertEqual(items.keys(),revised.keys())
        stamp='2026-12-31T10:00:00+01:00'
        complete=m.merge(SEED,{},stamp,(recipe,{**items,'b':{}},True,2))
        partial=m.merge(SEED,complete,'2026-12-31T11:00:00+01:00',(recipe,revised,False,1))
        self.assertEqual(partial['complete_at'],stamp)
        self.assertIn('b',partial['snapshot'])
        self.assertIsNone(partial['delta'])
        failure=m.merge(SEED,partial,stamp,error='restricted',blocked=True)
        self.assertFalse(failure['current'])
        self.assertFalse(m.due({'key':failure},'2027-01-01'))
        next_full=m.merge(SEED,partial,stamp,(recipe,revised,True,1))
        self.assertEqual(next_full['delta'],dict(missing=1,added=0,changed=1,baseline=False))
