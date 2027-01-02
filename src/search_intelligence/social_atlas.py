"""Offline adapter for reviewed public organization observations. No networking."""
from collections import defaultdict
from . import social_registry as registry


def import_atlas(conn, pool, atlas, extracted):
    """Match a complete reviewed placement manifest, even when no URL survives.

    Extracted rows are (group_index, literal homepage, grade, role). Hashes
    from the earlier pilot identify candidate domains, never URL spellings.
    Missing strings are deliberately left unresolved. Keep sources separate.
    """
    version = registry.pool_version(pool)[0]
    if (atlas['overture']['release']!=registry.SOURCES['overture'][0]
            or atlas['osm']['source']!='https://download.geofabrik.de/europe/germany/niedersachsen/niedersachsen-261231.osm.pbf'):
        raise ValueError('unreviewed dataset release')
    manifest = atlas['group_summary']
    if (atlas['pool_version']!=version or len(manifest)!=len(pool['groups'])
            or set(extracted)-{'overture','osm','wikidata'}):
        raise ValueError('snapshot mismatch')
    audits = {}
    for entry in atlas['independent_audit']['results']:
        if entry['independent_portal'] is True:
            i = entry['group_index']
            if type(i)!=int or i in audits or not 0<=i<len(manifest):
                raise ValueError('conflicting portal audit')
            audits[i] = entry['portal_url']
    batches = defaultdict(list)
    for source in ('overture','osm','wikidata'):
        observed = defaultdict(list)
        for index,url,grade,role in extracted.get(source,()):
            if type(index)!=int or not 0<=index<len(manifest) or not url:
                raise ValueError('invalid local observation')
            observed[index,registry.host_key(url)].append((url,grade,role))
        for index,(group,item) in enumerate(zip(pool['groups'],manifest)):
            key = registry.atlas_key(group)
            if item['index']!=index or item['group_sha256']!=key:
                raise ValueError('different placement')
            for domain in item[source+'_domain_hashes']:
                for row in observed.pop((index,domain),[('', 'digest_only', 'domain')]):
                    batches[source].append((key,domain,*row))
            if source=='overture':
                portal = item['independent_portal_proof']
                if portal!=audits.get(index):
                    raise ValueError('inconsistent independent observation')
                if portal:
                    domain = registry.host_key(portal)
                    if not any(domain in item[k+'_domain_hashes'] for k in ('overture','osm','wikidata')):
                        raise ValueError('unbound portal')
                    batches['audit'].append((key,domain,portal,'observed','portal'))
        if observed:
            raise ValueError('unmatched observation')
    if conn.in_transaction:
        raise ValueError('separate transaction required')
    with conn:
        conn.execute('BEGIN')
        return {source:registry.ingest(conn,pool,version,source,
                atlas['independent_audit']['observed_at'] if source=='audit' else atlas['created_at'],rows)
                for source,rows in batches.items()}


def prepare(conn, pool, folder):
    """One-shot offline export from reviewed staging tables. No original sensor data."""
    import json
    from hashlib import sha256
    version = registry.pool_version(pool)[0]
    index = registry.group_index(pool)
    manifest = dict(schema=1,version=version,files={})
    folder.mkdir()
    for source,(release,licence) in registry.SOURCES.items():
        rows = conn.execute(f"""SELECT placement,lineage,domain,url,grade,relation,observed
            FROM registry_{source} WHERE version=? AND release=? AND licence=?
            ORDER BY placement,lineage,domain,url,grade,relation""",(version,release,licence)).fetchall()
        for key,identity,*_ in rows:
            groups = index[key]
            if identity!=(registry.lineage(groups[0]) if len(groups)==1 else ''):
                raise ValueError('incorrect lineage')
        raw = json.dumps(rows,separators=(',',':')).encode()
        (folder/(source+'.json')).write_bytes(raw)
        manifest['files'][source] = [release,licence,len(rows),sha256(raw).hexdigest()]
    raw = json.dumps(manifest,sort_keys=True).encode()
    (folder/'manifest.json').write_bytes(raw)
    return sha256(raw).hexdigest()


# Release integrity anchor only. The data and all per-source hashes stay local.
MANIFEST = '787c6ac7abe4222ede160e6c2b7b04d7561e2bef21f2d9f5eec150d7b32d2c3b'


def _read(path, expected, limit):
    import json
    import os
    import stat
    from hashlib import sha256
    for part in (path,*path.parents):
        st = part.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('redirect')
    before = path.lstat()
    if (path.resolve()!=path or not stat.S_ISREG(before.st_mode)
            or before.st_nlink!=1 or before.st_size>limit):
        raise ValueError('unsafe path')
    with path.open('rb') as f:
        if not os.path.samestat(before,os.fstat(f.fileno())):
            raise ValueError('changed file')
        data = f.read(limit+1)
    if len(data)>limit or sha256(data).hexdigest()!=expected:
        raise ValueError('integrity')
    return json.loads(data)


def startup(conn):
    """Native startup only. Never infer access or re-stamp imported evidence."""
    from pathlib import Path
    import sqlite3
    try:
        if not registry.members.permitted(conn) or conn.in_transaction:
            return 'unavailable'
        folder = Path(conn.execute('PRAGMA database_list').fetchone()[2]).parent/'Registry-v1'
        manifest = _read(folder/'manifest.json',MANIFEST,4096)
        version = manifest['version']
        if (manifest['schema']!=1 or not registry.HEX.fullmatch(version)
                or set(manifest['files'])!=set(registry.SOURCES)):
            raise ValueError('schema')
        with conn:
            conn.execute('BEGIN')
            for source,meta in registry.SOURCES.items():
                release,licence,count,checksum = manifest['files'][source]
                if (release,licence)!=meta or not 0<count<=10000:
                    raise ValueError('release')
                rows = _read(folder/(source+'.json'),checksum,1048576)
                if len(rows)!=count:
                    raise ValueError('length')
                items = set()
                for key,identity,domain,url,grade,role,stamp in rows:
                    if not registry.HEX.fullmatch(key) or identity!='' and not registry.HEX.fullmatch(identity):
                        raise ValueError('placement')
                    registry.validate(source,domain,url,grade,role,stamp)
                    items.add((version,key,identity,domain,url,grade,role,release,licence,stamp))
                if len(items)!=count:
                    raise ValueError('duplicate')
                registry.persist(conn,source,items)
        return 'loaded'
    except FileNotFoundError:
        return 'missing'
    except (ValueError,OSError,sqlite3.Error,KeyError,TypeError,OverflowError,RecursionError):
        return 'invalid'


# Optional, separately reviewed display projection. No import into the source tables.
PUBLICATIONS_SHA256 = '720d8a6a7844ca86a8e20a03539d3d1ae4e4d2abd69a41ae4301ebb436704fc6'


def publication_rows(packet, today):
    """Validate the entire private, non-actionable projection before display."""
    from datetime import date
    import re

    if (not isinstance(packet, dict) or set(packet) != {'schema', 'rows'}
            or packet['schema'] != 'publication-review.v1'
            or not isinstance(packet['rows'], list) or len(packet['rows']) > 500):
        raise ValueError('publication schema')
    fields = {'channel', 'employer', 'publisher', 'place', 'observed', 'proof', 'pattern', 'format'}
    for row in packet['rows']:
        if (not isinstance(row, dict) or set(row) != fields
                or not all(isinstance(v, str) for v in row.values())
                or row['channel'] not in ('board', 'site', 'association', 'unknown')
                or row['proof'] not in ('index', 'navigation_hint', 'identity_hold', 'legal_hold',
                                        'navigation_hold', 'conflicting_notice', 'unknown')
                or row['pattern'] not in ('single', 'repeated', 'unknown', 'historical', 'empty_notice')
                or row['format'] not in ('web', 'pdf', 'caption', 'unknown')):
            raise ValueError('publication fields')
        for key in ('employer', 'publisher', 'place'):
            label = row[key]
            if label and (not re.fullmatch(r"[\w .&()’'-]{1,140}", label)
                          or label.strip() != label or re.search(r'\d{6}|(?:\d[ .-]*){7}', label)):
                raise ValueError('invalid public label')
        stamp = date.fromisoformat(row['observed'])
        if (stamp.isoformat() != row['observed'] or stamp > today
                or row['channel'] == 'unknown' and (row['employer'] or row['place'])
                or row['pattern'] == 'repeated' and not all(row[k] for k in ('employer','publisher'))
                or row['channel'] == 'association' and row['proof'] == 'navigation_hint'
                or row['proof'] in ('identity_hold', 'legal_hold', 'navigation_hold', 'conflicting_notice')
                and row['channel'] != 'unknown'):
            raise ValueError('invalid publication evidence')
    return packet['rows']


def publications(conn):
    from datetime import date
    from pathlib import Path
    if PUBLICATIONS_SHA256 is None or not registry.members.permitted(conn):
        return dict(status='unavailable', rows=[])
    try:
        folder = Path(conn.execute('PRAGMA database_list').fetchone()[2]).parent / 'Registry-v1'
        data = _read(folder / 'publications.json', PUBLICATIONS_SHA256, 524288)
        return dict(status='loaded', rows=publication_rows(data, date.today()))
    except FileNotFoundError:
        return dict(status='missing', rows=[])
    except (ValueError, OSError, TypeError, OverflowError, RecursionError):
        return dict(status='invalid', rows=[])
