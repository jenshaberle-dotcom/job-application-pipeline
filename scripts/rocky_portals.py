"""Private, read-only work list for Rocky. No scheduler, search or connector activation."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import os
from tempfile import NamedTemporaryFile

from src.search_intelligence import social_daily, social_market, social_members, social_registry
from urllib.parse import urlsplit
from src.search_intelligence.social_transport import ba_authorized


def candidate(url):
    # Recording an observed address never grants network access. Preserve ATS tenants.
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password


def plan(pool, registry, sources, history, audits):
    # Keys suppress duplicate searches only. Never infer legal identity or share access.
    if not isinstance(history, dict):
        raise ValueError('invalid private history')
    for key, entry in history.items():
        if not isinstance(entry, dict) or entry.get('state') not in {
                'claimed', 'found', 'active', 'hold', 'moved'}:
            raise ValueError('unknown work state')
        if entry['state'] in {'found', 'active', 'moved'} and not candidate(entry.get('url', '')):
            raise ValueError('missing public portal')
        if entry['state'] == 'moved' and not entry.get('evidence'):
            raise ValueError('missing move evidence')
    known = {social_members.legal_key(s['employer']) for s in sources if s.get('registered')}
    reports = {r['lineage']: r for r in registry['groups']}
    work = {}
    counts = Counter()
    for group in pool['groups']:
        observations = [o for o in group['observations'] if o['origin'] != 'BA' or ba_authorized()]
        if not observations:
            counts['ba_withheld_groups'] += 1
            continue
        label = group['label']
        report = reports[social_registry.lineage(group)]
        item = work.setdefault(label, dict(places=set(), conflict=False, audit=False, registered=False))
        item['places'].update([group['town']] if group['town'] else [])
        item['conflict'] |= any(o['conflict'] for o in observations)
        item['audit'] |= report['audit_portal'] or social_registry.atlas_key(group) in audits
        item['registered'] |= report['registered'] or label in known
    tasks = []
    for label, item in sorted(work.items()):
        entry = history.get(label, {})
        state = entry.get('state')
        if item['conflict']:
            action = 'identity_review'
        elif state == 'moved':
            action = 'relocate'
        elif item['registered'] or state == 'active':
            action = 'known'
        elif state == 'found':
            action = 'build'
        elif state in ('claimed', 'hold'):
            action = state
        elif item['audit']:
            action = 'reuse_audit'
        else:
            action = 'search'
        counts[action] += 1
        if action in ('search', 'relocate', 'build', 'reuse_audit', 'identity_review'):
            tasks.append(dict(label=label, places=sorted(item['places']), action=action,
                              url=entry.get('url')))
    return dict(counts=dict(counts), invalid=pool['invalid'], tasks=tasks)


def review(db, history):
    if not social_members.permitted(db) or db.execute('PRAGMA query_only').fetchone() != (1,):
        raise ValueError('requires read-only Classic Preview')
    now = social_daily.now()
    summary = social_daily.project(db, []) or {}
    pool = social_market.research_pool(db, summary, now)
    registry = social_registry.projection(db, pool, summary, now)
    audits = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registry_audit'").fetchone():
        # A previous observation is a reason to check existing evidence first,
        # never proof of current ownership or permission.
        audits.update(k for k, in db.execute("SELECT placement FROM registry_audit WHERE url <> ''"))
    return plan(pool, registry, summary.get('sources', []), history, audits)


def claim(db, path, label):
    # Exclusive single-writer reservation outside Preview. Never auto-expire on crash.
    lock = path.with_suffix(path.suffix + '.lock')
    with lock.open('x') as handle:
        try:
            ledger = json.loads(path.read_text(encoding='utf-8'))
            task = next((t for t in review(db, ledger)['tasks'] if t['label'] == label
                         and t['action'] in ('search', 'relocate')), None)
            if task is None:
                raise ValueError('not eligible for search')
            ledger[label] = dict(ledger.get(label, {}), state='claimed',
                                 claimed_at=social_daily.now().isoformat())
            with NamedTemporaryFile('w', dir=path.parent, encoding='utf-8', delete=False) as tmp:
                json.dump(ledger, tmp, ensure_ascii=False, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            return dict(task, query=label + ' Jobs')
        finally:
            handle.close()
            lock.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('history', type=Path)
    parser.add_argument('--claim')
    args = parser.parse_args()
    path = args.history.resolve(strict=True)
    if not args.history.is_absolute() or path.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error('use absolute private history outside Git')
    ledger = json.loads(path.read_text(encoding='utf-8'))
    preview = Path('C:/Development/Runtime/JAP/Preview/social.sqlite3').resolve(strict=True)
    with closing(sqlite3.connect(preview.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        result = claim(db, path, args.claim) if args.claim else review(db, ledger)
        print(json.dumps(result, ensure_ascii=False))
