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
