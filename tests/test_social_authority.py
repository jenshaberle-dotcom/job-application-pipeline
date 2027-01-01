import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts.check_classic_documentation_truth import check_authority


class AuthorityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        repo = Path(__file__).resolve().parents[1]
        self.assertEqual(check_authority(repo), [])
        self.index = self.root / 'docs/current/authority.json'
        self.data = json.loads((repo / 'docs/current/authority.json').read_text())
        for name in self.data['files']:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / name, self.root / name)
        self.index.write_text(json.dumps(self.data))

    def test_unknown_input(self):
        (self.index.parent / 'old.md').touch()
        self.assertIn('unclassified: docs/current/old.md', check_authority(self.root))

    def test_modified_input(self):
        (self.root / 'README.md').write_text('Cloud only')
        self.assertTrue(any('review required: README.md' in i for i in check_authority(self.root)))

    def test_no_second_scope(self):
        self.data['files']['docs/current/REENTRY.md']['use'] = 'scope'
        self.index.write_text(json.dumps(self.data))
        self.assertIn('expected workflow: docs/current/REENTRY.md', check_authority(self.root))

    def test_missing_scope(self):
        (self.index.parent / 'SOCIAL.md').unlink()
        self.assertIn('missing or unsafe: docs/current/SOCIAL.md', check_authority(self.root))

    def test_unknown_default(self):
        self.data['default'] = 'scope'
        self.index.write_text(json.dumps(self.data))
        self.assertTrue(check_authority(self.root))

    def test_preview_exception_cannot_expand_global_access_even_after_rehash(self):
        import hashlib
        key = 'docs/current/FREEZE-II-CONNECTOR-ACTIVATION-AUTHORITY.md'
        path = self.root/key
        original = path.read_text()
        for field in ('activation_allowed','production_allowed','rcc_allowed','local_preview_scope',
                      'preview_policy_pilot','pilot_live_access','alternative_identity_mode'):
            for text in (original+'\n'+field+': true\n', original.replace(field+':','removed:')):
                path.write_text(text)
                self.data['files'][key]['sha256']=hashlib.sha256(path.read_bytes().replace(b'\r\n',b'\n')).hexdigest()
                self.index.write_text(json.dumps(self.data))
                self.assertIn('invalid activation boundary: '+field,check_authority(self.root))
