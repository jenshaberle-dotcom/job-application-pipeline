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

    def test_corroboration_cannot_add_a_route_or_select_across_hosts(self):
        from src.search_intelligence.social_members import corroborated_list
        host = 'www.beispielverein.de'
        url = HOME+'stellenangebote/'
        other = HOME+'stellenmarkt/'
        choices = {HOME+'karriere/':'Karriere',url:'Stellenangebote'}
        legal = {url:'Stellenangebote',other:'Stellenmarkt'}
        self.assertEqual(corroborated_list(host,choices,legal),1)
        for links,proof in [(choices,{other:'Stellenmarkt'}),(choices,{url:'Bewerben'}),
                            (choices|{other:'Stellenmarkt'},legal),(choices|{PORT:'Karriere'},legal),
                            (choices|{'https://www.beispielverein.de.falsch.de/jobs/':'Jobs'},legal)]:
            self.assertIsNone(corroborated_list(host,links,proof))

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

    def test_directory_initials_are_not_an_identity_alias(self):
        from src.search_intelligence import social_members as members
        name = 'Verein Offene Freizeit e.V. (VOF)'
        base = name.split(' (')[0]
        seed = (name,PLACE,HOME)
        rows = {seed[:2]:HOME}
        self.assertEqual(prospective(rows),[seed])
        self.assertNotEqual(members.legal_key(name),members.legal_key(base))
        for invalid in ('Verein Offene Freizeit (VOF)',base+' (OFF)',base+' (vof)',
                        base+' (VOF) Hannover',base+' (VOF) GmbH',base+' (GmbH)',
                        'Verbund Muster GmbH e.V. (VMG)','Erika Muster Person e.V. (EMP)',
                        'Verein Offene Freizeit GmbH (VOF)','Verein Offene Freizeit e.V. (Ort)'):
            self.assertEqual(prospective({(invalid,PLACE):HOME}),[],invalid)
        alternate = 'https://andere-quelle.de/'
        for other in (name,base,base+' (ABC)',base.replace('e.V.','e. V.')):
            duplicate = rows | {(other,'30167 Hannover'):alternate}
            self.assertFalse(members.plan(duplicate,{},'2027-01-01')[0])
        self.assertFalse(prospective(rows | {('Andere Stiftung',PLACE):HOME.rstrip('/')}))
        for old,new in [(base,name),(name,base),(name,name)]:
            old_seed = old,PLACE,alternate
            state = dict(seed=old_seed,status='rot',attempt='2026-12-30')
            states = {members.key_for(old_seed):state}
            self.assertFalse(members.plan({(new,PLACE):HOME},states,'2027-01-01')[0])
        self.pages = {k:v.replace(NAME,name) for k,v in self.pages.items()}
        recipe,jobs,_,_ = check(self.s,seed,TODAY,self.trace)
        self.assertTrue(recipe and jobs)
        for changed in (base,base+' (ABC)','Verein Offene Freizeit GmbH',name+' Tochter GmbH'):
            self.pages[JOB] = self.pages[JOB].replace('>'+name+'<','>'+changed+'<')
            self.assertEqual(check(self.s,seed,TODAY,self.trace,recipe)[1],{})
            self.pages[JOB] = self.pages[JOB].replace('>'+changed+'<','>'+name+'<')
        self.pages[IMPRINT] = wrap(IMPRINT,'Impressum','<address>'+name+'<br>Testweg 2<br>'+PLACE+'</address>')
        self.assertTrue(check(self.s,seed,TODAY,self.trace,recipe)[1])
        for changed in (base+' · '+PLACE,name+' · 30167 Hannover','Tochter '+name+' · '+PLACE,
                        name+' Tochter GmbH · '+PLACE,name+' · '+PLACE+' Andere Stiftung'):
            self.pages[IMPRINT] = wrap(IMPRINT,'Impressum',changed)
            with self.assertRaisesRegex(ValueError,'imprint mismatch'):
                check(self.s,seed,TODAY,self.trace,recipe)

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

    def test_explicit_vacancy_conflict_blocks_details_even_on_saved_and_single_checks(self):
        from src.search_intelligence.social_members import stop_report
        recipe = self.read()[0]
        source = self.pages[LIST]
        for notice in ['Aktuell keine offenen Stellen.', 'Zur Zeit haben wir keine Stellenausschreibung.',
                       'Keine <strong>Stellenangebote</strong>']:
            self.pages[LIST] = f'<p>{notice}</p>'+source
            for saved,only in [(None,None), (recipe,None), (recipe,JOB)]:
                with self.subTest(notice=notice,saved=bool(saved),single=bool(only)):
                    self.s.page.reset_mock()
                    with self.assertRaisesRegex(ValueError,'vacancy conflict') as caught:
                        check(self.s,SEED,TODAY,[],saved,only)
                    self.assertEqual(stop_report(caught.exception,[])[0]['code'],'VACANCY_CONFLICT')
                    self.assertNotIn(JOB,[c.args[0] for c in self.s.page.call_args_list])

    def test_vacancy_conflict_on_selected_career_page_and_unrelated_text(self):
        self.pages[HOME] = wrap(HOME,'Verein',anchor(IMPRINT,'Impressum')+anchor(PORT,'Karriere'))
        portal = self.pages[PORT]
        self.pages[PORT] += '<p>Derzeit gibt es keine Stellen.</p>'
        with self.assertRaisesRegex(ValueError,'vacancy conflict'):
            self.read()
        self.assertNotIn(JOB,[c.args[0] for c in self.s.page.call_args_list])
        self.pages[PORT] = portal+'<template>Keine Stellen.</template><p>Keine Stellen im Ausland.</p>'
        self.pages[LIST] += '<p>Für Praktikanten haben wir keine Stellen.</p>'
        self.assertEqual(len(self.read()[1]),1)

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
            duplicate={**rows,('Beispielverein e.V.',PLACE):'https://anderer-verein.de/'}
            with patch.object(daily,'directory'),patch.object(daily,'members',return_value=duplicate):
                self.assertIsNone(m.reopen(c,JOB,job['daily_id']))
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

    def structured(self):
        addr={'@type':'PostalAddress','addressLocality':'Hannover','postalCode':'30165','addressCountry':'DE'}
        posting={'@context':'https://schema.org','@type':'JobPosting','url':JOB,'title':TITLE,
                 'datePosted':'2026-10-10','validThrough':'2027-01-15',
                 'hiringOrganization':{'@type':'Organization','name':NAME,'sameAs':PORT},
                 'jobLocation':{'@type':'Place','address':addr}}
        self.pages[LIST]=wrap(LIST,'1 Stellenangebote',anchor(IMPRINT,'Impressum')+
                              anchor(JOB,TITLE)+'<span>In Hannover</span>')
        self.pages[JOB]=wrap(JOB,TITLE,anchor(IMPRINT,'Impressum')+anchor(LIST,'Alle Stellenangebote')+
            '<script type="application/ld+json">'+json.dumps(posting,ensure_ascii=False)+'</script>'+
            'Wir suchen in Hannover. Bewerbungsfrist: 15.01.2027.')

    def observed_list(self, target, label, delegated=False):
        self.structured()
        host = target[:target.index('/',8)+1]
        detail = JOB.replace(PORT,host)
        link = anchor(target,label)
        self.pages[HOME] = wrap(HOME,'Verein',anchor(IMPRINT,'Impressum')+link)
        self.pages[IMPRINT] = wrap(IMPRINT,'Impressum',NAME+' · '+PLACE+(link if delegated else ''))
        self.pages[target] = self.pages[LIST].replace(LIST,target).replace(JOB,detail)
        self.pages[detail] = self.pages[JOB].replace(LIST,target).replace(PORT,host)
        self.s.page.reset_mock()
        return detail

    def test_jobs_overview_requires_exact_visible_links_and_an_accounted_job_list(self):
        from src.search_intelligence import social_members as members
        entry = HOME+'jobs/'
        board = entry+'ausschreibungen/'
        job = HOME+'stellen/angebot-beispiel/'
        legal = anchor(IMPRINT,'Impressum')
        link = anchor(board,'Stellenangebote')
        self.pages[HOME] = wrap(HOME,NAME,legal+anchor(entry,'Jobs'))
        self.pages[IMPRINT] = wrap(IMPRINT,'Impressum',f'<address>{NAME} · {PLACE}</address>')
        self.pages[entry] = wrap(entry,'Jobs',NAME+legal+link)
        self.pages[board] = wrap(board,'1 Stellenangebote',legal+anchor(job,TITLE)+'<p>In Hannover</p>')
        recipe = dict(version=1,entry=entry,board=board,imprint=IMPRINT)
        self.assertTrue(members.valid_recipe(SEED,recipe))
        self.assertEqual(members.routes(self.s,SEED,[],None)[0],recipe)
        for overrides in [dict(entry=HOME+'karriere/'),dict(entry=board),dict(board=PORT+'jobs/ausschreibungen/'),
                          dict(entry=PORT+'jobs/',board=PORT+'jobs/ausschreibungen/')]:
            self.assertFalse(members.valid_recipe(SEED,recipe|overrides))
        for path,old,new in [
            (HOME,anchor(entry,'Jobs'),anchor(board,'Stellenangebote')),
            (HOME,anchor(entry,'Jobs'),'<div hidden>'+anchor(entry,'Jobs')+'</div>'),
            (IMPRINT,PLACE,'30167 Hannover'),(IMPRINT,NAME,'Tochter '+NAME),
            (entry,NAME,'Andere Organisation'),(entry,NAME,'Tochter '+NAME),(entry,legal,''),
            (entry,link,'<div style="display:none">'+link+'</div>'),
            (entry,link,link+link),(entry,link,link+anchor(HOME+'weitere/','Offene Stellen')),
            (entry,link,link+'<p>Aktuell keine Stellenangebote.</p>'),
            (entry,link,link.replace('Stellenangebote','Ausschreibungen')),
            (entry,link,link.replace('Stellenangebote','Ehrenamtliche Stellenangebote')),
            (entry,board,'https://www.fremd.de/jobs/ausschreibungen/'),
            (entry,board,board+'#list'),(entry,board,board+'?tenant=other'),
            (entry,board,'/jobs/../jobs/ausschreibungen/'),
            (board,'1 Stellenangebote','2 Stellenangebote'),
            (board,'1 Stellenangebote','Ausschreibungen'),
            (board,legal,''),(board,legal,legal+'<p>Derzeit keine Stellenangebote.</p>'),
            (board,legal,legal+'<p>Mehr laden</p>'),(board,TITLE,'Praktikum (m/w/d)')]:
            with self.subTest(path=path,new=new),patch.dict(self.pages,{path:self.pages[path].replace(old,new)}):
                for saved in (None,recipe):
                    self.s.page.reset_mock()
                    with self.assertRaises(ValueError):
                        self.read(saved)
                    requested = [x.args[0] for x in self.s.page.call_args_list]
                    self.assertTrue(set(requested)<={HOME,IMPRINT,entry,board})
                    if path!=board:
                        self.assertNotIn(board,requested)

    def test_observed_counted_board_replays_with_fresh_evidence(self):
        from src.search_intelligence import social_members as m, social_discovery as d
        for target,label,delegated in [(HOME+'mitarbeit/','Mitarbeit',False),
                                       (HOME+'fachkraefte/','Offene Stellen',False),
                                       (PORT+'fachkraefte/','Stellenangebote für Fachkräfte',True)]:
            with self.subTest(target=target):
                detail = self.observed_list(target,label,delegated)
                result = self.read()
                recipe,proofs,full,n = result
                self.assertTrue(full)
                self.assertEqual(n,1)
                self.assertEqual([p['url'] for p in proofs.values()],[detail])
                self.assertEqual(recipe['entry'],recipe['board'])
                self.assertEqual(recipe['board'],target)
                self.assertFalse(d.CAREER.fullmatch(m.endpoint(target).path))
                self.assertTrue(m.valid_recipe(SEED,recipe))
                self.assertFalse(m.valid_recipe(SEED,dict(recipe,board=LIST)))
                self.assertEqual(self.read(recipe),result)
                self.assertEqual(check(self.s,SEED,TODAY,[],recipe,detail)[1],proofs)
                self.assertEqual([c.args[0] for c in self.s.page.call_args_list],
                                 [HOME,IMPRINT,target,detail]*3)
        self.choose.assert_not_called()

    def test_special_route_never_derives_delegation_or_authority_from_path(self):
        target = PORT+'fachkraefte/'
        self.observed_list(target,'Stellenangebote',True)
        recipe = self.read()[0]
        for url,label,mirror in [(target,'Fachkräfte',True),(target,'Stellenangebote',False),
                                 (PORT+'mitarbeit/','Mitarbeit',True),
                                 ('https://karriere.beispielverein.de.evil.de/fachkraefte/','Jobs',True),
                                 (HOME+'mitarbeit/','Ehrenamtliche Mitarbeit',True),
                                 (HOME+'fachkraefte/','Bewerbung',False)]:
            self.observed_list(url,label,mirror)
            for saved in (None,recipe):
                with self.subTest(url=url,label=label,saved=bool(saved)):
                    self.assertRaises(ValueError,self.read,saved)
                    self.assertTrue(all(c.args[0] in (HOME,IMPRINT) for c in self.s.page.call_args_list))
        self.observed_list(target,'Jobs',True)
        self.pages[HOME] = wrap(HOME,'Verein',anchor(IMPRINT,'Impressum'))
        self.assertRaises(ValueError,self.read,recipe)
        self.assertEqual([c.args[0] for c in self.s.page.call_args_list],[HOME,IMPRINT])
        for extra in [anchor(HOME+'mitarbeit/','Mitarbeit'),anchor(target,'Fachkräfte')]:
            self.observed_list(target,'Stellenangebote',True)
            self.pages[HOME] += extra
            self.assertRaises(ValueError,self.read)
            self.assertEqual([c.args[0] for c in self.s.page.call_args_list],[HOME,IMPRINT])
        self.observed_list(target,'Jobs',True)
        self.pages[target] = self.pages[target].replace(IMPRINT,PORT+'impressum/')
        self.assertRaises(ValueError,self.read,recipe)
        self.assertEqual([c.args[0] for c in self.s.page.call_args_list],[HOME,IMPRINT,target])

    def test_member_hint_never_grants_a_generic_route_or_overrides_an_existing_board(self):
        from src.search_intelligence import social_registry as registry, social_discovery as discovery
        url = HOME+'mitarbeit/'
        self.assertEqual(registry.audit_checks([url],[('key',SEED,dict(stage='unseen'))],True,set()),
                         ['needs_observed_listing'])
        self.assertFalse(discovery.member_listing_hint('/fachkraefte/','Fachkräfte'))
        self.assertTrue(discovery.member_listing_hint('/fachkraefte/','Jobs für Fachkräfte'))
        self.assertFalse(discovery.member_listing_hint('/info/mitarbeit/','Mitarbeit'))
        self.pages[HOME] += anchor(url,'Mitarbeit')
        self.assertEqual(self.read()[0]['board'],LIST)
        self.assertNotIn(url,[c.args[0] for c in self.s.page.call_args_list])
        for link in ['<div hidden><div></div>'+anchor(url,'Mitarbeit')+'</div>',
                     '<a href="/jobs/" href="/mitarbeit/">Mitarbeit</a>',
                     '<a href="/alt/../mitarbeit/">Mitarbeit</a>',
                     '<a href="/mitarbeit/" onclick="edit()">Mitarbeit</a>']:
            self.pages[HOME] = wrap(HOME,'Verein',anchor(IMPRINT,'Impressum')+link)
            self.s.page.reset_mock()
            self.assertRaises(ValueError,self.read)
            self.assertEqual([c.args[0] for c in self.s.page.call_args_list],[HOME,IMPRINT])

    def test_special_board_requires_static_inventory_and_rejects_volunteering(self):
        from src.search_intelligence.social_members import PortalOnly
        for target,label in [(HOME+'mitarbeit/','Mitarbeit'),(PORT+'fachkraefte/','Jobs')]:
            detail = self.observed_list(target,label,True)
            recipe = self.read()[0]
            board = self.pages[target]
            for changed in (board.replace('1 Stellenangebote','Fachkräfte'),
                            board.replace('1 Stellenangebote','2 Stellenangebote'),
                            board.replace(TITLE,'Ehrenamt (m/w/d)'),
                            board.replace(TITLE,'Initiativbewerbung (m/w/d)'),
                            board+'<p>Derzeit keine Stellen.</p>',board+'<form></form>',
                            wrap(target,'Stellenangebote',anchor(IMPRINT,'Impressum')+'Aktuell keine Stellen.')):
                self.s.page.reset_mock()
                self.pages[target] = changed
                self.assertRaises(ValueError,self.read,recipe)
                self.assertNotIn(detail,[c.args[0] for c in self.s.page.call_args_list])
            self.pages[target] = board
            original = self.pages[detail]
            for changed in (original.replace(NAME,'Fremder Verein e. V.'),original+'<p>Ehrenamt</p>',
                            original+'<p>Derzeit keine Stellen.</p>',
                            original+'<form action="/bewerbung/"></form>'):
                self.pages[detail] = changed
                self.assertEqual(self.read()[:3],(None,{},False))
        target = HOME+'mitarbeit/'
        self.observed_list(target,'Mitarbeit')
        self.pages[target] = wrap(target,'Mitarbeit',anchor(IMPRINT,'Impressum'))
        self.assertRaises(PortalOnly,self.read)

    def test_section_heading_proves_only_individual_revalidated_details(self):
        from src.search_intelligence import social_members as m
        self.s.member_vetoes = {}  # No transport metadata on the in-memory pages.
        for target,heading in [(HOME+'mitarbeit/','Mitarbeit'),
                               (PORT+'fachkraefte/','Stellenangebote für Fachkräfte')]:
            with self.subTest(heading=heading):
                detail = self.observed_list(target,heading,target.startswith(PORT))
                self.pages[target] = self.pages[target].replace('1 Stellenangebote',heading)
                self.pages[detail] = self.pages[detail].replace('"@type": "JobPosting"',
                    '"@type": "JobPosting", "identifier": "QA-4711"')
                progress = {}
                result = check(self.s,SEED,TODAY,[],progress=progress)
                recipe,proofs,complete,seen = result
                self.assertFalse(complete)
                self.assertEqual(seen,1)
                self.assertEqual(progress['gaps']['listing'],'count')
                self.assertNotIn('listing',progress)
                proof, = proofs.values()
                self.assertEqual(proof['url'],detail)
                self.assertEqual(proof['source_id'],m.id_digest('QA-4711'))
                self.assertEqual(self.read(recipe),result)
                self.assertEqual(check(self.s,SEED,TODAY,[],recipe,detail),result)
                self.assertEqual([c.args[0] for c in self.s.page.call_args_list],
                                 [HOME,IMPRINT,target,detail]*3)
                original = self.pages[detail]
                for old,new in [(NAME,'Anderer Verein e. V.'),(TITLE,'Anderer Beruf (m/w/d)'),
                                ('30165','10115'),('QA-4711','?'),('15.01.2027','12.01.2027')]:
                    self.assertIn(old,original)
                    self.pages[detail] = original.replace(old,new)
                    self.assertEqual(self.read()[:3],(None,{},False))
                self.pages[HOME] = wrap(HOME,'Verein',anchor(IMPRINT,'Impressum'))
                self.s.page.reset_mock()
                self.assertRaises(ValueError,self.read,recipe)
                self.assertEqual([c.args[0] for c in self.s.page.call_args_list],[HOME,IMPRINT])

    def test_uncounted_sections_stop_before_mixed_or_unaccounted_cards(self):
        for target,heading,wrong in [(HOME+'mitarbeit/','Mitarbeit','Stellenangebote für Fachkräfte'),
                                     (PORT+'fachkraefte/','Stellenangebote für Fachkräfte','Mitarbeit')]:
            detail = self.observed_list(target,heading,target.startswith(PORT))
            board = self.pages[target].replace('1 Stellenangebote',heading)
            for changed in [board.replace(heading,wrong), board.replace(heading,'2 Stellenangebote'),
                            board.replace(heading,'0 '+heading), board.replace('<span>','<span hidden>'),
                            board.replace(detail,'https://anders.de/stellen/angebot-eins/'),
                            board+'<script src="/app.js"></script>', board+'<p>Nächste Seite</p>',
                            board+'<p>Aktuell keine Stellen.</p>', board+'<form></form>',
                            wrap(target,heading,anchor(IMPRINT,'Impressum')),
                            *[board.replace(TITLE,label+' (m/w/d)') for label in
                              ('Freiwilligendienst','Initiativbewerbung','Bewerbung','Praktikum')]]:
                self.pages[target] = changed
                self.s.page.reset_mock()
                self.assertRaises(ValueError,self.read)
                self.assertEqual([c.args[0] for c in self.s.page.call_args_list],[HOME,IMPRINT,target])

    def test_explicit_deadline_no_assumed_start_or_age_expiry(self):
        from src.search_intelligence import social_members as m
        self.structured()
        recipe,items,complete,total=self.read()
        self.assertEqual((complete,total),(True,1))
        job,=items.values()
        self.assertEqual((job['start'],job['deadline']),('','2027-01-15'))
        self.assertTrue(m.current_item(job,job['number'],recipe,TODAY))
        self.assertFalse(m.current_item(job,job['number'],recipe,date(2027,1,15)))

    def test_deadline_and_structured_contradictions_never_prove_absence(self):
        self.structured()
        good=self.pages[JOB]
        for source,target in [('15.01.2027','14.01.2027'),('2027-01-15','2026-11-20'),
                              ('2026-10-10','2027-01-01'),('Bewerbungsfrist','Eintritt'),
                              ('Wir suchen','Stelle bereits besetzt'),('30165','10115'),(NAME,'Dritter Verein'),
                              ('"title":','"title":"Alt","title":'),('"url": "'+JOB+'"','"url":"https://evil.de/"'),
                              ('</script>','</script><div itemprop="title">Konflikt</div>'),
                              ('</script>','</script><script type="application/ld+json">{}</script>'),
                              ('15.01.2027','15.01.2027. Bewerbungsschluss: 12.12.2026')]:
            self.assertIn(source,good)
            self.pages[JOB]=good.replace(source,target)
            self.assertEqual(self.read()[:3],(None,{},False),source)

    def test_member_vacancy_is_not_social_or_formal_evidence(self):
        from src.search_intelligence import social_members as m
        self.structured()
        for u in (JOB,LIST):
            self.pages[u]=self.pages[u].replace(TITLE,'Hausmeister (m/w/d)')
        result=self.read()
        self.assertTrue(result[2])
        stamp=m.datetime(2026,12,31,9).astimezone()
        state=m.merge(SEED,{},stamp.isoformat(),result)
        jobs=[]
        data=dict(sources=[])
        with patch.object(m,'records',return_value={m.key_for(SEED):state}):
            m.project(None,data,jobs,stamp)
        self.assertEqual(jobs,[])
        src,=data['sources']
        self.assertEqual((src['registered'],src['count'],src['social']),(True,1,0))

    def test_empty_article_and_unrelated_donation_appeal(self):
        from src.search_intelligence import social_members as m
        empty='<article>Zur Zeit haben wir keine Stellenausschreibung.</article>'
        aside='<aside>Spenden. Wir suchen Unterstützung.</aside>'
        body=wrap(LIST,'Stellenausschreibungen',anchor(IMPRINT,'Impressum')+empty+aside)
        self.pages[LIST]=body
        self.assertEqual(self.read()[:3],(None,{},True))
        for html in [body.replace('Unterstützung','eine Fachkraft'),body.replace('Spenden','Angebote'),
                     body+' Wir suchen Aushilfen.',body+anchor(JOB,'Neue Stelle'),body+' Mehr laden',
                     body+anchor(HOME+'job.pdf','PDF'),body+' (m/w/d)',body+' Fehler.']:
            self.pages[LIST]=html
            self.assertFalse(self.read()[2],html)

    def test_nested_career_page_without_listing_never_registers(self):
        from src.search_intelligence import social_members as m
        nested=HOME+'ueber-uns/karriere/'
        imprint=anchor(IMPRINT,'Impressum')
        self.pages[HOME]=wrap(HOME,'Start',imprint+anchor(nested,'Karriere'))
        self.pages[nested]=wrap(nested,'Ihre Karriere bei uns',imprint+anchor(HOME+'bewerben/','Jetzt bewerben'))
        with self.assertRaises(m.PortalOnly) as exc:
            self.read()
        self.assertEqual(exc.exception.entry,nested)
        self.assertNotIn(HOME+'bewerben/',[x.args[0] for x in self.s.page.call_args_list])
        self.pages[nested]=wrap(nested,'Karriere','')
        with self.assertRaisesRegex(ValueError,'missing delegation'):
            self.read()
        self.pages[HOME]=wrap(HOME,'Start',imprint+anchor(HOME+'login/karriere/','Karriere'))
        with self.assertRaisesRegex(ValueError,'no route'):
            self.read()

    def test_typographic_dash_preserves_full_legal_identity(self):
        name='Beispiel - Verein e. V.'
        self.pages[IMPRINT]=self.pages[IMPRINT].replace(NAME,'Beispiel – Verein e. V.')
        self.pages[JOB]=self.pages[JOB].replace(NAME,name)
        self.assertTrue(check(self.s,(name,PLACE,HOME),TODAY,[])[1])
        self.assertRaises(ValueError,check,self.s,(name.replace('Verein','Verband'),PLACE,HOME),TODAY,[])

    def test_zero_job_baseline_needs_the_same_inventory_scope(self):
        from src.search_intelligence import social_members as m
        self.structured()
        empty = m.merge(SEED,{},'2026-12-30',(None,{},True,0),inventory_scope='one')
        result = self.read()
        same = m.merge(SEED,empty,'2026-12-31',result,inventory_scope='one')
        other = m.merge(SEED,empty,'2026-12-31',result,inventory_scope='another')
        self.assertEqual(same['delta']['added'],1)
        self.assertEqual(other['delta'],dict(baseline=True,added=0,changed=0,missing=0))

    def test_uncertain_lists_never_advance_the_comparison(self):
        self.structured()
        recipe = self.read()[0]
        source = self.pages[LIST]
        self.assertTrue(self.read(recipe)[2])
        for body in [source.replace('1 Stellenangebote','2 Stellenangebote'),
                     source.replace('In Hannover','Andere GmbH in Hannover'),
                     source.replace('<span>','<span hidden>'),
                     source.replace('<span>','<span data-job-id="abc">'),
                     source.replace('<span>','<span class="filter">'),
                     source.replace('<span>','<span onclick="x">'),
                     source.replace('<span>','<span><span>'),
                     source.replace('<span>In Hannover</span>','<span>In Hannover</span></div>'),
                     source.replace('<h1>','<h1 id="dup">').replace('<span>','<span id="dup">'),
                     source+'<link rel="alternate next" href="/page-2/">',
                     source+'<button>Weitere Stellen</button>',
                     source+'<script src="/load.js"></script>',
                     source+anchor('https://andere.de/stellen/angebot-b/',TITLE),
                     source+anchor(JOB,'Doppeltes Ziel'),
                     source+anchor(LIST,'Weitere Stellen'),
                     source+anchor(LIST,'Stellenangebote')*2,
                     source+'<div>Nächste Seite</div>']:
            self.pages[LIST] = body
            progress = {}
            result = check(self.s,SEED,TODAY,[],saved=recipe,progress=progress)
            self.assertFalse(result[2])
            self.assertNotIn('listing',progress)

    def test_candidate_priority_scoped_bounded_and_rotation_preserved(self):
        from src.search_intelligence import social_members as m
        raw = [PORT+'stelle-'+str(i) for i in range(12)]
        ids = [m.sha256(u.encode()).hexdigest() for u in raw]
        old = dict(scope='a',routes=dict.fromkeys(ids[:5],'x'),day='2026-12-30')
        new = dict(scope='a',routes=dict.fromkeys(ids,'x'),day='2026-12-31')
        state = dict(listing=old,inventory={i:dict(title=TITLE) for i in ids[:2]})
        self.assertEqual(m.listing_priority(dict(new,scope='b'),state,raw),[])
        self.assertEqual(m.listing_priority(dict(new,day=old['day']),state,raw),[])
        priority = m.listing_priority(new,state,raw)
        self.assertEqual(priority,raw[5:])
        self.assertEqual(m.window(raw,state,{},priority),raw[:2]+raw[5:7]+raw[2:3])
        state['listing']=dict(new,pending=ids[7:]+['unseen'])
        repeat = dict(new,day='2027-01-01')
        self.assertEqual(m.listing_priority(repeat,state,raw),raw[7:])
        self.assertEqual(m.listing_priority(repeat,state,raw[:5]),[])

    def test_bounded_rotation_rebinds_only_current_candidates(self):
        from src.search_intelligence import social_members as m
        raw=[PORT+'stelle-'+str(i) for i in range(13)]
        inventory={m.sha256(u.encode()).hexdigest():dict(title=TITLE) for u in raw[:2]}
        state=dict(inventory=inventory)
        seen=set()
        for _ in range(4):
            selected=m.window(raw,state,state)
            self.assertEqual(selected[:2],raw[:2])
            self.assertEqual(len(set(selected)),m.LIMIT)
            seen.update(selected)
        self.assertEqual(seen,set(raw))
        self.assertEqual(m.window(raw[-1:],state,state),raw[-1:])


class Rotation(TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.search_intelligence import social_members as m
        self.m=m
        self.path=Path(self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-')))/'fixture.sqlite3'
        self.rows={('Test '+str(i)+' e. V.',PLACE):'https://verein-'+str(i)+'.de/' for i in range(12)}
        self.clock=self.enterContext(patch.object(daily,'now',return_value=m.datetime(2026,12,31,8).astimezone()))
        self.enterContext(patch.object(daily,'directory'))
        self.enterContext(patch.object(daily,'members',return_value=self.rows))
        self.ba=self.enterContext(patch.object(daily,'market'))
        self.land=self.enterContext(patch.object(daily,'refresh'))
        self.called=[]
        def read(s,seed,*args,**kwargs):
            self.called.append(seed)
            if len(self.called)==1:
                raise m.Blocked('robots disallow')
            return None,{},len(self.called)%2==0,0
        self.enterContext(patch.object(m,'check',side_effect=read))

    def batch(self,minutes=0):
        import sqlite3
        from contextlib import closing
        from threading import Event
        self.clock.return_value+=self.m.timedelta(minutes=minutes)
        with closing(sqlite3.connect(self.path)) as c:
            status=daily.cycle(c,Event())
            self.view=daily.project(c,[])
            return status

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_blocked_priority_lead_does_not_displace_independent_discovery(self):
        eligible,_,order,_,_=self.m.plan(self.rows,{},str(self.clock.return_value.date()))
        links={order[-1]:['X'],order[-2]:['Y']}
        with patch.object(self.m,'sensor_links',return_value=links):
            first=self.batch()
            self.assertEqual(self.called,[eligible[order[-2]],eligible[order[0]]])
            self.assertEqual([r['ba_refs'] for r in first['member_runs']],[['Y'],[]])
            self.assertEqual(len(first['errors']),1)
            self.batch(6)
            self.assertEqual(self.called[2:],[eligible[order[1]],eligible[order[-1]]])
        self.assertEqual(self.m.schedule(['due'],order,[],links,1,(8,8)),['due',order[-2]])
        self.assertEqual(self.m.schedule(['due'],order,[],links,2,(8,7)),['due',order[0]])
        self.assertEqual(self.m.schedule([],order,[],links,1,(1,7)),[order[-2]])

    def test_distinct_volume_respects_stable_ties_due_and_delayed_retries(self):
        fresh=['single','left','right','many']
        links={'single':['x']*7,'left':['a','b'],'right':['c','d'],'many':['e','f','g']}
        schedule=self.m.schedule
        self.assertEqual(schedule([],fresh,[],links,1,(8,8)),['many','left'])
        self.assertEqual(schedule([],fresh[:-1],[],links,1,(8,8)),['left','right'])
        self.assertEqual(schedule(['due'],fresh,[],links,1,(8,8)),['due','many'])
        self.assertEqual(schedule(['d1','d2'],fresh,[],links,1,(8,8)),['d1','d2'])
        self.assertEqual(schedule([],fresh,['retry'],links,3,(8,8)),['retry','many'])
        self.assertEqual(schedule([],fresh+['ordinary'],['retry'],links,3,(8,8)),['retry','ordinary'])
        self.assertEqual(schedule([],fresh,[],links,1,(0,8)),[])
        self.assertEqual(fresh,['single','left','right','many'])

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_ranked_blocked_first_visit_is_not_replayed_on_reopen(self):
        eligible,_,order,_,_=self.m.plan(self.rows,{},str(self.clock.return_value.date()))
        links={order[1]:['x'],order[-2]:['a','b'],order[-1]:['c','d','e']}
        with patch.object(self.m,'sensor_links',return_value=links):
            first=self.batch()
            self.assertEqual(self.called,[eligible[order[-1]],eligible[order[0]]])
            self.assertEqual(first['member_queue'],order[1:-1])
            self.assertEqual([r['ba_refs'] for r in first['member_runs']],[['c','d','e'],[]])
            self.batch(6)
            self.assertEqual(self.called[2:],[eligible[order[2]],eligible[order[-2]]])
            self.assertEqual(self.called.count(eligible[order[-1]]),1)

    def test_robots_status_is_distinct_from_content_type(self):
        codes=iter(('404','200'))
        def read(s,seed,*args,**kwargs):
            s.attempts.append((seed[2],'robots'))
            raise self.m.Blocked('unexpected response '+next(codes))
        with patch.object(self.m,'check',side_effect=read):
            result=self.batch()
        self.assertTrue(result['errors'][0].endswith('Robots-Prüfung · HTTP 404'))
        self.assertTrue(result['errors'][1].endswith('Robots-Prüfung · HTTP 200 · unzulässiger Inhaltstyp'))
        self.assertEqual(self.view['coverage']['blocked'],2)

    def test_redirect_stops_show_the_actual_request_stage(self):
        stages=iter(('robots','page'))
        def read(s,seed,*args,**kwargs):
            s.attempts.append((seed[2],next(stages)))
            raise self.m.Blocked('redirect denied')
        with patch.object(self.m,'check',side_effect=read):
            self.batch()
        errors={source['error'] for source in self.view['sources']}
        self.assertEqual(errors,{'Robots-Prüfung · Weiterleitung nicht freigegeben',
                                 'Seitenprüfung · Weiterleitung nicht freigegeben'})
        self.assertFalse(any(s['registered'] or s['due'] or s['delta'] for s in self.view['sources']))

    def test_diversify_only_inside_newly_observed_independent_pool(self):
        m=self.m
        eligible,_,order,_,_=m.plan(self.rows,{},str(self.clock.return_value.date()))
        linked=order[2]
        blocked={k:dict(status='rot') for k in order[:4]}
        runs=[dict(id=k,reused=False) for k in blocked]
        fresh=order[4:]
        links={fresh[2]:['BA']}
        with patch.object(daily.research,'choose_local',return_value=1) as choose:
            targets=fresh[:2]
            status=dict(member_runs=runs,model=[])
            m.diversify(targets,fresh,links,eligible,blocked,status)
            self.assertEqual(targets,[fresh[0],fresh[3]])
            self.assertEqual(choose.call_args.args[1],[eligible[fresh[i]][0] for i in (1,3,4,5)])
            self.assertTrue(status['model'][0]['changed'])
            for pair in (['due','second'],[fresh[0],fresh[2]],['due'],[]):
                m.diversify(pair,fresh,links,eligible,blocked,dict(member_runs=runs,model=[]))
            m.diversify(fresh[:2],fresh,links,eligible,blocked,status)
            blocked[linked]['status']='gelb'
            m.diversify(fresh[:2],fresh,links,eligible,blocked,dict(member_runs=runs,model=[]))
            choose.assert_called_once()
            blocked[linked]['status']='rot'
            choose.return_value='https://unobserved.invalid/'
            targets=fresh[:2]
            m.diversify(targets,fresh,links,eligible,blocked,dict(member_runs=runs,model=[]))
            self.assertEqual(targets,fresh[:2])

    def test_persist_and_rotate_after_reopen_and_rollover(self):
        self.rows.update({('Test '+str(i)+' e. V.',PLACE):'https://verein-'+str(i)+'.de/' for i in range(12,24)})
        first=self.batch()
        self.assertEqual((first['pending'],len(self.called)),(22,2))
        self.assertTrue(first['resume_at'])
        self.assertIsNone(self.batch(4))
        self.assertNotIn('member_queue',self.view)
        self.assertEqual(self.view['coverage'],dict(unseen=22,blocked=1,checked=1,excluded=0,registered=0,open=0))
        remainder=first['member_queue']
        for n in range(2,11):
            batch=self.batch(6)
            self.assertEqual((batch['batches'],batch['pending']),(n,24-2*n))
        self.assertTrue(batch['member_baseline'])
        self.assertEqual(batch['new_members'],0)
        self.assertIsNone(batch['resume_at'])
        self.assertIsNone(self.batch(20))
        self.assertEqual(len(set(self.called)),20)
        self.assertEqual(batch['member_usage'],dict(reserved=20,remaining=0,limit=20,discovery=20,recheck=0))
        self.assertEqual([self.m.key_for(x) for x in self.called[2:]],remainder[:18])
        self.ba.assert_not_called()
        self.land.assert_called_once()
        self.assertEqual(self.view['coverage']['open'],9)
        day2=self.batch(1440)
        self.assertEqual([self.m.key_for(x) for x in self.called[-2:]],remainder[18:20])
        self.ba.assert_not_called()
        self.assertEqual(day2['pending'],12)
        self.batch(6)
        self.assertEqual(self.called.count(self.called[0]),1)
        self.assertEqual(self.called.count(self.called[1]),2)

    def test_blocked_host_stays_out_after_directory_alias_change(self):
        self.batch()
        name,place,h=self.called[0]
        del self.rows[name,place]
        self.rows['Anderer Name e. V.',place]=h
        self.batch(1440)
        hint,=[r for r in self.view['hints'] if r['employer']=='Anderer Name e. V.']
        self.assertEqual((hint['stage'],hint['due']),('blocked',None))
        self.assertEqual(sum(x[2]==h for x in self.called),1)

    def test_queue_never_authorizes_a_missing_link(self):
        first=self.batch()
        k=first['member_queue'][0]
        seed,=[s for s in self.m.prospective(self.rows) if self.m.key_for(s)==k]
        del self.rows[seed[:2]]
        result=self.batch(6)
        self.assertNotIn(seed,self.called)
        self.assertNotIn(k,result['member_queue'])
        self.assertEqual(self.view['coverage']['excluded'],1)

    def test_registered_precede_discovery_and_overflow_remains_due(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.path)) as c:
            daily.setup(c)
            c.execute('CREATE TABLE preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
            self.rows.update({('Test '+str(i)+' e. V.',PLACE):'https://verein-'+str(i)+'.de/' for i in range(12,24)})
            known=self.m.prospective(self.rows)[:22]
            for i,seed in enumerate(known):
                prev=self.m.merge(seed,{},f'2026-12-29T{i:02}:00:00+01:00')
                prev['recipe']=dict(version=1,imprint=seed[2]+'impressum/',entry=seed[2]+'jobs/',board=seed[2]+'jobs/')
                c.execute('INSERT INTO preview_member VALUES (?,?)',(self.m.key_for(seed),json.dumps(prev)))
            c.commit()
        first=self.batch()
        self.assertEqual(first['member_due'],20)
        for n in range(18,0,-2):
            follow=self.batch(6)
            self.assertEqual(follow['member_due'],n)
        self.assertEqual(self.called,known[:20])
        self.assertEqual(follow['member_usage']['recheck'],20)
        self.assertIsNone(follow['resume_at'])
        self.assertEqual((follow['member_waiting'],follow['pending']),(2,4))
        self.assertIsNone(self.batch(10))
        self.batch(1440)
        self.assertEqual(self.called[20:],known[20:])
        self.assertNotIn(self.called[0],self.called[20:])

    def test_land_not_extended_and_directory_stop_ends_followups(self):
        self.rows.update({('Test '+str(i)+' e. V.',PLACE):'https://verein-'+str(i)+'.de/' for i in range(12,25)})
        with patch.object(daily,'due_land',return_value=['due']):
            self.batch()
            for _ in range(4):
                self.batch(6)
            self.assertEqual(self.land.call_count,4)
            with patch.object(daily,'directory',side_effect=self.m.Blocked('directory policy')) as denied:
                last=self.batch(6)
                self.assertTrue(last['member_stopped'])
                self.assertIsNone(last['resume_at'])
                self.assertIsNone(self.batch(6))
                denied.assert_called_once()
        self.assertEqual(len(self.called),10)

    def test_last_slot_shared_across_reopen_unknown_legacy_and_retry(self):
        import sqlite3
        from contextlib import closing
        self.batch()
        with closing(sqlite3.connect(self.path)) as c:
            for i in range(17):
                seed=(f'Prior {i} e. V.',PLACE,f'https://prior-{i}.de/')
                reserved=self.m.merge(seed,{},self.clock.return_value.isoformat(),error='interrupted')
                if i:
                    reserved['visit']='recheck'
                c.execute('INSERT INTO preview_member VALUES (?,?)',(self.m.key_for(seed),json.dumps(reserved)))
            c.commit()
        last=self.batch(6)
        self.assertEqual(last['member_usage'],dict(reserved=20,remaining=0,limit=20,discovery=3,recheck=16))
        self.assertEqual(len(self.called),3)
        self.assertIsNone(last['resume_at'])
        self.assertIsNone(self.batch(6))

    def test_renamed_nonblocked_host_has_only_one_visit_per_day(self):
        self.batch()
        name,place,home=self.called[1]
        del self.rows[name,place]
        self.rows['Anderer Verein e. V.',place]=home
        for _ in range(6):
            self.batch(6)
        self.assertEqual(sum(seed[2]==home for seed in self.called),1)

    def test_interrupt_followup_does_not_restart_market(self):
        import sqlite3
        from contextlib import closing
        first=self.batch()
        first.update(end=None,follow=True,phase='Mitglieder',batches=2)
        with closing(sqlite3.connect(self.path)) as c:
            c.execute('UPDATE daily_cycle SET summary=?',(json.dumps(first),))
            c.commit()
        third=self.batch(6)
        self.assertEqual(third['batches'],3)
        self.ba.assert_not_called()
        self.assertEqual(len(set(self.called)),4)

    def test_interruption_before_land_keeps_reserved_source(self):
        import sqlite3
        from contextlib import closing
        from threading import Event
        stop=Event()
        with closing(sqlite3.connect(self.path)) as c:
            original=daily.collect_members
            def pause(*args):
                original(*args)
                stop.set()
            with patch.object(daily,'collect_members',side_effect=pause):
                self.assertIsNone(daily.cycle(c,stop))
        self.assertEqual(len(self.called),2)
        self.ba.assert_not_called()
        self.land.assert_not_called()
        self.batch(1)
        self.assertEqual(len(self.called),2)
        self.land.assert_called_once()
        self.ba.assert_not_called()


class EmployerEvidence(TestCase):
    def setUp(self):
        from contextlib import closing
        from pathlib import Path
        import sqlite3
        from tempfile import TemporaryDirectory
        from src.search_intelligence import social_members as m, social_market as ba
        self.m,self.ba=m,ba
        tmp=self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-'))
        self.db=self.enterContext(closing(sqlite3.connect(Path(tmp)/'fixture.sqlite3')))
        self.stamp=m.datetime(2026,12,31,11).astimezone()
        self.enterContext(patch.object(daily,'now',return_value=self.stamp))
        self.rows={(NAME,PLACE):HOME}
        daily.setup(self.db)

    def lead(self,ref='A',*,name=NAME,town='Hannover',place='30165',when=None,extra=None):
        from src.search_intelligence.social_preview import save_review,save_ba_fields
        fields={'Arbeitsort-PLZ':place,'Angebot':'Arbeit',**(extra or {})}
        signal=self.ba.Signal(name,TITLE,town,sensor_fields=tuple(fields.items()))
        stamp=(when or self.stamp).isoformat()
        save_review(self.db,'BA',ref,signal,stamp,self.ba.PENDING)
        save_ba_fields(self.db,ref,stamp,signal)

    def matches(self):
        return self.m.sensor_links(self.db,self.rows,self.stamp)

    def test_strict_legal_form_locality_and_reference_scoping(self):
        self.lead('one',name='Beispielverein e.V.')
        self.lead('two')
        self.lead('another',place='30159')
        self.lead('legal',name='Beispielverein gGmbH')
        self.lead('suffix',name='Beispielverein e. V. Stiftung')
        self.lead('similar',name='Beispiel Verein e. V.')
        self.lead('different',town='Lehrte',place='31275')
        self.lead('blank',place='')
        self.lead('multi',extra={'Mehrere Arbeitsorte':'Hannover'})
        self.lead('conflict',extra={'Sensorabgleich':'Widerspruch'})
        self.assertEqual(self.matches(),{self.m.key_for(SEED):['one','two']})
        self.assertNotEqual(self.m.legal_key('Maße e. V.'),self.m.legal_key('Masse e.V.'))

    def test_current_matching_stamps_only(self):
        self.lead('old',when=self.stamp-self.m.timedelta(days=1))
        self.lead('future',when=self.stamp+self.m.timedelta(minutes=1))
        self.lead('expired',extra={'Anzeigenende':'2026-12-30'})
        self.lead('early',extra={'Erstveröffentlichung':'2027-01-01'})
        self.lead('bad',extra={'Erstveröffentlichung':'unknown'})
        self.lead('other')
        self.db.execute("UPDATE ba_fields SET checked='other' WHERE ref='other'")
        self.lead('closed')
        self.db.execute("UPDATE social_reviews SET status='excluded' WHERE ref='closed'")
        self.assertEqual(self.matches(),{})

    def test_ambiguous_name_or_shared_domain_does_not_rank(self):
        self.lead()
        for name,place,url in [('Beispielverein e.V.','30159 Hannover','https://weiterer.de/'),
                               ('Anderer Verein e. V.',PLACE,HOME.rstrip('/'))]:
            self.rows[name,place]=url
            self.assertFalse(self.matches())
            self.assertFalse(self.m.plan(self.rows,{},str(TODAY))[2])
            del self.rows[name,place]

    def test_same_recipe_identity_on_another_host_cannot_register_twice(self):
        last=dict(seed=SEED,status='gelb',recipe={'version':1},attempt=self.stamp.isoformat())
        self.rows[NAME,PLACE]='https://neuer-verein.de/'
        eligible,_,fresh,_,_=self.m.plan(self.rows,{self.m.key_for(SEED):last},str(TODAY))
        self.assertFalse(eligible or fresh)
        self.assertFalse(self.m.plan({('Anderer Verein e. V.',PLACE):HOME},
                                     {self.m.key_for(SEED):last},str(TODAY))[2])

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_only_fresh_consistent_refs_influence_the_actual_linked_slot(self):
        from threading import Event
        rows={('Test '+str(i)+' e. V.',PLACE):'https://test-'+str(i)+'.de/' for i in range(6)}
        eligible,_,order,_,_=self.m.plan(rows,{},str(TODAY))
        first,frequent=eligible[order[0]],eligible[order[-1]]
        def market(*args):
            for _ in range(3):
                self.lead('once',name=first[0])
            self.lead('old',name=first[0],when=self.stamp-self.m.timedelta(days=1))
            self.lead('other',name=first[0],extra={'Sensorabgleich':'Widerspruch'})
            self.lead('wrong',name=first[0],place='30159')
            for ref in ('two','three'):
                self.lead(ref,name=frequent[0])
        with patch.object(daily,'market',side_effect=market),patch.object(daily,'refresh'),patch.object(
                daily,'members',return_value=rows),patch.object(daily,'directory'),patch.object(
                self.m,'check',return_value=(None,{},False,0)) as check:
            result=daily.cycle(self.db,Event())
        self.assertEqual([c.args[1] for c in check.call_args_list],[frequent,eligible[order[1]]])
        self.assertEqual((result['member_overlap'],result['member_refs']),(2,3))
        self.assertEqual([r['ba_refs'] for r in result['member_runs']],[['three','two'],[]])
        self.assertEqual(result['member_queue'][0],order[0])

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_observed_signal_changes_priority_but_is_never_a_vacancy_or_url(self):
        rows={('Test '+str(i)+' e. V.',PLACE):'https://test-'+str(i)+'.de/' for i in range(6)}
        eligible,_,order,_,_=self.m.plan(rows,{},str(TODAY))
        wanted=order[-1]
        def market(*args):
            self.lead('A',name=eligible[wanted][0])
            self.lead('B',name=eligible[wanted][0])
        from threading import Event
        with patch.object(daily,'market',side_effect=market),patch.object(daily,'refresh'),patch.object(
                daily,'members',return_value=rows),patch.object(daily,'directory'),patch.object(
                self.m,'check',return_value=(None,{},False,0)) as check:
            result=daily.cycle(self.db,Event())
            self.assertEqual(check.call_count,2)
            self.assertEqual(check.call_args_list[0].args[1],eligible[wanted])
        self.assertEqual((result['member_overlap'],result['member_refs']),(1,2))
        jobs=[]
        view=daily.project(self.db,jobs)
        src,=[s for s in view['sources'] if s['ba_refs']]
        self.assertEqual(src['ba_refs'],['A','B'])
        self.assertFalse(src['registered'] or jobs)
        self.assertEqual(sum(bool(h['ba_refs']) for h in view['hints']),1)

    def test_ba_alone_and_blocked_host_never_grant_access(self):
        self.lead()
        state=self.m.merge(SEED,{},self.stamp.isoformat(),error='access',blocked=True)
        self.db.execute('CREATE TABLE preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
        self.db.execute('INSERT INTO preview_member VALUES (?,?)',(self.m.key_for(SEED),json.dumps(state)))
        with patch.object(self.m,'Session') as transport:
            for rows in ({},self.rows):
                status=dict(verified=0,model=[],errors=[])
                self.m.refresh(self.db,rows,status)
                self.assertFalse(status['member_runs'])
            transport.assert_not_called()

    def test_shared_usage_still_prioritizes_due_rechecks(self):
        states={n:dict(visit='discovery',attempt=self.stamp.isoformat()) for n in range(8)}
        remaining=self.m.usage(states,str(TODAY))['remaining']
        self.assertEqual(remaining,12)
        limits=self.m.allocation(remaining,['a','b'])
        self.assertEqual(limits,(0,2))
        self.assertEqual(self.m.allocation(1,['a']),(0,1))
        self.assertEqual(self.m.allocation(2,['a']),(1,1))
        self.assertEqual(self.m.schedule(['a','b'],['c'],[],{'c':['1']},1,limits),['a','b'])
        self.assertEqual(self.m.schedule([],['a','b','c'],[],{'c':['1']},3,(8,8)),['a','b'])
