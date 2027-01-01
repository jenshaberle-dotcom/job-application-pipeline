"""Offline generic BA -> employer HTML -> signed original regression."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import test_social_discovery
from scripts import social_preview_server as api
from scripts.social_desktop import original
from src.search_intelligence import social_discovery as d, social_handoff as hand, social_search


@patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
class GenericOriginalTests(TestCase):
    def setUp(self):
        f = self.f = test_social_discovery.DiscoveryTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.hits = []
        self.db = Path(self.enterContext(TemporaryDirectory())) / 'test.db'
        now = datetime.now(timezone.utc)
        self.limit = (now.date()+timedelta(days=10)).strftime('%d.%m.%Y')
        end = (now.date()+timedelta(days=90)).strftime('%d.%m.%Y')
        self.text = ('Vollzeit befristet bis zum '+end+' wöchentlich 38 Stunden '
                     'Entgeltgruppe E 9 Bewerbung bis zum '+self.limit+' Ihre Aufgaben '+
                     ' '.join('wort'+str(n) for n in range(120)))
        self.job = dict(f.job, description=self.text, employmentType=['TEMPORARY','FULL_TIME'],
                        datePosted=now.date().isoformat(), **{'@type':'JobPosting'})
        self.job['jobLocation']['address']['postalCode'] = '30159'
        self.seed()
        self.link = f.board+'berater*in'
        f.pages[f.board] = f.pages[f.board].split('<iframe')[0]+'<a href="'+self.link+'">Beratung</a>'
        f.pages[self.link] = '<h1>Beratung</h1> Testfreunde GmbH Standort 30159 Hannover '+self.text
        with closing(sqlite3.connect(self.db)) as c:
            api.save_review(c,'BA','ref',f.signal,now.isoformat(),'offen')
        self.enterContext(patch.object(hand,'public_address',return_value='8.8.8.8'))

    def seed(self):
        f = self.f
        f.pages[f.ba] = ('<script type="application/ld+json">'+json.dumps(self.job)
                         +'</script><a href="'+f.site+'">Unternehmen</a>')

    def row(self):
        with closing(sqlite3.connect(self.db)) as c:
            return hand.issue(api.selectable(c)[0],api.token)['job_readiness'][0]

    def test_signed_reopen_revalidates_source(self):
        self.assertEqual(api.refresh_one(self.db,self.row()['recheck']),'verified')
        job = self.row()
        self.assertEqual(job['source_url'],self.link)
        self.assertEqual(job['research_state']['verification'],d.ORIGINAL)
        self.assertEqual(list(job['actions']),['original'])
        path = job['actions']['original']
        self.f.urls.clear()
        action,url,body = api.handoff(self.db,path,original)
        self.assertEqual((action,url),('original',self.link))
        self.assertIn('Beratung',body)
        self.assertIn(self.f.legal,self.f.urls)
        self.assertFalse(any('wiby' in u for u in self.f.urls))
        self.f.pages[self.link] += ' bereits besetzt'
        self.assertRaises(ValueError,api.handoff,self.db,path,original)
        self.assertEqual(api.refresh_one(self.db,job['recheck']),'review')
        self.assertNotIn('original',self.row()['actions'])
        self.assertRaises(ValueError,api.handoff,self.db,path,original)

    def test_acquisition_encoded_star_exact_only(self):
        f = self.f
        encoded = self.link.replace('*','%2A')
        f.pages[f.board] = f.pages[f.board].replace(self.link,encoded)
        f.pages[encoded] = f.pages.pop(self.link)
        with patch.object(social_search,'ba_signals',return_value=[('ref',f.signal)]), \
             patch.object(social_search,'import_preview',return_value=[]):
            result = social_search.acquire(f.db,None,lambda event:None,regional=False)
        self.assertEqual(result['verified'],1)
        self.assertNotIn(self.link,f.urls)
        self.assertIn(encoded,f.urls)

    def test_no_fetch_for_other_authority_or_unsafe_encoding(self):
        f = self.f
        html = f.pages[f.board]
        unsafe = ['http://anderer-name.de/jobs/test','https://other.de/jobs/berater*in',
                  'https://127.0.0.1/jobs/test','https://anderer-name.de@other.de/jobs/test']
        unsafe += [f.board+suffix for suffix in (
            '../test','a%2fb','a%5Cb','a%2Eb','a%252Ab','a%2','a%zz','a%00b','a**b',
            'a%2Ab?test','a*b#section','lo*gin','apply','a%3Fb','a%23b','a%2A/b')]
        for url in unsafe:
            with self.subTest(url=url):
                self.assertFalse(d.detail_path(f.board,url))
                f.pages[f.board] = html.replace(self.link,url)
                f.urls.clear()
                self.assertEqual(d.discover(f.signal,'ref')[0]['disposition'],d.REVIEW)
                self.assertEqual([v for v in f.urls if v.startswith(f.board) and v!=f.board],[])
                self.assertNotIn(url,f.urls)

    def test_overlap_does_not_prove_identity(self):
        f = self.f
        html = f.pages[self.link]
        for change in (('30159','30158'),('Hannover','Celle'),('38 Stunden','39 Stunden'),
                       ('E 9','E 8'),('Vollzeit','Teilzeit'),('Beratung','Leitung'),
                       (self.limit,'01.01.2001'),('Testfreunde GmbH','Andere GmbH'),
                       ('wort0','Kennziffer 12345'),('wort0','bereits besetzt')):
            with self.subTest(change=change):
                f.pages[self.link] = html.replace(*change)
                self.assertEqual(d.discover(f.signal,'ref')[0]['disposition'],d.REVIEW)
        f.pages[self.link] = html
        self.job['validThrough'] = '2001-01-01'
        self.seed()
        self.assertEqual(d.discover(f.signal,'ref')[0]['disposition'],d.REVIEW)

    def test_competing_listing_same_role(self):
        self.f.pages[self.f.board] += '<a href="/jobs/other">Beratung (m/w/d)</a>'
        self.assertEqual(d.discover(self.f.signal,'ref')[0]['disposition'],d.REVIEW)
        self.assertNotIn(self.link,self.f.urls)

    def test_expired_both_sides(self):
        self.job['datePosted'] = '2000-01-01'
        self.job['description'] = self.text.replace(self.limit,'01.01.2001')
        self.seed()
        self.f.pages[self.link] = self.f.pages[self.link].replace(self.limit,'01.01.2001')
        self.assertEqual(d.discover(self.f.signal,'ref')[0]['disposition'],d.REVIEW)

    def test_conflicting_ba_references_never_share_one_original(self):
        self.assertEqual(api.refresh_one(self.db,self.row()['recheck']),'verified')
        with closing(sqlite3.connect(self.db)) as c:
            checked,data = c.execute('SELECT checked,data FROM linked_routes').fetchone()
            other = json.loads(data)
            other['sensor'] = other['original']['sensor'] = d.SENSOR+'second'
            api.save_review(c,'BA','second',self.f.signal,checked,'offen')
            api.social_linked.save(c,'second',checked,other)
            jobs = hand.issue(api.selectable(c)[0],api.token)['job_readiness']
            self.assertEqual(len(jobs),2)
            for j in jobs:
                self.assertIsNone(j['source_url'])
                self.assertNotIn('original',j['actions'])
                self.assertEqual(j['research_state']['obstacle'],'AMBIGUOUS')

    def test_corrupted_proof_cannot_grant_destination(self):
        self.assertEqual(api.refresh_one(self.db,self.row()['recheck']),'verified')
        with closing(sqlite3.connect(self.db)) as c:
            data = json.loads(c.execute('SELECT data FROM linked_routes').fetchone()[0])
            data['original']['detail'] = 'https://external.de/jobs/berater*in'
            c.execute('UPDATE linked_routes SET data=?',(json.dumps(data),))
            c.commit()
        j=self.row()
        self.assertIsNone(j['source_url'])
        self.assertEqual(j['research_state']['disposition'],d.REVIEW)

    def test_structured_identity_and_ba_ref_are_distinct(self):
        f = self.f
        self.job['description'] = ('38 Wochenstunden befristet Bewerbungsfrist: '+self.limit+
                                   ' '+' '.join('wort'+str(n) for n in range(120)))
        self.job['employmentType']=['FULL_TIME']
        self.seed()
        f.pages[f.ba] += '<h1>Beratung</h1>'
        for identifier, expected in [('ref',d.REVIEW),('org-31',d.ORIGINAL)]:
            job=dict(self.job,url=self.link,identifier=dict(name=f.signal.employer,value=identifier))
            f.pages[self.link] = ('<h1>Beratung</h1><script type="application/ld+json">'+
                                  json.dumps(job)+'</script>')
            self.assertEqual(d.discover(f.signal,'ref')[0]['disposition'],expected)

    def test_provider_only_board_not_promoted(self):
        f = self.f
        f.hits = [{'Title':'Karriere','URL':f.board}]
        f.pages[f.site] = f.pages[f.site].split('<a href="/jobs')[0]
        self.assertEqual(d.discover(f.signal,'ref')[0]['disposition'],d.REVIEW)
        self.assertNotIn(self.link,f.urls)

    def test_normalized_ba_title_only_allows_verified_parent(self):
        self.job['title']='  Beratung\u00a0'
        self.seed()
        self.assertEqual(api.refresh_one(self.db,self.row()['recheck']),'review')
        job=self.row()
        self.assertIn('portal',job['actions'])
        self.assertNotIn('original',job['actions'])
        self.assertNotIn(self.link,self.f.urls)
        self.assertIsNone(job['source_url'])
