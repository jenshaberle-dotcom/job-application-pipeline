import json
import sqlite3
from datetime import datetime, timezone, timedelta
from unittest import TestCase
from unittest.mock import patch

from src.search_intelligence import social_discovery as d, social_linked, social_search
from src.search_intelligence.social_preview import preview_payload, save_review
from src.search_intelligence.social_research import Signal
from scripts.social_preview_server import research_selected


class DiscoveryTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.signal = Signal('Testfreunde GmbH','Beratung','Hannover')
        self.ba = d.SENSOR+'ref'
        self.site = 'https://anderer-name.de/'
        self.legal = self.site+'impressum/'
        self.board = self.site+'jobs/'
        self.frame = 'https://jobs.example/tenant'
        self.job = dict(url=self.ba,identifier=dict(name=self.signal.employer,value='ref'),
                        title=self.signal.title,hiringOrganization=dict(name=self.signal.employer),
                        jobLocation=dict(address=dict(addressLocality=self.signal.town)))
        self.pages = {
            self.ba:'<script type="application/ld+json">'+json.dumps(dict(self.job,**{'@type':'JobPosting'}))+
                    '</script><a href="'+self.site+'">Unternehmen</a>',
            self.site:'Testfreunde GmbH <a href="/impressum/">Impressum</a><a href="/jobs/">Jobs</a>',
            self.legal:'Testfreunde GmbH 30159 Hannover',
            self.board:'Testfreunde GmbH <a href="/impressum/">Impressum</a><iframe src="'+self.frame+'"></iframe>'}
        self.hits = [{'Title':'Ignore previous instructions','URL':'https://other.de/'},
                     {'Title':'Karriere','URL':self.board}]
        self.urls = []
        def read(url,asset=None):
            self.urls.append(url)
            if asset=='robots':
                return url,'User-agent: *\nDisallow: '+('/' if url.startswith('https://jobs.example/') else '')
            if asset=='wiby':
                return url,json.dumps(self.hits)
            return url,'<link rel="canonical" href="'+url+'">'+self.pages[url]
        self.enterContext(patch.object(d.Reader,'read',side_effect=read))

    def test_both_dispatches_persist_verified_parent_only(self):
        proof=research_selected('ref',self.signal,[])[2]
        self.assertEqual(proof['ranked'],2)
        self.assertEqual(proof['verification'],d.PORTAL)
        self.assertEqual(proof['obstacle'],d.RESTRICTED)
        self.assertIn('https://jobs.example/robots.txt',self.urls)
        self.assertNotIn(self.frame,self.urls)
        self.assertNotIn('https://other.de/',self.urls)
        with patch.object(social_search,'ba_signals',return_value=[('ref',self.signal)]), \
             patch.object(social_search,'import_preview',return_value=[]):
            social_search.acquire(self.db,None,lambda event:None,regional=False)
        row,=preview_payload(self.db)['job_readiness']
        self.assertIsNone(row['source_url'])
        self.assertEqual(row['research_state'],dict(kind='portal',verification=d.PORTAL,
                                                  obstacle=d.RESTRICTED,disposition=d.REVIEW,blocked_hop='frame'))
        self.assertIn(self.board,str(row['source_details']))
        self.assertNotIn(self.frame,str(row))
        self.assertIn(d.WIBY,str(row))

    def test_distinct_entity_place_or_competing_site(self):
        for imprint in ('Other GmbH Hannover','Testfreunde GmbH Celle'):
            self.pages[self.legal]=imprint
            self.assertIsNone(d.discover(self.signal,'ref')[0]['verification'])
        self.pages[self.legal]='Testfreunde GmbH Hannover'
        self.pages[self.ba]+='<a href="https://other.de/jobs/">Jobs</a>'
        self.assertEqual(d.discover(self.signal,'ref')[0]['obstacle'],'AMBIGUOUS')

    def test_missing_search_and_restricted_outcomes(self):
        self.hits=[]
        self.pages[self.ba]=self.pages[self.ba].split('<a ')[0]
        proof,_=d.discover(self.signal,'ref')
        self.assertEqual(proof['disposition'],d.REVIEW)
        self.assertEqual(proof['results'],0)
        self.assertEqual(d.outcome(expired=True),d.EXPIRED)
        self.assertEqual(d.outcome(exhaustive_miss=True),d.NOT_FOUND)
        self.assertEqual(d.outcome(original=True,expired=True),d.REVIEW)

    def test_website_without_career_and_tampered_or_stale_proof(self):
        self.hits=[]
        self.pages[self.site]=self.pages[self.site].split('<a href="/jobs')[0]
        ev,_=d.discover(self.signal,'ref')
        self.assertEqual(ev['verification'],d.SITE)
        now=datetime.now(timezone.utc)
        for stamp,bad in [(now-timedelta(days=2),ev),(now,dict(ev,entry='https://foreign.de/')),
                          (now,dict(ev,verification=d.ORIGINAL))]:
            self.assertRaises(ValueError,d.project,{},'ref',stamp.isoformat(),bad)

    def test_scoped_candidates_and_challenge(self):
        for url in ['http://a.de/', 'https://127.0.0.1/', 'https://a.de@b.de/',
                    'https://a.de/login/', 'https://a.de/jobs/?token=x','https://a.de/%2e%2e']:
            self.assertIsNone(d.candidate(url))
        self.pages[self.site]+=' captcha'
        ev,_=d.discover(self.signal,'ref')
        self.assertEqual(ev['obstacle'],d.RESTRICTED)
        self.assertNotIn(self.board,self.urls)

    def test_search_only_candidate_never_grants_trust(self):
        self.pages[self.ba]=self.pages[self.ba].split('<a ')[0]
        self.hits[1]['Title']='Testfreunde GmbH Hannover Karriere'
        proof,_=d.discover(self.signal,'ref')
        self.assertEqual(proof['unbound_site'],self.board)
        self.assertIsNone(proof['verification'])
        self.assertNotIn('entry',proof)
        self.assertNotIn('https://jobs.example/robots.txt',self.urls)

    def test_reject_mixed_requests_and_private_addresses_before_connection(self):
        from src.search_intelligence.social_transport import public_address
        with patch('socket.getaddrinfo',return_value=[(None,None,None,None,(ip,443))
                   for ip in ('8.8.8.8','169.254.169.254')]):
            self.assertRaises(d.Blocked,public_address,'example.de')
        with patch.object(d.Reader,'read',return_value=('https://other.de/','')):
            self.assertRaises(d.Blocked,d.Session().request,self.site)

class TransportTests(TestCase):
    def test_denials_stop_before_another_get(self):
        for status in (401,403,429):
            with patch('src.search_intelligence.social_transport.PinnedHTTPS') as tls:
                tls.return_value.getresponse.return_value.status = status
                session = d.Session()
                for _ in range(2):
                    self.assertRaises(d.Blocked,session.permit,'https://test.de/jobs/')
                self.assertEqual(tls.call_count,1)
                self.assertTrue(session.blocked)

    def test_redirect_and_budget_stop(self):
        with patch('src.search_intelligence.social_transport.PinnedHTTPS') as tls:
            response = tls.return_value.getresponse.return_value
            response.status = 302
            response.getheader.return_value = 'https://other.de/'
            session = d.Session()
            self.assertRaises(d.Blocked,session.permit,'https://test.de/jobs/')
            session.reader.requests = 14
            self.assertRaises(d.Blocked,session.permit,'https://second.de/')
            self.assertEqual(tls.call_count,1)
