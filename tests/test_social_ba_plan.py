"""Read-only BA priorities. Synthetic public observations, no research dispatch."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from hashlib import sha256
import json
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from scripts import social_preview_server as server
from src.search_intelligence import social_daily as daily, social_market as ba, social_members as members
from src.search_intelligence.social_preview import save_review

STAMP = datetime(2026,12,31,11).astimezone()
NAME = 'Beispielverein e. V.'
PLACE = '30165 Hannover'
HOME = 'https://www.beispielverein.de/'
SEED = NAME, PLACE, HOME
KEY = members.key_for(SEED)


def seed(c, now, leads):
    daily.setup(c)
    cursor = ba.resume(c)
    stats = dict(pages=[dict(term='Sozialarbeit',town='Hannover',page=1)],errors=0,unique=len(leads))
    ba.store(c,leads,now.isoformat(),stats)
    ba.checkpoint(c,cursor,stats,(now+timedelta(seconds=1)).isoformat())
    return stats


def lead(ref, name=NAME, town='Hannover', postal='30165', title='Sozialarbeit', **extra):
    fields={'Angebot':'Arbeit',**extra}
    if postal is not None:
        fields['Arbeitsort-PLZ']=postal
    return ref,ba.Signal(name,title,town,sensor_fields=tuple(fields.items()))


@patch('src.search_intelligence.social_transport.ba_authorized', new=lambda: True)  # Historical fixture only
class PriorityPlan(TestCase):
    def setUp(self):
        root=self.enterContext(TemporaryDirectory(prefix='JAP-Social-QA-'))
        self.c=self.enterContext(closing(sqlite3.connect(Path(root)/'fixture.sqlite3')))
        self.now=self.enterContext(patch.object(daily,'now',return_value=STAMP+timedelta(seconds=5)))
        for name in ('socket.getaddrinfo','socket.socket.connect',
                     'src.search_intelligence.social_discovery.discover',
                     'src.search_intelligence.social_research.choose_local'):
            self.enterContext(patch(name,side_effect=AssertionError('no dispatch')))

    def project(self):
        before=self.c.total_changes
        data,targets=server.selectable(self.c)
        self.assertEqual(before,self.c.total_changes)
        return data['daily']['ba_plan'],data['job_readiness'],targets

    def directory(self, when=STAMP):
        self.c.execute('INSERT OR REPLACE INTO directory_hint VALUES(?,?,?,?)',(*SEED,when.isoformat()))

    def test_frequency_then_distinct_identity_no_evidence_or_note_transfer(self):
        leads=[lead('A'),lead('B',name='Beispielverein e.V.',title='Sozialpädagogik'),
               lead('C',town='Lehrte',postal='31275'),lead('D',postal='30159'),
               lead('E',name='Beispiel Verein e. V.'),lead('F',name='Beispielverein gGmbH'),
               lead('G',name='Maße e. V.'),lead('H',name='Masse e. V.'),lead('I',postal=None)]
        seed(self.c,STAMP,leads)
        self.directory()
        plan,jobs,targets=self.project()
        self.assertEqual((plan['hints'],len(plan['groups']),plan['repeated'],plan['without_postal']),(9,8,1,1))
        group=plan['groups'][0]
        self.assertEqual((group['stage'],group['ids']),('directory',[-1,-3]))
        self.assertEqual(plan['open_hints'],7)
        self.assertEqual((plan['registered'],plan['repeated_inventory'],plan['portals']),(0,0,0))
        self.assertEqual(len(targets),9)
        self.assertTrue(all(not j.get('source_url') and j['product_readiness_status']=='review' for j in jobs))
        self.assertNotIn('https:',json.dumps(plan))
        versions=[j['recheck'] for j in jobs if j['silver_job_id'] in group['ids']]
        self.assertEqual([server.resolve(self.c,v)[0] for v in versions],['A','B'])
        first=versions[0]
        save_review(self.c,'BA','A',leads[0][1],self.now.return_value.isoformat(),'Abruf gescheitert')
        self.assertRaises(server.SelectionConflict,server.resolve,self.c,first)
        after,_,_=self.project()
        self.assertEqual(after['hints'],8)
        self.assertNotIn(-1,[i for g in after['groups'] for i in g['ids']])

    def test_missing_postal_keeps_unverified_group_no_join(self):
        seed(self.c,STAMP,[lead('1',postal=None),lead('2',postal=None)])
        self.directory()
        plan,_,_=self.project()
        self.assertEqual((plan['hints'],plan['open_hints'],plan['repeated']),(2,2,1))
        self.assertEqual(plan['groups'][0]['stage'],'open')
        self.assertFalse(self.c.execute("SELECT 1 FROM sqlite_master WHERE name='preview_member'").fetchone())

    def test_conflicts_exclusions_dates_and_mismatched_observations(self):
        seed(self.c,STAMP,[lead('valid'),lead('postal',postal='99999'),
             lead('blank',postal=''),lead('multi',**{'Mehrere Arbeitsorte':'Hannover · Lehrte'}),
             lead('conflict',Sensorabgleich='Widerspruch'),lead('broken',Anzeigenende='unknown'),
             lead('expired',Anzeigenende='2026-12-30'),lead('early',Erstveröffentlichung='2027-01-01'),
             lead('other'),lead('stale'),lead('skip')])
        self.c.execute("UPDATE ba_fields SET checked='other' WHERE ref='other'")
        self.c.execute("UPDATE social_reviews SET checked='other' WHERE ref='stale'")
        self.c.execute("UPDATE social_reviews SET status='excluded' WHERE ref='skip'")
        self.assertEqual(self.project()[0]['groups'][0]['ids'],[-1])
        self.assertEqual(self.project()[0]['hints'],1)

    def test_duplicate_reference_counts_once_and_conflicting_reference_is_withheld(self):
        seed(self.c,STAMP,[lead('A'),lead('B')])
        # An old index or import may contain duplicate observations.
        self.c.execute('ALTER TABLE ba_fields RENAME TO previous_fields')
        self.c.execute('CREATE TABLE ba_fields AS SELECT * FROM previous_fields')
        self.c.execute("INSERT INTO ba_fields SELECT * FROM previous_fields WHERE ref='A'")
        self.c.execute("INSERT INTO ba_fields SELECT ref,checked,'{}' FROM previous_fields WHERE ref='B'")
        self.assertEqual(self.project()[0]['groups'][0]['ids'],[-1])

    def test_old_and_failed_batches_cannot_supply_priority(self):
        stats=seed(self.c,STAMP,[lead('A')])
        for when in (STAMP-timedelta(seconds=1),STAMP+timedelta(days=1)):
            self.now.return_value=when
            self.assertEqual(self.project()[0],dict(state='stale',groups=[]))
        self.now.return_value=STAMP+timedelta(seconds=15)
        stats.update(errors=1)
        ba.checkpoint(self.c,ba.resume(self.c),stats,self.now.return_value.isoformat())
        self.assertEqual(self.project()[0],dict(state='incomplete',groups=[]))

    def test_stale_directory_and_identical_host_do_not_grant_binding(self):
        seed(self.c,STAMP,[lead('A')])
        self.directory(STAMP-timedelta(days=1))
        self.assertEqual(self.project()[0]['open_hints'],1)
        self.directory()
        self.c.execute('INSERT INTO directory_hint VALUES(?,?,?,?)',('Zweiter e. V.',PLACE,HOME,STAMP.isoformat()))
        self.assertEqual(self.project()[0]['open_hints'],1)

    def test_registration_complete_recheck_and_stop_never_confirm_ba_posting(self):
        seed(self.c,STAMP,[lead('X'),lead('Y')])
        self.directory()
        self.c.execute('CREATE TABLE preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
        recipe=dict(version=1,imprint=HOME+'impressum/',entry=HOME+'stellenangebote/',board=HOME+'stellenangebote/')
        state=dict(seed=SEED,recipe=recipe,status='grün',attempt=STAMP.isoformat(),success=STAMP.isoformat(),
                   complete_at=STAMP.isoformat(),current={},snapshot={},inventory={},error='',
                   delta=dict(baseline=False,added=0,changed=0,missing=0))
        for stage,changes in [('repeat',{}),('baseline',dict(delta=dict(baseline=True))),
                              ('pending',dict(status='gelb',delta=None)),('blocked',dict(status='rot',delta=None))]:
            self.c.execute('INSERT OR REPLACE INTO preview_member VALUES(?,?)',(KEY,json.dumps({**state,**changes})))
            plan,jobs,_=self.project()
            self.assertEqual(plan['groups'][0]['stage'],stage)
            self.assertEqual(plan['repeated_inventory'],int(stage=='repeat'))
            self.assertEqual(plan['blocked'],int(stage=='blocked'))
            self.assertEqual(plan['registered'],1)
            self.assertTrue(all(j['source_url'] is None for j in jobs))

    def test_another_current_employer_job_is_not_the_ba_job(self):
        seed(self.c,STAMP,[lead('X'),lead('Y')])
        self.directory()
        self.c.execute('CREATE TABLE preview_member(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
        board=HOME+'stellenangebote/'
        recipe=dict(version=1,imprint=HOME+'impressum/',entry=board,board=board)
        url=board+'beratung/'
        number=sha256(url.encode()).hexdigest()
        item=dict(url=url,number=number,title='Sozialarbeit',posted='2026-12-27',start='',
                  deadline='2027-01-12',city='Hannover',postal='30165',hash='fixture')
        inventory={number:item}
        state=dict(seed=SEED,recipe=recipe,status='grün',attempt=STAMP.isoformat(),success=STAMP.isoformat(),
                   complete_at=STAMP.isoformat(),current=inventory,inventory=inventory,error='',
                   delta=dict(baseline=False,added=0,changed=0,missing=0))
        self.c.execute('INSERT INTO preview_member VALUES(?,?)',(KEY,json.dumps(state)))
        plan,jobs,_=self.project()
        self.assertEqual((plan['hints'],plan['portals'],plan['repeated_inventory']),(2,1,1))
        self.assertEqual(plan['groups'][0]['unassigned'],1)
        self.assertEqual([j['origin'] for j in jobs if j.get('source_url')],['Mitglied'])
        self.assertEqual([j['product_readiness_status'] for j in jobs if j['origin']=='BA'],['review']*2)

    def test_daily_entry_never_dispatches_ba_only_and_reopens_same_snapshot(self):
        def capture(key,*,cursor,stats,progress):
            stats.update(pages=[dict(term='Sozialarbeit',town='Hannover',page=1)],errors=0)
            return [lead('one'),lead('two',title='Familienberatung')]
        with patch.object(ba,'collect',side_effect=capture) as collect,patch.object(
                daily,'directory'),patch.object(daily,'members',return_value={
                    ('Anderer e. V.',PLACE):'https://andere.de/'}),patch.object(
                daily,'refresh'),patch.object(members,'check',return_value=(None,{},False,0)) as check:
            daily.cycle(self.c,Event())
            daily.cycle(self.c,Event())
            self.assertEqual(collect.call_count,1)
            self.assertEqual(check.call_count,1)
            self.assertNotEqual(check.call_args.args[1][0],NAME)
        plan,jobs,_=self.project()
        self.assertEqual((plan['hints'],plan['open_hints'],plan['repeated']),(2,2,1))
        self.assertEqual(plan['groups'][0]['stage'],'open')
        db=self.c.execute('PRAGMA database_list').fetchone()[2]
        with closing(server.preview_connection(Path(db),'ro')) as other:
            self.assertEqual(server.selectable(other)[0]['daily']['ba_plan'],plan)

    def test_delayed_checkpoint_and_bad_metadata_cannot_mix_observations(self):
        stats=seed(self.c,STAMP,[lead('A'),lead('B')])
        self.c.execute("UPDATE ba_fields SET data='{' WHERE ref='B'")
        ba.checkpoint(self.c,ba.resume(self.c),stats,self.now.return_value.isoformat())
        plan,_,_=self.project()
        self.assertEqual(plan['hints'],1)
        self.assertEqual(plan['checked'],STAMP.isoformat())

    def test_two_postings_one_observed_route_one_hint_keeps_identity_open(self):
        seed(self.c,STAMP,[lead('A'),lead('B'),lead('X',name='Anderer e. V.')])
        self.directory()
        plan,jobs,_=self.project()
        self.assertEqual(len(plan['groups']),2)
        self.assertEqual(plan['groups'][0]['ids'],[-1,-3])
        self.assertEqual(plan['groups'][0]['stage'],'directory')
        self.assertEqual(plan['groups'][1]['stage'],'open')
        self.assertEqual(plan['portals'],0)
        self.assertTrue(all(j['product_readiness_status']=='review' for j in jobs))

    def test_utc_recheck_after_local_cycle_and_reverse_order_preserve_identity(self):
        ref,signal=lead('A')
        local='2026-12-31T12:00:01.123456+01:00'
        later='2026-12-31T11:00:01.123457+00:00'
        self.assertTrue(save_review(self.c,'BA',ref,signal,local,ba.PENDING))
        self.assertTrue(save_review(self.c,'BA',ref,signal,later,'new'))
        self.assertFalse(save_review(self.c,'BA',ref,signal,local,'older'))
        self.assertFalse(save_review(self.c,'BA',ref,signal,'2026-12-31T12:00:04','ambiguous'))
        self.assertEqual(self.c.execute('SELECT checked,reason FROM social_reviews').fetchone(),(later,'new'))

    def test_market_retains_newer_utc_observation_and_its_own_fields(self):
        first=lead('A',postal='30165')
        older=lead('A',postal='30159')
        later='2026-07-01T11:00:01+00:00'
        local='2026-07-01T12:59:59+02:00'
        ba.store(self.c,[first],later,{})
        self.assertEqual(ba.store(self.c,[older],local,{}),[])
        checked,fields=self.c.execute('SELECT checked,data FROM ba_fields').fetchone()
        self.assertEqual((checked,json.loads(fields)['Arbeitsort-PLZ']),(later,'30165'))
