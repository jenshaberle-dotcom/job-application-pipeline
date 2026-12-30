"""Verified same-volume Preview exchange. Nothing under Runtime/JAP is managed here."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import io
import os
import re
import stat
import sys
import zipfile

CACHE = Path('C:/Development/Runtime/Cache/JAP-Social-Release')
PREVIEW = Path('C:/Development/Applications/JAP/Preview')


def checked(path):
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('absolute path required')
    for part in (*reversed(path.parents),path):
        meta = part.lstat()
        if stat.S_ISLNK(meta.st_mode) or getattr(meta,'st_file_attributes',0) & 1024:
            raise ValueError('redirected path')
    if path.resolve(strict=True) != path:
        raise ValueError('unexpected path')
    if not stat.S_ISDIR(meta.st_mode) and (not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1):
        raise ValueError('not a single regular file')
    return path


def manifest(path, digest):
    data = checked(path).read_bytes()
    if hashlib.sha256(data).hexdigest()!=digest.lower():
        raise ValueError('package drift')
    files = {}
    seen = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.infolist()
        if not info or len(info)>256 or sum(i.file_size for i in info)>256_000_000:
            raise ValueError('package size')
        for item in info:
            name = item.filename
            if (name!=item.orig_filename or name in files or
                    stat.S_IFMT(item.external_attr>>16) not in (0,stat.S_IFREG) or
                    not re.fullmatch(r'(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_.-]+\.(?:exe|dll|json|py|html|js|css)',name)):
                raise ValueError('unsafe archive member')
            for i, part in enumerate(name.split('/')):
                if re.fullmatch(r'con|prn|aux|nul|(?:com|lpt)[0-9]',part.split('.')[0],re.I):
                    raise ValueError('device name')
                prefix = '/'.join(name.split('/')[:i+1])
                if seen.setdefault(prefix.lower(),prefix)!=prefix:
                    raise ValueError('case collision')
            files[name] = archive.read(item)
    return files


def dirs(files):
    return {p.as_posix() for name in files for p in Path(name).parents if p!=Path('.')}


def verify(root, files):
    allowed = dirs(files)
    pending = [checked(root)]
    seen = set()
    while pending:
        for child in pending.pop().iterdir():
            path = checked(child)
            name = path.relative_to(root).as_posix()
            if path.is_dir():
                if name not in allowed:
                    raise ValueError('unknown directory')
                pending.append(path)
            else:
                if name not in files or path.read_bytes()!=files[name]:
                    raise ValueError('local changes protected')
                seen.add(name)
    if seen!=files.keys():
        raise ValueError('incomplete installation')


def discard(root, files):
    # Only a verified transaction tree, never an installation or unknown contents.
    verify(root,files)
    for name,data in files.items():
        path = checked(root/name)
        if path.read_bytes()!=data:
            raise ValueError('unexpected change')
        path.unlink()
    for name in sorted(dirs(files),key=len,reverse=True):
        checked(root/name).rmdir()
    checked(root).rmdir()


def move_verified(source, dest, files):
    verify(source,files)
    checked(dest.parent)
    if os.path.lexists(dest):
        raise ValueError('destination occupied')
    source.rename(dest)


def check_unlocked(dest,files):
    if os.name!='nt':
        return
    import ctypes
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    for name in files:
        handle = kernel.CreateFileW(str(checked(dest/name)),0x80000000,0,None,3,0,None)
        if handle == ctypes.c_void_p(-1).value:
            raise PermissionError('cannot obtain exclusive access')
        kernel.CloseHandle(ctypes.c_void_p(handle))


def exchange(dest, previous_zip, candidate_zip, previous, expected, *, recover=False):
    if os.name=='nt' and dest==PREVIEW:
        with idle_preview():
            return _exchange(dest,previous_zip,candidate_zip,previous,expected,recover)
    return _exchange(dest,previous_zip,candidate_zip,previous,expected,recover)


def _exchange(dest,previous_zip,candidate_zip,previous,expected,recover):
    cache = checked(previous_zip.parent)
    if (dest.name!='Preview' or checked(dest.parent).stat().st_dev!=cache.stat().st_dev
            or cache!=candidate_zip.parent or dest in cache.parents or cache==dest):
        raise ValueError('unexpected channel or volume')
    old = manifest(previous_zip,previous)
    new = manifest(candidate_zip,expected)
    if os.name=='nt' and dest==PREVIEW:
        required = {'JAP.Classic.Preview.exe','social_desktop.py','ui/index.html','scripts/social_preview_server.py'}
        if cache!=CACHE or not required<=old.keys() & new.keys():
            raise ValueError('invalid release')
    stage, backup = cache/'preview.incoming',cache/'preview.outgoing'
    if recover:
        # An interruption between renames leaves no runnable mixed installation.
        if not os.path.lexists(dest):
            move_verified(backup,dest,old)
        elif os.path.lexists(backup):
            verify(dest,new)
            verify(backup,old)
            discard(backup,old)
            return 'verified new'
        verify(dest,old)
        if os.path.lexists(stage):
            discard(stage,new)
        return 'verified previous'
    verify(dest,old)
    if os.path.lexists(backup) or os.path.lexists(stage):
        raise ValueError('pending exchange, inspect before recovery')
    check_unlocked(dest,old)
    stage.mkdir()
    for name,data in new.items():
        path = stage/name
        path.parent.mkdir(parents=True,exist_ok=True)
        checked(path.parent)
        with path.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    verify(stage,new)
    try:
        move_verified(dest,backup,old)
        try:
            move_verified(stage,dest,new)
            verify(dest,new)
        except BaseException:
            if os.path.lexists(dest):
                move_verified(dest,stage,new)
            move_verified(backup,dest,old)
            verify(dest,old)
            raise
    except BaseException:
        if os.path.lexists(stage):
            discard(stage,new)
        raise
    discard(backup,old)
    return 'verified new'


@contextmanager
def idle_preview():
    if os.name!='nt':
        raise RuntimeError('Windows only')
    import ctypes
    import subprocess
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None,False,r'Local\JAP.Classic.Preview')
    if not handle:
        raise OSError('mutex unavailable')
    try:
        if ctypes.get_last_error()==183:
            raise RuntimeError('Preview mutex active')
        subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',r"""
        $ErrorActionPreference='Stop'
        if (Get-CimInstance Win32_Process | Where-Object {
            $_.Name -eq 'JAP.Classic.Preview.exe' -or
            ($_.Name -match 'python|msedgewebview2' -and
             $_.CommandLine -match 'social_desktop.py|Runtime\\JAP\\Preview|JAP.Classic.Preview')
        }) {exit 1}
        """],check=True,timeout=20)
        yield
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def update(cache,dest,previous,expected):
    return exchange(dest,cache/'previous.zip',cache/'JAP-Classic-Preview.zip',previous,expected)


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('previous')
    parser.add_argument('expected')
    parser.add_argument('--candidate',required=True)
    parser.add_argument('--installed',default='JAP-Classic-Preview.zip')
    parser.add_argument('--recover',action='store_true')
    args = parser.parse_args()
    for name in (args.installed,args.candidate):
        if not re.fullmatch(r'JAP-Classic-(?:Preview|[0-9a-f]{8,40})\.zip',name):
            parser.error('invalid package name')
    print(exchange(PREVIEW,CACHE/args.installed,CACHE/args.candidate,
                       args.previous,args.expected,recover=args.recover))
