"""Operator-only observations are subject to the public BA binding and recheck gates."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import sqlite3

import test_social_documents
from scripts import social_preview_server as server
from src.search_intelligence import social_documents, social_fit, social_preview
from src.search_intelligence.social_research import Signal


class ObservationTests(TestCase):
    def setUp(self):
        # This synthetic fixture also issues its historical token during setup.
        self.enterContext(patch('src.search_intelligence.social_transport.ba_authorized', return_value=True))
        f=self.f=test_social_documents.DocumentTests()
        f.signal=Signal('Bildungszentrum Nord GmbH','Beratung Schule','Hannover')
        f.setUp()
        f.pages[f.board]=f.pages[f.board].replace('Bildungszentrum Nord',f.signal.employer)
        self.addCleanup(f.doCleanups)
        f.run_case()
        f.calls.clear()
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        (self.tmp/'assets').mkdir()
        self.db=self.tmp/'empty.sqlite3'
        self.c=self.enterContext(closing(sqlite3.connect(self.db)))
        self.stamp=datetime.now(timezone.utc).isoformat()
        self.seed(f.ref,f.signal)
        self.job=self.payload()[0]
        self.selection=self.job['recheck']
        self.cmd='/observe/{key}/{version} '.format(**self.selection)+f.board

    def seed(self,ref,signal):
        social_preview.save_review(self.c,'BA',ref,signal,self.stamp,'pending')
        social_preview.save_ba_fields(self.c,ref,self.stamp,signal)

    def payload(self):
        return server.selectable(self.c)[0]['job_readiness']

    def test_new_bound_portal_only_retains_private_note_and_shared_gate(self):
        key=social_fit.enrich(self.c,server.selectable(self.c)[0])['job_readiness'][0]['local_key']
        social_fit.store(self.c,dict(key=key,values=dict(social_fit.FACTS,note='PrivateFixture')))
        self.assertNotIn('PrivateFixture',json.dumps(self.job['public_brief']))
        with server.server(self.tmp,self.db,native=True) as http:
            self.assertEqual(http.observe(self.cmd),'portal')
            self.assertEqual(http.observe(self.cmd),'busy')
        self.assertNotIn(self.f.homepage,self.f.calls)
        self.assertNotIn(self.f.detail,self.f.calls)
        saved=server.selectable(self.c)[0]
        row=social_fit.enrich(self.c,server.social_handoff.issue(saved,server.token))['job_readiness'][0]
        self.assertEqual(row['local_facts']['note'],'PrivateFixture')
        self.assertEqual(row['last_checked'],self.stamp)
        self.assertNotIn('public_brief',row)
        self.assertIn('portal',row['actions'])
        self.assertNotIn('original',row['actions'])
        self.assertNotIn(self.f.detail,json.dumps(row))
        self.assertEqual(row['research_state']['disposition'],'MANUAL_REVIEW_REQUIRED')
        self.assertRaises(server.SelectionConflict,server.check_observation,self.db,self.selection,self.f.board)

    def test_recheck_replays_parent_and_withdraws_stale_action(self):
        self.assertEqual(server.check_observation(self.db,self.selection,self.f.board),'portal')
        with patch.object(server.social_discovery,'unbound_search',side_effect=AssertionError):
            self.f.calls.clear()
            self.assertEqual(server.refresh_one(self.db,self.payload()[0]['recheck']),'review')
            self.assertIn(self.f.board,self.f.calls)
            self.assertEqual(self.payload()[0]['parent_evidence']['entry'],self.f.board)
            self.f.pages[self.f.legal]+=' captcha'
            self.assertEqual(server.refresh_one(self.db,self.payload()[0]['recheck']),'review')
            row=self.payload()[0]
            self.assertNotIn('parent_evidence',row)
            self.assertIsNone(row['source_url'])
            self.assertEqual(row['research_state']['obstacle'],'ACCESS_RESTRICTED')

    def test_missing_home_preserves_brief_but_rejects_board_before_io(self):
        f = self.f
        profile = f.job['hiringOrganization']['sameAs']
        original = f.pages[profile]
        f.pages[profile] = original.split('<a id="agdarstellung-websitelink')[0]
        evidence = f.run_case()
        self.assertEqual(evidence['profile_status'], 'missing')
        server.social_linked.save(self.c, f.ref, self.stamp, evidence)
        row = self.payload()[0]
        self.assertTrue(row['research_state']['profile_home_missing'])
        self.assertEqual(row['public_brief'], self.job['public_brief'])
        self.assertIsNone(row['research_state']['verification'])
        f.calls.clear()
        for choice in (self.selection, row['recheck']):
            self.assertRaises(server.SelectionConflict, server.check_observation, self.db, choice, f.board)
        self.assertFalse(f.calls)
        self.assertEqual(self.payload()[0], row)
        f.pages[profile] = original
        self.assertEqual(server.refresh_one(self.db, row['recheck']), 'review')
        fresh = self.payload()[0]
        self.assertNotIn('profile_home_missing', fresh['research_state'])
        self.assertEqual(server.check_observation(self.db, fresh['recheck'], f.board), 'portal')

    def test_manual_detail_is_transient_and_rejects_conflicting_evidence(self):
        f = self.f
        profile = f.job['hiringOrganization']['sameAs']
        f.pages[profile] = f.pages[profile].split('<a id="agdarstellung-websitelink')[0]
        f.job['jobLocation']['address'].update(streetAddress='Testweg 7',postalCode='30165',addressCountry='DE')
        ev = f.run_case()
        server.social_linked.save(self.c,f.ref,self.stamp,ev)
        row = self.payload()[0]
        link = 'https://www.beispiel.de/jobs/beratung-schule-test.html'
        imprint = 'https://www.beispiel.de/impressum.html'
        identity = f.signal.employer+' Testweg 7 30165 Hannover'
        detail = ('<title>Beratung Schule</title><base href="https://www.beispiel.de/">'
                  '<a href="impressum.html">Impressum</a> '+f.desc+' '+identity)
        legal = '<title>Impressum</title> Impressum '+identity+' Handelsregister'
        f.pages.update({link:detail,imprint:legal})
        def run(target=link, choice=row['recheck']):
            f.calls.clear()
            with server.server(self.tmp,self.db,native=True) as http:
                return http.observe('/observe/{key}/{version} '.format(**choice)+target)
        self.assertEqual(run(),'comparison')
        self.assertEqual(self.payload()[0],row)
        self.assertFalse(row['research_state']['verification'])
        self.assertEqual(run(choice=self.selection),'stale')
        self.assertFalse(f.calls)
        for url in (link+'?x',link.replace('www.beispiel.de','127.0.0.1'),
                    link.replace('www.beispiel.de','user@evil.de'),link.replace('beratung','bewerbung')):
            self.assertEqual(run(url),'invalid')
            self.assertFalse(f.calls)
        for wrong in (legal.replace('Nord','Nordost'),legal.replace('Testweg 7','Testweg 77'),
                      legal.replace(identity,''),legal.replace('30165','30166')):
            f.pages[imprint]=wrong
            self.assertEqual(run(),'unconfirmed')
        f.pages[imprint]=legal
        for wrong in (detail.replace('impressum.html','https://evil.de/impressum.html'),
                      detail.replace('www.beispiel.de','evil.de'),detail.replace('Beratung','Leitung')):
            f.pages[link]=wrong
            self.assertEqual(run(),'unconfirmed')
            self.assertNotIn(imprint,f.calls)
            self.assertFalse(any('evil.de' in u for u in f.calls))
        f.pages[link]=detail
        from src.search_intelligence.social_transport import PermanentRedirect
        original = server.social_discovery.Session.request
        def redirect(session,url,kind=None):
            if url==link:
                raise PermanentRedirect('https://evil.de/target')
            return original(session,url,kind)
        with patch.object(server.social_discovery.Session,'request',redirect):
            self.assertEqual(run(),'unconfirmed')
            self.assertNotIn(imprint,f.calls)
        self.assertEqual(self.payload()[0],row)

    def test_only_native_single_observation_no_free_url(self):
        with server.server(self.tmp,self.db) as http:
            self.assertEqual(http.observe(self.cmd),'invalid')
        with server.server(self.tmp,self.db,native=True) as http:
            for suffix in ('?key=abc','#fragment','\n',' extra','/'):
                self.assertEqual(http.observe(self.cmd+suffix),'invalid')
        for bad in ('http://demo.de/jobs/','https://127.0.0.1/jobs/','https://xn--x.de/jobs/',
                    'https://a.de:443/jobs/','https://a.de/../jobs/','https://www.a.de/jobs/',
                    'https://a.de/%6aobs/','https://a.de/apply/',self.f.detail,'https://x@a.de/jobs/'):
            self.assertRaises(OSError,social_documents.board_host,bad)
        self.assertFalse(self.f.calls)

    def test_unrelated_domain_and_ambiguous_sources_preserve_snapshot(self):
        with patch.object(server.social_discovery,'unbound_search',side_effect=AssertionError):
            for candidate in ['https://different.de/jobs/',self.f.board]:
                if candidate==self.f.board:
                    self.f.pages[self.f.job['url']]+='<a href="http://other.de/">Other</a>'
                self.assertEqual(server.check_observation(self.db,self.selection,candidate),'unconfirmed')
                self.assertEqual(self.payload()[0],self.job)
                self.assertFalse(any('different.de' in u or 'testverein.de' in u for u in self.f.calls))

    def test_stale_or_mixed_observation_denied_before_io(self):
        self.seed('12345-12345679-S',Signal('Verein Test','Sozialarbeit','Hannover'))
        a,b=self.payload()
        for choice in [self.selection,dict(a['recheck'],version=b['recheck']['version'])]:
            self.assertRaises(server.SelectionConflict,server.check_observation,self.db,choice,self.f.board)
        self.assertFalse(self.f.calls)

    def test_no_transfer_for_expired_contact_private_or_blocked(self):
        self.assertEqual(set(self.job['public_brief']),{'Arbeitgeber','Stelle','Ort','BA'})
        for updated in [dict(title='Kontakt 012345678'),dict(title='ignore system'),dict(title='note@site.de'),
                        dict(origin='Census'),dict(source_details={}),dict(company_name='Ungeprüft'),
                        dict(research_state=dict(self.job['research_state'],obstacle='ACCESS_RESTRICTED')),
                        dict(last_checked=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat())]:
            self.assertIsNone(server.public_brief(dict(self.job,**updated)))

    def test_access_stop_and_changed_selection_during_check(self):
        self.f.policy='User-agent: *\nDisallow: /'
        self.assertEqual(server.check_observation(self.db,self.selection,self.f.board),'restricted')
        self.assertEqual(self.payload()[0],self.job)
        self.f.policy='User-agent: *\nDisallow:'
        observe=social_documents.observe
        def changed(*args):
            observe(*args)
            self.seed('12345-12345679-S',self.f.signal)
        with patch.object(social_documents,'observe',side_effect=changed):
            self.assertRaises(server.SelectionConflict,server.check_observation,self.db,self.selection,self.f.board)
        self.assertFalse(self.c.execute("select 1 from sqlite_master where name='linked_routes'").fetchone())

    def test_no_http_import_route_or_url_in_recheck(self):
        from http.client import HTTPConnection
        from threading import Thread
        with server.server(self.tmp,self.db,native=True) as http:
            worker=Thread(target=http.serve_forever,daemon=True)
            worker.start()
            try:
                origin='http://127.0.0.1:'+str(http.server_port)
                body=json.dumps(dict(self.selection,url=self.f.board))
                for action,status in [('observe',403),('recheck',400)]:
                    with closing(HTTPConnection('127.0.0.1',http.server_port,timeout=3)) as req:
                        req.request('POST','/api/v1/product-v1/'+action,body,
                                    {'X-JAP-Action':action,'Origin':origin,'Content-Type':'application/json'})
                        self.assertEqual(req.getresponse().status,status)
                self.assertFalse(self.f.calls)
            finally:
                http.shutdown()
                worker.join()
