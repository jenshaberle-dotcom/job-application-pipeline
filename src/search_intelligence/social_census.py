"""Offline import of the reviewed historical snapshot. No activation or extraction."""
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import zipfile

ARCHIVE = 'dd20b42150aaa1a6226ad70d1ec21d96c9799fc70bdcae486e304ac4d840b97e'
POPULATION = '233cfec179f156d04d7001e38fb8b6d0e6ca6cd8873f0a8f2bab25a698b8eb99'


def select(rows):
    selected = {}
    for row in rows:
        pairs = {(p['geography'], p['cohort']) for p in row['scope_memberships']}
        if ('REGION_HANNOVER', 'SOCIAL') not in pairs:
            continue
        key = row['company_key']
        item = dict(key=key, employer=row['company_name'], unverified_sites=row['websites'],
                    memberships=sorted(pairs), origin='census', population=POPULATION,
                    source_run='37284528867', source_date='2026-10-05')
        if selected.setdefault(key, item) != item:
            raise ValueError('conflicting company key')
    return list(selected.values())


def read_population(path):
    with Path(path).open('rb') as handle:
        data = handle.read(32320)
    if len(data) != 32319 or hashlib.sha256(data).hexdigest() != ARCHIVE:
        raise ValueError('unreviewed archive')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set()
        for member in archive.infolist():
            if (not re.fullmatch(r'connector-corpus/[a-z0-9_-]+\.json', member.filename)
                    or stat.S_ISLNK(member.external_attr >> 16) or member.file_size > 300000
                    or member.filename in names):
                raise ValueError('unsafe member')
            names.add(member.filename)
        payload = json.loads(archive.read('connector-corpus/multi-region-company-census.json'))
    recorded = payload.pop('population_digest')
    # Snapshot inventory was appended after the original population was signed off.
    payload.pop('source_snapshots')
    canonical = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    if recorded != POPULATION or hashlib.sha256(canonical).hexdigest() != POPULATION:
        raise ValueError('population mismatch')
    return select(payload['candidates'])


def import_preview(path, connection):
    rows = read_population(path)
    with connection:
        connection.execute('CREATE TABLE IF NOT EXISTS social_census '
                           '(population TEXT, company_key TEXT, evidence TEXT, '
                           'PRIMARY KEY(population, company_key))')
        connection.executemany('INSERT INTO social_census VALUES (?, ?, ?) '
                               'ON CONFLICT(population, company_key) DO NOTHING',
                               [(POPULATION, row['key'], json.dumps(row, sort_keys=True)) for row in rows])
    return rows
