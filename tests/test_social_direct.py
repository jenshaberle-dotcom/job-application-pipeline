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
