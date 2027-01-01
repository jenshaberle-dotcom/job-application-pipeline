from datetime import datetime, timezone, timedelta
from dataclasses import replace
import sqlite3
import unittest
from unittest.mock import patch
from src.search_intelligence.social_direct import corroborate, find_direct
from src.search_intelligence.social_portal import Document, Portal, Signal
from src.search_intelligence.social_preview import save_direct, preview_payload, save_review

ROOT = 'https://verein.example/jobs'
TARGET = Signal('Verein', 'Beratung Jugend Bildung', 'Ort')
NOW = datetime.now(timezone.utc)


def doc(url, /, **kwargs):
    d = Document(url, '')
    d.title = TARGET.title
    d.canonicals = [url]
    d.jobs = [dict(title=d.title, hiringOrganization={'name': 'Verein'},
                   jobLocation={'address': {'addressLocality': 'Ort'}},
                   identifier={'name': 'Verein', 'value': 55},
                   employmentType='PART_TIME', datePosted='2020-01-01',
                   description='18-20 Wochenstunden unbefristet Bewerbungsfrist bis zum 15.01.2099 '
                   + ' '.join(f'word{i}' for i in range(150)))]
    d.jobs[0].update(kwargs)
    return d


class DirectTests(unittest.TestCase):
    def test_contradictions(self):
        a = doc('https://sensor.example/1')
        b = doc(ROOT+'/detail')
        self.assertEqual(corroborate(TARGET, a, b, NOW).employer_id, '55')
        for field, value in [('employmentType','FULL_TIME'), ('validThrough','2000-01-01'),
                             ('datePosted','2020-02-01'), ('identifier',None),
                             ('jobLocation', [b.jobs[0]['jobLocation']]*2),
                             ('hiringOrganization',{'name':'Other'}), ('url',ROOT)]:
            self.assertIsNone(corroborate(TARGET, a, doc(b.url, **{field:value}), NOW))
        for old, new in [('18-20','35'), ('unbefristet','befristet'), ('2099','2019')]:
            changed = doc(b.url, description=b.jobs[0]['description'].replace(old, new))
            self.assertIsNone(corroborate(TARGET, a, changed, NOW))
        self.assertIsNone(corroborate(TARGET, a, b, NOW.replace(year=2100)))
        b.canonicals = [ROOT]
        self.assertIsNone(corroborate(TARGET, a, b, NOW))

    @patch('src.search_intelligence.social_direct.Reader.read')
    def test_multiple_plausible_links(self, read):
        read.side_effect = [('https://sensor.example/', ''), (ROOT, ''.join(
            f'<a href="{ROOT}/{i}">Beratung Jugend Bildung</a>' for i in range(2)))]
        self.assertIsNone(find_direct(Portal('Verein', ROOT), TARGET, '123')[0])
        self.assertEqual(read.call_count, 2)

    def test_attributes_follow_only_current_verified_observation(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        match = corroborate(TARGET, doc('https://sensor.example/1'), doc(ROOT+'/detail'), NOW)

        def observed():
            return preview_payload(db)['job_readiness'][0].get('observations')

        save_direct(db, 'ref', TARGET, ROOT, replace(match, checked=NOW-timedelta(days=2)))
        self.assertIsNone(observed())
        save_direct(db, 'ref', TARGET, ROOT, match)
        save_direct(db, 'ref', TARGET, ROOT, replace(match, attributes={'duplicate': {}}))
        self.assertEqual(observed()['fields'], match.attributes)
        self.assertEqual(observed()['posted'], match.posted.isoformat())
        save_review(db, 'BA', 'ref', TARGET, NOW.isoformat(), 'conflict')
        self.assertIsNone(observed())

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_note_follows_only_same_verified_vacancy(self):
        from src.search_intelligence.social_fit import enrich, store
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        match = corroborate(TARGET, doc('https://sensor.example/1'), doc(ROOT+'/detail'), NOW)

        def current():
            return enrich(db, preview_payload(db))['job_readiness'][0]

        save_direct(db, 'ref', TARGET, ROOT, replace(match, checked=NOW-timedelta(minutes=3)))
        row = current()
        store(db, dict(key=row['local_key'], values=dict(row['local_facts'], review='interesting',
                                                        note='Test-42', travel='15')))
        save_direct(db, 'ref', TARGET, ROOT, replace(match, checked=NOW-timedelta(minutes=2)))
        facts = current()['local_facts']
        self.assertEqual((facts['review'], facts['note'], facts['travel']), ('interesting', 'Test-42', ''))
        save_direct(db, 'ref', TARGET, ROOT, replace(match, employer_id='999', checked=NOW-timedelta(minutes=1)))
        self.assertEqual(current()['local_facts']['note'], '')
        save_review(db, 'BA', 'ref', TARGET, NOW.isoformat(), 'Conflict')
        self.assertEqual(current()['local_facts']['review'], '')

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_expiry_and_newer_review(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        match = corroborate(TARGET, doc('https://sensor.example/1'), doc(ROOT+'/detail'), NOW)
        def link():
            row, = preview_payload(db)['job_readiness']
            return row['source_url']
        save_direct(db, 'ref', TARGET, ROOT, replace(match, checked=NOW-timedelta(days=2)))
        self.assertIsNone(link())
        save_direct(db, 'ref', TARGET, ROOT, match)
        self.assertEqual(link(), match.url)
        save_review(db, 'BA', 'ref', TARGET, NOW.isoformat(), 'conflict')
        self.assertIsNone(link())


class CensusOriginalTests(unittest.TestCase):
    def setUp(self):
        from src.search_intelligence.social_search import BOARD, ASSOCIATION
        from src.search_intelligence.social_research import Link
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.link = Link(BOARD+'hannover/test-role/', 'Sozialarbeiter Beratung')
        self.board = Portal(ASSOCIATION, BOARD)
        self.board.routes[self.link.url] = self.link.label
        self.detail = doc(self.link.url, title=self.link.label, hiringOrganization={'name': ASSOCIATION},
                          identifier={'name': ASSOCIATION, 'value': '42'},
                          jobLocation={'address': {'addressLocality': 'Hannover'}})
        self.detail.title = self.link.label
        self.board.cache[self.link.url] = self.detail

    @patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
    def test_source_order_and_replay(self):
        from src.search_intelligence.social_search import observe_census
        from src.search_intelligence.social_direct import Evidence
        for _ in range(2):
            observe_census(self.db, self.board, self.link)
        row, = preview_payload(self.db)['job_readiness']
        self.assertEqual((row['origin'], row['source_url']), ('Census', self.link.url))
        signal = Signal(self.board.employer, self.link.label, 'Hannover')
        evidence = Evidence(self.link.url, '42', NOW.date(), NOW.date()+timedelta(days=2), '18', 'test', NOW)
        save_direct(self.db, 'sensor', signal, self.board.listing, evidence)
        row, = preview_payload(self.db)['job_readiness']
        self.assertEqual(row['origin'], 'BA + Census')
        self.db.execute("UPDATE social_direct SET identifier='different'")
        self.assertEqual(len(preview_payload(self.db)['job_readiness']), 2)

    def test_withheld_ba_does_not_absorb_a_current_independent_census_job(self):
        from src.search_intelligence.social_search import observe_census
        from src.search_intelligence.social_direct import Evidence
        observe_census(self.db, self.board, self.link)
        signal = Signal(self.board.employer, self.link.label, 'Hannover')
        evidence = Evidence(self.link.url, '42', NOW.date(), NOW.date()+timedelta(days=2), '18', 'test', NOW)
        save_direct(self.db, 'sensor', signal, self.board.listing, evidence)
        rows = {r['origin']:r for r in preview_payload(self.db)['job_readiness']}
        self.assertEqual(set(rows), {'BA', 'Census'})
        self.assertTrue(rows['BA']['ba_historical'])
        self.assertIsNone(rows['BA']['source_url'])
        self.assertEqual(rows['Census']['source_url'], self.link.url)

    def test_withdrawn_expired_or_wrong_employer(self):
        from src.search_intelligence.social_search import census_identity
        for field, value in [('identifier', {'name': 'Other', 'value': 42}),
                             ('validThrough', '2001-01-01'), ('title', 'Other')]:
            with patch.dict(self.detail.jobs[0], {field: value}):
                self.assertIsNone(census_identity(self.board, self.link.url, NOW))
        self.board.routes.clear()
        self.assertIsNone(census_identity(self.board, self.link.url, NOW))

    def test_desktop_revalidates_after_reopen(self):
        import tempfile
        from pathlib import Path
        from scripts.social_desktop import original
        from src.search_intelligence.social_search import observe_census
        self.detail.source = '<h1>Test</h1>'
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'preview.db'
            conn = sqlite3.connect(db)
            try:
                observe_census(conn, self.board, self.link)
            finally:
                conn.close()
            with patch('scripts.social_desktop.Portal', return_value=self.board), \
                    patch.object(self.board, 'discover'):
                self.assertEqual(original(db, self.link.url), self.detail.source)
                self.board.routes.clear()
                self.assertIsNone(original(db, self.link.url))


class ObservedOnlyTests(unittest.TestCase):
    def lookup(self, ref='123', second=False, approved=True):
        sensor = 'https://www.arbeitsagentur.de/jobsuche/jobdetail/123'
        detail = ROOT+'/detail'
        portal = Portal('Verein', ROOT)
        body = f'<a href="{detail}">{TARGET.title}</a>'
        if second:
            body += f'<a href="{ROOT}/other">{TARGET.title}</a>'
        portal.cache[ROOT] = Document(ROOT, body)
        portal.cache[detail] = doc(detail)
        if second:
            portal.cache[ROOT+'/other'] = doc(ROOT+'/other')
        with patch.dict('src.search_intelligence.social_search.DIRECT',
                        {'Verein': ROOT} if approved else {}, clear=True), patch(
                'src.search_intelligence.social_direct.Reader.read', return_value=(sensor, '')), patch(
                'src.search_intelligence.social_direct.Document',
                return_value=doc(sensor, url=sensor, identifier={'name':'Verein','value':ref})):
            return portal.lookup(TARGET, ba_ref='123')

    def test_only_observed_and_corroborated(self):
        self.assertEqual(self.lookup().detail_url, ROOT+'/detail')
        self.assertIsNone(self.lookup(ref='other').detail_url)
        self.assertIsNone(self.lookup(second=True).detail_url)
        self.assertIsNone(self.lookup(approved=False).detail_url)
