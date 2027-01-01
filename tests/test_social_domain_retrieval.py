"""Offline-only tests for publisher-neutral domain retrieval."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from scripts.social_domain_retrieval import Observation, PublisherIndex, name_key, order


def page(domain, name='Grüne Brücke e.V.', town='Feldstadt', code='12345', unique=True):
    return Observation.from_public(domain, name, town, code, single_site=unique)


class DomainRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError))
        self.enterContext(patch('socket.create_connection', side_effect=AssertionError))

    def test_no_network_no_host_generation(self):
        rows = [page('a.example', name='Anderer Verband GmbH'), page('b.example')]
        result = PublisherIndex(rows).rank('Grüne Brücke e. V.', 'Feldstadt', '12345', unambiguous=True)
        self.assertFalse(result.lexical)
        self.assertEqual(order(result.with_place), ['b.example'])
        self.assertEqual(result.review_row, 1)
        self.assertIsNone(PublisherIndex(rows).rank('Grüne Brücke e.V.', 'Feldstadt', '12345').review_row)
        self.assertEqual(PublisherIndex([]).rank('Brücke', '', '').with_place, {})

    def test_legal_name_and_geography_are_separate(self):
        index = PublisherIndex([page('verein.example')])
        for name, city, zip_code in (
                ('Gruene Bruecke e.V.', 'Feldstadt', '12345'),
                ('Grüne Brücke GmbH', 'Feldstadt', '12345'),
                ('Grüne Brücke e.V.', 'Andere Stadt', '12345'),
                ('Grüne Brücke e.V.', 'Feldstadt', '54321'),
                ('Grüne Brücke e.V.', 'Feldstadt', '')):
            result = index.rank(name, city, zip_code, unambiguous=True)
            self.assertEqual(order(result.with_place), ['verein.example'])
            self.assertIsNone(result.review_row)
        self.assertNotEqual(name_key('Straße'), name_key('Strasse'))

    def test_same_domain_never_splices_two_placements(self):
        index = PublisherIndex([page('gemeinsam.example', code='99999'),
                                page('gemeinsam.example', name='Grüne Brücke GmbH')])
        result = index.rank('Grüne Brücke e.V.', 'Feldstadt', '12345', unambiguous=True)
        self.assertFalse(result.exact_rows)
        self.assertIsNone(result.review_row)

    def test_multiple_sites_or_shared_host_cannot_win_by_sort_order(self):
        first = page('a.example')
        for rows in ([first, page('b.example')], [first, first],
                     [first, page('a.example', name='Zweiter Betreiber')],
                     [replace(first, single_site=False)]):
            result = PublisherIndex(rows).rank('Grüne Brücke e.V.', 'Feldstadt', '12345', unambiguous=True)
            self.assertIsNone(result.review_row)
            self.assertEqual(order(result.with_place),
                             order(PublisherIndex(reversed(rows)).rank(
                                 'Grüne Brücke e.V.', 'Feldstadt', '12345').with_place))

    def test_lexical_hint_cannot_establish_identity(self):
        result = PublisherIndex([page('gruene-bruecke.example', name='Fremde Firma GmbH')]).rank(
            'Grüne Brücke e.V.', 'Feldstadt', '12345', unambiguous=True)
        self.assertEqual(order(result.lexical), ['gruene-bruecke.example'])
        self.assertIsNone(result.review_row)

    def test_domain_only_syntax(self):
        for label in ('de', 'localhost', 'user@site.example', '127.0.0.1', 'localhost.local',
                      'https://site.example', '-host.example', 'site.example/a', 'site.example#x'):
            with self.assertRaises(ValueError):
                PublisherIndex([page(label)])
