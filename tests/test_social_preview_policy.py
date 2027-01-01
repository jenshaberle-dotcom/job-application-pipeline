"""Negative matrix and integration with existing Preview verification, offline only."""
from contextlib import closing, nullcontext
from tempfile import TemporaryDirectory
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from scripts import preview_policy_pilot as lab
from src.search_intelligence import social_members as members
from src.search_intelligence.social_transport import Blocked

DAY=date(2026,12,31)
HOST='www.beispielverein.de'
HOME='https://'+HOST+'/'
POLICY=HOME+'robots.txt'
DIRECT=b'User-agent: *\nDisallow: /privat/*\n'
BASE=f'<base href="{HOME}">'
LINKS='<a href="impressum/">Impressum</a><a href="/stellenangebote/">Stellenangebote</a>'


def response(body=b'',status=200,mime='text/html',locations=()):
    return lab.Reply(status,('93.184.216.34',),'93.184.216.34',HOST,True,mime,body,locations)


def document(url=HOME,header='',body=LINKS):
    return f'<html><head>{header}<link rel="canonical" href="{url}"></head><body>{body}</body></html>'.encode()


def review(url,day=DAY):
    role='robots' if 'robots.txt' in url else 'public-vacancy-read'
    return lab.Review(day,url,role,True)


def sample(policy=DIRECT):
    return {POLICY:response(policy,mime='text/plain'),HOME:response(document())}


def reader(data,terms=None,day=DAY):
    if terms is None:
        terms=tuple(review(url,day) for url in data)
    return lab.FixtureReader(HOME,day,terms,data)


NAME='Beispielverein e. V.'
PLACE='30165 Hannover'
JOB=HOME+'stellen/erzieher-gruppe-abc/'


def inventory():
    title='Erzieher (m/w/d)'
    imprint=HOME+'impressum/'
    board=HOME+'stellenangebote/'
    links=LINKS.replace('href="impressum/','href="/impressum/')
    address={'@type':'PostalAddress','postalCode':'30165','addressLocality':'Hannover','addressCountry':'DE'}
    posting={'@context':'https://schema.org','@type':'JobPosting','url':JOB,'title':title,
             'datePosted':'2026-12-21','validThrough':'2027-01-31',
             'hiringOrganization':{'@type':'Organization','name':NAME,'sameAs':HOME},
             'jobLocation':{'@type':'Place','address':address}}
    markup='<script type="application/ld+json">'+json.dumps(posting)+'</script>'
    return {**sample(),HOME:response(document(header=BASE,body=f"<h1>{NAME}</h1>"+LINKS)),
            imprint:response(document(imprint,body=f'<h1>Impressum</h1><address>{NAME} · {PLACE}</address>')),
            board:response(document(board,body='<h1>1 Stellenangebote</h1>'+links+
                                    f'<a href="{JOB}">{title}</a><p>In Hannover</p>')),
            JOB:response(document(JOB,body=f'<h1>{title}</h1>'+links+markup+
                                  'Wir suchen in Hannover. Bewerbungsfrist: 31.01.2027.'))}


SEED=(NAME,PLACE,HOME)
DIRECTORY={(NAME,PLACE):HOME}
DE=HOME+'de/'
LEGAL=HOME+'impressum/'
BOARD=HOME+'stellenangebote/'
SECOND=HOME+'stellen/erzieher-gruppe-xyz/'


def redirected(two=False,code=301):
    data=inventory()
    data[HOME]=response(status=code,locations=('/de/',))
    links=LINKS.replace('href="impressum/','href="/impressum/')
    data[DE]=response(document(DE,body=f'<h1>{NAME}</h1>'+links))
    data[LEGAL]=response(document(LEGAL,body=f'<h1>Impressum</h1><address>{NAME} · {PLACE}</address>'))
    if two:
        data[SECOND]=response(data[JOB].body.replace(JOB.encode(),SECOND.encode()))
        card=f'<a href="{SECOND}">Erzieher (m/w/d)</a><p>In Hannover</p>'.encode()
        data[BOARD]=response(data[BOARD].body.replace(b'1 Stellenangebote',b'2 Stellenangebote')
                             .replace(b'</body>',card+b'</body>'))
    return data


def cycle(c,day,data,*,pilot=False):
    session=reader(data,day=day)
    session.reader=session
    stamp=members.datetime(day.year,day.month,day.day,10).astimezone()
    status=dict(model=[],verified=0,errors=[])
    strict=members.observe

    def observe(s,url):
        # Test-only seam. Preserve the strict reparse at the actual destination.
        if url==HOME:
            verified=lab.bind_landing(s,SEED,DIRECTORY)
            url=verified.effective
        return strict(s,url)

    adapter=patch.object(members,'observe',observe) if pilot else nullcontext()
    with adapter,patch.object(members,'Session',return_value=session),patch.object(
            members,'BoardPage',lab.PilotPage),patch.object(members.daily,'now',return_value=stamp):
        members.daily.setup(c)
        with c:
            c.execute('INSERT OR REPLACE INTO directory_hint VALUES (?,?,?,?)',(NAME,PLACE,HOME,stamp.isoformat()))
        members.refresh(c,{(NAME,PLACE):HOME},status)
        jobs=[]
        view=members.daily.project(c,jobs)
        return status,view['sources'],jobs


class OfflineMatrix(TestCase):
    def setUp(self):
        for func in ('socket.create_connection','socket.getaddrinfo','socket.socket.connect',
                     'src.search_intelligence.social_research.choose_local'):
            self.enterContext(patch(func,side_effect=AssertionError('offline only')))

    def test_specific_agent_merges_groups_and_uses_wildcard_only_as_fallback(self):
        policy=b"""User-agent: *
Disallow: /
User-agent: JAP-Classic
User-agent: Another
Disallow: /jobs/
User-agent: jap-CLASSIC
Sitemap: https://example.invalid/file
Disallow: /verein/
"""
        for path in ('/jobs/x','/verein/x'):
            self.assertEqual(lab.evaluate(policy,path),lab.Decision('disallow',True))
        self.assertEqual(lab.evaluate(policy,'/Jobs/x'),lab.Decision('implicit',False))
        self.assertTrue(lab.evaluate(policy.replace(b'lass',b'other').replace(b'LASS',b'OTHER'),'/Jobs/x').veto)
        self.assertFalse(lab.evaluate(b'User-agent: Other\nDisallow: /','/').veto)
        self.assertFalse(lab.evaluate(b'User-agent: *\nDisallow:\n','/').veto)

    def test_normalized_octets_anchors_wildcards_and_comments(self):
        for rule,match,miss in [('/a*b$','/ab','/ab/c'),('/a*/b*/c$','/aa/bb/c','/a/b/cx'),
                                ('/Ä','/%C3%84rzte','/A'),('/%62','/buch','/Buch'),
                                ('/a%2Fb','/a%2fb','/a/b'),('/a%2A','/a*','/ax'),
                                ('/a%24','/a$','/a'),('/b','/%62','/a/b')]:
            with self.subTest(rule=rule):
                rules=('User-agent: *\r\nDisallow: '+rule+' # text\r\n').encode()
                self.assertTrue(lab.evaluate(rules,match).veto)
                self.assertFalse(lab.evaluate(rules,miss).veto)

    def test_precedence_is_distinct_from_local_veto(self):
        for raw,verdict in [(b'Allow: /a\nDisallow: /a','allow'),
                            (b'Allow: /a/b\nDisallow: /a','allow'),
                            (b'Allow: /a\nDisallow: /a/b','disallow')]:
            self.assertEqual(lab.evaluate(DIRECT+raw,'/a/b'),lab.Decision(verdict,True))
        self.assertEqual(lab.evaluate(DIRECT+b'Allow: /jobs','/jobs'),lab.Decision('allow',False))

    def test_unsupported_and_ambiguous_policy_does_not_enable_access(self):
        for body in (b'',b'\xff',b'Disallow: /',DIRECT+b'Crawl-delay: 1',DIRECT+b'Request-rate: 1/10',
                     DIRECT+b'Disallow: /x$y',DIRECT+b'User-agent: JAP-Classic/1',DIRECT+b'Unknown: yes',
                     DIRECT+b'Disallow: /%XX',DIRECT+b'Disallow: jobs',DIRECT+b'Sitemap: ',DIRECT+b'bad line'):
            r=reader(sample(body))
            self.assertRaises(Blocked,r.page,HOME)
            self.assertEqual(r.requests,1)
        self.assertEqual(lab.evaluate(DIRECT+b'Bad\nDisallow: /','/').protocol,'disallow')
        full=DIRECT+b'#'+b'a'*(512000-len(DIRECT)-1)
        self.assertFalse(lab.evaluate(full,'/').veto)
        self.assertRaises(Blocked,lab.evaluate,full+b'X','/')

    def test_unavailable_requires_separate_current_unique_review(self):
        for code in (404,410):
            data=sample()
            data[POLICY]=response(status=code)
            r=reader(data)
            self.assertEqual(r.page(HOME).url,HOME)
            self.assertEqual(r.decisions,[('missing',code)])
            for reviews in [(),(review(HOME,DAY-timedelta(days=1)),),(review(HOME),review(HOME)),
                            (replace(review(HOME),purpose='other'),),(replace(review(HOME),permitted=False),)]:
                r=reader(data,(review(POLICY),)+reviews)
                self.assertRaises(Blocked,r.page,HOME)
                self.assertEqual(r.requests,1)
            data[POLICY]=response(b'<form>login</form>',code)
            self.assertRaises(Blocked,reader(data).page,HOME)

    def test_denial_timeout_mime_and_server_errors_stop(self):
        for url in (POLICY,HOME):
            for code in (400,401,403,407,429,451,500,502,503,599):
                data=sample()
                data[url]=response(status=code)
                r=reader(data)
                self.assertRaises(Blocked,r.page,HOME)
                self.assertRaises(Blocked,r.page,HOME)
                self.assertEqual(r.requests,1 if url==POLICY else 2)
            for issue in (dict(elapsed=4.1),dict(elapsed=float('nan')),dict(mime='application/json'),
                          dict(body=b'captcha'),dict(body=b'X'*1000001)):
                data=sample()
                data[url]=replace(data[url],**issue)
                self.assertRaises(Blocked,reader(data).page,HOME)

    def test_single_hop_revalidates_policy_and_fresh_terms(self):
        for code in (301,302,307,308):
            target=HOME+'de/'
            data={**sample(),HOME:response(status=code,locations=('/de/',)),target:response(document(target))}
            r=reader(data)
            self.assertEqual(r.page(HOME).url,target)
            self.assertEqual((r.requests,len(r.decisions)),(3,2))
            self.assertGreaterEqual(r.clock,2)
            for case in ('no_terms','disallowed','wrong_canonical','second','login','timeout'):
                bad=data.copy()
                if case=='disallowed':
                    bad[POLICY]=response(DIRECT+b'Disallow: /de/$',mime='text/plain')
                if case=='wrong_canonical':
                    bad[target]=response(document())
                if case=='second':
                    bad[target]=response(status=301,locations=(HOME,))
                if case=='login':
                    bad[target]=response(document(target,body='Login required'))
                if case=='timeout':
                    bad[target]=replace(bad[target],elapsed=5)
                terms=tuple(review(x) for x in bad if case!='no_terms' or x!=target)
                r=reader(bad,terms)
                self.assertRaises(Blocked,r.page,HOME)
                self.assertEqual(r.requests,2 if case in ('no_terms','disallowed') else 3)

    def test_policy_redirect_is_not_general_page_authority(self):
        redirected=HOME+'robots/robots.txt'
        data={**sample(),POLICY:response(status=302,locations=(redirected,)),
              redirected:response(DIRECT,mime='text/plain')}
        self.assertEqual(reader(data).page(HOME).url,HOME)
        for failure in (response(b'User-agent: *\nDisallow: /',mime='text/plain'),
                        response(status=404),response(status=307,locations=(POLICY,))):
            r=reader({**data,redirected:failure})
            self.assertRaises(Blocked,r.page,HOME)
            self.assertEqual(r.requests,2)
        self.assertRaises(Blocked,lab.redirect,POLICY,('/de/',),True)

    def test_foreign_or_ambiguous_locations(self):
        for target in ('//attacker.de/de/', 'http://'+HOST+'/de/',HOME+'auth/',HOME+'login/',
                       HOME+'bewerben/','https://'+HOST+':443/de/','https://a@'+HOST+'/de/',
                       'https://other.de/de/','https://127.0.0.1/de/',HOME+'%64e/',HOME+'a/../de/',
                       HOME+'de/?token=a',HOME+'de/#',HOME+'de/?','/de/\\x','/de/\n','/de//',HOME):
            self.assertRaises(Blocked,lab.redirect,HOME,(target,),False)
        for headers in ((),('/de/','/de/')):
            self.assertRaises(Blocked,lab.redirect,HOME,headers,False)
        self.assertEqual(lab.redirect(HOME+'jobs',('/jobs/',),False),HOME+'jobs/')

    def test_dns_tls_peer_per_hop(self):
        target=HOME+'de/'
        src={**sample(),HOME:response(status=301,locations=(target,)),target:response(document(target))}
        for url in src:
            for bad in [dict(peer='1.1.1.1'),dict(tls_name='different.de'),dict(certificate_ok=False),
                        dict(answers=()),*(dict(answers=src[url].answers+(ip,)) for ip in (
                        '127.0.0.1','10.1.2.3','169.254.1.1','::1','::ffff:8.8.8.8','fc00::1','ff02::1'))]:
                r=reader({**src,url:replace(src[url],**bad)})
                self.assertRaises(Blocked,r.page,HOME)

    def test_self_base_is_only_inert_at_root(self):
        observed=reader({**sample(),HOME:response(document(header=BASE))}).page(HOME)
        self.assertEqual(observed.links,reader(sample()).page(HOME).links)
        self.assertEqual(len(observed.references),3)
        self.assertRaises(Blocked,members.BoardPage,HOME,document(header=BASE).decode())
        for header in (BASE*2,BASE.replace('href','target="a" href'),BASE.replace(HOME,HOME+'jobs/'),
                       BASE.replace(HOME,'https://other.de/'),BASE.replace(HOME,'/'),
                       BASE.replace(HOME,HOME[:-1]+'&#47;'),BASE+'<meta http-equiv=" Refresh " content="0">',
                       BASE+'<meta property="og:url" content="https://other.de/">',
                       BASE+f'<link rel="canonical" href="{HOME}">'):
            self.assertRaises(Blocked,reader({**sample(),HOME:response(document(header=header))}).page,HOME)
        for body in ('<iframe hidden></iframe>',BASE,'<input type=password>','Bitte anmelden',
                     '<script src="/captcha.js"></script>','<form></form>','<a href="/" href="/other">x</a>'):
            self.assertRaises(Blocked,reader({**sample(),HOME:response(document(header=BASE,body=body))}).page,HOME)

    def test_unobserved_destinations_and_shared_budget(self):
        r=reader(sample())
        self.assertRaises(Blocked,r.page,HOME+'jobs/')
        self.assertEqual(r.requests,0)
        for attr,spent in (('requests',14),('clock',40.0),('bytes_read',4_000_000)):
            r=reader(sample())
            setattr(r,attr,spent)
            self.assertRaises(Blocked,r.page,HOME)

    def test_unknown_forbidden_missing_and_unreachable_have_separate_evidence(self):
        for policy,stop in ((response(status=403),('RESTRICTED',403)),
                            (response(status=503),('UNREACHABLE',503)),
                            (None,('UNREACHABLE',None)),
                            (response(b'User-agent: *\nDisallow: /',mime='text/plain'),('DISALLOWED',None)),
                            (response(DIRECT+b'Crawl-delay: 3',mime='text/plain'),('POLICY_UNCERTAIN',None))):
            r=reader({**sample(),POLICY:policy})
            self.assertRaises(Blocked,r.page,HOME)
            self.assertEqual(r.stop,stop)
            self.assertFalse(r.missing)
        r=reader({**sample(),POLICY:response(status=410)},(review(POLICY),))
        self.assertRaises(Blocked,r.page,HOME)
        self.assertTrue(r.missing)
        self.assertEqual(r.requests,1)

    def test_unhandled_response_restrictions_stop_even_on_missing_and_redirect(self):
        for url in (POLICY,HOME):
            for status in (200,301,404,410):
                for name in ('Retry-After','WWW-Authenticate','X-Robots-Tag','Refresh'):
                    data=sample()
                    data[url]=replace(data[url],status=status,controls=((name,'1'),))
                    r=reader(data)
                    self.assertRaisesRegex(Blocked,'additional response constraints',r.page,HOME)
                    self.assertEqual(r.requests,1 if url==POLICY else 2)

    def test_redirect_does_not_substitute_canonical_identity_in_existing_recipe(self):
        data=inventory()
        target=HOME+'de/'
        data[HOME]=response(status=301,locations=('/de/',))
        data[target]=response(document(target,body=LINKS.replace('href="impressum/','href="/impressum/')))
        r=reader(data)
        self.assertEqual(r.page(HOME).url,target)
        with patch.object(members,'BoardPage',lab.PilotPage):
            self.assertRaises(Blocked,members.observe,r,HOME)
        self.assertEqual(r.requests,3)

    def test_policy_hop_or_missing_policy_cannot_substitute_for_a_verified_imprint(self):
        for code in (301,404,410):
            data=inventory()
            target=HOME+'robots/robots.txt'
            if code==301:
                data[target]=data[POLICY]
            data[POLICY]=response(status=code,locations=(target,) if code==301 else ())
            with patch.object(members,'BoardPage',lab.PilotPage):
                seed=(NAME,PLACE,HOME)
                route,proofs,full,total=members.check(reader(data),seed,DAY,[])
                self.assertTrue(route)
                self.assertEqual((len(proofs),full,total),(1,True,1))
                for wrong in ((NAME+' II',PLACE,HOME),(NAME,'30159 Hannover',HOME)):
                    self.assertRaisesRegex(ValueError,'imprint mismatch',members.check,reader(data),wrong,DAY,[])

    def test_intermediate_challenge_prevents_following_location(self):
        for url,path in [(HOME,'de/'),(POLICY,'robots/robots.txt')]:
            for content in (b'captcha',b'login required',b'<form action="/challenge">'):
                data={**sample(),url:response(content,301,locations=(HOME+path,))}
                data[HOME+path]=response(document(HOME+path)) if url==HOME else sample()[POLICY]
                r=reader(data)
                self.assertRaisesRegex(Blocked,'access barrier',r.page,HOME)
                self.assertEqual(r.requests,2 if url==HOME else 1)

    def test_registration_reuse_and_loss_of_access_keep_prior_inventory(self):
        with TemporaryDirectory(prefix='JAP-Social-QA-') as temp,closing(
                sqlite3.connect(Path(temp)/'fixture.sqlite3')) as c:
            for offset in (0,1):
                status,sources,jobs=cycle(c,DAY+timedelta(days=offset),inventory())
                self.assertEqual(status['errors'],[])
                self.assertEqual(status['verified'],1)
                self.assertEqual(status['model'],[])
                self.assertEqual(status['member_runs'][0]['reused'],bool(offset))
                source,=sources
                self.assertTrue(source['registered'])
                self.assertEqual((source['status'],source['count']),('grün',1))
                self.assertEqual(jobs[0]['source_url'],JOB)
            prior,=members.records(c).values()
            data=inventory()
            data[POLICY]=response(b'User-agent: *\nDisallow: /stellen/*',mime='text/plain')
            status,sources,jobs=cycle(c,DAY+timedelta(days=2),data)
            self.assertEqual(status['verified'],0)
            self.assertEqual(status['member_runs'][0]['requests'],4)
            state,=members.records(c).values()
            self.assertEqual((state['status'],state['delta']),('rot',None))
            self.assertEqual(state['inventory'],prior['inventory'])
            self.assertEqual(state['current'],{})
            self.assertEqual(jobs,[])

    def test_exact_permanent_root_rebinds_without_rewriting_document_or_seed(self):
        for code in (301,308):
            data=redirected(code=code)
            s=reader(data)
            proof=lab.bind_landing(s,SEED,DIRECTORY)
            self.assertEqual(proof,lab.Landing(SEED,HOME,code,DE,DE,LEGAL))
            self.assertEqual(s.requests,4)
            self.assertEqual(s.page(DE).source.encode(),data[DE].body)
            self.assertEqual(s.page(HOME).canonical_refs,[DE])
            self.assertRaises(Blocked,lab.bind_landing,s,SEED,DIRECTORY)
            # A receipt has no authority to authorize another observation.
            self.assertRaises(Blocked,lab.bind_landing,proof,SEED,DIRECTORY)

    def test_ambiguous_directory_or_different_tenant_stops_before_board(self):
        for rows in ({}, {SEED:HOME}, {SEED[:2]:None}, {**DIRECTORY,('Fremd e. V.',PLACE):HOME},
                     {**DIRECTORY,(NAME,'30159 Hannover'):'https://anderer-verein.de/'},
                     {(NAME,PLACE):'https://anderer-verein.de/'}):
            s=reader(redirected())
            self.assertRaises(Blocked,lab.bind_landing,s,SEED,rows)
            self.assertEqual(s.requests,0)
        for url,old,new in [
            (DE,NAME,'Beispielverein II e. V.'),(DE,'</h1>','</h1><h1>Fremd e. V.</h1>'),
            (DE,'/impressum/','https://fremd.de/impressum/'),
            (DE,'/stellenangebote/','/fremd/stellenangebote/'),
            (DE,'/stellenangebote/','https://jobs.beispielverein.de/stellenangebote/'),
            (DE,'<h1>','<h1 hidden>'),(LEGAL,'<body>','<body aria-hidden="true">'),
            (LEGAL,'</html>',''),(LEGAL,NAME,'Fremd e. V.'),(LEGAL,PLACE,'30159 Hannover'),
            (LEGAL,'</address>','</address><address>Fremd e. V.</address>'),
            (LEGAL,'</address>','</address> und Fremd e. V.')]:
            with self.subTest(target=url,change=new):
                data=redirected()
                data[url]=response(data[url].body.replace(old.encode(),new.encode()))
                s=reader(data)
                self.assertRaises(Blocked,lab.bind_landing,s,SEED,DIRECTORY)
                self.assertNotIn(BOARD,s.pages)
                self.assertTrue(s.stopped)
                self.assertRaises(Blocked,s.page,BOARD)

    def test_alias_needs_positive_identity_not_only_a_valid_transport(self):
        for case in ('temporary','missing','wrong_canonical','alternate','blocked','incomplete','wrong_og'):
            data=redirected()
            if case=='temporary':
                data[HOME]=response(status=302,locations=(DE,))
            elif case=='missing':
                data[POLICY]=response(status=404)
            elif case=='wrong_canonical':
                data[DE]=response(data[DE].body.replace(DE.encode(),HOME.encode()))
            elif case=='alternate':
                data[HOME]=response(status=301,locations=('/startseite/',))
                data[HOME+'startseite/']=response(document(HOME+'startseite/'))
            elif case=='blocked':
                data[POLICY]=response(DIRECT+b'Disallow: /de/$',mime='text/plain')
            elif case=='incomplete':
                data[HOME]=replace(data[HOME],complete=False)
            else:
                og=f'<meta property="og:url" content="{HOME}">'.encode()
                data[DE]=response(data[DE].body.replace(b'</head>',og+b'</head>'))
            s=reader(data)
            self.assertRaises(Blocked,lab.bind_landing,s,SEED,DIRECTORY)
            self.assertNotIn(BOARD,s.pages)

    def test_root_binding_cannot_confirm_wrong_job_or_mixed_board(self):
        for old,new in [(NAME,'Beispielverein II e. V.'),('"sameAs": "'+HOME,'"sameAs": "'+DE),
                        ('"postalCode": "30165"','"postalCode": "99999"'),
                        ('2027-01-31','2025-01-31'),(JOB,SECOND)]:
            with self.subTest(change=new),TemporaryDirectory(prefix='JAP-Social-QA-') as temp,closing(
                    sqlite3.connect(Path(temp)/'fixture.sqlite3')) as c:
                data=redirected()
                self.assertIn(old.encode(),data[JOB].body)
                data[JOB]=response(data[JOB].body.replace(old.encode(),new.encode()))
                status,sources,jobs=cycle(c,DAY,data,pilot=True)
                self.assertFalse(sources[0]['registered'])
                self.assertIsNone(sources[0]['delta'])
                self.assertEqual((status['verified'],jobs),(0,[]))

    def test_redirect_backend_reuse_and_inventory_requires_positive_full_snapshot(self):
        with TemporaryDirectory(prefix='JAP-Social-QA-') as temp,closing(
                sqlite3.connect(Path(temp)/'fixture.sqlite3')) as c,patch.object(
                    members.daily.research,'choose_local',side_effect=OSError('offline')):
            for step in range(5):
                data=redirected(two=step<4)
                if step==2:
                    data[BOARD]=response(data[BOARD].body.split(b'<a href="'+SECOND.encode())[0]+b'</body></html>')
                if step==3:
                    # Duplicate rows make the whole list ambiguous.
                    data[BOARD]=response(data[BOARD].body.replace(SECOND.encode(),JOB.encode()))
                status,sources,jobs=cycle(c,DAY+timedelta(days=step),data,pilot=True)
                source,=sources
                state,=members.records(c).values()
                self.assertTrue(source['registered'],status['errors'])
                self.assertEqual(state['seed'],list(SEED))
                self.assertEqual(state['recipe']['board'],BOARD)
                self.assertNotIn(DE,state['recipe'].values())
                self.assertEqual(status['member_runs'][0]['reused'],step>0)
                self.assertEqual(len(state['snapshot']),1 if step==4 else 2)
                if step<2:
                    self.assertEqual(len(jobs),2)
                    self.assertEqual(state['status'],'grün')
                    self.assertEqual(state['delta'],dict(baseline=step==0,added=0,changed=0,missing=0))
                    last=state['complete_at']
                elif step<4:
                    self.assertEqual(len(jobs),1 if step==2 else 0)
                    self.assertIsNone(state['delta'])
                    self.assertEqual(state['complete_at'],last)
                    self.assertEqual(len(state['inventory']),2)
                    self.assertNotEqual(state['status'],'grün')
                else:
                    self.assertEqual(state['delta'],dict(baseline=False,added=0,changed=0,missing=1))
                    self.assertEqual(len(jobs),1)
                    self.assertEqual(jobs[0]['source_url'],JOB)

    def test_incomplete_transfer_or_changed_tenant_preserves_snapshot_and_hold(self):
        for change in ('transfer','tenant','hop','forbidden'):
            with self.subTest(change=change),TemporaryDirectory(prefix='JAP-Social-QA-') as temp,closing(
                    sqlite3.connect(Path(temp)/'fixture.sqlite3')) as c,patch.object(
                        members.daily.research,'choose_local',side_effect=OSError('offline')):
                cycle(c,DAY,redirected(two=True),pilot=True)
                before,=members.records(c).values()
                data=redirected(two=True)
                if change=='transfer':
                    data[SECOND]=replace(data[SECOND],complete=False)
                elif change=='tenant':
                    data[LEGAL]=response(data[LEGAL].body.replace(NAME.encode(),b'Fremd e. V.'))
                elif change=='hop':
                    data[HOME]=response(status=301,locations=('https://other.de/de/',))
                else:
                    data[POLICY]=response(DIRECT+b'Disallow: /de/$',mime='text/plain')
                status,_,jobs=cycle(c,DAY+timedelta(days=1),data,pilot=True)
                after,=members.records(c).values()
                self.assertEqual(after['status'],'rot')
                self.assertEqual(jobs,[])
                self.assertEqual(len(after['snapshot']),2)
                for field in ('recipe','inventory','snapshot','complete_at','success'):
                    self.assertEqual(after[field],before[field])
                self.assertIsNone(after['delta'])
                status,_,_=cycle(c,DAY+timedelta(days=2),redirected(),pilot=True)
                self.assertEqual(status['member_runs'],[])

    def test_isolation_from_shipped_code(self):
        root=Path(__file__).resolve().parents[1]
        sources=list((root/'src/search_intelligence').glob('social_*.py'))
        sources.extend(root/'scripts'/x for x in ('package_social.py','social_desktop.py','social_preview_server.py'))
        for src in sources:
            self.assertNotIn('preview_policy_pilot',src.read_text(encoding='utf-8'))


class MemberWireBoundary(TestCase):
    """Exercise the daily entry point down to HTTP bytes. No network or model."""
    def setUp(self):
        import socket
        from threading import Event
        from src.search_intelligence import social_transport as transport
        from src.search_intelligence import social_daily as daily
        self.transport=transport
        self.stop=Event()
        self.clock=self.enterContext(patch.object(daily,'now'))
        self.enterContext(patch.object(daily,'market'))
        self.enterContext(patch.object(daily,'refresh'))
        self.enterContext(patch.object(daily.research,'choose_local',side_effect=AssertionError('no model')))
        self.enterContext(patch.object(transport.time,'sleep'))
        self.enterContext(patch.object(socket.socket,'connect',side_effect=AssertionError('no socket')))
        self.enterContext(patch.object(socket.socket,'connect_ex',side_effect=AssertionError('no socket')))
        self.dns=self.enterContext(patch.object(socket,'getaddrinfo',side_effect=self.lookup))
        self.connect=self.enterContext(patch.object(socket,'create_connection'))
        self.wrap=self.enterContext(patch('ssl.SSLContext.wrap_socket',autospec=True,side_effect=self.secure))
        self.ip='93.184.216.34'
        self.directory_host=transport.endpoint(transport.DIRECTORY).hostname
        self.fail_tls=False
        self.extra_dns=[]
        self.urls=[]
        self.framing={}

    def lookup(self,host,port,**options):
        self.assertIn(host,(HOST,self.directory_host))
        self.assertEqual(port,443)
        return [(2,1,6,'',(ip,port)) for ip in [self.ip,*self.extra_dns]]

    def secure(self,context,raw,*,server_hostname):
        from io import BytesIO
        from unittest.mock import Mock
        import ssl
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
        self.assertEqual(self.connect.call_args.args[0],(self.ip,443))
        self.assertEqual(self.dns.call_args.args[0],server_hostname)
        if self.fail_tls and server_hostname==HOST:
            raise ssl.SSLCertVerificationError('fixture')
        sock=Mock()
        def send(wire):
            method,path,http=wire.split(b'\r\n',1)[0].decode('ascii').split()
            self.assertEqual(method,'GET')
            self.assertIn(b'Host: '+server_hostname.encode()+b'\r\n',wire)
            self.assertNotIn(b'Authorization:',wire)
            self.assertNotIn(b'Cookie:',wire)
            url='https://'+server_hostname+path
            self.assertIn(url,self.pages)
            self.urls.append(url)
            reply=self.pages[url]
            head=[f'HTTP/1.1 {reply.status} Fixture',f'Content-Type: {reply.mime}',
                  'Content-Length: '+str(len(reply.body)+int(not reply.complete))]
            head.extend('Location: '+u for u in reply.locations)
            head.extend(f'{k}: {v}' for k,v in reply.controls)
            body=reply.body
            if url in self.framing:
                headers,body=self.framing[url]
                head=head[:2]+headers
            sock.makefile.return_value=BytesIO(('\r\n'.join(head)+'\r\n\r\n').encode()+body)
        sock.sendall.side_effect=send
        return sock

    def fixture(self,*,base=False):
        data=inventory()
        data[POLICY]=response(b'User-agent: *\nDisallow: /privat/',mime='text/plain')
        if not base:
            data[HOME]=response(document())
        directory=self.transport.DIRECTORY
        body=(f'<div class="memberOrg-art-info-name"><li>{NAME}</li><li>{PLACE}</li></div>'
              f'<div class="memberOrg-art-info-web"><a href="{HOME}">Web</a></div>')
        data[directory]=response(document(directory,body=body))
        data['https://'+self.directory_host+'/robots.txt']=data[POLICY]
        return data

    def run_day(self,data,*,offset=0,db=None,trial=False):
        self.urls.clear()
        self.pages=data
        day=DAY+timedelta(days=offset)
        self.clock.return_value=members.datetime(day.year,day.month,day.day,11).astimezone()
        if db is None:
            root=self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-'))
            db=self.enterContext(closing(sqlite3.connect(Path(root)/'fixture.sqlite3')))
        # The only proposed parser substitution exists inside this test. The
        # transport, policy checks, URL selection and inventory remain intact.
        adapter=patch.object(members,'BoardPage',lab.RootTrial(SEED)) if trial else nullcontext()
        with adapter:
            status=members.daily.cycle(db,self.stop)
            jobs=[]
            view=members.daily.project(db,jobs)
        source,=view['sources']
        self.assertEqual(status['member_batch'],1)
        self.assertEqual(status['model'],[])
        self.assertEqual(self.urls[1],self.transport.DIRECTORY)
        return db,source,jobs

    def test_wire_control_and_inert_base_are_distinct(self):
        _,source,jobs=self.run_day(self.fixture())
        self.assertEqual((source['status'],len(jobs)),('grün',1))
        self.assertEqual(self.urls[2:],[POLICY,HOME,LEGAL,BOARD,JOB])
        data=self.fixture(base=True)
        _,source,jobs=self.run_day(data)
        self.assertEqual((source['stop']['code'],jobs),('HTML_SELF_BASE',[]))
        self.assertEqual(self.urls[2:],[POLICY,HOME])
        db,source,jobs=self.run_day(data,trial=True)
        self.assertEqual([j['source_url'] for j in jobs],[JOB])
        self.assertTrue(source['delta']['baseline'])
        _,source,jobs=self.run_day(data,db=db,offset=1,trial=True)
        self.assertEqual(self.urls[2:],[POLICY,HOME,LEGAL,BOARD,JOB])
        self.assertEqual(source['delta'],dict(baseline=False,added=0,changed=0,missing=0))
        self.assertEqual(len(jobs),1)
        self.assertEqual(members.BoardPage.__module__,'src.search_intelligence.social_documents')

    def test_conflicting_allow_never_suppresses_veto_on_wire(self):
        for raw,stop in [('User-agent: *\nAllow: /\nDisallow: /',HOME),
                         ('User-agent: JAP-Classic\nAllow: /\n\nUser-agent: JAP-Classic\nDisallow: /impressum/',LEGAL),
                         ('User-agent: *\nAllow: /\nDisallow: /%73tellen/',JOB),
                         ('User-agent: *\nDisallow: /privat/*',HOME),
                         ('User-agent: *\nCrawl-delay: 10',HOME),
                         ('User-agent: *\nDisallow /',HOME)]:
            with self.subTest(policy=raw):
                data=self.fixture()
                data[POLICY]=response(raw.encode(),mime='text/plain')
                _,source,jobs=self.run_day(data)
                self.assertNotIn(stop,self.urls)
                self.assertEqual((source['status'],source['registered'],jobs),('rot',False,[]))

    def test_response_controls_and_truncated_body_are_not_permission(self):
        for url in (POLICY,HOME,JOB):
            for header in ('Retry-After','WWW-Authenticate','X-Robots-Tag','Refresh',None):
                with self.subTest(target=url,header=header):
                    data=self.fixture()
                    data[url]=replace(data[url],controls=((header,'1'),) if header else (),complete=bool(header))
                    _,source,jobs=self.run_day(data)
                    self.assertEqual(self.urls[-1],url)
                    self.assertEqual((source['status'],source['registered'],jobs),('rot',False,[]))

    def test_missing_policy_denials_and_redirects_stop_at_first_response(self):
        for code in (404,410,401,403,429,500,503,301,308):
            for url in (POLICY,HOME):
                with self.subTest(code=code,target=url):
                    data=self.fixture()
                    data[url]=replace(data[url],status=code,locations=('/de/',))
                    _,source,jobs=self.run_day(data,trial=True)
                    self.assertEqual(self.urls[-1],url)
                    self.assertEqual((source['status'],jobs),('rot',[]))

    def test_tls_failure_and_mixed_dns_stop_before_employer_request(self):
        self.fail_tls=True
        _,source,jobs=self.run_day(self.fixture(),trial=True)
        self.assertEqual((len(self.urls),jobs,source['registered']),(2,[],False))
        self.fail_tls=False
        original=self.lookup
        def mixed(host,port,**kwargs):
            self.extra_dns=['127.0.0.1'] if host==HOST else []
            return original(host,port,**kwargs)
        self.dns.side_effect=mixed
        _,source,jobs=self.run_day(self.fixture(),trial=True)
        self.assertEqual((len(self.urls),jobs,source['registered']),(2,[],False))


    def test_only_literal_self_base_in_isolated_parser_trial(self):
        for extra in (BASE,'<iframe src="/jobs/"></iframe>','<meta http-equiv="refresh" content="0">',
                      '<link rel="canonical" href="/other/">','<form action="/login"></form>',
                      '<span>CAPTCHA</span>','<base target="_blank">'):
            with self.subTest(extra=extra):
                data=self.fixture(base=True)
                data[HOME]=response(document(header=BASE+extra,body=f'<h1>{NAME}</h1>'+LINKS))
                _,source,jobs=self.run_day(data,trial=True)
                self.assertEqual(self.urls[2:],[POLICY,HOME])
                self.assertEqual((source['status'],jobs),('rot',[]))

    def test_live_guard_is_only_a_veto_and_checks_cached_policy_on_reopen(self):
        data=self.fixture()
        db,source,jobs=self.run_day(data)
        self.assertEqual(len(jobs),1)
        self.urls.clear()
        data[POLICY]=response(b'User-agent: *\nAllow: /\nDisallow: /stellen/',mime='text/plain')
        with self.assertRaises(Blocked):
            members.reopen(db,JOB,source['id'])
        self.assertEqual(self.urls[2:],[POLICY,HOME,LEGAL,BOARD])
        self.assertNotIn(JOB,self.urls)

    def test_partial_windows_never_form_a_complete_inventory_across_days(self):
        db,first,_=self.run_day(self.fixture())
        self.assertEqual(first['count'],1)
        data=self.fixture()
        old=data.pop(JOB)
        paths=[HOME+'stellen/erzieher-gruppe-'+letter+'/' for letter in 'abcdef']
        for u in paths:
            data[u]=response(old.body.replace(JOB.encode(),u.encode()))
        cards=''.join(f'<a href="{u}">Erzieher (m/w/d)</a><p>In Hannover</p>' for u in paths)
        data[BOARD]=response(document(BOARD,body='<h1>6 Stellenangebote</h1>'+
            LINKS.replace('href="impressum/','href="/impressum/')+cards))
        union=set()
        for offset in (1,2):
            _,source,jobs=self.run_day(data,db=db,offset=offset)
            visited=set(self.urls).intersection(paths)
            self.assertEqual((len(visited),source['seen'],source['inspected']),(5,6,5))
            self.assertEqual((source['status'],source['delta'],source['complete_at']),
                             ('gelb',None,first['complete_at']))
            self.assertEqual({j['source_url'] for j in jobs},visited)
            state=members.records(db)[first['id']]
            self.assertEqual([i['url'] for i in state['snapshot'].values()],[JOB])
            union.update(visited)
        self.assertEqual(union,set(paths))

    def test_only_unambiguous_response_framing_reaches_navigation(self):
        data=self.fixture()
        body=data[POLICY].body
        length='Content-Length: '+str(len(body))
        chunk=b'%x\r\n'%len(body)+body+b'\r\n0\r\n\r\n'
        transfer='Transfer-Encoding: chunked'
        for headers in ([],[length,length],[length,transfer],[transfer,'Trailer: X-Robots-Tag']):
            self.framing[POLICY]=(headers,chunk if transfer in headers else body)
            _,source,jobs=self.run_day(data)
            self.assertEqual(self.urls[2:],[POLICY])
            self.assertEqual((source['status'],jobs),('rot',[]))
        self.framing[POLICY]=([transfer],chunk)
        _,source,jobs=self.run_day(data)
        self.assertEqual((source['status'],len(jobs)),('grün',1))

    def test_self_base_never_trusts_browser_error_recovery_or_hidden_routes(self):
        original=self.fixture(base=True)[HOME].body.decode()
        for replacement in (
            original.replace(BASE,'<div>'+BASE+'</div>'),
            original.replace(BASE,'\u00a0'+BASE),
            original.replace('<head>','<head><head>'),
            original.replace('<body>','<body><body>'),
            original.replace('<body>','<body hidden>'),
            original.replace('</body>','</head></body>'),
            original.removesuffix('</body></html>'),
            original.replace('</html>','</html><div>more</div>'),
            original.replace(LINKS,'<template><template></template>'+LINKS+'</template>'),
            original.replace(LINKS,'<textarea>'+LINKS+'</textarea>'),
            original.replace(LINKS,'<a href="/test">'+LINKS+'</a>'),
            original.replace('href="impressum/','href="///impressum/'),
            original.replace('href="impressum/','href=" &#x2F;impressum/'),
            original.replace('href="impressum/','href="/%2e%2e/impressum/'),
            original.replace(BASE,BASE+f'<meta property="og:url" content="{HOME[:-1]}">'),
            original.replace(BASE,BASE+f'<meta property="og:url" content="{HOME}">'*2),
        ):
            with self.subTest(document=replacement):
                self.assertNotEqual(replacement,original)
                data=self.fixture(base=True)
                data[HOME]=response(replacement.encode())
                _,source,jobs=self.run_day(data,trial=True)
                self.assertEqual(self.urls[2:],[POLICY,HOME])
                self.assertEqual((source['status'],source['registered'],jobs),('rot',False,[]))

    def test_same_legal_entity_required_before_using_self_base_links(self):
        for url,old,new in ((HOME,NAME,'Anderer Verein e. V.'),(LEGAL,PLACE,'30159 Hannover'),
                            (LEGAL,'</body>','<address>Weitere GmbH</address></body>'),
                            (LEGAL,'<address>','<address hidden>')):
            with self.subTest(target=url,change=new):
                data=self.fixture(base=True)
                src=data[url].body
                self.assertIn(old.encode(),src)
                data[url]=response(src.replace(old.encode(),new.encode()))
                _,source,jobs=self.run_day(data,trial=True)
                self.assertEqual(self.urls[2:],[POLICY,HOME] if url==HOME else [POLICY,HOME,LEGAL])
                self.assertFalse(source['registered'] or jobs)

    def test_explicit_parent_equivalence_and_changed_imprint_keep_last_complete(self):
        data=self.fixture(base=True)
        plain=self.fixture()
        head=f'<title>Arbeit</title><meta property="og:url" content="{HOME}">'
        body=f'<h1>{NAME}</h1><nav>'+LINKS+'</nav>'
        plain[HOME]=response(document(header=head,body=body))
        data[HOME]=response(document(header=head+BASE,body=body))
        parent=members.BoardPage(HOME,plain[HOME].body.decode())
        candidate=lab.PilotPage(HOME,data[HOME].body.decode())
        for field in ('links','canonical_refs','canonicals','og','title','frames','jobs'):
            self.assertEqual(getattr(parent,field),getattr(candidate,field))
        _,baseline,initial=self.run_day(plain)
        calls=self.urls.copy()
        db,first,jobs=self.run_day(data,trial=True)
        self.assertEqual(calls,self.urls)
        self.assertEqual((baseline['delta'],initial),(first['delta'],jobs))
        _,again,_=self.run_day(data,trial=True,db=db,offset=1)
        self.assertEqual(calls,self.urls)
        self.assertFalse(again['delta']['baseline'])
        data[LEGAL]=response(data[LEGAL].body.replace(b'</body>',b'<address>Other</address></body>'))
        _,stopped,visible=self.run_day(data,trial=True,db=db,offset=2)
        self.assertEqual(self.urls[2:],[POLICY,HOME,LEGAL])
        self.assertEqual((stopped['status'],stopped['previous'],stopped['delta'],visible),('rot',1,None,[]))
        self.assertEqual(stopped['complete_at'],again['complete_at'])


class AlternativeIdentity(TestCase):
    """No Directory entry, network, model, schedule override or user database."""

    def setUp(self):
        from scripts import social_identity_replay as trial
        from src.search_intelligence import social_market as market, social_registry as reg
        from src.search_intelligence.social_preview import save_review, save_ba_fields
        self.trial = trial
        for func in ('socket.create_connection','socket.getaddrinfo','socket.socket.connect',
                     'src.search_intelligence.social_research.choose_local'):
            self.enterContext(patch(func,side_effect=AssertionError('offline only')))
        top = self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-'))
        db = self.db = self.enterContext(closing(sqlite3.connect(Path(top)/'fixture.sqlite3')))
        self.now = members.datetime(2026,12,31,13).astimezone()
        stamp = (self.now-timedelta(minutes=1)).isoformat()
        signal = market.Signal(NAME,'Handwerk','Hannover',
                               sensor_fields=(('Angebot','Arbeit'),('Arbeitsort-PLZ','30165')))
        self.ref = '12345-12345678-S'
        save_review(db,'BA',self.ref,signal,stamp,market.PENDING)
        save_ba_fields(db,self.ref,stamp,signal)
        self.pool = market.research_pool(db,{},self.now)
        g, = self.pool['groups']
        self.target = reg.lineage(g)
        self.version = reg.pool_version(self.pool)[0]
        self.key = reg.atlas_key(g)
        self.identifier = 'Amtsgericht Hannover VR 77881'
        self.witnesses = ()
        db.execute('BEGIN')
        for ch,role in [('overture','place'),('osm','operator'),('audit',None),('wikidata',None)]:
            rows = [(self.key,reg.host_key(HOME),HOME,'literal_local',role)] if role else []
            reg.ingest(db,self.pool,self.version,ch,stamp,rows)
            if role:
                row = db.execute('SELECT * FROM registry_'+ch).fetchone()
                self.witnesses += (trial.Witness(ch,trial.fingerprint(ch,row),(reg.digest(ch+'-upstream'),),
                                                 NAME,PLACE),)
        db.commit()
        self.read_only()
        self.data = inventory()
        self.data[HOME] = response(document(body=f'<h1>{NAME}</h1>'+LINKS))
        self.data[POLICY] = response(b'User-agent: *\nDisallow: /privat/',mime='text/plain')
        self.data[LEGAL] = response(document(LEGAL,body=f'<h1>Impressum</h1><address>{NAME} · {PLACE}</address>'
                                             f'<p>{self.identifier}</p>'))
        self.claim = trial.qualify(db,self.pool,self.target,self.witnesses,self.now)
        self.access = trial.Review(trial.review_subject(self.claim,self.identifier),self.identifier,self.now,'offline-public-vacancy-read-v1',
                                   tuple(review(u) for u in self.data))

    def read_only(self):
        self.db.execute('PRAGMA query_only=ON')
        self.db.execute('BEGIN')

    def run_trial(self, **changes):
        options = dict(db=self.db,pool=self.pool,target=self.target,witnesses=self.witnesses,
                       review=self.access,responses=self.data,now=self.now)
        return self.trial.replay(**{**options,**changes})

    def test_two_origins_exact_imprint_and_current_unrelated_role(self):
        self.assertFalse(self.db.execute("SELECT name FROM sqlite_master WHERE name='directory_hint'").fetchall())
        changes = self.db.total_changes
        for u in (JOB,BOARD):
            self.data[u] = replace(self.data[u],body=self.data[u].body.replace(b'Erzieher',b'Haustechniker'))
        result = self.run_trial()
        self.assertEqual((result['fixture_reads'],result['observed'],result['complete']),(5,1,True))
        self.assertFalse(result['registered'] or result['live_access'])
        self.assertNotIn(HOME,json.dumps(result))
        self.assertEqual(self.run_trial(previous=result['scope']),result)
        self.assertRaises(Blocked,self.run_trial,previous='a'*64)
        self.assertEqual(self.db.total_changes,changes)

    def test_no_implicit_access_and_no_dependent_or_changed_identity(self):
        a,b = self.witnesses
        with patch.object(lab.FixtureReader,'_read',side_effect=AssertionError('no document')):
            for w in ((),(a,),(a,a),(a,replace(b,observation=a.observation)),
                      (a,replace(b,ancestry=(a.observation,))),
                      (a,replace(b,ancestry=())),(a,replace(b,ancestry=b.ancestry+a.ancestry)),
                      (a,replace(b,channel='wikidata')),(a,replace(b,name='Fremd e. V.')),
                      (a,replace(b,place='30159 Hannover'))):
                self.assertRaises(Blocked,self.run_trial,witnesses=w)
            for rev in (None,replace(self.access,legal_id=self.identifier+'1'),
                        replace(self.access,legal_id=''),replace(self.access,evidence='b'*64),replace(self.access,purpose='anything'),
                        replace(self.access,reviewed_at=self.now-timedelta(minutes=2)),
                        replace(self.access,reviewed_at=self.now-timedelta(days=1)),
                        replace(self.access,terms=tuple(t for t in self.access.terms if t.url!=HOME))):
                self.assertRaises(Blocked,self.run_trial,review=rev)
            self.assertRaises(Blocked,self.run_trial,target='c'*64)
            self.assertRaises(Blocked,self.run_trial,now=self.now+timedelta(days=1))
            self.assertRaises(Blocked,self.run_trial,pool=dict(self.pool,invalid=1))

    def with_ba_profile(self):
        from urllib.parse import quote
        from src.search_intelligence import social_discovery as d, social_linked, social_registry as reg
        from src.search_intelligence.social_research import Signal
        key = 'A'*43+'='
        sensor,profile = d.SENSOR+self.ref,d.PROFILE+key
        job = dict(url=sensor, title='Handwerk', identifier=dict(name=NAME,value=self.ref),
                   hiringOrganization={'@type':'Organization','name':NAME,'sameAs':profile,'logo':d.LOGO+key},
                   jobLocation=dict(address=dict(postalCode='30165',addressCountry='DE',addressLocality='Hannover')),
                   **{'@context':'https://schema.org','@type':'JobPosting'})
        pages = {sensor:document(sensor,body='<script type="application/ld+json">'+json.dumps(job)+'</script>').decode(),
                 profile:f'<h1 id="agdarstellung-heading">Unternehmensdarstellung: {NAME}</h1>'
                         f'<a href="{d.BACK}{key}__del__{quote(NAME)}">Jobs</a>'
                         f'<a id="agdarstellung-websitelink-0" href="{HOME}">Homepage</a>'}
        session = d.Session(advisor=False)
        session.observation_only = True
        with patch.object(d.Reader,'read',side_effect=lambda u,asset=None:
                          (u,'User-agent: *\nDisallow:' if asset=='robots' else pages[u])):
            ev,_ = d.discover(Signal(NAME,'Handwerk','Hannover'),self.ref,session)
        self.assertEqual(ev['profile_status'],'candidate')
        self.assertIsNone(ev['verification'])
        stamp = (self.now-timedelta(minutes=1)).isoformat()
        self.db.rollback()
        self.db.execute('PRAGMA query_only=OFF')
        self.db.execute('DELETE FROM registry_overture')
        social_linked.save(self.db,self.ref,stamp,ev)
        self.read_only()
        record = social_linked.profile_record(self.ref,stamp,ev['profile_lineage'])
        return self.trial.Witness('ba_profile',self.trial.fingerprint('ba_profile',[(record,stamp)]),
                                  (reg.digest('independent-fixture-issuer'),),NAME,PLACE)

    def test_one_publisher_plus_independent_operator_requires_separate_legal_review(self):
        ba = self.with_ba_profile()
        operator = self.witnesses[1]
        witnesses = ba,operator
        claim = self.trial.qualify(self.db,self.pool,self.target,witnesses,self.now)
        self.assertEqual(claim.seed,SEED)
        self.assertFalse(hasattr(claim,'legal_id'))
        self.assertNotEqual(claim.evidence,self.claim.evidence)
        with patch.object(lab.FixtureReader,'_read',side_effect=AssertionError('no document')):
            self.assertRaises(Blocked,self.run_trial,witnesses=witnesses)
            self.assertRaises(Blocked,self.run_trial,witnesses=(ba,ba))
            self.assertRaises(Blocked,self.run_trial,witnesses=(ba,replace(operator,ancestry=ba.ancestry)))
            self.assertRaises(Blocked,self.run_trial,witnesses=(ba,replace(operator,channel='wikidata')))
        review = replace(self.access,evidence=self.trial.review_subject(claim,self.identifier))
        result = self.run_trial(witnesses=witnesses,review=review)
        self.assertEqual((result['observed'],result['fixture_reads']),(1,5))
        self.assertFalse(result['live_access'] or result['registered'])
        bad = replace(review,legal_id=self.identifier+'9',
                      evidence=self.trial.review_subject(claim,self.identifier+'9'))
        self.assertRaisesRegex(Blocked,'legal block',self.run_trial,witnesses=witnesses,review=bad)

    def test_ba_profile_cannot_override_prior_block_or_mutated_evidence(self):
        ba = self.with_ba_profile()
        witnesses = ba,self.witnesses[1]
        claim = self.trial.qualify(self.db,self.pool,self.target,witnesses,self.now)
        review = replace(self.access,evidence=self.trial.review_subject(claim,self.identifier))
        old = json.loads(self.db.execute('SELECT data FROM linked_routes').fetchone()[0])
        for change in (dict(obstacle='ACCESS_RESTRICTED'),dict(profile_record='1'*64),
                       dict(profile_proof=dict(old['profile_proof'],home='https://fremd.de/'))):
            self.db.rollback()
            self.db.execute('PRAGMA query_only=OFF')
            with self.db:
                self.db.execute('UPDATE linked_routes SET data=?',(json.dumps(dict(old,**change)),))
            self.read_only()
            with patch.object(lab.FixtureReader,'_read',side_effect=AssertionError('no document')):
                self.assertRaises(Blocked,self.run_trial,witnesses=witnesses,review=review)

    def test_changed_registry_rows_and_shared_domains_stop_before_reader(self):
        self.db.rollback()
        self.db.execute('PRAGMA query_only=OFF')
        with patch.object(lab.FixtureReader,'_read',side_effect=AssertionError('no document')):
            for sql in ("UPDATE registry_osm SET url='',relation='domain',grade='digest_only'",
                        "UPDATE registry_osm SET url='https://anderer-verein.de/'",
                        "UPDATE registry_osm SET grade='normalized_local'",
                        "DELETE FROM registry_osm",
                        "INSERT INTO registry_osm SELECT version,'other','other',domain,'','digest_only',"
                        "'domain',release,licence,observed FROM registry_osm"):
                self.db.execute(sql)
                self.db.execute('PRAGMA query_only=ON')
                self.assertRaises(Blocked,self.run_trial)
                self.db.rollback()
                self.db.execute('PRAGMA query_only=OFF')

    def test_current_snapshot_excludes_another_directory_owner(self):
        from src.search_intelligence import social_registry as reg, social_market as market
        self.db.rollback()
        self.db.execute('PRAGMA query_only=OFF')
        members.daily.setup(self.db)
        with self.db:
            self.db.execute("INSERT INTO directory_hint VALUES(?,?,?,?)",
                            ('Zweiter Verein e. V.',PLACE,HOME,self.now.isoformat()))
        with patch.object(members.daily,'now',return_value=self.now):
            updated = market.research_pool(self.db,members.daily.project(self.db,[]),self.now)
            with self.db:
                for source in ('osm','overture'):
                    self.db.execute(f'UPDATE registry_{source} SET version=?',(reg.pool_version(updated)[0],))
            self.read_only()
            with patch.object(lab.FixtureReader,'_read',side_effect=AssertionError('no document')):
                self.assertRaisesRegex(Blocked,'pool changed',self.run_trial)
                self.assertRaisesRegex(Blocked,'source conflict',self.run_trial,pool=updated)

    def test_no_current_detail_cannot_create_a_receipt(self):
        empty = response(document(BOARD,body='<h1>Stellenangebote</h1>'+LINKS.replace('impressum/', '/impressum/')+
                                  '<p>Aktuell keine Stellenangebote.</p>'))
        self.assertRaisesRegex(Blocked,'no current local proof',self.run_trial,responses={**self.data,BOARD:empty})
        self.assertRaises(Blocked,self.run_trial,responses={**self.data,JOB:response(status=404)})

    def test_redirect_denial_and_legal_or_delegation_conflict(self):
        for u,r in [(HOME,response(status=301,locations=('/de/',))),
                    (HOME,replace(self.data[HOME],locations=('/de/',))),
                    (POLICY,response(status=404,mime='text/plain')),
                    (POLICY,response(b'User-agent: *\nDisallow: /',mime='text/plain')),
                    (BOARD,response(status=403)),(JOB,response(status=429)),
                    (LEGAL,replace(self.data[LEGAL],certificate_ok=False))]:
            self.assertRaises(Blocked,self.run_trial,responses={**self.data,u:r})
        for u,old,new in [(LEGAL,NAME,'Fremd '+NAME),(LEGAL,PLACE,'30159 Hannover'),
                          (LEGAL,'<body>','<body hidden>'),
                          (LEGAL,'</body>','<address></address></body>'),
                          (LEGAL,self.identifier,self.identifier+'0'),(HOME,'/stellenangebote/','https://fremd.de/jobs/'),
                          (HOME,'</body>','<a href="/jobs/">Jobs</a></body>'),
                          (BOARD,'href="/impressum/"','href="/anderes/"'),
                          (JOB,'2027-01-31','2026-12-24'),(JOB,NAME,'Fremd e. V.')]:
            changed = replace(self.data[u],body=self.data[u].body.replace(old.encode(),new.encode()))
            self.assertNotEqual(changed,self.data[u])
            with self.subTest(page=u,field=old):
                self.assertRaises((Blocked,ValueError),self.run_trial,responses={**self.data,u:changed})
        for missing in (LEGAL,BOARD,JOB):
            terms = tuple(t for t in self.access.terms if t.url!=missing)
            self.assertRaises(Blocked,self.run_trial,review=replace(self.access,terms=terms))
