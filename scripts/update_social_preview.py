"""Replace only bytes matching the previous Preview package. Never access application data."""
import hashlib
from pathlib import Path
import os
import sys
import zipfile


def update(cache, dest, previous, expected):
    paths = [cache/'previous.zip', cache/'JAP-Classic-Preview.zip']
    for path, digest in zip(paths, [previous, expected]):
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest.lower():
            raise ValueError('package drift')
    if dest.resolve() != dest or not dest.is_dir():
        raise ValueError('unexpected installation path')
    with zipfile.ZipFile(paths[0]) as old, zipfile.ZipFile(paths[1]) as new:
        names = old.namelist()
        if names != new.namelist() or len(names) != len(set(names)):
            raise ValueError('file set changed')
        changed = []
        for name in names:
            path = dest/name
            if not path.resolve().is_relative_to(dest) or path.resolve() != path:
                raise ValueError('unexpected file path')
            if old.read(name) != path.read_bytes():
                raise ValueError('local changes protected')
            if new.read(name) != old.read(name):
                changed.append(name)
        installed = []
        try:
            for name in changed:
                replace(dest/name, new.read(name))
                installed.append(name)
            if any((dest/name).read_bytes() != new.read(name) for name in names):
                raise ValueError('installation verification failed')
        except Exception:
            for name in installed:
                replace(dest/name, old.read(name))
            raise
        print('verified', len(names), 'changed', len(changed))


def replace(path, data):
    temp = path.with_suffix(path.suffix+'.incoming')
    with temp.open('xb') as f:
        f.write(data)
    os.replace(temp, path)


if __name__ == '__main__':
    update(Path('C:/Development/Runtime/Cache/JAP-Social-Release'),
           Path('C:/Development/Applications/JAP/Preview'), *sys.argv[1:])
