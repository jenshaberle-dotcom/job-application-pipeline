"""Minimal Preview-only projection. Keep unverified URLs out of Classic's Open action."""
from datetime import date, datetime, timezone, timedelta
from .social_transport import endpoint


def record(connection, ref, signal, result, checked):
    if not ref or not checked:
        raise ValueError('source reference and observation time required')
    link = result.detail_url if result.status == 'exact_match' else None
    if link:
        endpoint(link)
    with connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS social_preview_ba (
            id INTEGER PRIMARY KEY, sensor_ref TEXT UNIQUE NOT NULL, title TEXT,
            company_name TEXT, city TEXT, checked TEXT, status TEXT, source_url TEXT)''')
        connection.execute('''INSERT INTO social_preview_ba
            (sensor_ref,title,company_name,city,checked,status,source_url) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(sensor_ref) DO UPDATE SET title=excluded.title,
            company_name=excluded.company_name, city=excluded.city, checked=excluded.checked,
            status=excluded.status, source_url=excluded.source_url
            WHERE excluded.checked >= social_preview_ba.checked''',
                           (ref, signal.title, signal.employer, signal.town, checked, result.status, link))


def classic_rows(connection):
    cursor = connection.execute('''SELECT id AS silver_job_id, title, company_name, city,
        checked AS last_checked, status AS product_readiness_status, source_url
        FROM social_preview_ba ORDER BY id''')
    return [dict(zip((col[0] for col in cursor.description), row)) for row in cursor]


def save_review(connection, origin, reference, signal, checked, reason, *, excluded=False):
    """Keep separate lineage for unconfirmed and excluded observations."""
    if origin not in ('BA', 'Census') or not reference or not checked or not reason:
        raise ValueError('incomplete review')
    with connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS social_reviews (
            id INTEGER PRIMARY KEY, origin TEXT, ref TEXT, title TEXT, employer TEXT,
            city TEXT, checked TEXT, reason TEXT, status TEXT, UNIQUE(origin, ref))''')
        connection.execute('''INSERT INTO social_reviews
            (origin,ref,title,employer,city,checked,reason,status) VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(origin,ref) DO UPDATE SET title=excluded.title, employer=excluded.employer,
            city=excluded.city, checked=excluded.checked, reason=excluded.reason, status=excluded.status
            WHERE excluded.checked >= social_reviews.checked AND social_reviews.status != 'excluded' ''',
                           (origin, reference, signal.title, signal.employer, signal.town,
                            checked, reason, 'excluded' if excluded else 'review'))


def preview_payload(connection):
    tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    jobs = []
    replaced = set()
    if 'social_reviews' in tables:
        for row in connection.execute('SELECT * FROM social_reviews ORDER BY id'):
            key, origin, ref, title, employer, city, checked, reason, status = row
            replaced.add((origin, ref))
            jobs.append(dict(silver_job_id=1-2*key, origin=origin, title=title, company_name=employer,
                             city=city, last_checked=checked, review_reason=reason,
                             product_readiness_status=status, source_url=None))
    if 'social_direct' in tables:
        now = datetime.now(timezone.utc)
        for row in connection.execute('SELECT * FROM social_direct'):
            key, ref, title, employer, city, listing, url, identifier, checked, deadline, hours, contract = row
            if ('BA', ref) in replaced:
                review = connection.execute("SELECT id,checked,status FROM social_reviews WHERE origin='BA' AND ref=?", (ref,)).fetchone()
                if review[1] >= checked or review[2] == 'excluded':
                    continue
                jobs = [j for j in jobs if j['silver_job_id'] != 1-2*review[0]]
            replaced.add(('BA', ref))
            valid = False
            try:
                age = now - datetime.fromisoformat(checked)
                valid = (timedelta(0) <= age < timedelta(hours=24)
                         and now.date() < date.fromisoformat(deadline)
                         and endpoint(url).hostname == endpoint(listing).hostname
                         and url.startswith(listing.rstrip('/') + '/') and bool(identifier))
            except (ValueError, TypeError, OSError):
                pass
            jobs.append(dict(silver_job_id=-2*key, origin='BA', title=title, company_name=employer,
                             city=city, last_checked=checked,
                             review_reason=(f'{hours} Wochenstunden · {contract} · Bewerbungsfrist {deadline}'
                                            if valid else 'Erneute Prüfung erforderlich'),
                             product_readiness_status='exact_match' if valid else 'review',
                             source_url=url if valid else None))
    if 'social_preview_ba' in tables:
        refs = dict(connection.execute('SELECT id,sensor_ref FROM social_preview_ba'))
        for job in classic_rows(connection):
            if ('BA', refs[job['silver_job_id']]) in replaced:
                continue
            # Legacy observations do not carry an independently reviewed expiry.
            job.update(origin='BA', review_reason='Erneute Prüfung erforderlich',
                       product_readiness_status='review', source_url=None)
            jobs.append(job)
    return dict(job_readiness=jobs, top_jobs=[], summary={'top_job_count': 0},
                source_connector_overview={'summary': {'attention_count': 0}})


def save_direct(connection, ref, signal, listing, evidence):
    if not evidence or endpoint(evidence.url).hostname != endpoint(listing).hostname:
        raise ValueError('direct evidence required')
    with connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS social_direct (
            id INTEGER PRIMARY KEY, ref TEXT UNIQUE, title TEXT, employer TEXT, city TEXT,
            listing TEXT, url TEXT, identifier TEXT, checked TEXT, deadline TEXT, hours TEXT, contract TEXT)''')
        connection.execute('''INSERT INTO social_direct
            (ref,title,employer,city,listing,url,identifier,checked,deadline,hours,contract)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(ref) DO UPDATE SET title=excluded.title, employer=excluded.employer,
            city=excluded.city, listing=excluded.listing, url=excluded.url, identifier=excluded.identifier,
            checked=excluded.checked, deadline=excluded.deadline, hours=excluded.hours, contract=excluded.contract
            WHERE excluded.checked > social_direct.checked''',
                           (ref, signal.title, signal.employer, signal.town, listing, evidence.url,
                            evidence.employer_id, evidence.checked.isoformat(),
                            evidence.deadline.isoformat(), evidence.hours, evidence.contract))
