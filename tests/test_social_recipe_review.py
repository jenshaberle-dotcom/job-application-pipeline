"""Synthetic observations. No stored draft can serve as a member recipe."""
from datetime import date
import json
import unittest

from scripts import social_recipe_review as review
from src.search_intelligence import social_members as members, social_registry as registry


DAY = date(2026,12,31)
HOME = 'https://qa-wiesenhaus.de/'


class Drafts(unittest.TestCase):
    def setUp(self):
        self.seed = ('Wiesenhaus Testverein e. V.', '30165 Hannover', HOME)
        obs = dict(origin='Directory', conflict=False, evidence=[], name=self.seed[0],
                   token=registry.digest_member(members.key_for(self.seed)))
        group = dict(label=members.legal_key(self.seed[0]), town='Hannover', postal='30165', observations=[obs])
        self.pool = dict(groups=[group], observations=1, invalid=0)
        self.key = registry.lineage(group)
        self.row = [self.key, HOME+'stellenangebote/', 'own', 'index', str(DAY), False]
        self.packet = dict(schema='route-review.v1', version=registry.pool_version(self.pool)[0],
                           roots={self.key:[HOME,False]}, rows=[self.row])

    def compile(self, domains=None):
        return review.compile_review(self.pool,self.packet,DAY,domains or {})

    def test_only_fingerprints_and_roles(self):
        self.packet['rows'] *= 2
        answer = self.compile()
        draft, = answer['drafts']
        self.assertEqual(draft['roles'], ['board'])
        self.assertEqual(answer['links'], 1)
        self.assertFalse(members.valid_recipe(self.seed,draft))
        self.assertFalse(answer['dispatch'])
        self.assertIsNone(answer['rights'])
        self.assertNotIn('https:',json.dumps(answer))
        self.assertNotIn(self.seed[0],json.dumps(answer))

    def test_reader_scopes(self):
        for path, expected in [('jobs/ausschreibungen/', ['board']),('karriere/', ['entry']),
                               ('jobs/', ['board','entry']),('mitarbeit/', ['entry_and_board'])]:
            self.assertEqual(review.roles(self.seed,HOME+path),expected)

    def test_no_guessed_transition_or_documents(self):
        for url in [HOME+'jobs/?key=5',HOME+'jobs/?',HOME+'jobs/#open',HOME+'karriere/news.pdf',
                    HOME+'about/',HOME+'bewerbung/jobs/',HOME.replace('//','//www.')+'jobs/',
                    HOME.replace('//','//jobs.')+'stellenangebote/', 'http://qa-wiesenhaus.de/jobs/']:
            self.row[1] = url
            self.assertEqual(self.compile()['holds'],{'route_hold':1})

    def test_no_role_transfer(self):
        for kind in ('external','shared','collective','facility'):
            self.row[2] = kind
            self.assertFalse(self.compile()['drafts'])
        self.row[2] = 'own'
        for signal in ('pdf','historical','notice','application'):
            self.row[3] = signal
            self.assertFalse(self.compile()['drafts'])
        self.row[3] = 'empty'
        self.assertEqual(self.compile()['drafts'][0]['signal'],'empty')

    def test_hold_and_conflicting_claim(self):
        self.row[-1] = True
        self.assertFalse(self.compile()['drafts'])
        self.packet['rows'].append(self.row[:-1]+[False])
        with self.assertRaises(ValueError):
            self.compile()

    def test_prior_directory_hold_and_competing_atlas(self):
        self.assertFalse(self.compile({'other':{registry.host_key(HOME)}})['drafts'])
        self.assertFalse(self.compile({self.key:{registry.host_key('https://qa-torwerk.de/')}})['drafts'])
        self.packet['roots'][self.key][1] = True
        self.assertEqual(self.compile()['holds'],{'directory_hold':1})

    def test_shared_publisher_and_unsafe_secondary_path_can_only_veto(self):
        other = dict(label='zweiter testverein e.v.', town='Hannover', postal='30165',
                     observations=[dict(origin='audit',token='a'*64,conflict=False,evidence=[])])
        self.pool['groups'].append(other)
        self.pool['observations'] += 1
        self.packet['version'] = registry.pool_version(self.pool)[0]
        second = [registry.lineage(other),self.row[1],'collective','index',str(DAY),False]
        self.packet['rows'].append(second)
        report = self.compile()
        self.assertEqual(report['paths'],1)
        self.assertEqual(report['shared'][registry.digest(self.row[1])],
                         {self.key:'own',second[0]:'collective'})
        self.assertFalse(report['drafts'])
        second[1] += '?example=1'
        self.assertEqual(self.compile()['holds'],{'shared_or_competing':1,'collective':1})

    def test_changed_cohort_version_or_future_date(self):
        for root in ({}, {self.key:[HOME.rstrip('/'),False]}):
            self.packet['roots'] = root
            with self.assertRaises((KeyError,ValueError)):
                self.compile()
        self.packet['roots'] = {self.key:[HOME,False]}
        self.row[4] = '2027-01-01'
        with self.assertRaises(ValueError):
            self.compile()
        self.row[4] = str(DAY)
        self.pool['invalid'] += 1
        with self.assertRaises(ValueError):
            self.compile()
