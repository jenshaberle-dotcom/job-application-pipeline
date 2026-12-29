from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src.search_intelligence import social_state as state


class StatePortalTests(TestCase):
    def setUp(self):
        self.title = 'Sozialarbeiter Beratung'
        url = state.LAND+'stellenausschreibungen/beratung-42.html'
        self.target = state.TENANT+'talentcommunity/apply/7/?locale=de_DE'
        self.job = dict(title=self.title, datePosted='2026-11-01', validThrough='2027-02-10',
                        hiringOrganization=dict(name=state.EMPLOYER, sameAs='www.mhh.de/test'),
                        jobLocation=[dict(address=dict(addressRegion='Hannover', addressCountry='DE',
                                                       addressLocality='Niedersachsen', postalCode='30625'))])
        self.doc = SimpleNamespace(url=url, title=self.title, canonicals=[url], challenge=False,
                                   jobs=[self.job], links={state.OFFICE: 'Office', self.target: 'Jetzt bewerben'},
                                   source=state.EMPLOYER+' 30625 Hannover Stellennummer 42 '
                                   'Bewerbungsschluss: 10.02.27 Bewerbungsschluss: 10.02.2027')

    def check_detail(self):
        return state.verify(self.doc, self.title, date(2026, 12, 1))

    def test_independent_state_identity_and_dates(self):
        self.assertEqual(self.check_detail(), ('42', '2027-02-10', self.target, '2026-11-01'))
        self.assertIsNone(state.verify(self.doc, self.title, date(2027, 2, 11)))
        for field in ('title', 'validThrough', 'hiringOrganization', 'jobLocation'):
            with patch.dict(self.job, {field: 'other'}):
                self.assertIsNone(self.check_detail())
        self.doc.source += ' Bewerbungsschluss: 11.02.27'
        self.assertIsNone(self.check_detail())

    def test_other_tenant_and_missing_backlink(self):
        del self.doc.links[self.target]
        for url in [self.target.replace('mhh.', 'other.'), self.target+'&locale=en', state.TENANT]:
            with patch.dict(self.doc.links, {url: 'Jetzt bewerben'}):
                self.assertIsNone(self.check_detail())
        self.doc.links = {self.target: 'Jetzt bewerben'}
        self.assertIsNone(self.check_detail())

    @patch.object(state, 'fetch')
    def test_office_only_and_no_application_request(self, fetch):
        fetch.side_effect = [SimpleNamespace(links={state.CAREER: ''}),
                             SimpleNamespace(links={state.TENANT+'search/': ''}),
                             SimpleNamespace(canonicals=[state.OFFICE], links={
                                 state.HOME: '', self.doc.url: self.title, self.target: self.title})]
        self.assertEqual(state.discover(), [(self.doc.url, self.title)])
        self.assertEqual([c.args[1] for c in fetch.call_args_list], [state.HOME, state.CAREER, state.OFFICE])

    def test_structured_terms_do_not_invent_salary_or_hours(self):
        self.job['employmentType'] = 'PART_TIME'
        self.doc.source += (' Befristung: 30.11.2028 Besoldungs-/Entgeltgruppe: S 10 TV-L S '
                            'Vergütung bis zur Entgeltgruppe S12 gemäß TV-SuE möglich')
        result = state.state_fields(self.doc, '2026-11-01')
        self.assertEqual(result['Umfang'], 'Teilzeit')
        self.assertEqual(result['Vertrag'], 'befristet')
        self.assertIn('S12', result['Tarifhinweis'])
        self.assertIn('S 10', result['Entgeltgruppe'])
        self.assertNotIn('Gehalt', result)
        self.assertNotIn('Arbeitsende', result)
