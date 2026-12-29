"""Run from the worktree with python -m scripts.check_social_hannover.

Private read-only BA sample. Only run while the city's public listing and
detail paths permit retrieval. No profile, persistence or activation.
"""
from datetime import datetime, timezone
import json

from src.search_intelligence.social_portal import Portal, ba_signals


def run(api_key):
    rows = list(ba_signals(api_key))
    report = dict(checked=datetime.now(timezone.utc).isoformat(), ba_count=len(rows),
                  status='no_city_signal')
    for ref, signal in rows:
        if signal.employer != 'Landeshauptstadt Hannover' or signal.town != 'Hannover':
            continue
        portal = Portal(signal.employer, 'https://karriere.hannover.de/Stellenangebote')
        result = portal.lookup(signal)
        report.update(status=result.status, sensor_ref=ref, signal=vars(signal),
                      detail=result.detail_url, observed=portal.checked, reasons=portal.reasons,
                      requests=portal.reader.requests, listing_links=len(portal.routes))
        break
    return report


if __name__ == '__main__':
    from src.config import BA_API_KEY
    print(json.dumps(run(BA_API_KEY), indent=2))
