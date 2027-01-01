import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.search_intelligence import social_search as search
from src.search_intelligence.social_preview import preview_payload, save_review


@patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
class SearchTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        for name in ('ba_signals', 'import_preview', 'Portal', 'find_direct'):
            mock = patch.object(search, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.import_preview.return_value = [dict(employer=search.ASSOCIATION,
                                               memberships=[['REGION_HANNOVER', 'SOCIAL']])]
        self.Portal.return_value.discover.return_value = [
            SimpleNamespace(url=f'https://board.example/hannover/{i}', label='Listing') for i in range(5)]
        self.Portal.return_value.document.return_value.title = 'Example'
        self.signal = search.Signal('Example', 'Social', 'Hannover')
        self.events = []
        self.discovery = self.enterContext(patch('src.search_intelligence.social_discovery.discover',
                                                 return_value=({'sensor':'fixture'},'open')))

    def lookup(self):
        return search.acquire(self.db, None, self.events.append, regional=False)

    def test_ba_failure_then_retry_no_duplicate_or_unverified_link(self):
        self.ba_signals.side_effect = TimeoutError()
        self.assertEqual(self.lookup()['issues'], ['BA'])
        self.assertEqual(self.events[-1]['census'], 3)
        self.ba_signals.side_effect = None
        self.ba_signals.return_value = [('ref', self.signal)] * 2
        self.assertEqual(self.lookup()['status'], 'done')
        rows = preview_payload(self.db)['job_readiness']
        self.assertEqual(len(rows), 4)
        self.assertFalse(any(row['source_url'] for row in rows))
        self.find_direct.assert_not_called()
        self.assertEqual(self.discovery.call_args.args[:2],(self.signal,"ref"))

    def test_no_cross_region_activation_or_overwriting_exclusion(self):
        self.import_preview.return_value[0]['memberships'] = [['OTHER', 'SOCIAL'], ['REGION_HANNOVER', 'TECH']]
        save_review(self.db, 'BA', '0', self.signal, search.now(), 'excluded', excluded=True)
        self.ba_signals.return_value = [(str(i), self.signal) for i in range(90)]
        result = self.lookup()
        self.assertEqual((result['ba'], result['issues']), (90, ['Census']))
        self.Portal.assert_not_called()
        self.assertEqual(self.db.execute("SELECT status FROM social_reviews WHERE ref='0'").fetchone()[0],
                         'excluded')

    def test_challenge_stops_route_and_keeps_independent_census(self):
        signal = search.Signal(next(iter(search.DIRECT)), 'Social', 'Hannover')
        self.ba_signals.return_value = [('ref1', signal), ('ref2', signal)]
        self.find_direct.side_effect = OSError('challenge')
        result = self.lookup()
        self.assertEqual((result['issues'], result['census']), (['Original'], 3))
        self.find_direct.assert_called_once()
        self.assertEqual([e['phase'] for e in self.events[:3]], ['BA', 'Original', 'Census'])

    def test_only_listed_titles_consume_agency_budget(self):
        from src.search_intelligence import social_agency
        first = search.Signal(social_agency.COMPANY, 'Other', 'Hannover')
        target = search.Signal(social_agency.COMPANY, 'Test role', 'Hannover')
        self.ba_signals.return_value = [('other', first)] + [(str(i), target) for i in range(10)]
        with patch.object(social_agency, 'listing', return_value={'1234': [('a','b','test role')]}), \
                patch.object(social_agency, 'check', side_effect=ValueError()) as check:
            self.lookup()
            self.assertEqual([c.args[1] for c in check.call_args_list], [str(i) for i in range(8)])

    def test_blocked_sensor_keeps_first_batch_without_more_ba_lookups(self):
        from src.search_intelligence import social_market
        from src.search_intelligence.social_transport import Blocked
        def partially_read(key,**options):
            return social_market.collect(key,**options)
        self.ba_signals.side_effect=partially_read
        sample=dict(referenznummer='ref',stellenangebotsTitel='Sozialarbeit',firma='Verein',
                    stellenangebotsart='ARBEIT',stellenlokationen=[dict(adresse=dict(
                        ort='Hannover',plz='30159',region='NIEDERSACHSEN',land='DEUTSCHLAND'))])
        with patch.object(social_market,'read_page',side_effect=[([sample],1),Blocked('restriction')]):
            result=self.lookup()
        self.assertEqual((result['status'],result['ba'],result['market']['open']),('partial',1,1))
        self.assertEqual(result['market']['attempted'],0)
        self.discovery.assert_not_called()
        self.assertEqual(result['census'],3)
