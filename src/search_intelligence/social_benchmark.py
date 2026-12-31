"""Read-only strategy comparison. Never create labels from retrieval results."""
from dataclasses import dataclass, replace
from time import monotonic

from .product_e2e_origin_url_bridge import build_origin_url_bridge_plan
from .social_research import Result


@dataclass(frozen=True)
class Reference:
    ref: str
    employer: str
    tenant: str  # explicit 'direct' for an employer-hosted site
    vacancy: str
    active: bool | None
    url: str
    evidence: str
    checked: str


def grade(ref, expected, result):
    if (expected is None or expected.ref != ref or type(expected.active) is not bool
            or not all((expected.employer, expected.tenant, expected.vacancy,
                        expected.url, expected.evidence, expected.checked))):
        return 'unlabelled'
    if result.status != 'exact_match':
        return 'miss' if expected.active else 'withheld'
    if expected.active and result.detail_url == expected.url:
        return 'correct'
    return 'false_confirmation'


def compare(candidate, signal, new_portal, legacy=None, *, ba_ref=None):
    """No cross-arm result reuse. A requires a real legacy retrieval callback."""
    if (candidate.company_name != signal.employer or candidate.status != 'discovery'
            or candidate.discovery_source_class != 'public_job_api_discovery'):
        raise ValueError('BA provenance required')
    plan = build_origin_url_bridge_plan(candidate)
    reports = {}
    for arm in 'ABC':
        started = monotonic()
        portal = new_portal()
        try:
            if portal is None:
                if arm == 'A' and legacy and plan.origin_discovery_allowed:
                    legacy(plan)  # No approved transport for any returned route.
                result = Result('unavailable', None, ())
            elif arm == 'A':
                route = plan.current_candidate_url
                if not route and legacy and plan.origin_discovery_allowed:
                    route = legacy(plan)
                if not route:
                    result = Result('unavailable', None, ())
                else:
                    # A uses only the old route, no new search or portal traversal.
                    from .social_research import assess
                    page = portal.observe(route)
                    verdict = assess(signal, page)
                    result = Result(verdict, page.final_url if verdict == 'exact_match' else None,
                                    ((verdict, page.final_url),))
            else:
                route = candidate.candidate_url if arm == 'C' else ''
                target = replace(signal, portal=route or '')
                result = portal.lookup(target, ba_ref=ba_ref) if ba_ref else portal.lookup(target)
        except OSError:
            result = Result('unavailable', None, ())
        requests = portal.reader.requests if portal is not None else 0
        if ba_ref and portal is not None:
            requests += portal.sensor_requests
        reports[arm] = dict(result=result, seconds=monotonic()-started, requests=requests,
                            actions=len(result.trace), model_calls=0)
    return reports


def field_case(ref, proof, *, expected_portal, expected_job=None):
    """Join a frozen independent label only after retrieval. Never call a reader."""
    from hashlib import sha256
    from .social_discovery import SENSOR, PORTAL, SITE, ORIGINAL
    from .social_transport import endpoint
    if proof.get('sensor') != SENSOR+ref or not expected_portal:
        raise ValueError('missing or mismatched portal label')
    endpoint(expected_portal)
    target = sha256(expected_portal.encode()).hexdigest()
    pages = []
    for page in proof.get('provider_pages', []):
        rows = [h for h in page.get('hits', []) if h['route']==target]
        observed = page['status']=='observed'
        seen = (True if rows else None if page.get('truncated') else False) if observed else None
        pages.append(dict(step=page['step'],query=page['query'],status=page['status'],
                          seen=seen,positions=[r['position'] for r in rows],
                          gates=[r['gate'] for r in rows],
                          passed=any(r['gate'] in ('eligible','duplicate') for r in rows) if observed else None))
    calls = {r['task']:r for r in proof.get('advice',[])}
    def outcome(task):
        call = calls.get(task)
        if not call:
            return proof.get('skipped',{}).get(task,'not_reached')
        return call.get('error',call['status'])
    model = outcome('ranking') in ('same','changed')
    order = proof.get('search_order',[])
    ranks = [(h.get('baseline_rank'),i) for i,h in enumerate(order,1) if h['route']==target]
    baseline,final = ranks[0] if len(ranks)==1 else (None,None)
    confirmed = proof.get('disposition')==ORIGINAL and proof.get('verification')==PORTAL
    result = Result('exact_match' if confirmed else 'review',
                    proof.get('original',{}).get('detail') if confirmed else None,())
    return dict(pages=pages,raw_present=True if any(p['seen'] for p in pages) else
                False if pages and all(p['seen'] is False for p in pages) else None,
                baseline_rank=baseline,model_rank=final if model else None,final_rank=final,
                query_model=outcome('query'),rank_model=outcome('ranking'),
                calls=len(calls),provider_calls=proof.get('provider_calls',0),
                employer_verified=proof.get('verification') in (SITE,PORTAL),
                portal_verified=proof.get('verification')==PORTAL and proof.get('entry')==expected_portal,
                original_reported=confirmed,independent_job=grade(ref,expected_job,result))


def field_totals(cases):
    """Count once per independently labelled BA reference. Unknown is not a miss."""
    rows = list(cases.values())  # keyed by frozen reference
    return dict(labelled=len(rows),observed=sum(r['raw_present'] is not None for r in rows),
                raw=sum(r['raw_present'] is True for r in rows),
                passed=sum(any(p['passed'] for p in r['pages']) for r in rows),
                ranked=sum(r['baseline_rank'] is not None for r in rows),
                paired=sum(r['baseline_rank'] is not None and r['model_rank'] is not None for r in rows),
                portal=sum(r['portal_verified'] for r in rows),
                job_labels=sum(r['independent_job']!='unlabelled' for r in rows),
                originals=sum(r['independent_job']=='correct' for r in rows),
                false_confirmations=sum(r['independent_job']=='false_confirmation' for r in rows))


def pool_version(pool):
    """Freeze every lineage, including unresolved groups, separately from labels."""
    import json
    from hashlib import sha256
    def digest(value):
        return sha256(json.dumps(value, sort_keys=True, separators=(',',':')).encode()).hexdigest()
    members = {}
    for group in pool['groups']:
        placement = digest([group['label'],group['town'],group['postal']])
        for item in group['observations']:
            key = digest([placement,item['token']])
            if key in members:
                raise ValueError('duplicate lineage')
            members[key] = dict(placement=placement,origin=item['origin'],conflict=item['conflict'],
                                facts=sorted(digest(f) for f in item['evidence']))
    if len(members)!=pool['observations']:
        raise ValueError('incomplete projection')
    return digest(['pool-v1',members,pool['invalid']]),members


def pool_report(pool, version, assignments, checks):
    """Evaluation only. Inputs are independently reviewed private records for one snapshot.
    No proof or dispatch decision is generated by this tally.
    """
    actual,members = pool_version(pool)
    if actual!=version or not assignments.keys()<=members.keys():
        raise ValueError('wrong pool')
    entities = set()
    for record in assignments.values():
        if (record['version']!=version or not record['identity_evidence']
                or not isinstance(record['entity'],str) or not record['entity'].strip()):
            raise ValueError('unreviewed assignment')
        entities.add(record['entity'])
    if not checks.keys()<=entities:
        raise ValueError('unknown entity')
    stages = ('agentic_portal','independent_binding','reusable_recipe','current_original',
              'complete_daily_repeat','profile_match')
    counts = {stage:0 for stage in stages}
    successes = 0
    for entity,row in checks.items():
        if row['version']!=version:
            raise ValueError('stale check')
        # Require a reviewed evidence id per stage, never a Boolean or model score.
        proved = {s for s in stages if isinstance(row.get(s),str) and row[s].strip()}
        for stage in proved:
            counts[stage] += 1
        if row.get('source_state')=='complete_current' and proved.issuperset(stages[:4]):
            successes += 1
    unresolved = len(members)-len(assignments)
    complete = bool(entities) and not unresolved and not pool['invalid']
    return dict(version=actual,observations=len(members),unresolved=unresolved,invalid=pool['invalid'],
                reviewed_entities=len(entities),unattempted=len(entities)-len(checks),stages=counts,
                successes=successes,denominator=len(entities) if complete else None,
                share=successes/len(entities) if complete else None,
                meets_target=5*successes>=4*len(entities) if complete else None)
