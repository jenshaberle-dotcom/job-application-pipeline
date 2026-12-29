"""Explicit, bounded Hannover SOCIAL acquisition. Never follow sensor-supplied sites."""
from datetime import datetime, timezone
from itertools import islice
import os
import re

from .social_census import import_preview
from .social_direct import find_direct
from .social_portal import Portal, Signal, ba_signals
from .social_preview import save_direct, save_review
from .social_transport import BA_SAMPLE

# Independently reviewed public listings. The regional association and the
# local company are different employers; no inherited trust across domains.
DIRECT = {'Parit\u00e4tischer Hannover gGmbH':
          'https://www.paritaetischer-hannover.de/jobs/stellenangebote'}
ASSOCIATION = 'Parit\u00e4tischer Wohlfahrtsverband Niedersachsen e.V.'
BOARD = 'https://www.paritaetischer.de/karriere/karriere-beim-paritaetischen/stellenboerse/'
SNAPSHOT = 'jap-corrected-census-37284528867.zip'
SOURCE_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError)


def now():
    return datetime.now(timezone.utc).isoformat()


def acquire(conn, archive, publish):
    state = dict(ba=0, census=0, verified=0, issues=[])

    def report(phase, status='running'):
        snapshot = dict(state, issues=list(state['issues']), phase=phase, status=status)
        publish(snapshot)
        return snapshot

    report('BA')
    try:
        # Same public client identifier as src.config, without dotenv in desktop.
        signals = list(islice(ba_signals(os.getenv('BA_API_KEY', 'jobboerse-jobsuche'), BA_SAMPLE), 100))
    except SOURCE_ERRORS:
        signals = []
        state['issues'].append('BA')
    seen = set()
    attempts = 0
    portal = None
    for ref, signal in signals:
        if not isinstance(ref, str) or not re.fullmatch('[A-Za-z0-9_-]+', ref) or ref in seen:
            continue
        if not all(isinstance(s, str) and s.strip() for s in (signal.employer, signal.title, signal.town)):
            continue
        seen.add(ref)
        listing = DIRECT.get(signal.employer)
        evidence = None
        reason = 'BA-Hinweis ohne freigegebene Arbeitgeberroute'
        if listing:
            reason = 'Originalpr\u00fcfung ausstehend'
            if attempts < 3:
                attempts += 1
                report('Original')
                try:
                    portal = portal or Portal(signal.employer, listing)
                    evidence, _ = find_direct(portal, signal, ref)
                    reason = 'Identit\u00e4t oder Aktualit\u00e4t offen'
                except SOURCE_ERRORS:
                    state['issues'].append('Original')
                    attempts = 3  # stop this route on access failures
                    reason = 'Originalabruf unterbrochen'
        if evidence:
            save_direct(conn, ref, signal, listing, evidence)
            state['verified'] += 1
        else:
            save_review(conn, 'BA', ref, signal, now(), reason)
        state['ba'] += 1
        if len(seen) == 50:
            break

    report('Census')
    try:
        rows = import_preview(archive, conn)
        if not any(row['employer'] == ASSOCIATION and
                   ('REGION_HANNOVER', 'SOCIAL') in map(tuple, row['memberships']) for row in rows):
            raise ValueError('no approved member')
        board = Portal(ASSOCIATION, BOARD)
        local = [link for link in board.discover() if '/hannover/' in link.url.lower()]
        for link in local[:3]:
            report('Census')
            title = board.document(link.url).title.strip() or link.label
            if not title:
                continue
            save_review(conn, 'Census', link.url, Signal(ASSOCIATION, title, 'Hannover'),
                        now(), 'Portalhinweis: Rechtstr\u00e4ger, SOCIAL-Eignung und Frist offen')
            state['census'] += 1
    except SOURCE_ERRORS:
        state['issues'].append('Census')
    return report('Ende', 'partial' if state['issues'] else 'done')
