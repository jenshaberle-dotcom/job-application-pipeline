import argparse
from pathlib import Path
import zipfile

root = Path(__file__).resolve().parents[1]
cache = Path('C:/Development/Runtime/Cache/JAP-Social-Release')
parser = argparse.ArgumentParser()
parser.add_argument('--candidate', action='store_true', help='Build without replacing the installed release archive')
args = parser.parse_args()
archive = cache / ('JAP-Classic-Candidate.zip' if args.candidate else 'JAP-Classic-Preview.zip')
files = {}
for folder, prefix in [(cache/'publish', ''), (root/'frontend/control-center/dist', 'ui/')]:
    for f in folder.rglob('*'):
        if f.is_file() and f.suffix in ('.dll', '.exe', '.json', '.html', '.css', '.js'):
            files[prefix+f.relative_to(folder).as_posix()] = f
files['social_desktop.py'] = root/'scripts/social_desktop.py'
for name in ['scripts/social_preview_server.py', 'src/search_intelligence/origin_vacancy_identity.py',
             *['src/search_intelligence/social_'+x+'.py' for x in ('preview','transport','research','direct','portal','search','census','state','ats','agency','fit','routes','linked','coverage','regional','discovery','handoff')]]:
    files[name] = root/name
assert {'ui/index.html','JAP.Classic.Preview.exe'} <= files.keys()
if archive.is_symlink() or archive.parent.resolve() != cache:
    raise RuntimeError('Unexpected archive redirect')
with zipfile.ZipFile(archive, 'x' if args.candidate else 'w') as z:
    for name, f in sorted(files.items()):
        z.writestr(zipfile.ZipInfo(name), f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
print(len(files), 'files')
