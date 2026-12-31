"""Negative matrix and integration with existing Preview verification, offline only."""
from contextlib import closing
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
    return {**sample(),HOME:response(document(header=BASE)),
            imprint:response(document(imprint,body=f'<h1>Impressum</h1>{NAME} · {PLACE}')),
            board:response(document(board,body='<h1>1 Stellenangebote</h1>'+links+
                                    f'<a href="{JOB}">{title}</a><p>In Hannover</p>')),
            JOB:response(document(JOB,body=f'<h1>{title}</h1>'+links+markup+
                                  'Wir suchen in Hannover. Bewerbungsfrist: 31.01.2027.'))}


def cycle(c,day,data):
    session=reader(data,day=day)
    session.reader=session
    stamp=members.datetime(day.year,day.month,day.day,10).astimezone()
    status=dict(model=[],verified=0,errors=[])
    with patch.object(members,'Session',return_value=session),patch.object(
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

    def test_isolation_from_shipped_code(self):
        root=Path(__file__).resolve().parents[1]
        sources=list((root/'src/search_intelligence').glob('social_*.py'))
        sources.extend(root/'scripts'/x for x in ('package_social.py','social_desktop.py','social_preview_server.py'))
        for src in sources:
            self.assertNotIn('preview_policy_pilot',src.read_text(encoding='utf-8'))
