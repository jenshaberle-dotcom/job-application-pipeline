"""Inverse publisher observations in read-only reconciliation only."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts import social_source_graph as graph
from src.search_intelligence import social_daily as daily, social_discovery as discovery
from src.search_intelligence import social_linked as linked, social_market as market
from src.search_intelligence import social_preview as preview, social_registry as registry
from src.search_intelligence.social_research import Signal


class SourceGraphTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError))
        self.enterContext(patch('socket.create_connection', side_effect=AssertionError))
        path = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='JAP-Social-QA-')))
        self.db = self.enterContext(closing(sqlite3.connect(path/'fixture.sqlite3')))
        daily.setup(self.db)
        self.now = datetime(2026, 8, 25, tzinfo=timezone.utc)
        self.stamp = '2026-08-20T12:00:00+00:00'
        self.signal = Signal('Musterhilfe GmbH', 'Beratung', 'Hannover')
        self.ev = dict(sensor=discovery.SENSOR+'QA', kind='portal', verification=discovery.PORTAL,
                       disposition=discovery.REVIEW, entry='https://muster.de/jobs/',
                       legal='https://muster.de/impressum/')
        preview.save_review(self.db, 'BA', 'QA', self.signal, self.stamp, 'offen')
        linked.save(self.db, 'QA', self.stamp, self.ev)

    def pool(self):
        return market.research_pool(self.db, daily.project(self.db, []), self.now)

    def snapshot(self):
        self.db.execute('PRAGMA query_only=ON')
        pool = self.pool()
        return pool, registry.projection(self.db, pool, daily.project(self.db, []), self.now)

    def test_archival_routes_have_no_current_authority_or_exposed_addresses(self):
        for branch in ('eins', 'zwei'):
            daily.save(self.db, daily.land.LAND+'dienststellen/'+branch+'.html',
                       'Dienststelle '+branch, {}, self.stamp, complete=True)
        pool, historical = self.snapshot()
        before = self.db.total_changes
        edges = graph.observations(self.db, pool, pool, self.now)
        summary = graph.summarize(pool, historical, edges)
        self.assertEqual(summary['publisher_groups'], {'office':2, 'social_reviews':1})
        self.assertEqual(summary['shared_domains'], 1)
        self.assertEqual(summary['historical_only_in_gaps'], 3)
        self.assertEqual(summary['access_grants'], 0)
        self.assertNotIn('muster', json.dumps(summary).lower())
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(historical['with_address'], 0)
        self.assertEqual(historical['with_current_job'], 0)

    def test_missing_postcode_never_inherits_the_other_group(self):
        with self.db:
            self.db.execute("INSERT INTO directory_hint VALUES(?,?,?,?)",
                            (self.signal.employer, '30165 Hannover','https://muster.de/', self.stamp))
            self.db.execute('DELETE FROM linked_routes')
        pool, history = self.snapshot()
        evidence = graph.observations(self.db, pool, pool, self.now)
        summary = graph.summarize(pool, history, evidence)
        self.assertEqual(len(summary['same_label_without_transfer']['missing_postcode']), 1)
        self.assertEqual(summary['historical_only_in_gaps'], 0)

    def test_changed_record_and_issuer(self):
        for update in (dict(sensor=discovery.SENSOR+'OTHER'), dict(entry='https://other.de/jobs/'),
                       dict(legal='https://muster.de/login'), dict(partner='external'),
                       dict(obstacle='ACCESS_RESTRICTED'), dict(verification=None)):
            linked.save(self.db, 'QA', self.stamp, dict(self.ev, **update))
            pool, _ = self.snapshot()
            self.assertFalse(graph.observations(self.db, pool, pool, self.now))
            self.db.execute('PRAGMA query_only=OFF')
        linked.save(self.db, 'QA', self.now.isoformat(), self.ev)
        pool, _ = self.snapshot()
        self.assertFalse(graph.observations(self.db, pool, pool, self.now))

    def test_funding_operator_and_mirrors_are_not_transitive(self):
        # Similar names denote two distinct legal carriers. The city funds a
        # facility, the first carrier runs it, the second delegates recruiting.
        snapshot = '2019'
        statements = {
            graph.Relationship(0, 'funds', 'facility', 'city', 'city', snapshot, self.stamp),
            graph.Relationship(1, 'operates', 'facility', 'carrier', 'carrier', None, self.stamp),
            graph.Relationship(2, 'hires_via', 'recruiter', 'carrier2', 'carrier2', None, self.stamp),
        }
        for source in ('regional', 'state'):
            statements.add(graph.Relationship(1, 'links_to_site', 'https://muster.de/', source,
                                               'membership_directory', None, self.stamp))
        index = graph.relation_index(statements)
        self.assertNotIn((0, 'operates', 'facility'), index)
        self.assertNotIn((1, 'hires_via', 'recruiter'), index)
        self.assertNotIn((2, 'operates', 'facility'), index)
        self.assertEqual(index[1, 'links_to_site', 'https://muster.de/'], {'membership_directory'})
        self.assertEqual(len(index), 4)
        self.assertRaises(ValueError, graph.relation_index, [
            graph.Relationship(1, 'member_of', 'board', 'city', '', None, self.stamp)])
        facts = list(graph.assertions([
            graph.Edge(1, 'archive', 'historical_region', 'https://muster.eu/', '2019'),
            graph.Edge(1, 'directory', 'member_home', 'https://muster.de/', self.stamp)]))
        self.assertEqual((facts[0].snapshot, facts[0].observed), ('2019', None))
        self.assertEqual((facts[1].snapshot, facts[1].observed), (None, self.stamp))
        self.assertEqual(facts[2].predicate, 'member_of')
        self.assertFalse(any(f.predicate in ('hires_via', 'operates') for f in facts))

    def test_damaged_link_evidence_does_not_create_a_route(self):
        for invalid in ('{', '[]', 'null'):
            with self.db:
                self.db.execute('UPDATE linked_routes SET data=?', (invalid,))
            pool, _ = self.snapshot()
            self.assertFalse(graph.observations(self.db, pool, pool, self.now))
            self.db.execute('PRAGMA query_only=OFF')

    def test_exact_lineage_required(self):
        pool = self.pool()
        self.assertRaises(ValueError, graph.observations, self.db, pool, pool, self.now)
        self.snapshot()
        for change in (dict(label='musterhilfe ag'), dict(town='Burgdorf'), dict(postal='30165')):
            live = deepcopy(pool)
            live['groups'][0].update(change)
            self.assertFalse(graph.observations(self.db, pool, live, self.now))

    def test_changed_publisher_locator_not_joined(self):
        daily.save(self.db, daily.land.LAND+'dienststellen/alpha.html',
                   'Dienststelle Alpha', {}, self.stamp, complete=True)
        with self.db:
            self.db.execute('UPDATE daily_source SET office=?', (daily.land.LAND+'dienststellen/beta.html',))
        pool, _ = self.snapshot()
        self.assertEqual({e.relation for e in graph.observations(self.db, pool, pool, self.now)},
                         {'historical_board'})
