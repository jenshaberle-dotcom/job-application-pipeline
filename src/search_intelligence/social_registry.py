"""Local employer evidence. No requests, executable recipes or access grants."""
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
import re

from . import social_members as members
from .social_discovery import candidate

# Source-separated tables. Keep the ODbL input independently replaceable.
SOURCES = {
    'overture': ('2026-12-16.0', 'CDLA-Permissive-2.0 / Foursquare © 2024 Foursquare Labs, Inc. Apache-2.0'),
    'osm': ('2026-12-31', '© OpenStreetMap contributors ODbL-1.0'),
    'wikidata': ('linked', 'Wikidata CC0-1.0'),
    'audit': ('independent', 'Local public portal observation'),
}
ROLES = {'overture': {'place'}, 'osm': {'name','operator'},
         'wikidata': {'linked'}, 'audit': {'portal'}}
GRADES = {'literal_local','normalized_local','similar_local','literal_region','normalized_region',
          'literal_other_location','normalized_other_location','linked','observed'}
HEX = re.compile('[a-f0-9]{64}')


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',',':')).encode()).hexdigest()


def location(g):
    return [g['label'],g['town'],g['postal']]


def lineage(g):
    return digest([location(g),sorted((o['origin'],o['token'],o['conflict']) for o in g['observations'])])


def atlas_key(g):
    return sha256(json.dumps(location(g),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def group_index(pool):
    index = defaultdict(list)
    for g in pool['groups']:
        index[atlas_key(g)].append(g)
    return index


def observed_host(url):
    # For comparison only. Preserve the exact stored spelling, including
    # absent trailing slash. Never turn this into a navigation request.
    if not isinstance(url,str):
        return None
    bare = re.fullmatch(r'https://[a-z0-9.-]+\.de',url)
    return candidate(url+'/' if bare else url)


def host_key(url):
    host = observed_host(url)
    if host:
        return sha256(host.removeprefix('www.').encode()).hexdigest()


def ingest(conn, pool, version, source, observed, rows):
    """Trusted local dataset preparation only. Never exposed to HTTP or the model.

    Each row is (placement digest, observed domain digest, optional literal URL,
    match grade, relation). A digest alone stays unresolved. No name/address
    fields or raw records are accepted from the datasets.
    """
    if not members.permitted(conn) or source not in SOURCES or pool_version(pool)[0]!=version:
        raise ValueError('invalid channel, source or snapshot')
    index = group_index(pool)
    release,license_text = SOURCES[source]
    prepared = set()
    for count,(key,domain,url,grade,relation) in enumerate(rows,1):
        if count>10000 or key not in index:
            raise ValueError('invalid placement')
        validate(source,domain,url,grade,relation,observed)
        groups = index[key]
        # A placement hash can collide for two unlocated sensor lineages.
        identity = lineage(groups[0]) if len(groups)==1 else ''
        prepared.add((version,key,identity,domain,url,grade,relation,release,license_text,observed))
    persist(conn,source,prepared)
    return len(prepared)


def validate(source,domain,url,grade,relation,observed):
    stamp = datetime.fromisoformat(observed)
    if not stamp.tzinfo or stamp>datetime.now(stamp.tzinfo):
        raise ValueError('invalid observation date')
    if (not HEX.fullmatch(domain)
            or not isinstance(url,str) or not (
                grade in GRADES and relation in ROLES[source] and url or
                (grade,relation,url)==('digest_only','domain',''))):
        raise ValueError('unknown observation')
    if source=='audit':
        if (grade!='observed' or not url or members.normalize(url)!=url or '#' in url
                or not re.fullmatch(r'/(?:[a-z-]+/){0,2}(?:stellenangebote|jobs|karriere|'
                                    r'stellenmarkt|arbeiten-bei-[a-z-]+)/?',members.endpoint(url).path)):
            raise ValueError('invalid portal')
    elif url and not members.ROOT.fullmatch(url):
        raise ValueError('not a public root')
    if url and host_key(url)!=domain:
        raise ValueError('unbound address')


def persist(conn,source,prepared):
    if source not in SOURCES:
        raise ValueError('invalid source')
    table = 'registry_'+source
    if not conn.in_transaction:
        raise ValueError("import transaction required")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS {table}(
        version TEXT, placement TEXT, lineage TEXT, domain TEXT, url TEXT, grade TEXT,
        relation TEXT, release TEXT, licence TEXT, observed TEXT,
        PRIMARY KEY(version,placement,lineage,domain,url,grade,relation,release))""")
    conn.executemany(f"""INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT DO UPDATE SET observed=excluded.observed
        WHERE julianday(excluded.observed)>julianday(observed)""",sorted(prepared))


def _same_member(seed, state, group):
    key = members.key_for(seed)
    return (tuple(state['seed'])==tuple(seed)
            and location(group)==[members.legal_key(seed[0]),seed[1][6:],seed[1][:5]]
            and not any(o['conflict'] for o in group['observations'])
            and [o['token'] for o in group['observations'] if o['origin']=='Directory']==[digest_member(key)]
            and members.valid_recipe(seed,state.get('recipe')))


def member_binding(seed, state, version, group):
    """Fingerprint only validated member evidence, including non-SOCIAL roles."""
    if (not _same_member(seed,state,group) or state.get('success')!=state['attempt']
            or not state.get('current')):
        return None
    key = members.key_for(seed)
    recipe = state['recipe']
    jobs = state['current']
    today = datetime.fromisoformat(state['attempt']).date()
    if not all(members.current_item(item,k,recipe,today) and
               item.get('member_key')==key for k,item in jobs.items()):
        return None
    return digest([version,lineage(group),key,recipe,state['attempt'],jobs])


def operational_binding(seed, state, group):
    """Local integrity check only. No new proof from an earlier pool snapshot."""
    version = state.get('pool_version')
    if not isinstance(version,str) or not HEX.fullmatch(version):
        return None
    jobs = state.get('current')
    if not isinstance(jobs,dict):
        return None
    if jobs:
        if not state.get('binding') or state['binding']!=member_binding(seed,state,version,group):
            return None
    elif not (_same_member(seed,state,group) and state.get('snapshot')=={} and state.get('complete_at')==state['attempt']
              and state.get('status')=='grün' and state.get('delta')):
        return None
    # Re-reading an identical directory entry during a later batch changes
    # its timestamp, not its key. The projection checks same-day freshness.
    facts = sorted((o['token'],sorted(map(digest,o['evidence']))) for o in group['observations']
                   if o['origin']!='Directory')
    return digest(['member-day-v1',version,members.key_for(seed),lineage(group),facts,
                   state['recipe'],state['attempt'],
                   state.get('binding'),state.get('status'),state.get('complete_at'),
                   state.get('snapshot'),state.get('delta'),state.get('inventory_scope')])


def observation_token(source,key):
    return sha256(json.dumps([source,key]).encode()).hexdigest()


def digest_member(key):
    return observation_token('Directory',key)


def bind_run(conn, runs):
    """Seal only new successful checked observations, never re-date an old job."""
    from . import social_daily, social_market
    if not runs or not members.permitted(conn):
        return
    states = members.records(conn)
    summary = social_daily.project(conn,[])
    pool = social_market.research_pool(conn,summary,social_daily.now())
    version = pool_version(pool)[0]
    directory = {o['token']:g for g in pool['groups'] for o in g['observations'] if o['origin']=='Directory'}
    with conn:
        for run in runs:
            key = run['id']
            state = states.get(key)
            group = directory.get(digest_member(key))
            if not state or not group or not run['requests']:
                continue
            seal = member_binding(state['seed'],state,version,group)
            if seal:
                state.update(binding=seal)
            state['pool_version'] = version
            local = operational_binding(state['seed'],state,group)
            if local:
                state['operational_binding'] = local
                conn.execute('UPDATE preview_member SET data=? WHERE id=?',(json.dumps(state),key))


def audit_checks(portals, linked, fresh, flags):
    """Compatibility only. Even an exact match requires a new reader decision."""
    stops = set()
    if len(portals)!=1:
        stops.add('ambiguous_portal')
    if not linked:
        stops.add('no_directory')
    if flags & {'competing','conflict','missing_place'}:
        stops.add('ambiguous_placement')
    if not fresh:
        stops.add('needs_fresh_directory')
    for _,seed,h in linked:
        if h['stage'] in ('blocked','excluded'):
            stops.add(h['stage'])
        if not members.ROOT.fullmatch(seed[2]) or not members.daily.clean(seed[0]):
            stops.add('unsupported_seed')
        if any(candidate(u)!=observed_host(seed[2]) for u in portals):
            stops.add('needs_independent_delegation')
    for url in portals:
        path = members.endpoint(url).path
        if members.MEMBER_SECTION.fullmatch(path):
            stops.add('needs_observed_listing')
        elif not (members.BOARD.fullmatch(path) or members.PORTAL.fullmatch(path)):
            stops.add('unsupported_entry')
    return sorted(stops)


def profile_candidates(conn,tables,pool,reports,domains,now):
    """Separate planning overlay. No mutation of the pinned source sets or reader choices."""
    from . import social_discovery as discovery, social_linked
    from .social_market import _placement, _same_day
    stats = dict(observed=0,rejected=0,conflicts=0,refs=0,groups=0,additional=0,overlap=0)
    if not {'linked_routes','social_reviews','ba_fields'} <= tables:
        return stats
    by_token = {}
    for g,row in zip(pool['groups'],reports,strict=True):
        for item in g['observations']:
            if item['origin']=='BA' and not item['conflict']:
                by_token[item['token']] = g,row,item
    query = """SELECT l.ref,l.checked,l.data,r.employer,r.title,r.city,b.data
               FROM linked_routes l LEFT JOIN social_reviews r
               ON r.ref=l.ref AND r.checked=l.checked AND r.origin='BA' AND r.status='review'
               LEFT JOIN ba_fields b ON b.ref=r.ref AND b.checked=r.checked
               WHERE length(l.data)<=65536 AND instr(l.data,'"profile_proof"')>0"""
    candidates = defaultdict(list)
    owners = defaultdict(set)
    def unique(pairs):
        fields = dict(pairs)
        if len(fields)!=len(pairs):
            raise ValueError('duplicate field')
        return fields
    for ref,stamp,raw,name,title,town,fields in conn.execute(query):
        stats['observed'] += 1
        try:
            ev = json.loads(raw,object_pairs_hook=unique)
            proof = ev['profile_proof']
            home = proof['home']
            host = candidate(home)
            g,row,item = by_token[observation_token('BA',ref)]
            postal = _placement(json.loads(fields,object_pairs_hook=unique),town,now.date())
            until = ev['ba_until']
            token = discovery.profile_lineage(ev['sensor'],name,title,town,postal,until,proof)
            if (not _same_day(stamp,now) or not re.fullmatch(r'[0-9]{4,6}-[a-zA-Z0-9_-]+-S',ref)
                    or not postal or location(g)!=[members.legal_key(name),town,postal]
                    or item['name']!=name or not any(f['source']=='social_reviews' and f['checked']==stamp
                        and f['today'] and f['state']=='review' for f in item['evidence'])
                    or ev['sensor']!=discovery.SENSOR+ref or ev['ba_check']!='exact'
                    or ev.get('location_list') or ev.get('partner') or ev.get('profile_gap') in ('entity','location')
                    or ev['profile_status']!='candidate' or ev['disposition'] not in (discovery.REVIEW,discovery.ORIGINAL)
                    or ev['obstacle'] not in (None,discovery.RESTRICTED,'INCOMPLETE','UNCONFIRMED','TENANT_UNPROVEN','NO_BOUND_ROUTE')
                    or ev['kind']!={None:'BA',discovery.SITE:'website',discovery.PORTAL:'portal'}[ev['verification']]
                    or (until is not None and datetime.fromisoformat(until).date()<=now.date())
                    or set(proof)!={'binding','home'} or not HEX.fullmatch(proof['binding'])
                    or not host or home!='https://'+host+'/' or host=='arbeitsagentur.de'
                    or (ev['verification'] and not ev.get('entry'))
                    or any(candidate(ev[k])!=host for k in ('entry','legal') if k in ev)
                    or ev['profile_lineage']!=token
                    or ev['profile_record']!=social_linked.profile_record(ref,stamp,token)):
                raise ValueError
            key = row['lineage']
            domain = host_key(home)
            candidates[key].append((ref,home,domain,proof['binding'],row))
            for value in (domain,proof['binding']):
                owners[value].add(key)
        except (ValueError,KeyError,AttributeError,TypeError,RecursionError,OverflowError):
            stats['rejected'] += 1
    shared = defaultdict(set)
    for lineage_id,values in domains.items():
        for value in values:
            shared[value].add(lineage_id)
    for key,observations in candidates.items():
        _,_,domain,binding,row = observations[0]
        if (len({(o[1],o[3]) for o in observations})!=1
                or any(len(owners[v])!=1 for v in (domain,binding))
                or shared[domain]-{key}
                or domains[key]-{domain} or set(row['flags']) & {'invalid','conflict','competing','shared_domain'}):
            stats['conflicts'] += len(observations)
            continue
        row['ba_profile_refs'] = len({o[0] for o in observations})
        stats['refs'] += row['ba_profile_refs']
        stats['groups'] += 1
        stats['overlap' if row['addresses'] or row['prior_addresses'] else 'additional'] += 1
    return stats


def projection(conn, pool, daily, now):
    """Read-only planning facts. No API URLs, user data or positive access bit."""
    from .social_market import _same_day
    from .social_census import POPULATION
    version = pool_version(pool)[0]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    sources = defaultdict(list)
    ambiguous = Counter()
    historical = Counter()
    prior = defaultdict(set)
    prior_audits = defaultdict(set)
    past_roots = defaultdict(set)
    unique = group_index(pool)
    for source in SOURCES:
        if 'registry_'+source not in tables:
            continue
        for v,k,identity,domain,url,grade,role,stamp in conn.execute(
                f'SELECT version,placement,lineage,domain,url,grade,relation,observed FROM registry_{source}'):
            if not identity:
                ambiguous[source]+=1
                continue
            if v!=version:
                historical[source]+=1
                if (len(unique.get(k,()))!=1 or lineage(unique[k][0])!=identity
                        or any(x['conflict'] for x in unique[k][0]['observations'])
                        or not isinstance(domain,str) or not HEX.fullmatch(domain)):
                    continue
                if source!='audit':
                    prior[identity].add(source)
                    if url and isinstance(url,str) and members.ROOT.fullmatch(url) and host_key(url)==domain:
                        past_roots[identity].add(url)
                elif url and host_key(url)==domain:
                    prior_audits[identity].add(url)
                continue
            sources[identity].append((source,k,domain,url,grade,role,stamp))
    hints = {}
    for h in (daily or {}).get('hints',[]):
        seed = h['employer'],h['place'],h['homepage']
        key = members.key_for(seed)
        hints[digest_member(key)] = (key,seed,h)
    host_counts = Counter(host_key(seed[2]) for _,seed,_ in hints.values())
    employer_counts = Counter(members.legal_key(seed[0]) for _,seed,_ in hints.values())
    archive = {}
    if 'social_census' in tables:
        for k,raw in conn.execute('SELECT company_key,evidence FROM social_census WHERE population=?',(POPULATION,)):
            try:
                entry = json.loads(raw)
                if (entry['key']==k and entry['origin']=='census' and entry['population']==POPULATION
                        and isinstance(entry.get('employer'),str)
                        and isinstance(entry.get('unverified_sites'),list)
                        and ['REGION_HANNOVER','SOCIAL'] in entry.get('memberships',[])):
                    archive[observation_token('CensusOrg',k)] = entry
            except (KeyError,ValueError,TypeError):
                continue
    states = members.records(conn)
    counts = Counter()
    reports = []
    domain_groups = defaultdict(list)
    profile_domains = {}
    for g in pool['groups']:
        domains,urls,origins = set(),set(),set()
        flags = set()
        roots = set()
        audit = []
        linked = []
        group_id = lineage(g)
        quality = set()
        relations = set()
        for source,k,domain,url,grade,role,stamp in sources[group_id]:
            if (k!=atlas_key(g) or not isinstance(domain,str) or not HEX.fullmatch(domain)
                    or not isinstance(url,str) or (url and host_key(url)!=domain)
                    or (source=='audit' and (not url or not candidate(url)))
                    or (url and source!='audit' and not members.ROOT.fullmatch(url))):
                flags.add('invalid')
                continue
            domains.add(domain)
            origins.add(source)
            if role in ROLES[source]:
                relations.add(source+'/'+role)
            quality.add(grade if grade in GRADES else 'unresolved')
            if url:
                urls.add(url)
                if source!='audit':
                    roots.add(url)
            if source=='audit':
                audit.append(url)
            elif grade!='literal_local':
                flags.add('weak_match')
        for o in g['observations']:
            if o['conflict']:
                flags.add('conflict')
            if o['origin']=='CensusOrg' and o['token'] in archive:
                entry = archive[o['token']]
                if members.legal_key(entry['employer'])==g['label']:
                    for site in entry.get('unverified_sites') or []:
                        if isinstance(site,str) and host_key(site):
                            origins.add('census')
                            flags.add('historical')
                            domains.add(host_key(site))
                            urls.add(site)
            if o['origin']=='Directory' and o['token'] in hints:
                key,seed,h = hints[o['token']]
                linked.append((key,seed,h))
                if host_key(seed[2]):
                    domains.add(host_key(seed[2]))
                    urls.add(seed[2])
                    origins.add('directory')
        if len(domains)>1 or len(linked)>1:
            flags.add('competing')
        if not g['postal'] or not g['town']:
            flags.add('missing_place')
        fresh = False
        row = dict(lineage=group_id,quality=sorted(quality),relations=sorted(relations),
                   prior_sources=sorted(prior[group_id]-origins),prior_addresses=len(past_roots[group_id]),
                   historical_digest_only=bool(prior[group_id] and not past_roots[group_id]),
                   origins=sorted(origins),domains=len(domains),addresses=len(urls),
                   audit_portal=bool(audit),flags=sorted(flags),registered=False,
                   current_jobs=0,complete=False,repeat=False,operational_jobs=0,
                   operational_repeat=False,directory_stage='unassessed',audit_same_host=False,
                   exact_portal_reobserved=False,prior_portal_reobserved=False,delegation='unverified')
        if len(linked)==1:
            key,seed,h = linked[0]
            state = states.get(key,{})
            fresh = _same_day(h['checked'],now)
            row['directory_stage'] = h['stage'] if fresh else 'stale'
            row['audit_same_host'] = any(bool(candidate(u)) and candidate(u)==observed_host(seed[2]) for u in audit)
            row['registered'] = bool(tuple(state.get('seed',()))==seed and state.get('recipe')
                                     and members.valid_recipe(seed,state['recipe']))
            unique_member = host_counts[host_key(seed[2])]==1 and employer_counts[members.legal_key(seed[0])]==1
            active = (fresh and row['registered'] and h['stage']=='registered'
                      and _same_day(state['attempt'],now) and unique_member)
            complete = (state.get('status')=='grün' and state.get('complete_at')==state.get('attempt')
                        and state.get('snapshot')==state.get('current'))
            repeat = complete and (state.get('delta') or {}).get('baseline') is False
            verified = (active and state.get('operational_binding')
                        and state['operational_binding']==operational_binding(seed,state,g))
            if verified:
                row['operational_jobs'] = len(state['current'])
                row['operational_repeat'] = repeat
            if (active and state.get('pool_version')==version and state.get('binding')
                    and (verified or 'operational_binding' not in state
                         and state['binding']==member_binding(seed,state,version,g))):
                row['current_jobs'] = len(state['current'])
                recipe = state['recipe']
                row['delegation'] = ('same_host' if candidate(recipe['board'])==observed_host(seed[2])
                                     else 'first_party_subdomain')
                routes = {recipe['entry'],recipe['board']}
                row['exact_portal_reobserved'] = bool(set(audit) & routes)
                row['prior_portal_reobserved'] = bool(prior_audits[group_id] & routes)
            if (fresh and h['stage'] in ('checked','registered')
                    and _same_day(state.get('attempt'),now) and tuple(state.get('seed',()))==seed
                    and complete and unique_member
                    and not flags.intersection({'conflict','missing_place'})
                    and (row['current_jobs'] or state.get('snapshot')==state.get('current')=={})):
                row['complete'] = True
                row['repeat'] = bool(row['registered'] and repeat and state.get('pool_version')==version
                                     and (row['current_jobs'] or row['operational_repeat']))
        # Join planning facts only. Never feed the imported address into dispatch.
        if not roots:
            row['root_comparison'] = 'no_literal_root'
        elif not linked:
            row['root_comparison'] = 'needs_directory'
        elif not fresh or flags or len(roots)!=1 or row['directory_stage'] in ('blocked','excluded'):
            row['root_comparison'] = 'review'
        elif linked[0][1][2] in roots:
            row['root_comparison'] = 'same_directory_root'
        else:
            row['root_comparison'] = 'review'
        if audit:
            row['audit_checks'] = audit_checks(audit,linked,fresh,flags)
        counts.update(origins)
        reports.append(row)
        profile_domains[group_id] = domains | {host_key(u) for u in past_roots[group_id]}
        for domain in domains:
            domain_groups[domain].append(row)
    for shared in domain_groups.values():
        if len(shared)>1:
            for row in shared:
                if 'shared_domain' not in row['flags']:
                    row['flags'].append('shared_domain')
                    # The shared-host check needs the complete pool. Carry
                    # it into the portal audit after the per-row checks.
                    if row['audit_portal']:
                        row['audit_checks'] = sorted(set(row['audit_checks']) | {'shared_domain'})
                if row['root_comparison']=='same_directory_root':
                    row['root_comparison'] = 'review'
    profiles = profile_candidates(conn,tables,pool,reports,profile_domains,now)
    return dict(ba_profiles=profiles,root_comparisons=dict(Counter(r['root_comparison'] for r in reports)),
                version=version,groups=reports,by_source=dict(counts),historical_rows=dict(historical),
                ambiguous_rows=dict(ambiguous),
                with_domain=sum(bool(r['domains']) for r in reports),
                with_address=sum(bool(r['addresses']) for r in reports),
                digest_only=sum(bool(r['domains']) and not r['addresses'] for r in reports),
                historical_pending=sum(bool(r['prior_addresses']) for r in reports),
                historical_digest_only=sum(r['historical_digest_only'] for r in reports),
                address_union=sum(bool(r['addresses'] or r['prior_addresses']) for r in reports),
                operational_with_current_job=sum(bool(r['operational_jobs']) for r in reports),
                operational_complete_repeat=sum(r['operational_repeat'] for r in reports),
                with_current_job=sum(bool(r['current_jobs']) for r in reports),
                complete_repeat=sum(r['repeat'] for r in reports),legal_denominator=None)


def pool_version(pool):
    """Freeze every lineage, including unresolved groups, separately from labels."""
    entries = {}
    for group in pool['groups']:
        placement = digest([group['label'],group['town'],group['postal']])
        for item in group['observations']:
            key = digest([placement,item['token']])
            if key in entries:
                raise ValueError('duplicate lineage')
            entries[key] = dict(placement=placement,origin=item['origin'],conflict=item['conflict'],
                                facts=sorted(digest(f) for f in item['evidence']))
    if len(entries)!=pool['observations']:
        raise ValueError('incomplete projection')
    return digest(['pool-v1',entries,pool['invalid']]),entries
