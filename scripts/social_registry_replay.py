"""Offline release builder and read-only evidence reconciliation. Never shipped."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import social_recipe_review, social_source_graph
from src.search_intelligence import social_atlas as atlas, social_registry as registry
from src.search_intelligence import social_daily as daily, social_market as market, social_members as members


def load(path):
    if (not path.is_absolute() or path.resolve()!=path or not path.is_file()
            or path.stat().st_nlink!=1 or any(getattr(x.lstat(),'st_file_attributes',0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT for x in (path,*path.parents))):
        raise ValueError('unsafe local input')
    with path.open('rb') as stream:
        raw = stream.read(4*1024*1024+1)
    if len(raw)>4*1024*1024:
        raise ValueError('input size')
    return json.loads(raw.decode('utf-8-sig')), sha256(raw).hexdigest()


def verify_overlay(pool, overlay, pool_hash, atlas_hash):
    rows = overlay['group_summary']
    if (overlay['pool_sha256']!=pool_hash or overlay['atlas_sha256']!=atlas_hash
            or len(rows)!=len(pool['groups'])):
        raise ValueError('different baseline')
    for i,(row,g) in enumerate(zip(rows,pool['groups'])):
        if row['index']!=i or row['group_sha256']!=registry.atlas_key(g):
            raise ValueError('different placement')
    return rows


def rebuild(db, pool, report, roots, folder):
    """Reconstruct from separate, already minimized inputs. No download or repinning."""
    counts = atlas.import_atlas(db,pool,report,roots)
    if atlas.prepare(db,pool,folder)!=atlas.MANIFEST:
        raise ValueError('not the reviewed release')
    return counts


def check_bundle(folder):
    if {p.name for p in folder.iterdir()}!={k+'.json' for k in ('manifest',*registry.SOURCES)}:
        raise ValueError('unexpected file set')
    release = atlas._read(folder/'manifest.json',atlas.MANIFEST,4096)
    for source in registry.SOURCES:
        atlas._read(folder/(source+'.json'),release['files'][source][3],1048576)


def stage(bundle, destination):
    # Offline operator action only, outside the application. Never replace existing data.
    from shutil import copyfile
    check_bundle(bundle)
    if destination.exists():
        check_bundle(destination)
        return
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        folder = Path(staging)/'Registry-v1'
        folder.mkdir()
        for source in ['manifest',*registry.SOURCES]:
            copyfile(bundle/(source+'.json'),folder/(source+'.json'))
        check_bundle(folder)
        if destination.exists() or destination.is_symlink():
            raise ValueError('destination changed')
        folder.rename(destination)


def compare(db, staged, version):
    for source in registry.SOURCES:
        def rows(conn):
            return sorted(conn.execute('SELECT * FROM registry_'+source+' WHERE version=?',(version,)))
        if rows(db)!=rows(staged):
            raise ValueError('installed observation mismatch')


def reconcile(frozen, observed, overlay, atlas_rows):
    gaps = Counter()
    totals = Counter()
    index = registry.group_index(frozen)
    for g,row,old,raw in zip(frozen['groups'],observed['groups'],overlay,atlas_rows,strict=True):
        if row['lineage']!=registry.lineage(g):
            raise ValueError('projection out of order')
        has_atlas = any(raw[k+'_domain_hashes'] for k in ('overture','osm','wikidata'))
        prior = has_atlas or any(old[k+'_domain_hashes'] for k in
                                 ('directory','member_seed','direct','historical_census'))
        if bool(prior)!=old['has_combined_candidate']:
            raise ValueError('overlay contradiction')
        totals['atlas'] += bool(has_atlas)
        totals['overlay'] += bool(prior)
        totals['strict_only'] += bool(row['domains'] and not prior)
        if prior and not row['domains']:
            if has_atlas:
                reason = ('ambiguous_atlas_placement' if len(index[registry.atlas_key(g)])>1
                          else 'unresolved_atlas_input')
            elif old['directory_domain_hashes']:
                reason = 'overlay_without_exact_directory'
            elif old['historical_census_domain_hashes']:
                reason = 'overlay_without_exact_census'
            else:
                reason = 'other_unbound'
            gaps[reason] += 1
    return dict(**totals,removed=dict(gaps),strict_domains=observed['with_domain'],
                digest_only=observed['digest_only'],literal=observed['with_address'])


def planning(pool, current, summary, now):
    # Indices are local to this exact version. Never serialize a URL or a queue key.
    hints = {registry.digest_member(members.key_for((h['employer'],h['place'],h['homepage']))):h
             for h in summary['hints']}
    buckets = defaultdict(list)
    for i,(g,row) in enumerate(zip(pool['groups'],current['groups'],strict=True)):
        joined = [hints[o['token']] for o in g['observations']
                  if o['origin']=='Directory' and o['token'] in hints]
        if row['lineage']!=registry.lineage(g):
            raise ValueError('lineage mismatch')
        if 'conflict' in row['flags'] or len(joined)>1:
            state = 'identity_conflict'
        elif row['registered']:
            state = 'registered_hold' if joined and joined[0]['stage'] in ('blocked','excluded') else 'registered_revalidate'
        elif not joined:
            if row['addresses'] or row['prior_addresses']:
                state = 'address_needs_binding'
            elif row['domains'] or row['historical_digest_only']:
                state = 'digest_needs_literal'
            else:
                state = 'no_bound_address'
        elif joined[0]['stage'] in ('blocked','excluded'):
            state = joined[0]['stage']
        elif not market._same_day(joined[0]['checked'],now):
            state = 'refresh_directory'
        elif joined[0]['stage'] in ('unseen','checked','open'):
            state = 'check_existing_scheduler'
        else:
            state = 'review'
        buckets[state].append(i)
    return dict(counts={k:len(v) for k,v in buckets.items()},indices=dict(buckets))


def transfer(staged, version, live, summary, now):
    """Exact historical-to-current join. A planning comparison cannot enqueue work."""
    placements = registry.group_index(live)
    hints = {registry.digest_member(members.key_for((h['employer'],h['place'],h['homepage']))):h
             for h in summary['hints']}
    observed = defaultdict(set)
    issuers = defaultdict(set)
    for source in ('overture','osm','wikidata'):
        for key,identity,domain,url,grade in staged.execute(
                f"SELECT placement,lineage,domain,url,grade FROM registry_{source} WHERE version=? AND url!=''",
                (version,)):
            observed[key,identity].add((url,grade))
            issuers[domain].add((key,identity))
    result = Counter()
    for (key,identity),values in observed.items():
        groups = placements.get(key,[])
        if (len(groups)!=1 or not identity or registry.lineage(groups[0])!=identity
                or any(o['conflict'] for o in groups[0]['observations'])):
            result['changed_or_ambiguous'] += 1
            continue
        joined = [hints[o['token']] for o in groups[0]['observations']
                  if o['origin']=='Directory' and o['token'] in hints]
        addresses = {u for u,_ in values}
        if len(joined)!=1:
            reason = 'no_unique_directory'
        elif len(addresses)!=1:
            reason = 'competing_roots'
        elif joined[0]['homepage'] not in addresses:
            url, = addresses
            home = joined[0]['homepage']
            if registry.observed_host(url)==registry.observed_host(home):
                reason = 'same_host_literal_differs'
            elif registry.host_key(url)==registry.host_key(home):
                reason = 'host_variant_unbound'
            else:
                reason = 'different_root'
        elif len(issuers[registry.host_key(joined[0]['homepage'])])!=1:
            reason = 'shared_root'
        elif not any(grade=='literal_local' for _,grade in values):
            reason = 'weak_placement'
        elif joined[0]['stage'] in ('blocked','excluded'):
            reason = 'held'
        elif not market._same_day(joined[0]['checked'],now):
            reason = 'same_root_pending_refresh'
        else:
            reason = 'same_root_needs_reader'
        result[reason] += 1
    return dict(result)


def alternative(staged, frozen, historical, live, summary):
    """Reduce pinned observations only. Do not equate a second channel with a second origin."""
    groups = registry.group_index(live)
    roots = defaultdict(set)
    domains = defaultdict(set)
    owners = defaultdict(set)
    directory = {(g['label'],g['town']) for g in frozen['groups']
                 if any(o['origin']=='Directory' for o in g['observations'])}
    for source in ('overture','osm','wikidata'):
        for key,identity,host,url,grade in staged.execute(
                f"SELECT placement,lineage,domain,url,grade FROM registry_{source} WHERE version=?",
                (historical['version'],)):
            # Even a fingerprint without a URL can contradict exclusivity.
            domains[key,identity].add(host)
            owners[host].add((key,identity))
            if identity and url:
                roots[key,identity].add((source,url,grade))
    counts = Counter()
    stops = Counter()
    exact_stops = Counter()
    directory_hosts = {registry.host_key(h['homepage']) for h in summary['hints']}
    for group,row in zip(frozen['groups'],historical['groups'],strict=True):
        key = registry.atlas_key(group)
        placement = key,registry.lineage(group)
        values = roots.get(placement)
        if not values:
            continue
        counts['literal'] += 1
        exact = {(source,url) for source,url,grade in values if grade=='literal_local'}
        if any(o['origin']=='Directory' for o in group['observations']):
            counts['directory_lineage'] += 1
            if len(exact)>1 and len({url for _,url in exact})==1:
                counts['directory_exact_multi_channel'] += 1
            continue
        if (group['label'],group['town']) in directory:
            counts['directory_postcode_conflict'] += 1
            continue
        counts['without_directory'] += 1
        hosts = domains[placement]
        if len(hosts)>1:
            stops['competing'] += 1
            continue
        if any(len(owners[host])!=1 for host in hosts):
            stops['shared'] += 1
            continue
        counts['single_unshared_host'] += 1
        if exact:
            counts['single_unshared_exact_local'] += 1
            if len(exact)==1:
                channel,_ = next(iter(exact))
                exact_stops['single_channel_'+channel] += 1
            else:
                exact_stops['ancestry_unknown'] += 1
            if hosts & directory_hosts:
                exact_stops['directory_host_collision'] += 1
            for flag in row['flags']:
                exact_stops['flag_'+flag] += 1
        if len(groups[key])!=1 or registry.lineage(groups[key][0])!=placement[1]:
            stops['changed_or_ambiguous'] += 1
        elif set(row['flags']).intersection({'conflict','missing_place','invalid','shared_domain','competing'}):
            stops['other_placement_or_source_conflict'] += 1
        elif len({url for _,url,_ in values})!=1:
            stops['different_literal'] += 1
        elif not exact:
            stops['no_exact_local'] += 1
        elif len(exact)==1:
            stops['one_exact_channel'] += 1
        else:
            stops['independence_unproven'] += 1
    # The release schema retains placement, relation, channel and time but
    # supplies neither independently reviewed ancestry nor per-resource rights.
    return dict(counts=dict(counts),first_stop=dict(stops),exact_local_diagnostics=dict(exact_stops),
                ancestry='not_recorded',access_review='not_recorded',requests=0,scope='pinned-atlas-only')


def capacity(groups):
    # Hypothetical one member per planning group. This is never an employer count.
    target = (4*groups+4)//5
    limit = members.DAY_LIMIT
    return dict(group_scenario=target,max_daily_visits=limit,
                minimum_days_without_rechecks=(target+limit-1)//limit,
                daily_shortfall=max(0,target-limit),remaining_today=None)


def portal_cases(frozen, historical, current, summary, now):
    by_id = {r['lineage']:r for r in current['groups']}
    hints = {registry.digest_member(members.key_for((h['employer'],h['place'],h['homepage']))):h
             for h in summary['hints']}
    cases = []
    for i,(g,r) in enumerate(zip(frozen['groups'],historical['groups'],strict=True)):
        if not r['audit_portal']:
            continue
        matches = [hints[x['token']] for x in g['observations']
                   if x['origin']=='Directory' and x['token'] in hints]
        h = matches[0] if len(matches)==1 else None
        active = by_id.get(r['lineage'])
        eligible_label = bool(h and members.daily.clean(h['employer']))
        supported_root = bool(h and members.ROOT.fullmatch(h['homepage']))
        stops = set(r['audit_checks'])
        if not active or 'conflict' in active['flags']:
            stops.add('lineage_unresolved')
            active = None
        if historical['version']!=current['version']:
            stops.add('prior_version')
        if h and not eligible_label:
            stops.add('label_rejected')
        if h and not supported_root:
            stops.add('unsupported_root')
        cases.append(dict(index=i,origins=r['origins'],quality=r['quality'],flags=r['flags'],
                          unique_hint=h is not None,stage=h['stage'] if h else None,
                          fresh=bool(h and market._same_day(h['checked'],now)),
                          host_matches=r['audit_same_host'],barriers=sorted(stops),
                          unchanged_lineage=bool(active and 'conflict' not in active['flags']),
                          current_job_count=active['current_jobs'] if active else 0,
                          registered=bool(active and active['registered']),
                          portal_reobserved=bool(active and (active['exact_portal_reobserved']
                                                            or active['prior_portal_reobserved'])),
                          access='not_tested'))
    return cases


def inspect(db, staged, frozen, overlay, report, review=None):
    if not members.permitted(db) or db.execute('PRAGMA query_only').fetchone()!=(1,):
        raise ValueError('requires isolated or Preview read-only database')
    compare(db,staged,report['pool_version'])
    now = daily.now()
    jobs = []
    summary = daily.project(db,jobs)
    live = market.research_pool(db,summary,now)
    current = registry.projection(db,live,summary,now)
    historical = registry.projection(db,frozen,summary,now)
    if review is not None:
        review['comparison'] = social_recipe_review.compare(review,live,current,members.records(db),jobs)
    cases = portal_cases(frozen,historical,current,summary,now)
    return dict(schema=1,manifest=atlas.MANIFEST,day=str(now.date()),frozen_version=historical['version'],
                source_graph=social_source_graph.inspect(db,staged,frozen,historical,live,now),
                comparison=reconcile(frozen,historical,overlay,report['group_summary']),
                planning=planning(live,current,summary,now),capacity=capacity(len(live['groups'])),
                alternative=alternative(staged,frozen,historical,live,summary),
                literal_transfer=transfer(staged,historical['version'],live,summary,now),
                audit=cases,groups=len(live['groups']),directory=summary['coverage'],
                current={k:v for k,v in current.items() if k!='groups'},
                local_reservations=members.usage(members.records(db),str(now.date()))['reserved'],
                new_requests=0,remaining_capacity=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('pool','atlas','overture','osm','overlay'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--stage',type=Path,help='new private cache directory, never the installed runtime')
    parser.add_argument('--inspect-preview',action='store_true')
    parser.add_argument('--operator-review', type=Path, help='private offline observations only')
    parser.add_argument('--recipe-review', type=Path, help='offline reader predicates only')
    args = parser.parse_args()
    if args.recipe_review and (args.stage or args.operator_review):
        parser.error('recipe review cannot be staged or mixed with operator input')
    if args.operator_review and (args.stage or args.inspect_preview):
        parser.error('operator review requires isolated replay')
    frozen, pool_hash = load(args.pool)
    pool = frozen['pool']
    report, atlas_hash = load(args.atlas)
    if report['pool_sha256']!=pool_hash:
        raise ValueError('pool integrity')
    overlay = verify_overlay(pool,load(args.overlay)[0],pool_hash,atlas_hash)
    roots = {k:load(getattr(args,k))[0] for k in ('overture','osm')}
    with tempfile.TemporaryDirectory(prefix='JAP-Social-QA-') as tmp, closing(
            sqlite3.connect(Path(tmp)/'fixture.sqlite3')) as db:
        bundle = Path(tmp)/'Registry-v1'
        counts = rebuild(db,pool,report,roots,bundle)
        result = dict(manifest=atlas.MANIFEST,counts=counts)
        if args.recipe_review:
            db.execute('PRAGMA query_only=ON')
            domains = defaultdict(set)
            for source in registry.SOURCES:
                for key,host in db.execute(f'SELECT lineage,domain FROM registry_{source}'):
                    domains[key].add(host)
            packet, digest = load(args.recipe_review)
            result['recipe_review'] = social_recipe_review.compile_review(pool,packet,daily.now().date(),domains)
            result['recipe_review']['input_sha256'] = digest
        if args.operator_review:
            db.execute('PRAGMA query_only=ON')
            result['operator_review'] = social_source_graph.operator_review(
                db, pool, load(args.operator_review)[0], daily.now().date())
        if args.stage:
            dest = args.stage
            if (not dest.is_absolute() or dest.resolve()!=dest
                    or dest.parent.parent!=Path('C:/Development/Runtime/Cache')
                    or dest.name!='Registry-v1'):
                raise ValueError('private cache only')
            stage(bundle,dest)
        if args.inspect_preview:
            path = Path('C:/Development/Runtime/JAP/Preview/social.sqlite3')
            if path.resolve()!=path or not path.is_file():
                raise ValueError('preview location')
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as rd:
                rd.execute('PRAGMA query_only=ON')
                rd.execute('BEGIN')
                result['report'] = inspect(rd,db,pool,overlay,report,result.get('recipe_review'))
        print(json.dumps(result,sort_keys=True))


if __name__=='__main__':
    try:
        main()
    except (KeyError,TypeError,ValueError,sqlite3.Error,OSError,RecursionError,IndexError,AttributeError,OverflowError):
        raise SystemExit('Offline reconciliation failed. Check input lineage, release pin and local placement.')
