"""Local preferences and user observations. No network or source-status writes."""
import json
import re

PROFILE = dict(prefer='', lower='', exclude='', ideal='', latest='', salary='', permanent='', flexible='', view='')
FACTS = dict(end='', travel='', pay='', flexible='', activity='')
CLOCK = r'(?:[01]\d|2[0-3]):[0-5]\d'


def validate(values, schema):
    if type(values) is not dict or values.keys() != schema.keys():
        raise ValueError
    for key, val in values.items():
        if type(val) is not str or len(val) > 240 or not val.isprintable():
            raise ValueError
        if not val:
            continue
        rule = {'ideal': CLOCK, 'latest': CLOCK, 'end': CLOCK, 'travel': r'[0-9]{1,3}',
                'pay': r'[1-9][0-9]{0,5}', 'salary': r'[1-9][0-9]{0,5}',
                'flexible': 'ja|nein', 'permanent': 'ja', 'view': 'open|excluded|preferred'}.get(key)
        if rule and not re.fullmatch(rule, val, re.ASCII):
            raise ValueError
    if values.get('latest') and values['ideal'] > values['latest']:
        raise ValueError


def store(conn, body):
    if type(body) is not dict or set(body) != {'key', 'values'}:
        raise ValueError
    key, values = body['key'], body['values']
    if type(key) is not str or not re.fullmatch(r'profile|-?\d+@[0-9T:+.Z-]{10,45}', key):
        raise ValueError
    validate(values, PROFILE if key == 'profile' else FACTS)
    with conn:
        conn.execute('CREATE TABLE IF NOT EXISTS social_fit (id TEXT PRIMARY KEY, stamp TEXT, value TEXT)')
        conn.execute('INSERT OR REPLACE INTO social_fit VALUES (?,?,?)',
                     (key.split('@')[0], key, json.dumps(values)))


def minutes(value):
    return int(value[:2])*60 + int(value[3:])


def evaluate(job, p, f):
    reasons = {}
    failures = []
    points = 0

    def add(name, text, weight=0, hard=False):
        nonlocal points
        points += weight
        if hard:
            failures.append(name)
        status = 'Ausschluss' if hard else f'{weight:+}' if weight else 'Info'
        reasons[name] = dict(status=status, reason=text)

    text = (job.get('title') or '') + ' ' + f['activity']
    for key, label, weight in [('exclude', 'Ausschlussbegriff', 0), ('prefer', 'Schwerpunkt', 2),
                               ('lower', 'Nachrangig', -1)]:
        hits = [s.strip() for s in p[key].split(',') if s.strip() and s.strip().casefold() in text.casefold()]
        if hits:
            add(label, ', '.join(hits), weight, key == 'exclude')
    contract = job.get('contract') or ''
    add('Vertrag', contract or 'offen', int(bool(p['permanent']) and contract == 'unbefristet'))
    add('Flexibel', f['flexible'] or 'offen', int(p['flexible'] == f['flexible'] == 'ja'))
    pay = f['pay']
    salary = (1 if int(pay) >= int(p['salary']) else -1) if pay and p['salary'] else 0
    add('Brutto/Monat', pay + ' EUR' if pay else 'offen', salary)
    end, travel = f['end'], f['travel']
    add('Ende / Fahrt', (end or 'offen') + ' / ' + (travel + ' min' if travel else 'offen'))
    if end and travel:
        arrival = minutes(end) + int(travel)
        late = bool(p['latest']) and arrival > minutes(p['latest'])
        delta = (1 if arrival <= minutes(p['ideal']) else -1) if p['ideal'] and not late else 0
        add('Ankunft', f'{arrival//60:02}:{arrival%60:02}' if arrival < 1440 else 'Folgetag', delta, late)
    else:
        if end and p['latest'] and end > p['latest']:
            add('Arbeitsende', 'nach Abholgrenze', hard=True)
        add('Ankunft', 'offen')
    if job['product_readiness_status'] == 'excluded':
        add('Quelle', 'ausgeschlossen', hard=True)
    preferred = points > 0 and job['product_readiness_status'] == 'exact_match'
    decision = 'excluded' if failures else 'preferred' if preferred else 'open'
    job.update(profile_fit_decision=decision, profile_fit_factors=reasons,
               profile_fit_failed_factors=failures, affinity_preview_score=None if failures else points)


def enrich(conn, payload):
    saved = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='social_fit'").fetchone():
        saved = {key: json.loads(value) for key, value in conn.execute('SELECT stamp,value FROM social_fit')}
    profile = payload['local_profile'] = saved.get('profile', PROFILE)
    for job in payload['job_readiness']:
        key = f"{job['silver_job_id']}@{job['last_checked']}"
        facts = saved.get(key, FACTS)
        job.update(local_key=key, local_facts=facts)
        evaluate(job, profile, facts)
    return payload
