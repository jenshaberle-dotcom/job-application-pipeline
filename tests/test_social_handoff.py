from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock
import sqlite3

from scripts.social_preview_server import handoff, selectable, token
from src.search_intelligence import social_handoff as h
from src.search_intelligence.social_discovery import discover, PORTAL, SITE, WIBY
from src.search_intelligence.social_linked import save
from src.search_intelligence.social_preview import save_review, save_direct
from src.search_intelligence.social_direct import Evidence
import test_social_discovery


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
        self.assertEqual(handoff(self.db,job['actions']['wiby'],self.reader)[1],WIBY)
        self.assertEqual(handoff(self.db,job['actions']['search'],self.reader)[1],
                         h.SEARCH+'Testfreunde+GmbH+Beratung+Hannover')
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
            url = h.destinations(job)['search']
            self.assertTrue(url.startswith(h.SEARCH+'Hilfe+e.V.+Beratung+'))
            self.assertNotIn('privat',url)
            self.assertNotIn('/',job['public_query'])
        self.assertIn('f%C3%BCr',url)

    def test_sensitive_field_omitted_or_search_blocked(self):
        job = self.seed()
        for bad in ('a@b.de','https://example.org','example.org','0511/12 34 56',
                    'A\nB','A\r','A\u202eB','x'*181,'','  ',None):
            self.assertEqual(h.destinations(dict(job,title=bad))['search'],
                             h.SEARCH+'Testfreunde+GmbH+Hannover')
            for key in ('company_name','city'):
                self.assertNotIn('search',h.destinations(dict(job,**{key:bad})))
