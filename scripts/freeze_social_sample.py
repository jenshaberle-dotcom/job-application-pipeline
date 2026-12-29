"""Freeze the first 50 distinct, previously unseen BA references in source order."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from src.search_intelligence.social_transport import BA_SAMPLE, Reader


def freeze(key, pilot, destination):
    if not key or destination.exists():
        raise ValueError('missing access or existing snapshot')
    seen = {r['sensor_ref'] for r in json.loads(pilot.read_text())['rows']}
    data = json.loads(Reader([BA_SAMPLE]).read(BA_SAMPLE, api_key=key)[1])
    rows = data.get('ergebnisliste', data.get('stellenangebote', []))
    cases = []
    for row in rows:
        ref = row.get('referenznummer')
        if not ref or ref in seen:
            continue
        seen.add(ref)
        cases.append(dict(ref=ref, employer=row.get('firma'), title=row.get('stellenangebotsTitel'),
                          towns=[x.get('adresse', {}).get('ort') for x in row.get('stellenlokationen', [])]))
        if len(cases) == 50:
            break
    payload = dict(time=datetime.now(timezone.utc).isoformat(), source=BA_SAMPLE,
                   received=len(rows), selection='first distinct unseen refs, SOCIAL query, no outcome filter',
                   excluded_pilot=hashlib.sha256(pilot.read_bytes()).hexdigest(), cases=cases)
    with destination.open('x', encoding='utf-8') as f:
        json.dump(payload, f, indent=2)
    print(len(rows), len(cases), hashlib.sha256(destination.read_bytes()).hexdigest())


if __name__ == '__main__':
    from src.config import BA_API_KEY
    import sys
    freeze(BA_API_KEY, Path(sys.argv[1]), Path(sys.argv[2]))
