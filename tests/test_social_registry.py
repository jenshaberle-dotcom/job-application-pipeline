"""No real source, profile, user database, or model required."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch

from src.search_intelligence import social_atlas as atlas, social_registry as registry
from src.search_intelligence import social_daily as daily, social_members as members
from src.search_intelligence.social_preview import preview_payload


class RegisterTests(TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory(prefix='JAP-Social-QA-'))
        self.path = Path(root)/'fixture.sqlite3'
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.now = datetime(2026,1,2,11,tzinfo=timezone.utc)
        self.enterContext(patch.object(daily,'now',return_value=self.now))
        daily.setup(self.db)
        with self.db:
            for zip_code,host in [('30165','one'),('30159','two')]:
                self.db.execute('INSERT INTO directory_hint VALUES(?,?,?,?)',
                    ('Testwerk GmbH',zip_code+' Hannover','https://'+host+'.de/',self.now.isoformat()))
        self.pool = self.read()['research_pool']
        self.url = 'https://two.de/'
        host = registry.host_key(self.url)
        self.atlas = dict(overture={'release':'2026-12-16.0'},
            osm={'source':'https://download.geofabrik.de/europe/germany/niedersachsen/niedersachsen-261231.osm.pbf'},pool_version=registry.pool_version(self.pool)[0],
            created_at=self.now.isoformat(),independent_audit=dict(observed_at=self.now.isoformat(),
            results=[dict(group_index=0,portal_url=self.url+'jobs/',independent_portal=True)]),
            group_summary=[dict(index=i,group_sha256=registry.atlas_key(g),
                independent_portal_proof=self.url+'jobs/' if i==0 else None,
                overture_domain_hashes=[host] if i==0 else [],
                osm_domain_hashes=[registry.host_key('https://other.de/')] if i==0 else [],
                wikidata_domain_hashes=[host] if i==0 else [])
                for i,g in enumerate(self.pool['groups'])])

    def read(self):
        return preview_payload(self.db)['source_connector_overview']

    def load(self,url=None):
        return atlas.import_atlas(self.db,self.pool,self.atlas,
            {'overture':[(0,url or self.url,'literal_local','place')]})

    def test_sources_stay_separate_after_restart_no_dispatch(self):
        self.assertEqual(self.load(),dict(overture=1,osm=1,wikidata=1,audit=1))
        changes = self.db.total_changes
        self.load()
        self.assertEqual(self.db.total_changes,changes)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('pragma query_only=on')
            overview = preview_payload(db)['source_connector_overview']['registry']
            self.assertEqual(db.execute('SELECT url FROM registry_osm').fetchone(),('',))
            self.assertIn('ODbL',db.execute('SELECT licence FROM registry_osm').fetchone()[0])
            self.assertEqual(db.execute('SELECT url FROM registry_overture').fetchone(),(self.url,))
        first,second = overview['groups']
        self.assertTrue(first['audit_portal'] and first['audit_same_host'])
        self.assertIn('competing',first['flags'])
        self.assertFalse(second['audit_portal'])
        self.assertEqual(second['origins'],['directory'])
        self.assertNotIn('https:',json.dumps(overview))
        self.assertEqual(overview['with_current_job'],0)
        self.assertFalse(members.records(self.db))

    def test_same_host_does_not_merge_organizations_or_authorize_visits(self):
        with self.db:
            self.db.execute("UPDATE directory_hint SET employer='Separate GmbH',home='https://two.de/' "
                            "WHERE place='30165 Hannover'")
        rows = self.read()['registry']['groups']
        self.assertEqual(len(rows),2)
        self.assertTrue(all('shared_domain' in r['flags'] and not r['registered'] for r in rows))
        self.assertNotEqual(rows[0]['lineage'],rows[1]['lineage'])
        shared = {('Testwerk GmbH','30159 Hannover'):'https://two.de/',
                  ('Separate GmbH','30165 Hannover'):'https://two.de/'}
        self.assertFalse(members.prospective(shared))
        board = dict(imprint='https://two.de/impressum/',board='https://two.de/jobs/')
        fingerprint = members.id_digest('42')
        ids = {members.scoped_number(members.key_for((*k,v)),board,fingerprint) for k,v in shared.items()}
        self.assertEqual(len(ids),2)
        changed = dict(board,board='https://two.de/stellenangebote/')
        self.assertNotIn(members.scoped_number(members.key_for((*next(iter(shared)),'https://two.de/')),
                                               changed,fingerprint),ids)

    def test_shared_seed_with_independent_audit_remains_review_only(self):
        self.atlas['group_summary'][0]['osm_domain_hashes'] = []
        self.atlas['group_summary'][1]['osm_domain_hashes'] = [registry.host_key(self.url)]
        self.load()
        first, second = self.read()['registry']['groups']
        self.assertIn('shared_domain',first['audit_checks'])
        self.assertIn('shared_domain',second['flags'])
        self.assertFalse(first['registered'] or first['current_jobs'])
        self.assertNotEqual(first['root_comparison'],'same_directory_root')
        self.assertFalse(members.records(self.db))

    def test_bare_root_retained_literally_and_delegation_not_guessed(self):
        self.assertEqual(registry.observed_host('https://branch.two.de'),'branch.two.de')
        self.load('https://two.de')
        self.assertEqual(self.db.execute('SELECT url FROM registry_overture').fetchone(),('https://two.de',))
        self.assertEqual(self.read()['registry']['with_current_job'],0)
        checks = registry.audit_checks(['https://www.two.de/jobs/'],
            [('key',('Testwerk GmbH','30159 Hannover','https://two.de'),dict(stage='unseen'))],True,set())
        self.assertEqual(checks,['needs_independent_delegation'])

    def test_wrong_snapshot_or_changed_group_cannot_inherit(self):
        self.load()
        with self.db:
            self.db.execute("UPDATE directory_hint SET employer='Other GmbH'")
        report = self.read()['registry']
        self.assertEqual(sum(report['historical_rows'].values()),4)
        self.assertTrue(all(row['origins']==['directory'] for row in report['groups']))
        self.atlas['pool_version'] = '0'*64
        self.assertRaises(ValueError,self.load)

    def test_failed_import_is_atomic(self):
        self.atlas['group_summary'][0]['osm_domain_hashes'] = ['bad']
        self.assertRaises(ValueError,self.load)
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'registry_%'").fetchall())

    def test_no_private_host_query_application_or_portal_substitution(self):
        for url in ('http://two.de/','https://two.de/?secret','https://127.0.0.1/',
                    'https://user@two.de/','https://two.de/apply','https://other-company.de/'):
            self.assertRaises(ValueError,self.load,url)
        for portal in ('https://two.de/login','https://two.de/#x','https://other-company.de/jobs/'):
            self.atlas['group_summary'][0]['independent_portal_proof'] = portal
            self.atlas['independent_audit']['results'][0]['portal_url'] = portal
            self.assertRaises(ValueError,self.load)

    def test_no_unapproved_channel(self):
        with closing(sqlite3.connect(':memory:')) as db:
            self.assertRaises(ValueError,atlas.import_atlas,db,self.pool,self.atlas,{})

    def bundle(self):
        self.load()
        folder = self.path.parent/'Registry-v1'
        pin = atlas.prepare(self.db,self.pool,folder)
        self.enterContext(patch.object(atlas,'MANIFEST',pin))
        with self.db:
            for source in registry.SOURCES:
                self.db.execute('DELETE FROM registry_'+source)
        return folder

    def test_startup_and_historical_lineage(self):
        self.bundle()
        self.db.execute('CREATE TABLE personal(note TEXT)')
        with self.db:
            self.db.execute("INSERT INTO personal VALUES ('sample')")
        self.assertEqual(atlas.startup(self.db),'loaded')
        changes = self.db.total_changes
        self.assertEqual(atlas.startup(self.db),'loaded')
        self.assertEqual(self.db.total_changes,changes)
        with self.db:
            self.db.execute("UPDATE directory_hint SET employer='Other GmbH' WHERE place='30165 Hannover'")
        report = self.read()['registry']
        self.assertEqual(report['historical_pending'],1)
        self.assertEqual(report['address_union'],2)
        self.assertEqual(report['historical_digest_only'],0)
        self.assertEqual(report['with_current_job'],0)
        with self.db:
            self.db.execute("UPDATE directory_hint SET home='https://moved.de/' WHERE place='30159 Hannover'")
        self.assertEqual(self.read()['registry']['historical_pending'],0)
        self.assertEqual(self.db.execute('SELECT * FROM personal').fetchall(),[('sample',)])

    def test_corrupt_last_source_rolls_back_and_offline_cache_survives(self):
        self.assertEqual(atlas.startup(self.db),'missing')
        folder = self.bundle()
        last = folder/'audit.json'
        good = last.read_bytes()
        last.write_bytes(b'[]')
        self.assertEqual(atlas.startup(self.db),'invalid')
        self.assertFalse(self.db.execute('SELECT * FROM registry_osm').fetchall())
        last.write_bytes(good)
        self.assertEqual(atlas.startup(self.db),'loaded')
        last.unlink()
        self.assertEqual(atlas.startup(self.db),'missing')
        self.assertTrue(self.read()['registry']['groups'][0]['audit_portal'])
        last.write_bytes(b'x'*1048577)
        self.assertEqual(atlas.startup(self.db),'invalid')

    def test_native_server_import_has_no_network_action(self):
        from scripts.social_preview_server import server
        root = self.path.parent
        (root/'assets').mkdir()
        self.bundle()
        with patch('socket.create_connection',side_effect=AssertionError):
            with server(root,self.path,native=False):
                self.assertFalse(self.db.execute('SELECT * FROM registry_osm').fetchall())
            with server(root,self.path,native=True):
                self.assertTrue(self.db.execute('SELECT * FROM registry_osm').fetchall())
                self.assertFalse(members.records(self.db))

    def test_links_are_not_release_files(self):
        folder = self.bundle()
        first = folder/'overture.json'
        (folder/'alias').hardlink_to(first)
        self.assertEqual(atlas.startup(self.db),'invalid')
        self.assertFalse(self.db.execute('SELECT * FROM registry_overture').fetchall())

    def test_exact_root_comparison_never_authorizes_a_request(self):
        self.atlas['group_summary'][0]['osm_domain_hashes'] = []
        self.atlas['group_summary'][0]['wikidata_domain_hashes'] = []
        self.load()
        daily_view = daily.project(self.db,[])
        for hint in daily_view['hints']:
            hint['stage'] = 'unseen'
        view = registry.projection(self.db,self.pool,daily_view,self.now)
        self.assertEqual(view['groups'][0]['root_comparison'],'same_directory_root')
        self.assertEqual(self.read()['registry']['groups'][0]['root_comparison'],'review')
        with patch('socket.create_connection',side_effect=AssertionError):
            report = registry.projection(self.db,self.pool,None,self.now)
        self.assertEqual(report['groups'][0]['root_comparison'],'needs_directory')
        self.assertFalse(report['groups'][0]['registered'])
        self.assertEqual(report['with_current_job'],0)
        self.assertFalse(members.records(self.db))

    def test_prior_fingerprint_is_visible_but_never_an_address(self):
        atlas.import_atlas(self.db,self.pool,self.atlas,{})
        with self.db:
            self.db.execute("UPDATE directory_hint SET employer='Other GmbH' WHERE place='30165 Hannover'")
        report = self.read()['registry']
        self.assertEqual(report['historical_digest_only'],1)
        self.assertEqual(report['historical_pending'],0)
        self.assertEqual(report['address_union'],report['with_address'])
        self.assertEqual(report['with_current_job'],0)

    def test_publication_review_uses_explicit_visible_edges_only(self):
        from scripts import social_source_graph as graph
        from copy import deepcopy

        self.load()
        self.db.execute('PRAGMA query_only=ON')
        changes = self.db.total_changes
        pool = deepcopy(self.pool)
        g = pool['groups'][0]
        g['label'] = 'muster gmbh'
        home = 'https://muster.de/'
        board = home+'wir-suchen/'
        legal = home+'about/'
        pdf = board+'2025_Stellenausschreibung.pdf'
        imprint = dict(source=home,target=legal,label='Impressum',visible=True,context='navigation')
        entry = dict(imprint,target=board,label='Wir suchen')
        document = dict(entry,source=board,target=pdf,label='2025_Stellenausschreibung.pdf',context='document')
        def review(*links, **changes):
            row = dict(lineage=registry.lineage(g), legal_name='Muster GmbH', role='office',
                       alias='', alias_source='', imprint=legal, career=board, observed='2026-01-01',
                       postal=g['postal'], town=g['town'], relation='own_entry',
                       location_source=home+'kontakt/', anchors=list(links))
            row.update(changes)
            packet = dict(rows=[row],version=registry.pool_version(pool)[0])
            cards = []
            result = graph.operator_review(self.db,pool,packet,self.now.date(),private_cards=cards)
            card, = cards
            self.assertNotIn('https:',str(card))
            self.assertEqual(card['place'], '')
            if card['proof'] == 'navigation_hint':
                self.assertEqual(card['employer'], row['legal_name'])
                self.assertEqual(card['channel'], 'site')
            else:
                self.assertEqual((card['employer'],card['publisher'],card['channel']), ('','','unknown'))
            self.assertTrue(result['review_only'])
            self.assertNotIn(home,str(result))
            return result['publication_review']

        with patch('socket.socket',side_effect=AssertionError), patch('socket.getaddrinfo',side_effect=AssertionError):
            self.assertEqual(review(imprint,entry,entry,document,document),
                             dict(placements={'navigation_hint':1},document_hints=1,contexts={}))
            other = home+'verein/mitarbeit/'
            self.assertEqual(review(imprint,dict(entry,target=other,label='Offene Stellen'),career=other)
                             ['placements'],{'navigation_hint':1})
            self.assertEqual(review(dict(document,target=''),relation='unconfirmed',role='unknown'),
                             dict(placements={'identity_hold':1},document_hints=0,
                                  contexts={'unlocated_pdf_label':1}))
            for bad in (dict(imprint,visible=False),dict(imprint,label='About'),
                        dict(imprint,target='https://other.de/about/')):
                self.assertEqual(review(bad,entry)['placements'],{'legal_hold':1})
            for bad in (dict(entry,visible=False),dict(entry,label='Wir suchen Freiwillige'),
                        dict(entry,source=legal),dict(entry,target='https://jobs.muster.de/jobs/')):
                self.assertEqual(review(imprint,bad,document)['placements'],{'navigation_hold':1})
            self.assertEqual(review(imprint,entry,dict(entry,target=other))['placements'],{'navigation_hold':1})
            for bad in (dict(document,visible=False),dict(document,source=home),
                        dict(document,target='https://other.de/stellenausschreibung.pdf'),
                        dict(document,target=pdf+'?x'),dict(document,label='Praktikum')):
                self.assertEqual(review(imprint,entry,bad)['document_hints'],0)
            for change in (dict(legal_name='Muster Tochter GmbH'),dict(postal=''),dict(relation='unconfirmed')):
                self.assertEqual(review(imprint,entry,document,**change)['placements'],{'identity_hold':1})
            for kind in ('past_news','past_pdf','training','volunteer','internship','participant','unknown'):
                self.assertEqual(review(imprint,dict(entry,context=kind)),
                                 dict(placements={'navigation_hold':1},document_hints=0,contexts={kind:1}))
            self.assertEqual(review(imprint,entry,document,dict(entry,context='empty_notice'))['placements'],
                             {'conflicting_notice':1})
            for bad in (dict(entry,visible='true'),dict(entry,context='current'),dict(entry,dispatch=True)):
                with self.assertRaises(ValueError):
                    review(imprint,bad)
            self.assertEqual(review()['placements'],{'legal_hold':1})
        self.assertEqual(self.db.total_changes,changes)

    def test_operator_review_is_passive_and_keeps_the_office_separate(self):
        from scripts import social_source_graph as graph
        from copy import deepcopy

        self.load()
        before = self.read()
        changes = self.db.total_changes
        self.db.execute('PRAGMA query_only=ON')
        pool = deepcopy(self.pool)
        a, b = pool['groups']
        for g in (a,b):
            g['label'] = 'muster gmbh'
        root = 'https://muster.de/'
        def fact(g, role):
            return dict(lineage=registry.lineage(g), legal_name='Muster GmbH',
                        alias='', alias_source='', imprint=root+'impressum/',
                        career=root+'unusual-entry/', role=role, town=g['town'],
                        postal=g['postal'], location_source=root+'orte/',
                        observed='2026-01-01', relation='own_entry')
        office, branch = fact(a,'office'), fact(b,'branch')
        version = registry.pool_version(pool)[0]

        def review(*rows):
            packet = dict(rows=list(rows), version=version)
            return graph.operator_review(self.db,pool,packet,self.now.date())

        with patch('socket.getaddrinfo',side_effect=AssertionError), patch(
                'socket.socket',side_effect=AssertionError):
            self.assertEqual(review(office)['assessed'],1)
            self.assertEqual(review(office,branch),
                             dict(review_only=True, groups=2, assessed=2,
                                  outcomes={'office':1,'branch':1}, operators=1))
            for change in (dict(role='job'),dict(role='service'),dict(role='brand'),
                           dict(town='Other'),dict(postal=a['postal']),dict(postal=''),
                           dict(legal_name='Muster Tochter GmbH'),dict(legal_name='Muster e.V.'),
                           dict(relation='unconfirmed'),dict(career='https://jobs.muster.de/jobs/'),
                           dict(location_source='https://other.de/orte/')):
                self.assertEqual(review(dict(branch,**change))['operators'],0)
            for change in (dict(registered=True),dict(current='yes'),dict(role='processor'),
                           dict(alias='Muster GmbH'),dict(observed='2026-01-03'),
                           dict(career=root+'jobs/?key=private'),dict(lineage='wrong')):
                with self.assertRaises(ValueError):
                    review(dict(branch,**change))
            with self.assertRaises(ValueError):
                review(branch,branch)
            for state in ('registered', 'current', 'recipe', 'permission', 'dispatch'):
                with self.assertRaises(ValueError):
                    review(dict(branch, **{state:'true'}))
            self.assertEqual(review(dict(branch,role='own_site'))['outcomes'],{'own_site':1})
            self.assertEqual(review(dict(branch,legal_name='Example GmbH',alias='Muster GmbH',
                                         alias_source=root+'alias/'))['operators'],0)
            other = dict(branch,legal_name='Other GmbH')
            self.assertEqual(review(office,other)['operators'],0)
            self.assertEqual(review(office,dict(branch,career=root+'jobs/'))['operators'],0)
            a['observations'][0]['token'] += 'changed'
            with self.assertRaises(ValueError):
                review(branch)
        self.assertEqual(self.db.total_changes,changes)
        self.assertEqual(self.read(),before)
