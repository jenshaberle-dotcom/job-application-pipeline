from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts import social_preview_server as server
from src.search_intelligence import social_discovery as d, social_handoff as hand, social_preview as pv
from src.search_intelligence.social_portal import Signal


class Partner(unittest.TestCase):
    ref = '12345-998877-S'
    url = d.SENSOR + ref
    partner = 'https://jobs.example.de/listing/998877?source=arbeitsagentur'
    signal = Signal('Testverein e.V.', 'Beratung', 'Hannover')

    def setUp(self):
        self.job = dict(url=self.partner, directApply=False, title='Beratung', datePosted='2025-01-01',
                        identifier=dict(value=self.ref, name=self.signal.employer),
                        hiringOrganization=dict(name=self.signal.employer),
                        jobLocation=dict(address=dict(addressLocality='Hannover', postalCode='30159', addressCountry='DE')))
        self.anchor = '<a id="detail-beschreibung-externe-url-btn" href="'+self.partner+'">Externe Seite öffnen</a>'
        self.source = '<a id="externe-url-quelle" href="https://www.example.de">Portal</a>'
        self.enterContext(patch.object(d.Reader,'read',side_effect=self.read))

    def read(self, url, asset=None):
        if asset=='robots':
            self.assertEqual(url,'https://www.arbeitsagentur.de/robots.txt')
            return url,'User-agent: *\nDisallow:'
        self.assertEqual(url,self.url)
        return url,self.page

    def prepare(self, anchor=None, source=None, repeat=1, **job):
        self.page = ('<link rel="canonical" href="'+self.url+'">'
                     '<h1>Stellenangebot: Beratung bei Testverein e.V.</h1>Referenz-Nr.: '+self.ref+
                     '<p>Stellenbeschreibung bei unserem Kooperationspartner einsehen: '+
                     (self.anchor if anchor is None else anchor)+' Quelle: '+
                     (self.source if source is None else source)+'</p>'+
                     ('<script type="application/ld+json">'+json.dumps({**self.job,**job,'@type':'JobPosting'})+'</script>')*repeat)

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_selected_signed_ba_only(self):
        self.prepare()
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'fixture.db'
            with closing(sqlite3.connect(db)) as c:
                pv.save_review(c,'BA',self.ref,self.signal,datetime.now(timezone.utc).isoformat(),'offen')
                selection = server.selectable(c)[0]['job_readiness'][0]['recheck']
                self.assertEqual(server.refresh_one(db,selection),'review')
                job, = hand.issue(server.selectable(c)[0],server.token)['job_readiness']
                self.assertEqual(set(job['actions']),{'ba'})
                self.assertNotIn(self.partner,json.dumps(job))
                path = job['actions']['ba']
                self.assertEqual(hand.lookup(c,path,server.selectable,server.token),('ba',self.url,None))
                with self.assertRaises(ValueError):
                    hand.lookup(c,path+'0',server.selectable,server.token)
                c.execute("update social_reviews set city='Wedemark'")
                with self.assertRaises(ValueError):
                    hand.lookup(c,path,server.selectable,server.token)

    def test_malformed_control(self):
        for case in [dict(source=''), dict(source=self.source.replace('example.de','unrelated.de')),
                     dict(anchor=self.anchor.replace('998877','12345')), dict(repeat=2),
                     dict(anchor=self.anchor.replace('href=', 'hidden href=')),
                     dict(anchor=self.anchor.replace('href=', 'href="https://wrong.de" href=')),
                     dict(anchor='<div hidden>'+self.anchor+'</div>'), dict(anchor=self.anchor+self.anchor)]:
            with self.subTest(case=case):
                self.prepare(**case)
                self.assertNotIn('partner',d.discover(self.signal,self.ref)[0])

    def test_target_scope(self):
        for bad in ['http://jobs.example.de/listing/998877?source=arbeitsagentur',
                    'https://127.0.0.1/listing/998877?source=arbeitsagentur',
                    self.partner.replace('jobs.example.de','jobs.example.de.other.de'),
                    self.partner.replace('listing','redirect'),self.partner.replace('listing','bewerben'),
                    self.partner.replace('/998877','/%2e%2e/998877'), self.partner+'#frag',
                    self.partner+'&url=https://wrong.de',self.partner.replace('jobs.', 'other@jobs.')]:
            self.prepare(url=bad,anchor=self.anchor.replace(self.partner,bad))
            self.assertNotIn('partner',d.discover(self.signal,self.ref)[0])

    def test_field_conflicts(self):
        loc=self.job['jobLocation']
        for fields in [dict(identifier=dict(name=self.signal.employer,value='998877')),
                       dict(hiringOrganization=dict(name='Testverein GmbH')),dict(title='Beratung II'),
                       dict(validThrough='2025-01-02'),dict(datePosted='2099-01-01'),dict(directApply=True),
                       dict(jobLocation=[loc,loc]),dict(jobLocation=dict(address=dict(loc['address'],postalCode='99999')))]:
            self.prepare(**fields)
            self.assertNotIn('partner',d.discover(self.signal,self.ref)[0])

    def test_distinct_places_review_only(self):
        self.prepare(jobLocation=[self.job['jobLocation'],dict(address=dict(addressLocality='Bremen'))])
        ev,_=d.discover(self.signal,self.ref)
        self.assertEqual(ev['partner']['locations'],2)
        self.assertEqual(ev['disposition'],d.REVIEW)
        self.assertIsNone(ev['verification'])
        self.assertNotIn('ba_until',ev)
