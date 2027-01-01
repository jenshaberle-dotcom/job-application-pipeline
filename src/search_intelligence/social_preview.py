"""Minimal Preview-only projection. Keep unverified URLs out of Classic's Open action."""
import json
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


def observation_order(candidate, previous):
    """Compare instants across local daily and UTC manual observations."""
    try:
        a,b = datetime.fromisoformat(candidate),datetime.fromisoformat(previous)
        return (a>b)-(a<b)
    except (TypeError,ValueError,OverflowError):
        return None


def save_review(connection, origin, reference, signal, checked, reason, *, excluded=False):
    """Keep separate lineage for unconfirmed and excluded observations."""
    if origin not in ('BA', 'Census', 'Land') or not reference or not checked or not reason:
        raise ValueError('incomplete review')
    with connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS social_reviews (
            id INTEGER PRIMARY KEY, origin TEXT, ref TEXT, title TEXT, employer TEXT,
            city TEXT, checked TEXT, reason TEXT, status TEXT, UNIQUE(origin, ref))''')
        old = connection.execute('SELECT checked FROM social_reviews WHERE origin=? AND ref=?',
                                 (origin,reference)).fetchone()
        if old and observation_order(checked,old[0]) not in (0,1):
            return False
        # Tie the write to the version compared above. A concurrent change
        # must not inherit the decision for the previous observation.
        saved = connection.execute('''INSERT INTO social_reviews
            (origin,ref,title,employer,city,checked,reason,status) VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(origin,ref) DO UPDATE SET title=excluded.title, employer=excluded.employer,
            city=excluded.city, checked=excluded.checked, reason=excluded.reason, status=excluded.status
            WHERE social_reviews.checked = ? AND social_reviews.status != 'excluded' ''',
                           (origin, reference, signal.title, signal.employer, signal.town,
                            checked, reason, 'excluded' if excluded else 'review',
                            old[0] if old else None))
        return saved.rowcount==1


def save_ba_fields(conn, ref, checked, signal):
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS ba_fields(
            ref TEXT PRIMARY KEY, checked TEXT, data TEXT)""")
        conn.execute("INSERT OR REPLACE INTO ba_fields VALUES (?,?,?)",
                     (ref, checked, json.dumps(dict(signal.sensor_fields))))


def save_census_fields(conn, url, checked, values):
    conn.execute("""CREATE TABLE IF NOT EXISTS census_fields(
        url TEXT PRIMARY KEY, checked TEXT, data TEXT)""")
    conn.execute("INSERT OR REPLACE INTO census_fields VALUES (?,?,?)",
                 (url, checked, json.dumps(values)))


def _historical_ba(job):
    # Projection only. Preserve the observation key, exclusion, time and local user facts.
    from .social_fit import posting_key
    job['_historical_key'] = posting_key(job)
    job.update(ba_historical=True, source_url=None, ba_eligible=False,
               source_warning='Historischer BA-Hinweis · Nutzungsberechtigung ungeklärt')
    if job['product_readiness_status'] != 'excluded':
        job['product_readiness_status'] = 'review'
    for field in ('generic_original','vacancy_identity','parent_evidence','research_state',
                  'linked_candidate','employer_url','comparison_url','board_url'):
        job.pop(field,None)


def preview_payload(connection):
    from . import social_transport
    withheld = not social_transport.ba_authorized()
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
    reviews = {j['silver_job_id']: j for j in jobs}
    if 'agency_evidence' in tables:
        import re
        from .social_agency import COMPANY, DETAIL
        for key, url, number, checked, expires, ba, external, posted in connection.execute(
                '''SELECT r.id,e.url,e.number,e.checked,e.expires,e.ba_posted,e.external_posted,e.posted FROM agency_evidence e
                   JOIN social_reviews r ON r.ref=e.ref AND r.checked=e.checked
                   WHERE r.origin='BA' AND r.status='review' '''):
            row = reviews[1-2*key]
            now = datetime.now(timezone.utc)
            try:
                if (row['company_name'] == COMPANY and row['city'] == 'Hannover'
                        and re.fullmatch('[1-9][0-9]{2,9}', number)
                        and re.fullmatch(re.escape(DETAIL)+'[a-z0-9-]+-'+number, url)
                        and timedelta(0) <= now-datetime.fromisoformat(checked) < timedelta(hours=24)
                        and now.date() < date.fromisoformat(expires)):
                    row['employer_url'] = url
                    values = {'Umfang': 'Vollzeit aufgeführt', 'Vertrag': 'unbefristet',
                              'Tarifhinweis': 'GVP-Tarifvertrag'}
                    row['source_details'] = {
                        'BA-Hinweis': dict(values, Veröffentlichung=ba),
                        'Zwischenportal': dict(values, Veröffentlichung=external, Gültig_bis=expires),
                        'Arbeitgebervergleich': dict(values, Veröffentlichung=posted)}
                    row['source_warning'] = ('Abweichende Daten · Zuordnung offen'
                                             if len({ba, external, posted}) > 1 else 'Zuordnung offen')
            except (ValueError, TypeError):
                continue
    if 'board_candidates' in tables:
        from .social_routes import BETHEL, JOB, BOARD as regional_board
        for key, url, identifier, postal, stamp in connection.execute(
                '''SELECT r.id,c.url,c.identifier,c.postal,c.checked FROM board_candidates c
                   JOIN social_reviews r ON r.ref=c.ref AND r.checked=c.checked
                   WHERE r.origin='BA' AND r.status='review' '''):
            row = reviews[1-2*key]
            try:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(stamp)
                if (row['company_name'] == BETHEL and row['city'] == 'Hannover' and JOB.fullmatch(url)
                        and '-'+postal+'/' in url and timedelta(0) <= age < timedelta(hours=24)):
                    row['board_url'] = url
                    row['source_details'] = {'Arbeitgeberkandidat': {'Liste': regional_board,
                                             'Stellen-ID': identifier, 'PLZ': postal}}
                else:
                    row['review_reason'] = 'Stellenmarkt erneut prüfen'
            except (ValueError, TypeError):
                row['review_reason'] = 'Stellenmarkt offen'
    if 'comparison_routes' in tables:
        from .social_routes import ROOTS, local
        for key, root, listing, url, start, hours, overlap, stamp in connection.execute(
                '''SELECT r.id,c.root,c.listing,c.url,c.start,c.hours,c.overlap,c.checked
                   FROM comparison_routes c JOIN social_reviews r ON r.ref=c.ref AND r.checked=c.checked
                   WHERE r.origin='BA' AND r.status='review' '''):
            row = reviews[1-2*key]
            try:
                now = datetime.now(timezone.utc)
                if (ROOTS.get(row['company_name']) == root and row['city'] == 'Hannover'
                        and local(root, listing) and local(root, url) and url != listing
                        and timedelta(0) <= now-datetime.fromisoformat(stamp) < timedelta(hours=24)
                        and now.date() < date.fromisoformat(start) and overlap >= 35):
                    row['comparison_url'] = url
                    row['source_warning'] = 'Arbeitgeberkandidat · keine bestätigte Zuordnung'
                    row['source_details'] = {'Arbeitgeberseite → Stellenliste → Detail':
                        {'Herkunft': listing, 'Beginn': start, 'Wochenstunden': hours,
                         'Gemeinsame Wortfolgen': str(overlap)}}
                else:
                    row['review_reason'] = 'Arbeitgebervergleich erneut prüfen'
            except (ValueError, TypeError):
                row['review_reason'] = 'Arbeitgebervergleich offen'
    if 'linked_routes' in tables:
        from .social_linked import project
        project(connection, reviews)
    if 'ba_fields' in tables:
        for key, stamp, raw in connection.execute('''SELECT r.id,b.checked,b.data FROM ba_fields b
                JOIN social_reviews r ON r.ref=b.ref AND r.checked=b.checked
                WHERE r.origin='BA' AND r.status='review' '''):
            try:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(stamp)
            except (TypeError, ValueError):
                continue
            if timedelta(0) <= age < timedelta(hours=24):
                row = reviews[1-2*key]
                try:
                    fields = json.loads(raw)
                except (TypeError, ValueError, RecursionError):
                    continue
                if isinstance(fields, dict):
                    row.setdefault('source_details', {})['BA-Suche'] = fields
    if 'social_direct' in tables:
        now = datetime.now(timezone.utc)
        for row in connection.execute('SELECT * FROM social_direct'):
            key, ref, title, employer, city, listing, url, identifier, checked, deadline, hours, contract = row
            if ('BA', ref) in replaced:
                review = connection.execute("SELECT id,checked,status FROM social_reviews WHERE origin='BA' AND ref=?", (ref,)).fetchone()
                if observation_order(checked,review[1])!=1 or review[2] == 'excluded':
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
                             city=city, last_checked=checked, contract=contract if valid else None,
                             review_reason=(f'{hours} Wochenstunden · {contract} · Bewerbungsfrist {deadline}'
                                            if valid else 'Erneute Prüfung erforderlich'),
                             product_readiness_status='exact_match' if valid else 'review',
                             source_url=url if valid else None,
                             vacancy_identity=(ref, identifier, deadline) if valid else None))
    if 'social_attributes' in tables:
        evidence = {(key, stamp): json.loads(value) for key, stamp, value in connection.execute(
            'SELECT d.id,a.checked,a.value FROM social_attributes a JOIN social_direct d ON d.ref=a.ref')}
        for job in jobs:
            if job['product_readiness_status'] == 'exact_match':
                job['observations'] = evidence.get((-job['silver_job_id']//2, job['last_checked']))
    if withheld:
        # A suspended BA proof must not swallow an independently verified Census row.
        for job in jobs:
            if job['origin']=='BA':
                _historical_ba(job)
    if 'census_details' in tables:
        from .social_search import BOARD, ASSOCIATION
        now = datetime.now(timezone.utc)
        by_id = {j['silver_job_id']: j for j in jobs}
        for key, url, listing, identifier, deadline, checked in connection.execute(
                """SELECT r.id,d.* FROM census_details d JOIN social_reviews r
                   ON r.origin='Census' AND r.ref=d.url AND r.checked=d.checked WHERE r.status='review'"""):
            row = by_id[1-2*key]
            import re
            try:
                active = (timedelta(0) <= now-datetime.fromisoformat(checked) < timedelta(hours=24)
                          and now.date() < date.fromisoformat(deadline))
            except (TypeError, ValueError):
                active = False
            from . import social_state
            state = social_state.DETAIL.fullmatch(url)
            approved = (listing == BOARD and row['company_name'] == ASSOCIATION and
                        re.fullmatch(re.escape(BOARD) + 'hannover/[A-Za-z0-9_*-]+/?', url))
            if state and listing == social_state.OFFICE and 'state_routes' in tables:
                approved = (row['company_name'] == social_state.EMPLOYER and identifier == state[1]
                            and connection.execute('SELECT 1 FROM state_routes WHERE url=? AND checked=?',
                                                   (url, checked)).fetchone())
            if not active or not approved or not identifier or row['city'] != 'Hannover':
                continue
            same = [j for j in jobs if j['origin'] == 'BA' and j['source_url'] == url]
            if same:
                if len(same) == 1 and all(row[k] == same[0][k] for k in ('company_name','title','city')):
                    direct = connection.execute('SELECT identifier,listing FROM social_direct WHERE id=?',
                                                (-same[0]['silver_job_id']//2,)).fetchone()
                    if direct and tuple(direct) == (identifier, listing):
                        same[0]['origin'] = 'BA + Census'
                        jobs.remove(row)
                continue
            fields = {}
            if 'census_fields' in tables:
                saved = connection.execute('SELECT data FROM census_fields WHERE url=? AND checked=?',
                                           (url, checked)).fetchone()
                if saved:
                    fields = json.loads(saved[0])
            row['source_details'] = {'Census-Original': dict(fields, Bewerbungsfrist=deadline)}
            if fields.get('Vertrag') in ('befristet', 'unbefristet'):
                row['contract'] = fields['Vertrag']
            if fields.get('Tarifhinweis') and fields.get('Entgeltgruppe'):
                row['source_warning'] = 'Tarifangaben vergleichen · Betrag offen'
            row.update(source_url=url, vacancy_identity=(url, identifier, deadline), product_readiness_status='exact_match',
                       review_reason='Census | Bewerbungsfrist ' + deadline)
    if 'social_preview_ba' in tables:
        refs = dict(connection.execute('SELECT id,sensor_ref FROM social_preview_ba'))
        for job in classic_rows(connection):
            if ('BA', refs[job['silver_job_id']]) in replaced:
                continue
            # Legacy observations do not carry an independently reviewed expiry.
            job.update(origin='BA', review_reason='Erneute Prüfung erforderlich',
                       product_readiness_status='review', source_url=None)
            if withheld:
                _historical_ba(job)
            jobs.append(job)
    regional = None
    if 'regional_health' in tables:
        from .social_regional import project as project_regional
        regional = project_regional(connection, reviews, jobs)
    from . import social_daily
    daily = social_daily.project(connection,jobs)
    if daily is not None:
        daily['ba_withheld'] = withheld
    from .social_discovery import outcome, ORIGINAL, REVIEW
    from collections import Counter
    counts = Counter(j['source_url'] for j in jobs if j.get('source_url'))
    for item in jobs:
        if item.get('generic_original') and counts[item['source_url']] != 1:
            item.pop('generic_original')
            item.pop('vacancy_identity')
            item['research_state'].update(disposition=REVIEW,obstacle='AMBIGUOUS')
            item.update(source_url=None,product_readiness_status='review',
                        review_reason='Mehrdeutige Zuordnung · manuell prüfen')
        if item.get('source_url') and item.get('product_readiness_status')=='exact_match':
            item['research_state'] = dict(kind='detail', verification=ORIGINAL,
                                          obstacle=None, disposition=outcome(original=True))
        else:
            item.setdefault('research_state',dict(kind=item.get('origin'),verification=None,
                                                  obstacle=None, disposition=outcome()))
    coverage = []
    if 'census_health' in tables:
        for employer, status, message, url, checked, inspected in connection.execute(
                'SELECT employer,state,message,url,checked,inspected FROM census_health ORDER BY employer'):
            coverage.append(dict(employer=employer, status=status, message=message, url=url,
                                 checked=checked, inspected=inspected))
    # Count actual projected rows independently from historical employer and detail counts.
    census_rows = [j for j in jobs if j['origin'] in ('Census','BA + Census')]
    census_summary = dict(details=sum(r['inspected'] for r in coverage),
                          entries=len(census_rows),
                          excluded=sum(j['product_readiness_status']=='excluded' for j in census_rows),
                          originals=sum(bool(j.get('source_url')) for j in census_rows),
                          unresolved=sum(r['status'] not in ('Liste geprüft','Keine offenen Stellen') for r in coverage))
    market = None
    if 'ba_market' in tables:
        row = connection.execute('SELECT summary FROM ba_market WHERE id=1').fetchone()
        if row:
            market = json.loads(row[0])
            if not withheld and daily is not None and {'social_reviews','ba_fields'} <= tables:
                from .social_market import employer_plan
                daily['ba_plan'] = employer_plan(connection,jobs,daily,market,social_daily.now())
    from .social_market import research_pool
    from .social_registry import projection
    stamp = social_daily.now()
    pool = research_pool(connection,daily,stamp)
    registry = projection(connection,pool,daily,stamp)
    return dict(job_readiness=jobs, ba_withheld=withheld, daily=daily, ba_market=market, regional_health=regional, census_health=coverage,
                census_summary=census_summary, top_jobs=[], summary={'top_job_count': 0},
                source_connector_overview={'research_pool':pool,'registry':registry,'summary': {'attention_count': 0}})


def save_direct(connection, ref, signal, listing, evidence):
    if not evidence or endpoint(evidence.url).hostname != endpoint(listing).hostname:
        raise ValueError('direct evidence required')
    with connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS social_direct (
            id INTEGER PRIMARY KEY, ref TEXT UNIQUE, title TEXT, employer TEXT, city TEXT,
            listing TEXT, url TEXT, identifier TEXT, checked TEXT, deadline TEXT, hours TEXT, contract TEXT)''')
        saved = connection.execute('''INSERT INTO social_direct
            (ref,title,employer,city,listing,url,identifier,checked,deadline,hours,contract)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(ref) DO UPDATE SET title=excluded.title, employer=excluded.employer,
            city=excluded.city, listing=excluded.listing, url=excluded.url, identifier=excluded.identifier,
            checked=excluded.checked, deadline=excluded.deadline, hours=excluded.hours, contract=excluded.contract
            WHERE excluded.checked > social_direct.checked''',
                           (ref, signal.title, signal.employer, signal.town, listing, evidence.url,
                            evidence.employer_id, evidence.checked.isoformat(),
                            evidence.deadline.isoformat(), evidence.hours, evidence.contract))

        if not saved.rowcount:
            return
        connection.execute('CREATE TABLE IF NOT EXISTS social_attributes (ref TEXT PRIMARY KEY, checked TEXT, value TEXT)')
        payload = dict(posted=evidence.posted.isoformat(), deadline=evidence.deadline.isoformat(),
                       hours=evidence.hours, contract=evidence.contract, fields=evidence.attributes or {})
        connection.execute('''INSERT OR REPLACE INTO social_attributes
                              SELECT ref,checked,? FROM social_direct WHERE ref=? AND checked=?''',
                           (json.dumps(payload), ref, evidence.checked.isoformat()))
