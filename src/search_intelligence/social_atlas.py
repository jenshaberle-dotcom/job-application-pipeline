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
