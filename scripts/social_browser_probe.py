"""Private read-only pilot of the municipal careers filter using an isolated Chrome context."""
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from datetime import datetime, timezone

from src.search_intelligence.social_transport import Reader, Blocked
from src.search_intelligence.social_portal import Document, Portal

LIST = 'https://karriere.hannover.de/Stellenangebote'
DIGEST = 'e77bb2c9601e147758240f4134d1cb5d683d79477b49c6f97afa820ca04d5952'


def queries(case):
    return [' '.join((case['employer'], case['title'], case['towns'][0], 'Karriere')),
            "Arbeit", "Sozial", "Hilfe", case['title']]


def run(case):
    from playwright.sync_api import sync_playwright
    start = time.monotonic()
    report = dict(time=datetime.now(timezone.utc).isoformat(), source=LIST,
                  ref=case['ref'], events=[], status='review')
    portal = Portal(case['employer'], LIST)
    final, body = portal.reader.read(LIST)
    doc = Document(final, body)
    if final != LIST or doc.challenge:
        raise Blocked('listing restricted')
    portal.cache[LIST] = doc
    approved = {x.url for x in portal.discover()}
    assets = Reader([])
    assets.deadline = portal.reader.deadline
    assets.last = portal.reader.last

    def route_request(route):
        request = route.request
        url = request.url
        if request.method == 'GET' and url == LIST and request.resource_type == 'document':
            return route.fulfill(status=200, content_type='text/html; charset=utf-8', body=body)
        if (request.method == 'GET' and request.resource_type in ('script', 'stylesheet')
                and re.fullmatch(r'https://karriere\.hannover\.de/assets/storybook/build/assets/[\w.-]+\.(?:js|css)', url)):
            assets.allowed = frozenset([url])
            try:
                print('asset', assets.requests + 1, flush=True)
                _, js = assets.read(url, asset=request.resource_type)
                return route.fulfill(status=200, content_type='text/css' if url.endswith('.css') else 'application/javascript', body=js)
            except OSError:
                report.setdefault('asset_failures', []).append(urlsplit(url).path)
        route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True, chromium_sandbox=True)
        context = browser.new_context(service_workers='block', accept_downloads=False)
        context.route('**/*', route_request)
        page = context.new_page()
        page.on("pageerror", lambda exc: print(type(exc).__name__, flush=True))
        page.goto(LIST, wait_until='load', timeout=45000)
        field = page.locator('#searchTerm')
        baseline = page.locator('a.job:visible').count()
        for query in queries(case):
            field.fill(query, timeout=3000)
            field.press("Enter")
            page.wait_for_timeout(650)
            hits = page.locator('a.job:visible').evaluate_all(
                '(els) => els.map(e => [e.href, e.dataset.jobTitle])')
            report['events'].append(dict(query=query, count=len(hits), top=hits[:5],
                                        elapsed=round(time.monotonic()-start, 3)))
        browser.close()
    report.update(baseline=baseline, assets=assets.requests)
    if not baseline or not any(e['count'] != baseline for e in report['events']):
        report['reason'] = 'filter_not_observed'
    else:
        for url, title in report['events'][-1]['top']:
            if title == case['title'] and url in approved:
                page = portal.observe(url)
                report.update(candidate=url, reason=portal.reasons.get(url, 'independent_identity_required'),
                              active=page.active, requests=portal.reader.requests)
                break
    report['seconds'] = round(time.monotonic()-start, 3)
    return report


if __name__ == '__main__':
    data = Path(sys.argv[1]).read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError('unexpected sample')
    case = json.loads(data)['cases'][17]
    if case['employer'] != 'Landeshauptstadt Hannover':
        raise ValueError('unapproved source')
    result = run(case)
    out = Path(sys.argv[2]) / datetime.now(timezone.utc).strftime('JAP-browser-%Y%m%dT%H%M%SZ.json')
    with out.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)
    print(out, result['baseline'], [x['count'] for x in result['events']], result.get('reason'),
          result['seconds'], result.get('asset_failures'))
