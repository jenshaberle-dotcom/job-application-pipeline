from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock
import sqlite3

from scripts.social_preview_server import handoff, selectable, token
from src.search_intelligence import social_handoff as h
from src.search_intelligence.social_discovery import discover, PORTAL, SITE
from src.search_intelligence.social_linked import save
from src.search_intelligence.social_preview import save_review, save_direct
from src.search_intelligence.social_direct import Evidence
import test_social_discovery


@patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
class HandoffTests(TestCase):
    def setUp(self):
        self.f = test_social_discovery.DiscoveryTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        root = self.enterContext(TemporaryDirectory())
        self.db = Path(root)/'test.db'
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.signal = self.f.signal
        self.reader = Mock()
        self.dns = self.enterContext(patch.object(h,'public_address',return_value='8.8.8.8'))

    def seed(self, days=0):
        ev, reason = discover(self.signal,'ref')
        stamp = (datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
        save_review(self.conn,'BA','ref',self.signal,stamp,reason)
        save(self.conn,'ref',stamp,ev)
        return self.row()

    def row(self):
        return h.issue(selectable(self.conn)[0],token)['job_readiness'][0]

    def test_native_original_requires_signed_current_evidence_and_public_target(self):
        from scripts import social_desktop as desktop
        now = datetime.now(timezone.utc)
        url = self.f.board+'42'
        save_direct(self.conn,'other',self.signal,self.f.board,
                    Evidence(url,'42',now.date(),now.date()+timedelta(days=3),'18','test',now))
        path = self.row()['actions']['original']
        with patch.object(desktop,'original',return_value='<h1>verified</h1>') as checked:
            for forged in (url, 'file:///local', 'javascript:void(0)', path+'x',
                           path.replace('/original/', '/ba/')):
                self.assertRaises(ValueError, desktop.native_handoff, self.db, forged)
            checked.assert_not_called()
            self.assertEqual(desktop.native_handoff(self.db,path),
                             dict(action='original', url=url, html=None))
            checked.assert_called_once_with(self.db,url)
            checked.return_value = None
            self.assertRaises(ValueError, desktop.native_handoff, self.db, path)
            checked.return_value = '<h1>verified</h1>'
            self.dns.side_effect = OSError('not public')
            self.assertRaises(OSError, desktop.native_handoff, self.db, path)

    def test_native_fallback_stays_ba(self):
        from scripts import social_desktop as desktop
        ref = '12345-12345678-S'
        save_review(self.conn,'BA',ref,self.signal,datetime.now(timezone.utc).isoformat(),'review')
        with patch.object(desktop,'original') as checked:
            result = desktop.native_handoff(self.db,self.row()['actions']['ba'])
            checked.assert_not_called()
            self.assertEqual(result['action'],'ba')
            self.assertTrue(result['url'].endswith('/'+ref))

    def test_ba_fallback_bound_to_current_selection(self):
        refs = ('12345-12345678-S', '12345-abc12345-S', '12345-abcde_1ab-2-S',
                '12345-12345678-1234-S', '12345-abcdef01_JB1234567-S')
        stamp = datetime.now(timezone.utc).isoformat()
        for ref in refs:
            save_review(self.conn, 'BA', ref, self.signal, stamp, 'review')
        jobs = h.issue(selectable(self.conn)[0], token)['job_readiness']
        self.assertEqual({job['ba_reference'] for job in jobs}, set(refs))
        for job in jobs:
            path = job['actions']['ba']
            self.assertNotIn('original', job['actions'])
            self.assertEqual(handoff(self.db, path, self.reader),
                             ('ba', h.discovery.SENSOR + job['ba_reference'], None))
            for bad in (path + '?url=https://other.de/', path.replace('/ba/', '/original/')):
                self.assertRaises(ValueError, handoff, self.db, bad, self.reader)
        self.conn.execute("UPDATE social_reviews SET checked='2021-01-01T00:00:00+00:00'")
        self.conn.commit()
        self.assertRaises(ValueError, handoff, self.db, path, self.reader)
        self.assertNotIn('ba', self.row()['actions'])
        self.reader.assert_not_called()

    def test_ba_expired_or_mismatched_recheck_does_not_renew_fallback(self):
        import json
        ref = '12345-12345678-S'
        url = h.discovery.SENSOR + ref
        for fields, allowed in (({}, True), ({'validThrough':'2001-02-03'}, False),
                                ({'validThrough':'invalid'}, False), ({'title':'Other'}, False)):
            job = dict(self.f.job, url=url, identifier=dict(name=self.signal.employer, value=ref))
            job.update(fields)
            self.f.pages[url] = '<script type="application/ld+json">' + json.dumps(
                dict(job, **{'@type':'JobPosting'})) + '</script>'
            ev, reason = discover(self.signal, ref)
            stamp = datetime.now(timezone.utc).isoformat()
            save_review(self.conn, 'BA', ref, self.signal, stamp, reason)
            save(self.conn, ref, stamp, ev)
            row = self.row()
            self.assertIn('recheck', row)
            self.assertEqual('ba' in row['actions'], allowed, fields)

    def test_expired_direct_no_ba_downgrade(self):
        now = datetime.now(timezone.utc)
        save_direct(self.conn, '12345-12345678-S', self.signal, self.f.board,
                    Evidence(self.f.board+'42','42',now.date()-timedelta(days=2),
                             now.date()-timedelta(days=1),'18','test',now))
        job = self.row()
        self.assertIn('recheck', job)
        self.assertFalse({'original','ba'} & job['actions'].keys())

    def test_ba_invalid_expired_or_verified(self):
        job = self.seed()
        for value in ('12345-12345678-S/other', 'https://other.de', '12345-abc%20-S',
                      '12345-1234567_../bad-S', '12345-abcdef-xyz-S'):
            self.assertNotIn('ba', h.destinations(dict(job, ba_reference=value)))
        job['ba_reference'] = '12345-12345678-S'
        job['research_state']['obstacle'] = h.discovery.EXPIRED
        self.assertNotIn('ba', h.destinations(job))
        job.update(source_url='https://jobs.example/detail/123', product_readiness_status='exact_match')
        for kind in ('employer', 'ats'):
            job['research_state'].update(kind=kind, verification=h.discovery.ORIGINAL, obstacle=None)
            self.assertEqual(h.destinations(job), {'original': job['source_url']})

    def test_blocked_child_parent_only(self):
        job = self.seed()
        self.assertEqual(job['research_state']['verification'],PORTAL)
        self.assertNotIn('original',job['actions'])
        self.f.urls.clear()
        self.assertEqual(handoff(self.db,job['actions']['portal'],self.reader),('portal',self.f.board,None))
        self.assertFalse(any('jobs.example' in x or 'wiby' in x for x in self.f.urls))
        self.reader.assert_not_called()

    def test_site_only_and_identity_change(self):
        self.f.hits=[]
        self.f.pages[self.f.site]=self.f.pages[self.f.site].split('<a href="/jobs')[0]
        job=self.seed()
        self.assertEqual(job['research_state']['verification'],SITE)
        path=job['actions']['website']
        self.assertEqual(handoff(self.db,path,self.reader)[1],self.f.site)
        self.f.pages[self.f.legal]='Different GmbH Hannover'
        self.assertRaises(ValueError,handoff,self.db,path,self.reader)

    def test_unbound_expired_and_mutation(self):
        path=self.seed()['actions']['portal']
        self.f.urls.clear()
        for bad in (path+'?url=https://other.de/',path.replace('portal','original'),'https://evil.de/'):
            self.assertRaises(ValueError,handoff,self.db,bad,self.reader)
        self.assertFalse(self.f.urls)
        self.conn.execute("UPDATE linked_routes SET data=replace(data,'anderer-name.de','evil.de')")
        self.conn.commit()
        self.assertRaises(ValueError,handoff,self.db,path,self.reader)
        self.assertRaises(ValueError,handoff,self.db,self.row()['actions']['portal'],self.reader)
        self.f.pages[self.f.legal]='Other'
        self.assertNotIn('portal',self.seed()['actions'])

    def test_expired_proof_hidden(self):
        self.assertEqual(self.seed(2)['actions'],{})

    def test_search_and_attribution(self):
        job=self.seed()
        self.f.urls.clear()
        self.assertNotIn('wiby',job['actions'])
        self.assertNotIn('search',job['actions'])
        self.assertEqual(job['public_query'],'Testfreunde GmbH Beratung Hannover')
        self.assertFalse(self.f.urls)

    def test_original_separate_and_revalidated(self):
        self.seed()
        now=datetime.now(timezone.utc)
        url=self.f.board+'42'
        save_direct(self.conn,'other',self.signal,self.f.board,
                    Evidence(url,'42',now.date(),now.date()+timedelta(days=3),'18','test',now))
        jobs=h.issue(selectable(self.conn)[0],token)['job_readiness']
        path,=[j['actions']['original'] for j in jobs if 'original' in j['actions']]
        self.reader.return_value=None
        self.assertRaises(ValueError,handoff,self.db,path,self.reader)
        self.reader.return_value='example'
        self.assertEqual(handoff(self.db,path,self.reader),('original',url,'example'))

    def test_competing_career_target_rejected(self):
        path=self.seed()['actions']['portal']
        self.f.pages[self.f.site]+='<a href="/karriere/">Karriere</a>'
        self.assertRaises(ValueError,handoff,self.db,path,self.reader)

    def test_browser_requires_navigation_gesture_and_native_rejects_http(self):
        from http.client import HTTPConnection
        from threading import Thread
        from scripts.social_preview_server import server
        path=self.seed()['actions']['portal']
        (self.db.parent/'assets').mkdir()
        self.f.urls.clear()
        for native in (False,True):
            with server(self.db.parent,self.db,native=native) as http:
                worker=Thread(target=http.serve_forever,daemon=True)
                worker.start()
                client=HTTPConnection('127.0.0.1',http.server_port,timeout=3)
                try:
                    headers={'Sec-Fetch-Mode':'navigate','Sec-Fetch-Site':'same-origin',
                             'Sec-Fetch-Dest':'document'}
                    if native:
                        headers['Sec-Fetch-User']='?1'
                    client.request('GET',path,headers=headers)
                    self.assertEqual(client.getresponse().status,403)
                    self.assertFalse(self.f.urls)
                    if not native:
                        headers['Sec-Fetch-User']='?1'
                        client.request('GET',path,headers=headers)
                        response=client.getresponse()
                        self.assertEqual(response.status,303)
                        self.assertEqual(response.getheader('Location'),self.f.board)
                        self.f.urls.clear()
                finally:
                    client.close()
                    http.shutdown()
                    worker.join()
        self.assertFalse(self.f.urls)

    def test_public_role_tokens(self):
        job = dict(self.seed(), company_name='Hilfe e.V.', note='privat')
        for title in ('„Beratung“ | 25,60 € (m/w/d)', 'Beratung (m/w/d)', 'Beratung/Betreuung: m/w/d',
                      'Beratung\t(m/w/d)', 'Beratung\u00a0für Familien'):
            job['title'] = title
            self.assertNotIn('search',h.destinations(job))
            self.assertTrue(job['public_query'].startswith('Hilfe e.V. Beratung '))
            self.assertNotIn('privat',job['public_query'])
            self.assertNotIn('/',job['public_query'])
        self.assertIn('für',job['public_query'])

    def test_sensitive_field_omitted_or_search_blocked(self):
        job = self.seed()
        for bad in ('a@b.de','https://example.org','example.org','0511/12 34 56',
                    'A\nB','A\r','A\u202eB','x'*181,'','  ',None):
            candidate = dict(job,title=bad)
            self.assertNotIn('search',h.destinations(candidate))
            self.assertEqual(candidate['public_query'],'Testfreunde GmbH Hannover')
            for key in ('company_name','city'):
                candidate = dict(job,**{key:bad})
                h.destinations(candidate)
                self.assertNotIn('public_query',candidate)

    def test_failed_revalidation_returns_retry_message_without_redirect_or_token(self):
        from http.client import HTTPConnection
        from threading import Thread
        from scripts.social_preview_server import server
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'assets').mkdir()
            with server(root,self.db) as http, patch('scripts.social_preview_server.handoff',
                    side_effect=ValueError('state index unavailable')):
                Thread(target=http.serve_forever,daemon=True).start()
                client=HTTPConnection('127.0.0.1',http.server_port,timeout=5)
                try:
                    path='/open/original/'+'a'*64+'/'+'b'*64
                    client.request('GET',path,headers={'Sec-Fetch-User':'?1',
                        'Sec-Fetch-Site':'same-origin','Sec-Fetch-Mode':'navigate','Sec-Fetch-Dest':'document'})
                    response=client.getresponse()
                    self.assertEqual(response.status,409)
                    self.assertIsNone(response.getheader('Location'))
                    self.assertEqual(response.getheader('Cache-Control'),'no-store')
                    self.assertEqual(response.read().decode(),
                                     'Quelle konnte nicht erneut bestätigt werden. Bitte später erneut prüfen.')
                finally:
                    client.close()
                    http.shutdown()
