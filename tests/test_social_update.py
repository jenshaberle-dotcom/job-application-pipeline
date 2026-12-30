from pathlib import Path
import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import update_social_preview as u


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dest=self.root/'Preview'
        self.dest.mkdir()
        self.old={'app.dll':b'one','ui/old.js':b'v1'}
        self.new={'app.dll':b'two','ui/new.js':b'v2','src/new.py':b'addition'}
        for name,data in self.old.items():
            path=self.dest/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        self.before,self.after=self.root/'old.zip',self.root/'new.zip'
        self.a=self.pack(self.before,self.old)
        self.b=self.pack(self.after,self.new)

    def pack(self,path,files):
        with zipfile.ZipFile(path,'w') as z:
            for name,data in files.items():
                z.writestr(name,data)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def run_update(self,**kwargs):
        return u.exchange(self.dest,self.before,self.after,self.a,self.b,**kwargs)

    def test_exchange_and_reverse(self):
        self.assertEqual(self.run_update(),'verified new')
        u.verify(self.dest,self.new)
        u.exchange(self.dest,self.after,self.before,self.b,self.a)
        u.verify(self.dest,self.old)
        self.assertEqual(hashlib.sha256(self.before.read_bytes()).hexdigest(),self.a)

    def test_missing_extra_changed_and_digest(self):
        extra=self.dest/'private.txt'
        extra.write_bytes(b'private')
        self.assertRaises(ValueError,self.run_update)
        self.assertEqual(extra.read_bytes(),b'private')
        extra.unlink()
        app=self.dest/'app.dll'
        app.unlink()
        self.assertRaises(ValueError,self.run_update)
        app.write_bytes(b'changed')
        self.assertRaises(ValueError,self.run_update)
        app.write_bytes(b'one')
        self.b='0'*64
        self.assertRaises(ValueError,self.run_update)
        u.verify(self.dest,self.old)

    def test_archive_paths(self):
        for name in ('../outside.dll','/abs.dll','C:/outside.dll','UI/new.js','ui/CON.dll','app.dll:stream.dll'):
            self.b=self.pack(self.after,{**self.new,name:b'bad'})
            self.assertRaises(ValueError,self.run_update)
            u.verify(self.dest,self.old)

    def test_redirected_directory(self):
        path=self.dest/'ui'
        foreign=self.root/'external'
        path.rename(foreign)
        if os.name=='nt':
            import _winapi
            _winapi.CreateJunction(str(foreign),str(path))
        else:
            path.symlink_to(foreign,target_is_directory=True)
        self.assertRaises(ValueError,self.run_update)
        self.assertEqual((foreign/'old.js').read_bytes(),b'v1')

    def test_interrupted_switch_rolls_back(self):
        rename=Path.rename
        def fail(path,target):
            if path.name=='preview.incoming':
                raise PermissionError('locked')
            return rename(path,target)
        with patch.object(Path,'rename',fail):
            self.assertRaises(PermissionError,self.run_update)
        u.verify(self.dest,self.old)

    def test_recovery_between_renames(self):
        self.dest.rename(self.root/'preview.outgoing')
        self.assertEqual(self.run_update(recover=True),'verified previous')
        u.verify(self.dest,self.old)

    @unittest.skipUnless(os.name=='nt','Windows sharing')
    def test_real_file_lock(self):
        with (self.dest/'app.dll').open('rb'):
            self.assertRaises(PermissionError,self.run_update)
        u.verify(self.dest,self.old)
