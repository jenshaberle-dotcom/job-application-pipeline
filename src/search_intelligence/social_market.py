"""Bounded BA market collection. A sensor reference is not an original posting."""
from collections import Counter, deque
from dataclasses import replace
from datetime import date, datetime, timezone
import json
import re

from .social_portal import ba_fields, Signal
from .social_regional import ALIASES, SCHAUMBURG, postal_codes
from .social_transport import BA_AREAS, BA_TERMS, BA_SIZE, Reader, ba_url

REQUEST_LIMIT = 12

SOCIAL = re.compile(
    r'sozial[\s-]*(?:arbeit|pädagog|paedagog|dienst|beratung|psychiatr)|'
    r'(?:jugend|familien|erziehungs|eltern|sucht|schuldner|migrations|schul)[\s-]*(?:hilfe|arbeit|beratung|sozial)|'
    r'pflegekinder|psychosozial|sozialraum|erziehungsbeistand|jugendamt|jugendzentrum|'
    r'jugendpfleg|wohngrupp|schulbegleit|eingliederungshilfe|\b(?:asd|spfh)\b',re.I)
REASONS = ('invalid','offer','expired','outside','location','unrelated','duplicate','conflict')
PENDING = 'Öffentlicher BA-Hinweis · Originalprüfung offen'
MULTIPLE = 'Mehrere Arbeitsorte · Zuordnung und Originalprüfung offen'


def location(address):
    town = address.get('ort')
    if not isinstance(town,str) or not town.strip():
        return 'location'
    place = ALIASES.get(town,town)
    codes = postal_codes(place)
    if (not codes or address.get('land')!='DEUTSCHLAND'
            or address.get('region')!='NIEDERSACHSEN'):
        return 'outside'
    postal = address.get('plz')
    if postal and str(postal) not in codes.split():
        return 'location'
    if not postal and town not in ALIASES and place in ('Burgdorf','Hemmingen','Gehrden','Rodenberg','Lindhorst','Hagenburg'):
        return 'location'
    return 'Schaumburg' if place in SCHAUMBURG else 'Region Hannover'


def classify(row, term, town, page):
    if not isinstance(row,dict):
        return 'invalid'
    ref,title,employer = (row.get(k) for k in ('referenznummer','stellenangebotsTitel','firma'))
    if (not all(isinstance(v,str) and v.strip() and len(v)<=500 and '\0' not in v
                for v in (ref,title,employer)) or not re.fullmatch('[a-zA-Z0-9_-]{1,100}',ref)):
        return 'invalid'
    if row.get('stellenangebotsart')!='ARBEIT':
        return 'offer'
    period = row.get('veroeffentlichungszeitraum') or {}
    if not isinstance(period,dict):
        return 'invalid'
    if period.get('bis'):
        try:
            if date.fromisoformat(period['bis']) < datetime.now(timezone.utc).date():
                return 'expired'
        except (ValueError,TypeError):
            return 'invalid'
    places = row.get('stellenlokationen')
    if not isinstance(places,list) or not 1<=len(places)<=50:
        return 'location'
    found = {}
    reasons = set()
    for item in places:
        addr = item.get('adresse') if isinstance(item,dict) else None
        group = location(addr) if isinstance(addr,dict) else 'location'
        if group in ('outside','location'):
            reasons.add(group)
        else:
            found[ALIASES.get(addr['ort'],addr['ort'])] = group
    if not found:
        return 'location' if 'location' in reasons else 'outside'
    occupations = row.get('alleBerufe')
    titles = [title,row.get('hauptberuf')] + (occupations if isinstance(occupations,list) else [])
    if not any(isinstance(v,str) and SOCIAL.search(v) for v in titles):
        return 'unrelated'
    selected = sorted(found)[0]
    fields = [('Suchbegriff',term),('Suchraum',town),('Seite',str(page)),
              ('Region',found[selected]),('Angebot','Arbeit')]
    if len(places)>1:
        fields.append(('Mehrere Arbeitsorte',' · '.join(sorted(found))))
    else:
        # Public workplace evidence, never a profile address or a registered office.
        postal = places[0]['adresse'].get('plz')
        if postal:
            fields.append(('Arbeitsort-PLZ',str(postal)))
    if period.get('bis'):
        fields.append(('Anzeigenende',period['bis']))
    return ref,Signal(employer,title,selected,sensor_fields=tuple(fields)+ba_fields(row))


def towns(signal):
    return set(dict(signal.sensor_fields).get('Mehrere Arbeitsorte',signal.town).split(' · '))


def combine(first, second):
    # BA may select different workplaces for one reference across radius searches.
    # Keep the first observation. Multiple sites cannot prove one specific vacancy.
    if (first.employer,first.title)!=(second.employer,second.title):
        return None
    places = towns(first) | towns(second)
    fields = dict(first.sensor_fields)
    if len(places)>1 or 'Mehrere Arbeitsorte' in dict(second.sensor_fields):
        fields['Mehrere Arbeitsorte'] = ' · '.join(sorted(places))
    other = dict(second.sensor_fields)
    if any(fields.get(k)!=other.get(k) for k in ('Arbeitsort-PLZ','Anzeigenende')):
        fields['Sensorabgleich'] = 'Widerspruch'
    return replace(first,sensor_fields=tuple(fields.items()))


# Rotate secondary combinations instead of permanently favouring page one.
BASE = [(BA_TERMS[0],town) for town,_ in BA_AREAS]
VARIANTS = [(term,BA_AREAS[(i+offset)%len(BA_AREAS)][0])
            for offset in range(len(BA_AREAS)) for i,term in enumerate(BA_TERMS[1:])]


ROUTES = {term+'|'+town:(term,town) for term,town in BASE+VARIANTS}


def read_page(reader, key, term, town, page):
    target = ba_url(term,town,page)
    reader.allowed = frozenset([target])
    final, body = reader.read(target,api_key=key)
    data = json.loads(body)
    total = data['maxErgebnisse']
    rows = data.get('ergebnisliste',[] if total==0 else None)
    if (final!=target or type(data.get('page'))!=int or data['page']!=page or data.get('size')!=BA_SIZE
            or type(total)!=int or total<0 or not isinstance(rows,list) or len(rows)>min(BA_SIZE,total)
            or data['woOutput']['bereinigterOrt']!=town):
        raise ValueError('unexpected BA response')
    return rows,total


def collect(key, *, cursor, stats, progress):
    from . import social_transport
    social_transport.require_ba()
    offset = cursor['offset']
    done = set(cursor.get('done',[]))
    pending = deque(ROUTES[tag] for tag in cursor['next'])

    def unseen(pair):
        tag = '|'.join(pair)
        return tag not in done and tag not in cursor['next']

    pending.extend(filter(unseen,BASE))
    variants = deque(filter(unseen,VARIANTS[offset:]+VARIANTS[:offset]))
    reader = Reader([])
    reader.byte_limit = 4_000_000
    accepted, rejected, ownership = {}, set(), {}
    stats.update(pages=[],raw=0,unique=0,errors=0,limit=REQUEST_LIMIT,stopped=False,
                 areas={},employers=0,multi=0,neustadt=0,pending=0,**dict.fromkeys(REASONS,0))
    if not key:
        stats.update(errors=1,stopped=True)
        raise ValueError('missing BA client')
    for step in range(REQUEST_LIMIT):
        # Share each window between unfinished pages and untouched combinations.
        if variants and (not pending or step>=REQUEST_LIMIT//2):
            term,town = variants.popleft()
            cursor['offset'] = (VARIANTS.index((term,town))+1)%len(VARIANTS)
        elif pending:
            term,town = pending.popleft()
        else:
            break
        tag = term+'|'+town
        page = cursor['next'].get(tag,1)
        item = dict(term=term,town=town,radius=dict(BA_AREAS)[town],page=page,raw=0,added=0)
        stats['pages'].append(item)
        progress(f'BA {step+1}/{REQUEST_LIMIT} · {town} · {term} · S. {page}')
        try:
            rows,total = read_page(reader,key,term,town,page)
        except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError,RecursionError) as exc:
            item['error'] = 'Zugriff gestoppt' if reader.stopped else 'Abruf oder Antwort unvollständig'
            stats['errors'] += 1
            if isinstance(exc,OSError) or reader.stopped:
                stats['stopped'] = True
                break
            continue
        item.update(raw=len(rows),total=total)
        stats['raw'] += len(rows)
        for row in rows:
            result = classify(row,term,town,page)
            if isinstance(result,str):
                stats[result] += 1
                continue
            ref,signal = result
            if ref in rejected:
                stats['conflict'] += 1
            elif ref in accepted:
                merged = combine(accepted[ref],signal)
                if merged is None:
                    rejected.add(ref)
                    accepted.pop(ref)
                    ownership.pop(ref)['added'] -= 1
                    stats['conflict'] += 2
                else:
                    accepted[ref] = merged
                    stats['duplicate'] += 1
            else:
                accepted[ref] = signal
                ownership[ref] = item
                item['added'] += 1
        stats['unique'] = len(accepted)
        if len(rows)<min(BA_SIZE,max(0,total-(page-1)*BA_SIZE)) or page==999 and total>page*BA_SIZE:
            item['error'] = 'Seite unvollständig'
            stats['errors'] += 1
        elif page*BA_SIZE<total:
            cursor['next'].pop(tag,None)
            cursor['next'][tag] = page+1
            pending.append((term,town))
        else:
            cursor['next'].pop(tag,None)
            done.add(tag)
    stats['remaining'] = len(ROUTES)-len(done)
    cursor['done'] = sorted(done) if stats['remaining'] else []
    stats['pending'] = len(cursor['next'])
    stats['areas'] = dict(Counter(dict(s.sensor_fields)['Region'] for s in accepted.values()))
    stats['employers'] = len({s.employer for s in accepted.values()})
    stats['multi'] = sum('Mehrere Arbeitsorte' in dict(s.sensor_fields) for s in accepted.values())
    stats['neustadt'] = sum('Neustadt am Rübenberge' in towns(s) for s in accepted.values())
    return list(accepted.items())


def resume(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS ba_market(id INTEGER PRIMARY KEY CHECK(id=1), cursor TEXT, summary TEXT)')
    row = conn.execute('SELECT cursor,summary FROM ba_market WHERE id=1').fetchone()
    try:
        c = json.loads(row[0])
        if type(c['offset'])==int and 0<=c['offset']<len(VARIANTS) and isinstance(c['next'],dict):
            pages = {k:v for k,v in c['next'].items() if type(v)==int and 1<=v<=999 and k in ROUTES}
            result = dict(offset=c['offset'],next=pages)
            if 'done' in c:
                completed = c['done'] if isinstance(c['done'],list) else []
            else:
                # Old checkpoints only prove completion for the last reported pages.
                completed = [p['term']+'|'+p['town'] for p in json.loads(row[1]).get('pages',[])
                             if not p.get('error') and p['page']*BA_SIZE>=p['total']]
            done = sorted({k for k in completed if isinstance(k,str) and k in ROUTES and k not in pages})
            if done and len(done)<len(ROUTES):
                result['done'] = done
            return result
    except (KeyError,ValueError,TypeError,AttributeError):
        pass
    return dict(offset=0,next={})


def checkpoint(conn, cursor, stats, stamp):
    if stats.get('pages') and not stats.get('errors'):
        stats.setdefault('last_success',stamp)
    else:
        previous = conn.execute('SELECT summary FROM ba_market WHERE id=1').fetchone()
        if previous:
            stats['last_success'] = json.loads(previous[0]).get('last_success')
    with conn:
        conn.execute('INSERT OR REPLACE INTO ba_market VALUES (1,?,?)',
                     (json.dumps(cursor),json.dumps(dict(stats,checked=stamp))))


def store(conn, signals, stamp, stats):
    """Save the market before slow follow-ups. Do not demote older proofs."""
    from .social_preview import observation_order,save_review,save_ba_fields
    # Manual searches publish a second checkpoint after slow detail research.
    # Retain the sensor observation time, not the progress update time.
    stats['observation'] = stamp
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    protected = set()
    if 'social_direct' in tables:
        protected.update(r[0] for r in conn.execute('SELECT ref FROM social_direct'))
    if 'social_preview_ba' in tables:
        protected.update(r[0] for r in conn.execute('SELECT sensor_ref FROM social_preview_ba'))
    prior = {}
    if 'social_reviews' in tables:
        prior = {r[0]:r[1:] for r in conn.execute(
            "SELECT ref,employer,title,city,reason,status,checked FROM social_reviews WHERE origin='BA'")}
        if 'social_fit' in tables:
            protected.update(r[0] for r in conn.execute(
                "SELECT r.ref FROM social_reviews r JOIN social_fit f ON f.id=CAST(1-2*r.id AS TEXT) "
                "WHERE r.origin='BA'"))
    first_seen = {}
    for item in stats.get('pages',[]):
        item['inserted'] = 0
        first_seen[item['term'],item['town'],str(item['page'])] = item
    stats['inserted_areas'] = {}
    stats.update(inserted=0,retained=0,changed=0,refreshed=0)
    work = []
    for ref,signal in signals:
        old = prior.get(ref)
        if old and old[:3]!=(signal.employer,signal.title,signal.town):
            stats['changed'] += 1
            continue
        if ref in protected or old and (stats.get('continuation') or old[3]!=PENDING or old[4]!='review' or observation_order(stamp,old[5])!=1):
            stats['retained'] += 1
            continue
        multiple = 'Mehrere Arbeitsorte' in dict(signal.sensor_fields)
        if not save_review(conn,'BA',ref,signal,stamp,MULTIPLE if multiple else PENDING):
            stats['retained'] += 1
            continue
        if signal.sensor_fields:
            save_ba_fields(conn,ref,stamp,signal)
        stats['refreshed' if old else 'inserted'] += 1
        if not old and signal.sensor_fields:
            fields = dict(signal.sensor_fields)
            item = first_seen.get(tuple(fields.get(k) for k in ('Suchbegriff','Suchraum','Seite')))
            if item:
                item['inserted'] += 1
            area = fields.get('Region','Unklar')
            counts = stats['inserted_areas']
            counts[area] = counts.get(area,0)+1
        if not multiple:
            work.append((ref,signal))
    return work


def _same_day(value, now):
    try:
        observed = datetime.fromisoformat(value)
        return (observed.tzinfo is not None and observed <= now
                and observed.astimezone(now.tzinfo).date() == now.date())
    except (ValueError, TypeError, OverflowError):
        return False


def _placement(fields, town, today):
    """A missing postcode is usable for local grouping only."""
    if (not isinstance(fields, dict) or fields.get('Angebot') != 'Arbeit'
            or 'Sensorabgleich' in fields or 'Mehrere Arbeitsorte' in fields):
        return None
    codes = postal_codes(town)
    postal = fields.get('Arbeitsort-PLZ', '')
    if not codes or ('Arbeitsort-PLZ' in fields and postal not in codes.split()):
        return None
    try:
        if ('Anzeigenende' in fields and date.fromisoformat(fields['Anzeigenende']) < today
                or 'Erstveröffentlichung' in fields and date.fromisoformat(fields['Erstveröffentlichung']) > today):
            return None
    except (ValueError, TypeError):
        return None
    return postal


def _member_stage(hint, sources, now):
    """Consume only the already projected member result. Never export a route."""
    from .social_members import key_for
    key = key_for((hint['employer'],hint['place'],hint['homepage']))
    source = sources.get(key)
    if hint['stage']=='blocked' or source and source['status']=='rot':
        return 'blocked',0,bool(source and source.get('registered'))
    if not source or not source.get('registered') or hint['stage']!='registered':
        return 'directory',0,False
    if (not _same_day(source['attempt'], now) or source['status']!='grün'
            or source.get('complete_at')!=source['attempt'] or not source.get('delta')
            or type(source['delta'].get('baseline')) is not bool):
        return 'pending',0,True
    stage = 'repeat' if source['delta'].get('baseline') is False else 'baseline'
    return stage,source.get('count') or 0,True


def employer_plan(conn, jobs, daily, market, now):
    """Read-only priorities for the last successful BA collection, no dispatch.

    A name and workplace form a planning bucket, not an employer identifier.
    Use only previously validated, reference-specific directory links. Never
    distribute a job match, permissions or personal status to sibling hints.
    """
    from .social_members import legal_key
    checked = market.get('checked')
    stamp = market.get('observation',checked)
    if not _same_day(stamp,now) or not _same_day(checked,now):
        return dict(state='stale', groups=[])
    success = market.get('last_success')
    if (market.get('errors')!=0 or market.get('stopped') or not _same_day(success,now)
            or not datetime.fromisoformat(stamp)<=datetime.fromisoformat(success)<=datetime.fromisoformat(checked)):
        return dict(state='incomplete', groups=[])
    current = {j['silver_job_id']:j for j in jobs if j.get('origin')=='BA' and j.get('last_checked')==stamp}
    sources = {s['id']:s for s in daily['sources'] if s.get('kind')=='Verzeichnis'}
    bindings = {}
    for h in daily['hints']:
        if h['stage']=='excluded' or not _same_day(h['checked'],now):
            continue
        for ref in h.get('ba_refs',()):
            bindings.setdefault(ref,[]).append(h)
    rows = set(conn.execute("""SELECT r.id,r.ref,r.employer,r.title,r.city,b.data
        FROM social_reviews r JOIN ba_fields b ON b.ref=r.ref AND b.checked=r.checked
        WHERE r.origin='BA' AND r.status='review' AND r.reason=? AND r.checked=?""",(PENDING,stamp)))
    counts = Counter(r[1] for r in rows)
    buckets = {}
    for pk,ref,name,title,town,raw in sorted(rows,key=lambda row:row[0]):
        job_id = 1-2*pk
        job = current.get(job_id)
        if (not job or counts[ref]!=1 or not isinstance(ref,str) or not re.fullmatch('[a-zA-Z0-9_-]{1,100}',ref)
                or job['product_readiness_status']!='review' or job.get('source_url')
                or (job['company_name'],job['title'],job['city'])!=(name,title,town)
                or not all(isinstance(v,str) and v.strip() and len(v)<=500 for v in (name,title,town))):
            continue
        try:
            postal = _placement(json.loads(raw),town,now.date())
        except (TypeError,ValueError,RecursionError):
            continue
        if postal is None:
            continue
        label = legal_key(name)
        stage,other,registered = 'open',0,False
        hints = bindings.get(ref,[])
        if len(hints)>1:
            continue
        if hints:
            hint, = hints
            if (not postal or label!=legal_key(hint['employer']) or hint['place']!=postal+' '+town):
                continue
            stage,other,registered = _member_stage(hint,sources,now)
        # Do not inherit a binding from another reference in the same town.
        key = label,town,postal,stage
        group = buckets.setdefault(key,dict(employer=name, town=town, postal=postal,
                                            stage=stage, ids=[], registered=registered, unassigned=other))
        group['ids'].append(job_id)
    groups = sorted(buckets.values(), key=lambda g:(
        g['stage']=='blocked', -len(g['ids']), g['stage']=='open',
        legal_key(g['employer']),g['town'],g['postal'],g['stage']))
    return dict(state='current', checked=stamp, groups=groups,
                without_postal=sum(len(g['ids']) for g in groups if not g['postal']),
                portals=sum(g['stage'] in ('baseline','repeat') for g in groups),
                hints=sum(len(g['ids']) for g in groups),
                distinct_names=len({k[0] for k in buckets}),
                repeated=sum(len(g['ids'])>1 for g in groups),
                open_hints=sum(len(g['ids']) for g in groups if g['stage']=='open'),
                blocked=sum(g['stage']=='blocked' for g in groups),
                registered=sum(g['registered'] for g in groups),
                repeated_inventory=sum(g['stage']=='repeat' for g in groups))


def research_pool(conn, daily, now):
    """Local public observations only. No routes, selection keys or dispatch decisions."""
    from hashlib import sha256
    from .social_census import POPULATION
    from .social_members import key_for, legal_key
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    observations = {}
    identities = {}
    invalid = 0

    def add(origin, ref, name, town, postal, stamp, source, state):
        nonlocal invalid
        if not all(isinstance(v,str) and v.strip() for v in (ref,name)):
            invalid += 1
            return
        town = town.strip() if isinstance(town,str) else ''
        label = legal_key(name)
        if not label:
            invalid += 1
            return
        # A digest identifies an observation lineage, never an employer.
        token = sha256(json.dumps([origin,ref]).encode()).hexdigest()
        identity = label,town,postal
        identities.setdefault(token,set()).add(identity)
        key = token,identity
        item = observations.setdefault(key,dict(name=name,
                                               origin=origin,token=token,evidence=[]))
        fact = dict(source=source,checked=stamp,state=state,today=_same_day(stamp,now))
        if fact not in item['evidence']:
            item['evidence'].append(fact)

    fields = {}
    if 'ba_fields' in tables:
        for ref,stamp,raw in conn.execute('SELECT ref,checked,data FROM ba_fields'):
            try:
                fields[ref,stamp] = json.loads(raw)
            except (ValueError,TypeError,RecursionError):
                continue
    for table,columns in (
            ('social_reviews','origin,ref,employer,city,checked,status'),
            ('social_direct',"'BA',ref,employer,city,checked,'direct'"),
            ('social_preview_ba',"'BA',sensor_ref,company_name,city,checked,status")):
        if table not in tables:
            continue
        for origin,ref,name,town,stamp,status in conn.execute(f'SELECT {columns} FROM {table}'):
            if origin not in ('BA','Census','Land'):
                continue
            data = fields.get((ref,stamp)) if origin=='BA' else None
            postal = _placement(data,town,now.date()) if isinstance(town,str) else None
            add(origin,ref,name,town,postal or '',stamp,table,status)

    if 'social_census' in tables:
        for key,raw in conn.execute('SELECT company_key,evidence FROM social_census WHERE population=?',(POPULATION,)):
            try:
                row = json.loads(raw)
                if (row['key']!=key or row['population']!=POPULATION or row['origin']!='census'
                        or ['REGION_HANNOVER','SOCIAL'] not in row['memberships']):
                    invalid += 1
                    continue
                add('CensusOrg',key,row['employer'],'','',row['source_date'],'archive','historical')
            except (KeyError,ValueError,TypeError,RecursionError):
                invalid += 1
    if 'census_health' in tables:
        for key,name,stamp,state in conn.execute('SELECT company_key,employer,checked,state FROM census_health'):
            add('CensusOrg',key,name,'','',stamp,'health',state)

    daily = daily or {}
    sources = {s['id']:s for s in daily.get('sources',[]) if s.get('kind')=='Verzeichnis'}
    stages = Counter()
    seen = set()
    for h in daily.get('hints',[]):
        name,place = h['employer'],h['place']
        key = key_for((name,place,h['homepage']))
        postal,_,town = place.partition(' ')
        if postal not in postal_codes(town).split():
            postal,town = '',''
        stage = h.get('stage','unknown')
        if stage=='registered':
            stage = _member_stage(h,sources,now)[0] if _same_day(h['checked'],now) else 'stale'
        add('Directory',key,name,town,postal,h['checked'],'directory',stage)
        if key in sources:
            source = sources[key]
            add('Directory',key,name,town,postal,source['attempt'],'member_check',source['status'])
        stages[stage] += 1
        seen.add(key)
    for s in daily.get('sources',[]):
        member = s.get('kind')=='Verzeichnis'
        if member and s['id'] in seen:
            continue
        add('Directory' if member else 'StateOffice',s['id'],s['employer'],'','',
            s['attempt'],'prior_source' if member else 'office',s['status'])

    groups = {}
    origins = Counter()
    for (token,(label,town,postal)),item in observations.items():
        conflict = len(identities[token])>1
        # Only complete, non-conflicting locations share a planning bucket.
        # Preserve every independent observation and its own status inside it.
        key = label,town,postal,token if conflict or not postal else ''
        group = groups.setdefault(key,dict(label=label,town=town,postal=postal,observations=[]))
        item['conflict'] = conflict
        group['observations'].append(item)
        origins[item['origin']] += 1
    ordered = sorted(groups.values(),key=lambda g:(-len(g['observations']),g['label'],g['town'],g['postal']))
    return dict(groups=ordered,observations=len(observations),by_origin=dict(origins),
                distinct_labels=len({k[0] for k in groups}),without_postal=sum(not k[1][2] for k in observations),
                conflicting_refs=sum(len(v)>1 for v in identities.values()),invalid=invalid,
                today=sum(any(f['today'] for f in x['evidence']) for x in observations.values()),
                directory_stages=dict(stages),registered_recipes=sum(bool(s.get('registered')) for s in sources.values()),
                complete_today=stages['baseline']+stages['repeat'],repeat_today=stages['repeat'])
