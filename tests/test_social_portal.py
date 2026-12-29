from dataclasses import replace
import json
import socket
import unittest
from unittest.mock import Mock, patch

from src.search_intelligence.social_portal import Portal, Signal, ba_signals
from src.search_intelligence.social_transport import Blocked, Reader, public_address

LIST = 'https://employer.example/jobs'
DETAIL = LIST + '/72'
ATS = 'https://ats.example/unit/72'
TARGET = Signal('Verein', 'Beratung', 'Hannover', 'ID72')


def posting(url=DETAIL, **changes):
    facts = dict(title=TARGET.title, hiringOrganization={'name': TARGET.employer},
                 identifier={'value': TARGET.employer_ref}, url=url,
                 jobLocation={'address': {'addressLocality': TARGET.town}},
                 datePosted='2020-01-01', validThrough='2099-01-01')
    facts.update(changes)
    return '<h1>Beratung</h1><script type="application/ld+json">' + json.dumps(
        {'@type': 'JobPosting', **facts}) + '</script>'


def portal(body, url=DETAIL, ats=()):
    p = Portal(TARGET.employer, LIST, ats=ats)
    pages = {LIST: f'<a href="{url}">Beratung</a>', url: body}
    p.reader.read = Mock(side_effect=lambda u: (u, pages[u]))
    return p


class PortalTests(unittest.TestCase):
    def test_census_discovery_before_detail(self):
        p = portal(posting())
        self.assertEqual(p.discover()[0].url, DETAIL)
        self.assertEqual(p.reader.read.call_count, 1)
        self.assertEqual(p.lookup(TARGET).detail_url, DETAIL)
        self.assertEqual(p.reader.read.call_count, 2)

    def test_no_assertion_without_observation(self):
        for html in ('<h1>Beratung</h1>', '{"active":true,"employer_bound":true}',
                     posting(validThrough='2021-01-01'), posting(validThrough=None),
                     posting(identifier={'value': 'ID73'}), posting(url=LIST),
                     posting(hiringOrganization={'name': 'Other'}), posting() * 2):
            with self.subTest(html=html):
                self.assertIsNone(portal(html).lookup(TARGET).detail_url)

    def test_tenant_and_host_and_official_link(self):
        for url in (ATS.replace('unit', 'other'), ATS.replace('ats.', 'other.')):
            p = portal(posting(url), url, [ATS])
            self.assertFalse(p.discover())
            self.assertRaises(Blocked, p.observe, ATS)
        self.assertEqual(portal(posting(ATS), ATS, [ATS]).lookup(TARGET).detail_url, ATS)

    def test_challenge_and_no_invented_links(self):
        p = portal('CAPTCHA')
        self.assertIsNone(p.lookup(TARGET).detail_url)
        self.assertTrue(p.reader.stopped)
        self.assertEqual(p.reader.read.call_count, 2)
        self.assertRaises(Blocked, portal(posting()).observe, LIST + '/invented')

    @patch.object(Reader, 'read')
    def test_ba_id_stays_separate(self, read):
        row = dict(firma='Verein', stellenangebotsTitel='Beratung', referenznummer='ID72',
                   stellenlokationen=[{'adresse': {'ort': 'Hannover'}}])
        read.return_value = ('', json.dumps({'ergebnisliste': [row]}))
        ref, signal = next(ba_signals('fixture'))
        self.assertEqual(ref, 'ID72')
        self.assertEqual(signal.employer_ref, '')
        self.assertEqual(portal(posting()).lookup(signal).trace[1][0], 'review_identity')

    @patch.object(socket, 'getaddrinfo')
    def test_mixed_dns(self, dns):
        for ip in ('::1', '10.0.0.1', '169.254.169.254', 'fe80::1', '127.0.0.1', '::ffff:127.0.0.1'):
            dns.return_value = [(0, 0, 0, '', (x, 443)) for x in ('8.8.8.8', ip)]
            self.assertRaises(Blocked, public_address, 'employer.example')

    @patch('src.search_intelligence.social_transport.PinnedHTTPS')
    def test_redirect_outside_policy(self, conn):
        r = conn.return_value.getresponse.return_value
        r.status = 302
        for url in ('https://169.254.169.254/', 'https://other.example/', 'http://employer.example'):
            r.getheader.return_value = url
            self.assertRaises(Blocked, Reader([LIST]).read, LIST)
        self.assertEqual(conn.call_count, 3)

    def test_fresh_revalidation_required(self):
        p = portal(posting())
        p.lookup(TARGET)
        self.assertFalse(p.cache)
        self.assertRaises(Blocked, p.lookup, TARGET)

    @patch('src.search_intelligence.social_transport.PinnedHTTPS')
    def test_reject_credentials_before_open(self, conn):
        for url in ('https://user:secret@employer.example/', 'https://employer.example:444/'):
            self.assertRaises(Blocked, Reader([url]).read, url)
        conn.assert_not_called()

    def test_without_employer_id_requires_independent_url_and_dates(self):
        signal = replace(TARGET, employer_ref='', original_url=DETAIL,
                         posted='2020-01-01', deadline='2099-01-01')
        html = posting(identifier={})
        self.assertEqual(portal(html).lookup(signal).detail_url, DETAIL)
        for change in (dict(original_url=''), dict(original_url=LIST), dict(original_url=DETAIL+'3'),
                       dict(deadline=''), dict(posted='2021-01-01'), dict(deadline='2098-01-01'),
                       dict(town='Berlin'), dict(employer_ref='ID73')):
            with self.subTest(change=change):
                self.assertIsNone(portal(html).lookup(replace(signal, **change)).detail_url)
        self.assertIsNone(portal(posting(identifier={'value': 'ID73'})).lookup(
            replace(signal, employer_ref='ID72')).detail_url)

    def test_same_title_different_jobs_not_collapsed(self):
        p = Portal('Verein', LIST)
        other = LIST + '/73'
        pages = {LIST: ''.join(f'<a href="{u}">Beratung</a>' for u in (other, DETAIL)),
                 other: posting(other, identifier={'value': 'ID73'}), DETAIL: posting()}
        p.reader.read = Mock(side_effect=lambda u: (u, pages[u]))
        result = p.lookup(TARGET)
        self.assertEqual(result.detail_url, DETAIL)
        self.assertIn(('conflict', other), result.trace)


class ReviewedTenantTests(unittest.TestCase):
    def test_only_same_tenant_job_links(self):
        listing = 'https://provider.softgarden.io/de/vacancies'
        detail = 'https://provider.softgarden.io/job/123/Beratung?jobDbPVId=99&l=de'
        rejected = [detail.replace('provider.', 'other.'), detail.replace('/job/', '/apply/'),
                    detail+'&l=en', detail+'&jobDbPVId=88', detail.replace('123', '0'),
                    detail.replace('Beratung', '%2e%2e'), detail+'#apply']
        p = Portal(TARGET.employer, listing)
        body = ''.join(f'<a href="{u}">Beratung</a>' for u in [detail, *rejected])
        p.reader.read = Mock(return_value=(listing, body))
        self.assertEqual([x.url for x in p.discover()], [detail])
        p.reader.read.return_value = (detail, posting(detail,
            hiringOrganization={'name': TARGET.employer, '@id': 'ID72'}))
        self.assertIsNone(p.observe(detail).detail)


class IndexTests(unittest.TestCase):
    def test_index_numeric_sibling_and_reuse(self):
        index = LIST+'/index.php'
        p = Portal(TARGET.employer, index)
        detail = LIST+'/35/beratung'
        others = [LIST+'/37/other', detail+'?apply=1', LIST+'/apply/form',
                  'https://other.example/jobs/35/beratung', LIST+'/35/../beratung']
        page = ''.join(f'<a href="{u}">Other</a>' for u in others)
        p.reader.read = Mock(return_value=(index, page+f'<a href="{detail}">Beratung</a>'))
        self.assertEqual([link.url for link in p.discover()], [others[0], detail])
        p.target = TARGET
        self.assertEqual([link.url for link in p.observe(index).links], [detail])

    def test_static_career_index_accepts_only_observed_numbered_siblings(self):
        root = 'https://employer.example/karriere/'
        listing = root+'index.htm'
        detail = root+'80-beratung.htm'
        rejected = [root+'kontakt.htm', root+'80-beratung.pdf', detail+'?apply=1',
                    detail.replace('employer.', 'other.'), root+'80-beratung.htm/extra']
        p = Portal('Verein', listing)
        page = ''.join(f'<a href="{u}">Beratung</a>' for u in [detail, *rejected])
        p.reader.read = Mock(return_value=(listing, page))
        self.assertEqual([link.url for link in p.discover()], [detail])
        self.assertEqual(p.reader.allowed, {listing, detail})
