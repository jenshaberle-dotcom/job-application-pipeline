"""Capability links for explicit user navigation. Destinations never come from the client."""
from datetime import datetime, timezone
from urllib.parse import quote_plus
import re
import unicodedata

from . import social_discovery as discovery
from .social_transport import endpoint, public_address

COMPARISONS = ('linked_candidate','employer_url','comparison_url','board_url')
EXTERNAL = ('portal','website','search','wiby','ba')
BA_REFERENCE = re.compile(r'[0-9]{4,6}-[A-Za-z0-9]{5,40}(?:_[A-Za-z0-9]{1,20})?(?:-[0-9]{1,8})?-S')
SEARCH = 'https://duckduckgo.com/?q='


def current(job):
    try:
        seconds = (datetime.now(timezone.utc)-datetime.fromisoformat(job['last_checked'])).total_seconds()
        return 0 <= seconds < 86400
    except (KeyError,TypeError,ValueError):
        return False


def query_field(value):
    if not isinstance(value,str) or not 0 < len(value) <= 180:
        return ''
    text = unicodedata.normalize('NFKC',value).replace('\t',' ')
    # Reject contact details and URL syntax before tokenizing ordinary job punctuation.
    if (not re.fullmatch(r"(?:[^\W_]|[ .,'’()&*/:–—„“”|€-])*",text)
            or re.search(r'https?|www\.|//|:/|\w\.[^\W\d_]{2,}',text,re.I)
            or sum(c.isdigit() for c in text) >= 6
            or not any(c.isalpha() for c in text)):
        return ''
    return ' '.join(re.sub(r'[/():*„“”|€]+',' ',text).split())


def destinations(job):
    state = job['research_state']
    level = state['verification']
    if not current(job):
        return {}
    if level == discovery.ORIGINAL and job.get('source_url') and job['product_readiness_status']=='exact_match':
        return {'original':job['source_url']}
    if job['product_readiness_status']!='review' or state['disposition']!=discovery.REVIEW:
        return {}
    actions = {field:job[field] for field in COMPARISONS if job.get(field)}
    if job.get('recheck') and job['origin']=='BA':
        ref = job.get('ba_reference','')
        if BA_REFERENCE.fullmatch(ref) and state.get('obstacle')!=discovery.EXPIRED:
            actions['ba'] = discovery.SENSOR+ref
        if level in (discovery.PORTAL,discovery.SITE) and job.get('parent_evidence'):
            actions[state['kind']] = job['parent_evidence']['entry']
        if 'Öffentliche Recherche · Wiby' in job.get('source_details',{}):
            actions['wiby'] = discovery.WIBY
        company, title, city = (query_field(job.get(k)) for k in ('company_name','title','city'))
        if company and city:
            job['public_query'] = ' '.join(filter(None,(company,title,city)))
            actions['search'] = SEARCH+quote_plus(job['public_query'])
    return actions


def issue(payload, token):
    for job in payload['job_readiness']:
        targets = destinations(job)
        job['actions'] = {action:'/open/'+action+'/'+token([job['silver_job_id'],action])+'/'+token([action,job,url])
                          for action,url in targets.items()}
    return payload


def lookup(conn, path, selectable, token):
    if not re.fullmatch(r'/open/[a-z_]+/[a-f0-9]{64}/[a-f0-9]{64}',path):
        raise ValueError
    action = path.split('/')[2]
    payload, targets = selectable(conn)
    rows = issue(payload,token)['job_readiness']
    job, = [j for j in rows if j['actions'].get(action)==path]
    url = destinations(job)[action]
    endpoint(url)
    if action not in EXTERNAL:
        matches = [r for r in rows for k in (*COMPARISONS,'source_url') if r.get(k)==url]
        if len(matches)!=1:
            raise ValueError
    if action in ('portal','website','ba'):
        target = targets.get(job['recheck']['key'])
        if not target:
            raise ValueError
        version, ref, signal, _ = target
        if version != job['recheck']['version']:
            raise ValueError
        if action=='ba':
            if not BA_REFERENCE.fullmatch(ref) or url!=discovery.SENSOR+ref:
                raise ValueError
            return action,url,None
        return action,url,(signal,ref,job['parent_evidence'],job['research_state']['verification'])
    return action,url,None


def validate_parent(context):
    signal, ref, expected, level = context
    fresh,_ = discovery.discover(signal,ref,discovery.Session(parent_only=True))
    if (fresh['verification']!=level or fresh['obstacle'] is not None or
            any(fresh.get(k)!=v for k,v in expected.items())):
        raise ValueError('parent changed')


def resolve(path, snapshot, original):
    action,url,parent = snapshot(path)
    body = None
    if action in EXTERNAL:
        if parent:
            validate_parent(parent)
        public_address(endpoint(url).hostname)
    else:
        body = original(url)
        if not body:
            raise ValueError
    if (action,url,parent)!=snapshot(path):
        raise ValueError('selection changed')
    return action,url,body
