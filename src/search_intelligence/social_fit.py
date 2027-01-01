"""Local preferences and user observations. No network or source-status writes."""
import hashlib
import json
import re

PROFILE = dict(prefer='', lower='', exclude='', ideal='', latest='', salary='', permanent='', flexible='', view='')
FACTS = dict(review='', note='', end='', travel='', pay='', flexible='', activity='',
             paid='', actual='', schedule='', qualification='', start='', requirements='')
CLOCK = r'(?:[01]\d|2[0-3]):[0-5]\d'


def validate(values, schema):
    if type(values) is not dict or values.keys() != schema.keys():
        raise ValueError
    for key, val in values.items():
        if type(val) is not str or len(val) > 240 or not val.isprintable():
            raise ValueError
        if not val:
            continue
        if key in ('paid', 'actual'):
            if not re.fullmatch(r'[0-9]{1,3}(?:[.,][0-9]{1,3})?', val) or not 0 < float(val.replace(',', '.')) <= 168:
                raise ValueError
            continue
        rule = {'start': CLOCK, 'schedule': 'part|full|optional', 'qualification': 'met|missing|partial',
                'review': 'interesting|not_relevant|unsure', 'ideal': CLOCK, 'latest': CLOCK, 'end': CLOCK, 'travel': r'[0-9]{1,3}',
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
    if type(key) is not str or not re.fullmatch(r'profile|(?:-?\d+|v[a-f0-9]{64})@[0-9T:+.Z-]{10,45}', key):
        raise ValueError
    validate(values, PROFILE if key == 'profile' else FACTS)
    with conn:
        conn.execute('CREATE TABLE IF NOT EXISTS social_fit (id TEXT PRIMARY KEY, stamp TEXT, value TEXT)')
        conn.execute('INSERT OR REPLACE INTO social_fit VALUES (?,?,?)',
                     (key.split('@')[0], key, json.dumps(values)))


def minutes(value):
    return int(value[:2])*60 + int(value[3:])


ROLE_GROUPS = [
    ('leitung', 'leiter', 'führungskraft', 'führungsverantwortung'),
    ('asd', 'allgemeiner sozialer dienst', 'allgemeinen sozialen dienst'),
    ('spfh', 'sozialpädagogische familienhilfe', 'sozialpädagogischen familienhilfe'),
]


def mentions(term, text):
    term = term.casefold()
    pattern = re.escape(term)
    for i, group in enumerate(ROLE_GROUPS):
        if term in group:
            pattern = (r'\b(?:team|bereichs|einrichtungs|gruppen|abteilungs|fach|projekt|schicht|gesamt)?'
                       r'(?:leitung(?:sposition|sfunktion|saufgaben)?|leiter(?:in)?|führungskraft|führungsverantwortung)\b'
                       if i == 0 else r'\b(?:' + '|'.join(map(re.escape, group)) + r')\b')
            break
    for clause in re.split(r'[.;!?\n]|\b(?:aber|sondern)\b', text.casefold()):
        for match in re.finditer(pattern, clause):
            before = clause[:match.start()]
            after = clause[match.end():]
            if re.search(r'\b(?:kein\w*|ohne|nicht|kooperation|zusammenarbeit|abstimmung|austausch|kontakt|schnittstelle|zuarbeit|rücksprache|unterstützung)\b[^,]{0,55}$', before):
                continue
            if re.match(r'\s+(?:ist |wird )?(?:nicht|ausgeschlossen|als partner)\b', after):
                continue
            return True
    return False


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

    text = (job.get('title') or '') + '\n' + f['activity']
    for key, label, weight in [('exclude', 'Ausschlussbegriff', 0), ('prefer', 'Schwerpunkt', 2),
                               ('lower', 'Nachrangig', -1)]:
        hits = [s.strip() for s in p[key].split(',') if s.strip() and mentions(s.strip(), text)]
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
    # Source validity and self-assessed qualifications never contribute preference points.
    preferred = points > 0
    decision = 'excluded' if failures else 'preferred' if preferred else 'open'
    qualification = f['qualification'] or 'open'
    if job.get('daily_id'):
        requirement = job['source_details']['Arbeitgeber' if job.get('member_id') else 'Dienststelle']['Anforderungen']
        if qualification == 'met' and not f['requirements'].strip():
            qualification = 'open'
        job['formal_reason'] = requirement + (' · eigener Beleg fehlt' if qualification=='open'
                                               else ' · lokale Selbsteinschätzung')
    job.update(local_qualification=qualification, profile_fit_decision=decision, profile_fit_factors=reasons,
               profile_fit_failed_factors=failures, affinity_preview_score=None if failures else points)


def posting_key(job):
    """Bind notes to the verified posting even when it becomes read-only evidence."""
    identity = job.get('vacancy_identity')
    if (identity and all(identity) and job.get('source_url')
            and job['product_readiness_status'] == 'exact_match'):
        fields = [identity, job['source_url'], job['company_name'], job['title'], job['city']]
        return 'v' + hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def enrich(conn, payload):
    saved = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='social_fit'").fetchone():
        saved = {key: json.loads(value) for key, value in conn.execute('SELECT stamp,value FROM social_fit')}
    profile = payload['local_profile'] = saved.get('profile', PROFILE)
    previous = {k.partition('@')[0]: v for k, v in saved.items() if k.startswith('v')}
    for job in payload['job_readiness']:
        key = f"{job['silver_job_id']}@{job['last_checked']}"
        facts = {**FACTS, **saved.get(key, {})}
        stable = job.pop('_historical_key', None) or posting_key(job)
        if stable:
            key = stable + '@' + job['last_checked']
            if stable in previous:
                prior = previous[stable]
                facts = {**FACTS, **saved.get(key, {}), 'review': prior['review'], 'note': prior['note']}
        job.update(local_key=key, local_facts=facts)
        evaluate(job, profile, facts)
    return payload
