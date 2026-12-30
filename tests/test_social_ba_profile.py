"""BA directory provenance is not website or vacancy verification."""
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote
import json

from src.search_intelligence import social_discovery as d, social_handoff as h
from src.search_intelligence.social_research import Signal, public_plan


class ProfileTests(TestCase):
    def setUp(self):
        self.signal = Signal('Beispielzentrum Nord', 'Beratung', 'Hannover')
        self.ba = d.SENSOR+'12345-12345678-S'
        self.key = 'A'*43+'='
        self.profile = d.PROFILE+self.key
        self.site = 'https://arbeit.example.de/'
        self.legal = self.site+'impressum/'
        self.board = self.site+'karriere/'
        self.org = {'@type':'Organization','name':self.signal.employer,
                    'sameAs':self.profile,'logo':d.LOGO+self.key}
        self.place = {'address':{'addressLocality':'Hannover'}}
        self.job = {'@type':'JobPosting','url':self.ba,'title':'Beratung',
                    'identifier':{'value':'12345-12345678-S','name':self.signal.employer},
                    'hiringOrganization':self.org,'jobLocation':self.place}
        self.home = '<a id="agdarstellung-websitelink-0" href="'+self.site+'">Homepage</a>'
        self.body = ('<h1 id="agdarstellung-heading">Unternehmensdarstellung: Beispielzentrum Nord</h1>'
                     '<a href="'+d.BACK+self.key+'__del__'+quote(self.signal.employer)+'">Jobs</a>'+self.home)
        self.pages = {
            self.profile:self.body,
            self.site:'Beispielzentrum Nord <a href="/impressum/">Impressum</a><a href="/karriere/">Jobs</a>',
            self.legal:'Beispielzentrum Nord Hannover',
            self.board:'Beispielzentrum Nord <a href="/impressum/">Impressum</a>',
        }
        self.urls = []
        self.policy = 'User-agent: *\nDisallow:'
        self.redirect = False

        def read(url,asset=None):
            self.urls.append(url)
            if asset=='robots':
                return url,self.policy if url.startswith('https://web.arbeitsagentur.de/') else 'User-agent: *\nDisallow:'
            if url==self.profile:
                return (url+'2' if self.redirect else url),self.pages[url]
            return url,'<link rel="canonical" href="'+url+'">'+self.pages[url]
        self.enterContext(patch.object(d.Reader,'read',side_effect=read))
        self.enterContext(patch.object(d.Session,'search',side_effect=AssertionError('external query')))
        self.enterContext(patch.object(d.social_research,'choose_local',side_effect=AssertionError('model')))

    def run_case(self, session=None, extra=''):
        self.pages[self.ba]='<script type="application/ld+json">'+json.dumps(self.job)+'</script>'+extra
        self.urls.clear()
        return d.discover(self.signal,'12345-12345678-S',session)[0]

    def test_label_free_organization_only_via_observed_profile(self):
        self.assertIsNone(public_plan(self.signal))
        session = d.Session()
        ev = self.run_case(session)
        self.assertEqual(ev['verification'],d.PORTAL)
        self.assertEqual(ev['disposition'],d.REVIEW)
        self.assertNotIn(self.key,json.dumps(ev))
        self.assertNotIn(self.profile,session.pages)
        self.assertNotIn(self.org['logo'],self.urls)
        self.assertIn(self.legal,self.urls)
        self.assertRaises(d.Blocked,session.page,self.profile)
        self.run_case(session)
        self.assertNotIn(self.profile,self.urls)

    def test_profile_never_overrides_an_observed_route(self):
        ev = self.run_case(extra='<a href="'+self.site+'">Start</a>')
        self.assertEqual(ev['verification'],d.PORTAL)
        self.assertNotIn(self.profile,self.urls)
        self.assertNotIn('profile_proof',ev)

    def test_directory_id_and_origin_checked_before_request(self):
        for bad in ['http://web.arbeitsagentur.de/','https://evil.de/',
                    self.profile+'?next=/','https://127.0.0.1/',d.PROFILE+'../other',
                    self.profile+'#x',self.profile.replace('=', '%3D')]:
            self.org['sameAs']=bad
            self.assertIsNone(self.run_case()['verification'])
            self.assertEqual(self.urls,['https://www.arbeitsagentur.de/robots.txt',self.ba])
        self.org.update(sameAs=self.profile,logo=d.LOGO+'B'*43+'=')
        self.assertIsNone(self.run_case()['verification'])
        self.assertNotIn(self.profile,self.urls)

    def test_no_bypass_of_policy_challenge_redirect_or_canonical(self):
        self.policy='User-agent: *\nDisallow: /'
        self.assertEqual(self.run_case()['obstacle'],d.RESTRICTED)
        self.assertNotIn(self.profile,self.urls)
        self.policy='User-agent: *\nDisallow:'
        self.redirect=True
        self.assertIsNone(self.run_case()['verification'])
        self.assertNotIn(self.site,self.urls)
        self.redirect=False
        self.pages[self.profile]=self.body+' captcha'
        self.assertEqual(self.run_case()['obstacle'],d.RESTRICTED)
        self.assertNotIn(self.site,self.urls)
        self.pages[self.profile]=self.body+'<link rel="canonical" href="https://other.de/">'
        self.assertIsNone(self.run_case()['verification'])
        self.assertNotIn(self.site,self.urls)

    def test_conflicting_identity_hidden_unsafe_and_competing_homepages(self):
        for body in (self.body.replace(self.key,'B'*43+'='),
                     self.body.replace('Beispielzentrum Nord','Fremd'),
                     self.body.replace('Beispielzentrum%20Nord','Fremd'),
                     self.body.replace(self.site,'http://arbeit.example.de/'),
                     self.body.replace(self.site,'https://127.0.0.1/'),
                     self.body.replace(self.site,self.site+'login/'),
                     self.body.replace(self.site,self.site+'?token=xxx'),
                     self.body.replace('agdarstellung-websitelink-0','ordinary'),
                     self.body.replace(self.home,'<script>'+self.home+'</script>'),
                     self.body.replace(self.home,self.home.replace('<a ','<a hidden ')),
                     self.body+self.home.replace(self.site,'https://andere.de/')):
            self.pages[self.profile]=body
            self.assertIsNone(self.run_case()['verification'])
            self.assertEqual(self.urls[-1],self.profile)

    def test_no_trust_without_imprint_and_town(self):
        for imprint in ('Beispielzentrum Nord Celle','Anderer Name Hannover'):
            self.pages[self.legal]=imprint
            ev=self.run_case()
            self.assertIsNone(ev['verification'])
            self.assertEqual(ev['profile_status'],'candidate')
            self.assertNotIn('entry',ev)

    def test_location_list_can_only_verify_parent(self):
        self.job['jobLocation']=[{'address':{'addressLocality':'Celle'}},self.place]
        self.pages[self.board]+='<a href="/karriere/123">Beratung</a>'
        ev=self.run_case()
        self.assertEqual(ev['verification'],d.PORTAL)
        self.assertNotIn(self.board+'123',self.urls)
        self.assertNotIn('original',ev)
        for locations in ([self.place,self.place],[],[{'address':{'addressLocality':'Celle'}}]):
            self.job['jobLocation']=locations
            self.assertEqual(self.run_case()['obstacle'],'AMBIGUOUS')
            self.assertNotIn(self.profile,self.urls)

    def test_parent_replay_rejects_changed_profile(self):
        ev=self.run_case()
        row={}
        d.project(row,'12345-12345678-S',datetime.now(timezone.utc).isoformat(),ev)
        context=(self.signal,'12345-12345678-S',row['parent_evidence'],d.PORTAL)
        h.validate_parent(context)
        new='B'*43+'='
        self.org.update(sameAs=d.PROFILE+new,logo=d.LOGO+new)
        self.pages[d.PROFILE+new]=self.body.replace(self.key,new)
        self.run_case()
        self.assertRaises(ValueError,h.validate_parent,context)
        ev['profile_proof']['home']='https://andere.de/'
        self.assertRaises(ValueError,d.project,{},'12345-12345678-S',datetime.now(timezone.utc).isoformat(),ev)

    def test_signed_original_rechecks_exact_profile_binding(self):
        import test_social_generic_original
        from scripts import social_preview_server as api
        from scripts.social_desktop import original
        case=test_social_generic_original.GenericOriginalTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        fixture=case.f

        def bind(key):
            case.job['hiringOrganization'].update(
                {'@type':'Organization','sameAs':d.PROFILE+key,'logo':d.LOGO+key})
            fixture.pages[fixture.ba]='<script type="application/ld+json">'+json.dumps(case.job)+'</script>'
            fixture.pages[d.PROFILE+key]=(self.body.replace(self.key,key)
                .replace('Beispielzentrum Nord',fixture.signal.employer)
                .replace(quote('Beispielzentrum Nord'),quote(fixture.signal.employer))
                .replace(self.site,fixture.site))

        bind(self.key)
        self.assertEqual(api.refresh_one(case.db,case.row()['recheck']),'verified')
        row=case.row()
        self.assertNotIn('wiby',row['actions'])
        self.assertNotIn(self.key,json.dumps(row))
        path=row['actions']['original']
        self.assertEqual(api.handoff(case.db,path,original)[1],case.link)
        bind('B'*43+'=')
        self.assertRaises(ValueError,api.handoff,case.db,path,original)


    def regional_fixture(self):
        self.signal = Signal(self.signal.employer,'Beratung Nord (m/w/d)','Hannover')
        self.job.update(title=self.signal.title,
                        jobLocation=[self.place,{'address':{'addressLocality':'Celle'}}],
                        description='Beispielzentrum Nord Hannover und Celle '+
                                    ' '.join('Aufgabe'+str(i) for i in range(100)))
        self.pages[self.legal] = ('<h1>Impressum</h1>Angaben gemäß §5 DDG<br>'
                                  'Beispielzentrum Nord<br>Hamburg')
        self.pages[self.site] = self.pages[self.site].replace('/karriere/','/jobs-karriere/')
        self.board = self.site+'jobs-karriere/'
        self.detail = self.site+'beratung-nord-m-w-d/'
        link = '<a href="/impressum/">Impressum</a>'
        self.pages[self.board] = ('Beispielzentrum Nord '+link+'<a href="'+self.detail+'">'
                                  +self.signal.title+'</a>')
        self.pages[self.detail] = '<h1>'+self.signal.title+'</h1>'+self.job['description']+link

    def test_multi_town_profile_supports_only_signed_portal_and_requires_replay(self):
        self.regional_fixture()
        ev = self.run_case()
        self.assertEqual(ev['verification'],d.PORTAL)
        self.assertEqual(ev['disposition'],d.REVIEW)
        self.assertEqual(ev['regional_proof']['towns'],2)
        row = {'title':self.signal.title}
        stamp = datetime.now(timezone.utc).isoformat()
        d.project(row,'12345-12345678-S',stamp,ev)
        self.assertNotIn('source_url',row)
        self.assertNotIn('linked_candidate',row)
        context=(self.signal,'12345-12345678-S',row['parent_evidence'],d.PORTAL)
        h.validate_parent(context)
        self.pages[self.detail]+=' bereits besetzt'
        self.assertRaises(ValueError,h.validate_parent,context)
        for bad in (dict(ev,disposition=d.ORIGINAL),dict(ev,location_list=False),
                    dict(ev,regional_proof=dict(ev['regional_proof'],detail='https://fremd.de/beratung-nord-m-w-d/'))):
            self.assertRaises(ValueError,d.project,dict(title=self.signal.title),'12345-12345678-S',stamp,bad)

    def test_imprint_operator_must_not_be_a_prefix_or_later_mention(self):
        self.regional_fixture()
        for other in ('Andere GmbH','Beispielzentrum Nord GmbH','Beispielzentrum Nord &amp; Co. KG'):
            self.pages[self.legal] = ('<h1>Impressum</h1>Angaben nach § 5 TMG<br>'+other+
                                      '<br>Beispielzentrum Nord Hannover')
            ev = self.run_case()
            self.assertEqual(ev['profile_gap'],'entity')
            self.assertIsNone(ev['verification'])
            self.assertNotIn(self.board,self.urls)

    def test_one_town_copy_competitor_frame_and_changed_title_are_insufficient(self):
        self.regional_fixture()
        for fragment,replacement in (('Celle','Lüneburg'),('Hannover','Lüneburg'),
                                     ('Beratung Nord','Beratung West'),('Aufgabe','Andere'),
                                     ('/impressum/','/anderes/impressum/'),
                                     ('</h1>','</h1><iframe src="https://other.de/"></iframe>')):
            with self.subTest(fragment=fragment),patch.dict(self.pages):
                self.pages[self.detail]=self.pages[self.detail].replace(fragment,replacement)
                self.assertIsNone(self.run_case()['verification'])
                self.assertNotIn('https://other.de/robots.txt',self.urls)
        self.pages[self.board]+='<a href="https://other.de/">Beratung Nord</a>'
        self.assertIsNone(self.run_case()['verification'])
        self.assertNotIn(self.detail,self.urls)

    def test_never_construct_or_follow_unknown_detail(self):
        self.regional_fixture()
        for replacement in ('https://other.de/beratung-nord-m-w-d/',self.site+'bewerben/',
                            self.detail+'?x=1',self.site+'beratung-nord-m-w-d/../login/',''):
            with patch.dict(self.pages):
                self.pages[self.board]=self.pages[self.board].replace(self.detail,replacement)
                self.assertIsNone(self.run_case()['verification'])
                self.assertEqual(self.urls[-1],self.board)


class NavigationTests(TestCase):
    host = 'https://portal.example.de'
    entry = host+'/impressum'
    final = entry+'/'

    def response(self, status, body='', locations=(), mime='text/html'):
        from email.message import Message
        from unittest.mock import Mock
        headers = Message()
        headers['Content-Type'] = mime
        for value in locations:
            headers['Location'] = value
        response = Mock(status=status, headers=headers)
        response.getheader.side_effect = headers.get
        response.read1.side_effect = [body.encode(),b'']
        return response

    def start(self, *responses, rule=''):
        from src.search_intelligence import social_transport as transport
        self.enterContext(patch.object(transport.time,'sleep'))
        self.tls = self.enterContext(patch.object(transport,'PinnedHTTPS'))
        self.tls.return_value.getresponse.side_effect = [
            self.response(200,'User-agent: *\nDisallow: '+rule,mime='text/plain'),*responses]
        return d.Session()

    def test_permanent_slash_gets_fresh_connection_and_canonical(self):
        for status,path in ((301,'impressum'),(308,'jobs-karriere')):
            with self.subTest(path=path):
                url = self.host+'/'+path
                target = url+'/'
                s = self.start(self.response(status,locations=[target if status==301 else '/'+path+'/']),
                               self.response(200,'<link rel="canonical" href="'+target+'">'))
                self.assertEqual(s.navigation(url).url,target)
                self.assertEqual(s.navigation(url).url,target)
                self.assertEqual([c.args[1] for c in self.tls.return_value.request.call_args_list],
                                 ['/robots.txt','/'+path,'/'+path+'/'])
                self.assertEqual(self.tls.call_count,3)
                self.assertEqual(s.reader.requests,3)
                self.assertEqual(s.reader.allowed,{target})
                self.assertNotIn(url,s.pages)

    def test_denied_slash_and_budget_do_not_issue_get(self):
        for rule in ('/impressum/',''):
            s = self.start(self.response(301,locations=[self.final]),rule=rule)
            if not rule:
                s.reader.requests = 12
            self.assertRaises(d.Blocked,s.navigation,self.entry)
            self.assertEqual(self.tls.call_count,2)
            self.assertEqual(s.blocked,bool(rule))

    def test_no_foreign_private_login_encoding_or_ambiguous_redirect(self):
        for target in ('http://portal.example.de/impressum/','//portal.example.de/impressum/',
                       'https://other.de/impressum/','https://127.0.0.1/impressum/',
                       'https://portal.example.de@other.de/impressum/',self.final+'?next=/',
                       '/login/','/bewerben/','/karriere/','/%69mpressum/','/a/../impressum/',
                       '/impressum/#','/impressum//',self.entry,None):
            with self.subTest(target=target):
                locations = [target] if target else [self.final,self.final]
                s = self.start(self.response(301,locations=locations))
                self.assertRaises(d.Blocked,s.navigation,self.entry)
                self.assertEqual(self.tls.call_count,2)

    def test_no_second_hop_challenge_or_canonical_mismatch(self):
        for end in (self.response(301,locations=[self.entry]),self.response(200,'captcha'),
                    self.response(200,'<link rel="canonical" href="'+self.entry+'">')):
            s = self.start(self.response(301,locations=[self.final]),end)
            self.assertRaises(d.Blocked,s.navigation,self.entry)
            self.assertEqual(self.tls.call_count,3)
            self.assertFalse(s.slashes)

    def test_default_page_and_temporary_redirect_remain_closed(self):
        for status in (301,302,307):
            s = self.start(self.response(status,locations=[self.final]))
            self.assertRaises(d.Blocked,s.page if status==301 else s.navigation,self.entry)
            self.assertEqual(self.tls.call_count,2)
