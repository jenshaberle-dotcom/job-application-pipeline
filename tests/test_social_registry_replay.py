"""Offline reconstruction, exact source joins and unresolved placements."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts import social_registry_replay as replay
from src.search_intelligence import social_atlas as atlas, social_registry as registry
from src.search_intelligence import social_daily as daily, social_market as market


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='JAP-Social-QA-')))
        self.db = self.enterContext(closing(sqlite3.connect(self.base/'fixture.sqlite3')))
        self.stamp = datetime(2026,1,1,tzinfo=timezone.utc)
        self.enterContext(patch.object(daily,'now',return_value=self.stamp))
        self.enterContext(patch('socket.create_connection',side_effect=AssertionError))
        daily.setup(self.db)
        url = 'https://testzentrum.de/'
        with self.db:
            self.db.execute('INSERT INTO directory_hint VALUES(?,?,?,?)',
                            ('Testzentrum GmbH','30165 Hannover',url,self.stamp.isoformat()))
        self.pool = market.research_pool(self.db,daily.project(self.db,[]),self.stamp)
        key = registry.atlas_key(self.pool['groups'][0])
        domain = registry.host_key(url)
        self.rows = dict(overture=[(0,url,'literal_local','place')],osm=[])
        self.report = dict(overture={'release':registry.SOURCES['overture'][0]},
            osm={'source':'https://download.geofabrik.de/europe/germany/niedersachsen/niedersachsen-261231.osm.pbf'},
            pool_version=registry.pool_version(self.pool)[0],created_at=self.stamp.isoformat(),
            independent_audit=dict(observed_at=self.stamp.isoformat(),
                results=[dict(group_index=0,portal_url=url+'jobs/',independent_portal=True)]),
            group_summary=[dict(index=0,group_sha256=key,independent_portal_proof=url+'jobs/',
                overture_domain_hashes=[domain],osm_domain_hashes=[domain],wikidata_domain_hashes=[domain])])
        self.overlay=[dict(index=0,group_sha256=key,has_combined_candidate=True)]
        atlas.import_atlas(self.db,self.pool,self.report,self.rows)
        self.pin = atlas.prepare(self.db,self.pool,self.base/'reference')
        self.enterContext(patch.object(atlas,'MANIFEST',self.pin))

    def test_release_replay_is_idempotent_and_does_not_export_sites(self):
        folder = self.base/'generated'
        replay.rebuild(self.db,self.pool,self.report,self.rows,folder)
        dest = self.base/'staged'
        replay.stage(folder,dest)
        before = [(p.name,p.stat().st_mtime_ns) for p in sorted(dest.iterdir())]
        replay.stage(folder,dest)
        self.assertEqual(before,[(p.name,p.stat().st_mtime_ns) for p in sorted(dest.iterdir())])
        self.db.execute('PRAGMA query_only=ON')
        result = replay.inspect(self.db,self.db,self.pool,self.overlay,self.report)
        self.assertEqual(result,replay.inspect(self.db,self.db,self.pool,self.overlay,self.report))
        self.assertNotIn('testzentrum',json.dumps(result).lower())
        self.assertEqual(result['audit'][0]['access'],'not_tested')
        self.assertFalse(result['audit'][0]['registered'])
        self.assertEqual(result['planning']['indices'],{'check_existing_scheduler':[0]})
        graph = result['source_graph']
        self.assertEqual(graph['audit_overlap'], {'controls':1, 'same_hostname':1, 'exact_link':0})
        self.assertNotIn('audit', graph['publisher_groups'])
        self.assertEqual(graph['represented_groups'], 1)
        self.assertNotIn('https:', json.dumps(graph))
        (dest/'extra').touch()
        self.assertRaises(ValueError,replay.stage,folder,dest)

    def test_snapshot_and_unrelated_pool_change(self):
        with self.db:
            self.db.execute("INSERT INTO directory_hint VALUES('Beispiel GmbH','30165 Hannover','https://beispiel.de/',?)",
                            (self.stamp.isoformat(),))
        self.db.execute('PRAGMA query_only=ON')
        result = replay.inspect(self.db,self.db,self.pool,self.overlay,self.report)
        self.assertEqual(result['current']['historical_pending'],1)
        self.assertIn('prior_version',result['audit'][0]['barriers'])
        self.assertTrue(result['audit'][0]['unchanged_lineage'])
        self.assertFalse(result['audit'][0]['portal_reobserved'])
        self.assertEqual(result['literal_transfer'],{'same_root_needs_reader':1})

    def test_change_of_identity_never_transfers_audit(self):
        with self.db:
            self.db.execute("UPDATE directory_hint SET employer='Anderer Verein e. V.'")
        self.db.execute('PRAGMA query_only=ON')
        result = replay.inspect(self.db,self.db,self.pool,self.overlay,self.report)
        self.assertFalse(result['audit'][0]['unchanged_lineage'])
        self.assertEqual(result['current']['historical_pending'],0)
        self.assertIn('no_directory',result['audit'][0]['barriers'])
        self.assertEqual(result['literal_transfer'],{'changed_or_ambiguous':1})

    def test_mixed_inputs_and_pin_mismatch(self):
        overlay = dict(pool_sha256='p',atlas_sha256='a',group_summary=self.overlay)
        self.assertRaises(ValueError,replay.verify_overlay,self.pool,overlay,'p','wrong')
        self.assertRaises(ValueError,replay.inspect,self.db,self.db,self.pool,self.overlay,self.report)
        with patch.object(atlas,'MANIFEST','a'*64):
            self.assertRaises(ValueError,replay.rebuild,self.db,self.pool,self.report,self.rows,self.base/'bad')

    def test_weak_or_competing_root_never_transfers(self):
        version = self.report['pool_version']
        summary = daily.project(self.db,[])
        def plan():
            return replay.transfer(self.db,version,self.pool,summary,self.stamp)
        self.assertEqual(plan(),{'same_root_needs_reader':1})
        summary['hints'][0]['checked'] = '2025-01-01T12:00:00+01:00'
        self.assertEqual(plan(),{'same_root_pending_refresh':1})
        with self.db:
            self.db.execute("UPDATE registry_overture SET grade='normalized_region'")
        self.assertEqual(plan(),{'weak_placement':1})
        with self.db:
            self.db.execute("UPDATE registry_overture SET url='https://other.de/'")
        self.assertEqual(plan(),{'different_root':1})

    def test_ba_publisher_selection_is_read_only_stratified_and_reproducible(self):
        from scripts import social_ba_publisher as publisher
        from src.search_intelligence import social_linked, social_preview
        from datetime import timedelta
        now = self.stamp+timedelta(hours=1)
        for i in range(11):
            name = ('Testzentrum GmbH' if i==0 else 'Doppel GmbH' if i in (1,2) else f'Beispiel {i} GmbH')
            city,postal = ('Barsinghausen','30890') if i==3 else ('Hannover','30165')
            stamp = (self.stamp-timedelta(days=3 if i==4 else 0)).isoformat()
            signal = market.Signal(name,'Beratung',city,
                                    sensor_fields=(('Angebot','Arbeit'),('Arbeitsort-PLZ',postal)))
            ref = f'12345-1234567{i}-S'
            social_preview.save_review(self.db,'BA',ref,signal,stamp,market.PENDING)
            social_preview.save_ba_fields(self.db,ref,stamp,signal)
            if i==5:
                social_linked.save(self.db,ref,stamp,{})
        pool = market.research_pool(self.db,daily.project(self.db,[]),now)
        self.assertRaises(ValueError,publisher.select,self.db,pool,set(),now)
        self.db.execute('PRAGMA query_only=ON')
        self.db.execute('BEGIN')
        before = self.db.total_changes
        hints,buckets = publisher.select(self.db,pool,{'beispiel 6 gmbh'},now)
        self.assertEqual(len(hints),5)
        self.assertEqual(len({h.signal.employer for h in hints}),5)
        self.assertEqual(buckets,dict(city_single=4,region_single=1,city_multiple=1))
        self.assertEqual({h.bucket for h in hints[:3]},set(buckets))
        self.assertEqual((hints,buckets),publisher.select(self.db,pool,{'beispiel 6 gmbh'},now))
        self.assertEqual(before,self.db.total_changes)

    def test_source_channels_do_not_prove_independence(self):
        with self.db:
            self.db.execute("""UPDATE registry_osm SET url='https://testzentrum.de/',
                              grade='literal_local',relation='operator'""")
        self.db.execute('PRAGMA query_only=ON')
        summary = daily.project(self.db,[])
        snapshot = registry.projection(self.db,self.pool,summary,self.stamp)
        result = replay.alternative(self.db,self.pool,snapshot,self.pool,summary)
        self.assertEqual(result['counts'],dict(literal=1,directory_lineage=1,directory_exact_multi_channel=1))
        self.assertEqual(result['first_stop'],{})
        self.assertEqual(result['ancestry'],'not_recorded')
        self.assertEqual(result['access_review'],'not_recorded')
        self.assertEqual(result['requests'],0)
        self.assertNotIn('testzentrum',json.dumps(result))

    def test_no_forecast_or_override(self):
        self.assertEqual(replay.capacity(342),dict(group_scenario=274,max_daily_visits=20,
                          minimum_days_without_rechecks=14,daily_shortfall=254,remaining_today=None))
