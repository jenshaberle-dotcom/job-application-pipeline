"""Cross-sensor planning must not confer employer identity or access."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from unittest import TestCase

from src.search_intelligence import social_market as market
from src.search_intelligence.social_preview import save_ba_fields, save_review
from src.search_intelligence.social_census import POPULATION


class ResearchPoolTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.now = datetime(2026,12,31,12,tzinfo=timezone.utc)
        self.stamp = self.now.isoformat()

    def observe(self,ref,town='Hannover',postal='30165',name='Testwerk GmbH',old=False):
        signal = market.Signal(name,'Technik',town,sensor_fields=(
            ('Angebot','Arbeit'),('Arbeitsort-PLZ',postal)))
        stamp = (self.now-timedelta(days=2)).isoformat() if old else self.stamp
        save_review(self.db,'BA',ref,signal,stamp,'test',excluded=old)
        save_ba_fields(self.db,ref,stamp,signal)

    def pool(self,summary=None):
        changes = self.db.total_changes
        self.db.execute('PRAGMA query_only=ON')
        result = market.research_pool(self.db,summary,self.now)
        self.assertEqual(self.db.total_changes,changes)
        self.assertNotIn('https:',json.dumps(result))
        return result

    def test_distinct_refs_and_places_missing_location_conflicts(self):
        self.observe('1')
        self.observe('1')
        self.observe('2',old=True)
        self.observe('3',postal='30159')
        self.observe('4',town='Barsinghausen',postal='30890')
        self.observe('5',postal='')
        self.observe('6',postal='')
        self.observe('7',name='Testwerk gGmbH')
        self.db.execute('CREATE TABLE social_preview_ba(sensor_ref,company_name,city,checked,status)')
        self.db.executemany('INSERT INTO social_preview_ba VALUES (?,?,?,?,?)',
            [('1',n,'Hannover',self.stamp,'review') for n in ('Testwerk GmbH','Anderes Werk GmbH')])
        pool = self.pool()
        self.assertEqual((pool['observations'],pool['conflicting_refs'],pool['today']),(8,1,7))
        self.assertEqual((pool['without_postal'],len(pool['groups'])),(2,8))
        facts = [o for g in pool['groups'] for o in g['observations']]
        self.assertEqual(sum(o['conflict'] for o in facts),2)
        self.assertTrue(any(len(o['evidence'])==2 for o in facts))
        self.assertTrue(any(o['evidence'][0]['state']=='excluded' for o in facts))

    def test_historical_and_empty_sources_remain_without_grant(self):
        self.db.execute('CREATE TABLE social_census(population,company_key,evidence)')
        self.db.execute('CREATE TABLE census_health(company_key,employer,checked,state)')
        name = 'Testwerk GmbH'
        row = dict(key='X',employer=name,population=POPULATION,origin='census',
                   memberships=[['REGION_HANNOVER','SOCIAL']],source_date='2026-10-05',
                   unverified_sites=['https://invalid.test/'])
        self.db.execute('INSERT INTO social_census VALUES (?,?,?)',(POPULATION,'X',json.dumps(row)))
        self.db.execute('INSERT INTO census_health VALUES (?,?,?,?)',('X',name,self.stamp,'Keine offenen Stellen'))
        hints = [dict(employer=name,place='30165 Hannover',homepage='https://example.de/',
                      checked=self.stamp,stage='blocked')]
        pool = self.pool(dict(hints=hints,sources=[]))
        self.assertEqual(pool['by_origin'],{'Directory':1,'CensusOrg':1})
        self.assertEqual(len(pool['groups']),2)
        self.assertEqual(pool['directory_stages'],{'blocked':1})
        self.assertEqual((pool['registered_recipes'],pool['complete_today']),(0,0))
        self.assertEqual(sum(len(o['evidence']) for g in pool['groups'] for o in g['observations']),3)

    def test_whole_pool_gate_requires_reviewed_deduplication_and_same_employer(self):
        from src.search_intelligence.social_benchmark import pool_version,pool_report
        for n in range(6):
            self.observe(str(n),name=f'Verein Test {n}')
        pool = self.pool()
        version,items = pool_version(pool)
        ids = list(items)
        labels = {k:dict(version=version,entity=str(i%5),identity_evidence='independent')
                  for i,k in enumerate(ids)}
        proof = dict(version=version,agentic_portal='search',independent_binding='legal',
                     reusable_recipe='recipe',current_original='job',source_state='complete_current')
        checks = {str(n):proof.copy() for n in range(4)}
        def measure():
            return pool_report(pool,version,labels,checks)
        self.assertEqual(measure()['share'],0.8)
        self.assertTrue(measure()['meets_target'])
        self.assertEqual(measure()['stages']['profile_match'],0)
        self.assertEqual(measure()['unattempted'],1)
        for state in ('blocked','empty','partial','stale'):
            checks['3']['source_state'] = state
            self.assertFalse(measure()['meets_target'])
        checks['3'] = dict(proof,current_original=True)
        checks['4'] = dict(proof,agentic_portal=None)
        self.assertEqual(measure()['successes'],3)
        del labels[ids[-1]]
        self.assertIsNone(measure()['share'])
        self.assertIsNone(measure()['meets_target'])
        pool['invalid'] += 1
        with self.assertRaises(ValueError):
            measure()
