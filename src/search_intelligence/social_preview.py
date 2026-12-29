"""Minimal Preview-only projection. Keep unverified URLs out of Classic's Open action."""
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
