"""Offline differential checks of the directory reader's rejection boundary."""
from contextlib import closing
from email.message import Message
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.search_intelligence import social_members as m, social_transport as transport
from src.search_intelligence.social_documents import ComparisonPage


ROW = ('Beispielverein e. V.', '30165 Hannover')
# The directory accepts only observed root .de domains without free subdomains.
HOME = 'https://beispielverein.de/'
CANON = f'<link rel="canonical" href="{HOME}">'
LINKS = '<a href="/impressum">Impressum</a><a href="/karriere/">Karriere</a>'
POLICY = 'User-agent: *\n'


def reply(status=200, body='', *locations, mime='text/html'):
    headers = Message()
    headers['Content-Type'] = mime
    headers['Content-Length'] = str(len(body.encode()))
    for url in locations:
        headers['Location'] = url
    response = Mock(status=status, headers=headers)
    response.getheader.side_effect = headers.get
    response.read1.side_effect = [body.encode(), b'']
    return response


def policy(text=''):
    return reply(200, POLICY+text, mime='text/plain')


class DirectoryStops(TestCase):
    def run_case(self, *responses, stage, code, http=None, color='rot'):
        with TemporaryDirectory(prefix='JAP-Social-QA-') as tmp, closing(sqlite3.connect(
                Path(tmp)/'fixture.sqlite3')) as db, patch.object(transport.time,'sleep'), patch.object(
                transport,'PinnedHTTPS') as https, patch.object(m.daily.research,'choose_local') as model:
            https.return_value.getresponse.side_effect = responses
            m.daily.setup(db)
            status = dict(model=[],errors=[],verified=0)
            m.refresh(db,{ROW:HOME},status)
            jobs = []
            source, = m.daily.project(db,jobs)['sources']
            expected = dict(stage=stage,code=code)
            if http:
                expected['http'] = http
            self.assertEqual(source['stop'],expected)
            self.assertEqual(source['status'],color)
            self.assertFalse(source['registered'] or source['delta'] or jobs or status['verified'])
            self.assertIsNone(source['count'])
            if color=='rot':
                self.assertIsNone(source['due'])
            self.assertNotIn('PRIVATE_TOKEN',json.dumps([m.records(db),status]))
            m.refresh(db,{ROW:HOME},status)
            self.assertEqual(https.call_count,len(responses))
            self.assertEqual(len(status['member_runs']),1)
            model.assert_not_called()

    def test_robots_policy_and_explicit_denial_are_distinct(self):
        for rule,code in [('Disallow: /','DISALLOWED'),('Disallow: /internal/*','POLICY_PATTERN'),
                          ('Crawl-delay: 4','POLICY_DELAY'),('Request-rate: 2/30','POLICY_RATE')]:
            with self.subTest(code=code):
                self.run_case(policy(rule),stage='robots',code=code)
        self.run_case(reply(200,'# PRIVATE_TOKEN',mime='text/plain'),stage='robots',code='POLICY_NO_AGENT')
        # A cached rule for the next path must not be attributed to the previous GET.
        self.run_case(policy('Disallow: /impressum'),reply(200,CANON+LINKS),stage='robots',code='DISALLOWED')

    def test_missing_policy_and_challenges(self):
        self.run_case(reply(404),stage='robots',code='HTTP_STATUS',http=404)
        self.run_case(reply(200,POLICY),stage='robots',code='CONTENT_TYPE',http=200)
        self.run_case(reply(429),stage='robots',code='HTTP_STOP',http=429)
        self.run_case(policy(),reply(403),stage='page',code='HTTP_STOP',http=403)
        self.run_case(policy(),reply(200,CANON+'captcha'),stage='page',code='CHALLENGE')

    def test_redirect_is_not_a_grant_even_if_same_host(self):
        for locations,code in [(('/policy.txt',),'REDIRECT_SAME_HOST'),
                               ((HOME+'policy.txt',),'REDIRECT_SAME_HOST'),
                               (('https://other.example.de/policy',),'REDIRECT_OTHER_HOST'),
                               (('/policy','/other'),'REDIRECT_UNBOUND'),
                               (('//127.0.0.1/',),'REDIRECT_UNCLASSIFIED'),
                               (('/login?key=PRIVATE_TOKEN',),'REDIRECT_UNCLASSIFIED')]:
            with self.subTest(code=code):
                self.run_case(reply(302,'',*locations),stage='robots',code=code,http=302)
        self.run_case(policy(),reply(301,'','/start/'),stage='page',code='REDIRECT_SAME_HOST',http=301)
        self.run_case(policy(),reply(200,CANON+LINKS),reply(308,'','/impressum/'),
                      stage='page',code='REDIRECT_SLASH',http=308)

    def test_observed_labels_before_indirection_do_not_authorize_a_route(self):
        for markup,code in [(f'<base href="{HOME}">','HTML_SELF_BASE'),
                            ('<base href="/PRIVATE_TOKEN/">','HTML_BASE'),
                            (f'<base href="{HOME}" target="_top">','HTML_BASE'),
                            ('<meta http-equiv="Refresh" content="0;/login">','HTML_REFRESH'),
                            ('<iframe src="/jobs/"></iframe>','EMBEDDED_FRAME'),
                            ('<meta property="og:url" content="/PRIVATE_TOKEN">','OG_CONFLICT')]:
            with self.subTest(code=code):
                self.run_case(policy(),reply(200,CANON+LINKS+markup),stage='page',code=code)
        # A manual comparison parser recognizes a root base. That does not
        # transfer authority to the automatic directory reader.
        self.assertIn(HOME+'impressum',ComparisonPage(HOME,CANON+f'<base href="{HOME}">'+LINKS).links)

    def test_missing_and_conflicting_identity(self):
        for markup,code in [('', 'CANONICAL_MISSING'),(CANON*2,'CANONICAL_MULTIPLE'),
                            (CANON.replace(HOME,HOME+'other/'),'CANONICAL_CONFLICT')]:
            self.run_case(policy(),reply(200,markup+LINKS),stage='page',code=code)
        wrong = CANON.replace(HOME,HOME+'impressum')+'<h1>Impressum</h1>Anderer Träger · 30165 Hannover'
        self.run_case(policy(),reply(200,CANON+LINKS),reply(200,wrong),
                      stage='identity',code='IMPRINT_MISMATCH',color='gelb')

    def test_old_observations_cannot_acquire_more_specific_causes(self):
        for reason in ('policy unclear','indirect page','canonical mismatch'):
            self.assertEqual(m.stop_report(m.Blocked(reason),[])[0]['code'],'UNCLASSIFIED')
        previous = dict(stop={'code':'HTML_SELF_BASE'},inventory={'old':{}})
        state = m.merge((*ROW,HOME),previous,'2026-12-31',error='new observation')
        self.assertNotIn('stop',state)
        self.assertEqual(state['inventory'],previous['inventory'])
