from unittest import TestCase
from src.search_intelligence.social_ats import BOARD, ENTITY, HOLDING, TENANT, compare_text, select
from src.search_intelligence.social_portal import Signal, Document

SIGNAL = Signal(HOLDING, 'Beratung', 'Hannover')


def card(job, town, host=TENANT):
    url = f'{host}/job/{job}/Beratung?jobDbPVId=7&l=de'
    return (f'<div class="matchElement" id="job_id_{job}"><div class="matchValue date">12.01.26</div>'
            f'<a href="{url}">Beratung</a><span class="location-view-item">{town}</span></div>')


class TenantTests(TestCase):
    def test_competing_same_title(self):
        a = card(20, 'Hannover')
        selected = select(Document(BOARD, card(12, 'Bonn')+a), SIGNAL)
        self.assertIn('/job/20/', selected[0])
        self.assertIsNone(select(Document(BOARD, a+card(21, 'Hannover')), SIGNAL))
        self.assertIsNone(select(Document(BOARD, a+a), SIGNAL))

    def test_tenant_and_parameter(self):
        for body in (card(21, 'Hannover', 'https://other.softgarden.io'),
                     card(21, 'Hannover').replace('&l=de', '&l=de&l=en'),
                     card(21, 'Hannover').replace('/job/', '/apply/')):
            self.assertIsNone(select(Document(BOARD, body), SIGNAL))

    def test_small_but_material_changes_override_similarity(self):
        text = (ENTITY+' Beispielweg 20 30175 Hannover Berufsausbildung als Erzieher mit '
                'f\u00fcnfj\u00e4hriger Berufserfahrung Vertragstyp: befristet Arbeitszeit: '
                'Teilzeit Arbeitsort: Hannover '+' '.join(f'word{i}' for i in range(300)))
        self.assertTrue(compare_text(text, text, 'Hannover', '30175'))
        for old, new in [('f\u00fcnf', 'ein'), ('Teilzeit', 'Vollzeit'), ('befristet', 'unbefristet'),
                         ('Beispielweg', 'Musterweg'), ('20 ', '21 '), (ENTITY, 'Other')]:
            self.assertFalse(compare_text(text, text.replace(old, new), 'Hannover', '30175'))
