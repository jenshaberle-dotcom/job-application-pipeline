"""One approved BA/direct-employer investigation. Never reads an expected result."""
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from time import monotonic

from src.search_intelligence.social_direct import find_direct
from src.search_intelligence.social_portal import Portal
from src.search_intelligence.social_preview import save_direct, save_review
from src.search_intelligence.social_research import Signal


def check(sample, ref, listing):
    case, = [c for c in json.loads(sample.read_text())['cases'] if c['ref'] == ref]
    town, = case['towns']
    target = Signal(case['employer'], case['title'], town)
    portal = Portal(target.employer, listing)
    started = monotonic()
    try:
        evidence, ranked = find_direct(portal, target, ref)
    except OSError as exc:
        return target, None, dict(seconds=monotonic()-started, error=type(exc).__name__,
                                  observed=portal.checked)
    return target, evidence, dict(seconds=monotonic()-started, routes=ranked,
                                  observed=portal.checked, evidence=asdict(evidence) if evidence else None)


if __name__ == '__main__':
    from datetime import datetime, timezone
    sample, ref, listing = sys.argv[1:]
    sample = Path(sample)
    target, evidence, report = check(sample, ref, listing)
    root = sample.parent.parent
    now = datetime.now(timezone.utc)
    conn = sqlite3.connect(root / 'JAP/Preview/social.sqlite3')
    try:
        if evidence:
            save_direct(conn, ref, target, listing, evidence)
        else:
            save_review(conn, 'BA', ref, target, now.isoformat(), 'Keine eindeutige Zuordnung')
    finally:
        conn.close()
    out = root / 'Logs' / now.strftime('JAP-direct-%Y%m%dT%H%M%SZ.json')
    with out.open('x') as f:
        json.dump(dict(report, ref=ref), f, default=str, indent=2)
    print(out, bool(evidence), round(report['seconds'], 2))
