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
