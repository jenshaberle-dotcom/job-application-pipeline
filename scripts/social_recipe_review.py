"""Compile observed links into local match predicates, never navigation instructions."""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from urllib.parse import urlsplit

from src.search_intelligence import social_members as members, social_registry as registry


SIGNALS = {'index', 'empty', 'empty_hint', 'expired_example', 'historical', 'application', 'notice', 'pdf'}
BLOCKING = {'conflict', 'missing_place', 'invalid', 'shared_domain', 'competing'}


def directory(pool, roots):
    """Reconstruct the entire cohort so a subset cannot conceal reader vetoes."""
    seeds, rows, held = {}, {}, set()
    for g in pool['groups']:
        obs = [o for o in g['observations'] if o['origin'] == 'Directory']
        if not obs:
            continue
        key = registry.lineage(g)
        item, = obs
        if not isinstance(roots[key], list):
            raise ValueError('invalid directory row')
        home, stop = roots[key]
        name, town, postal = item['name'], g['town'], g['postal']
        seed = name, postal+' '+town, home
        if (not isinstance(home, str) or type(stop) is not bool or seed[:2] in rows
                or members.legal_key(name) != g['label']
                or registry.digest_member(members.key_for(seed)) != item['token']):
            raise ValueError('directory mismatch')
        if stop:
            held.add(key)
        seeds[key] = seed
        rows[seed[:2]] = home
    if seeds.keys() != roots.keys():
        raise ValueError('different cohort')
    eligible = set(members.prospective(rows))
    return seeds, {k for k, seed in seeds.items() if seed in eligible
                   and seed[1][:5] in members.daily.land.postal_codes(seed[1][6:]).split()} - held


def roles(seed, url):
    # No invented /impressum, intermediate link, alias or slash.
    if not url or members.normalize(url) != url or registry.observed_host(seed[2]) != registry.observed_host(url):
        return []
    path = urlsplit(url).path
    if url != 'https://' + registry.observed_host(seed[2]) + path:
        return []
    if members.MEMBER_SECTION.fullmatch(path):
        return ['entry_and_board']
    if members.JOBS_LIST.fullmatch(path):
        return ['board']
    if members.BOARD.fullmatch(path):
        return ['board', 'entry'] if members.PORTAL.fullmatch(path) else ['board']
    return ['entry'] if members.PORTAL.fullmatch(path) else []


def compile_review(pool, packet, today, domains):
    """Private annotations can only narrow the independently bound cohort."""
    version = registry.pool_version(pool)[0]
    if (set(packet) != {'schema','version','roots','rows'} or packet['version'] != version
            or packet['schema'] != 'route-review.v1' or not isinstance(packet['roots'], dict)
            or not isinstance(packet['rows'], list) or len(packet['rows']) > 1000):
        raise ValueError('review context')
    groups = {registry.lineage(g):g for g in pool['groups']}
    seeds, eligible = directory(pool, packet['roots'])
    owners = defaultdict(set)
    for key, seed in seeds.items():
        owners[registry.host_key(seed[2])].add(key)
    for key, hosts in domains.items():
        for host in hosts:
            owners[host].add(key)
    links = {}
    placements = defaultdict(dict)
    for row in packet['rows']:
        if not isinstance(row, list):
            raise ValueError('invalid row')
        key, url, kind, signal, observed, stop = row
        if (key not in groups or not isinstance(url, str) or not url or len(url)>1024
                or kind not in {'own','collective','facility','shared','external'}
                or signal not in SIGNALS or type(stop) is not bool
                or date.fromisoformat(observed)>today or date.fromisoformat(observed).isoformat()!=observed):
            raise ValueError('invalid observation')
        # A disallowed query or document is still a potential collision.
        # The parsed authority can only veto, never supply a navigable root.
        domain = registry.host_key(url)
        host = urlsplit(url).hostname
        if not domain and host:
            domain = sha256(host.removeprefix('www.').encode()).hexdigest()
        owners[domain].add(key)
        placements[url][key] = kind
        if links.setdefault((key,url), row) != row:
            raise ValueError('ambiguous annotation')
    drafts, stops = [], Counter()
    for (key,url), (_,_,kind,signal,observed,stop) in sorted(links.items()):
        group = groups[key]
        if kind != 'own':
            stops[kind] += 1
        elif stop or any(o['conflict'] for o in group['observations']):
            stops['review_hold'] += 1
        elif signal not in {'index','expired_example','empty','empty_hint'}:
            stops[signal] += 1
        elif key not in eligible:
            stops['directory_hold' if key in seeds else 'no_directory'] += 1
        elif not (allowed := roles(seeds[key], url)):
            stops['route_hold'] += 1
        elif owners[registry.host_key(url)] != {key} or domains.get(key,set()) - {registry.host_key(url)}:
            stops['shared_or_competing'] += 1
        else:
            drafts.append(dict(lineage=key, target=registry.digest(url), roles=allowed,
                               observed=observed, signal=signal))
    shared = {registry.digest(url):group_roles for url,group_roles in placements.items()
              if len(group_roles)>1}
    return dict(schema='route-predicates.v1', shared=shared, version=version, drafts=drafts, holds=dict(stops),
                links=len(links), paths=len({url for _,url in links}), dispatch=False, rights=None)


def compare(review, pool, projection, states, jobs):
    """Use only the same read transaction's current registry and already observed results."""
    version = registry.pool_version(pool)[0]
    if version != projection['version']:
        raise ValueError('inconsistent projection')
    index = {registry.lineage(g):g for g in pool['groups']}
    rows = {r['lineage']:r for r in projection['groups']}
    records = {registry.digest_member(k):state for k,state in states.items()}
    outcomes = {}
    projected = {j['vacancy_identity'] for j in jobs if j.get('origin')=='Mitglied'}
    matched, social = set(), set()
    for d in review['drafts']:
        key, target = d['lineage'], d['target']
        row = rows.get(key)
        if not row or BLOCKING.intersection(row['flags']):
            outcomes[target] = 'lineage_or_conflict'
            continue
        if not row['current_jobs'] or not row['operational_jobs'] or row['delegation']!='same_host':
            outcomes[target] = 'no_bound_current_job'
            continue
        g = index[key]
        token, = [o['token'] for o in g['observations'] if o['origin']=='Directory']
        state = records[token]
        recipe = state['recipe']
        seed = state['seed']
        if (state.get('pool_version') != version or state['status'] not in ('grün','gelb')
                or registry.digest_member(members.key_for(seed)) != token
                or not state.get('operational_binding')
                or state['operational_binding'] != registry.operational_binding(state['seed'],state,g)):
            raise ValueError('different receipt')
        matches = {r for r in ('entry','board') if registry.digest(recipe[r]) == d['target']}
        if not matches.intersection(d['roles']) and not ('entry_and_board' in d['roles'] and len(matches)==2):
            outcomes[target] = 'different_route'
        else:
            matched.add(key)
            for number, item in state['current'].items():
                identity = (members.key_for(seed),number,item['url'],item['hash'])
                if identity in projected:
                    social.add(identity)
            outcomes[target] = 'repeat' if row['repeat'] else 'complete' if row['complete'] else 'partial'
    return dict(routes=dict(Counter(outcomes.values())), outcomes=outcomes,
                matched_groups=len(matched), projected_social=len(social))
