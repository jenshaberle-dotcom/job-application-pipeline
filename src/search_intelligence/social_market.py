"""Bounded BA market collection. A sensor reference is not an original posting."""
from collections import Counter, deque
from dataclasses import replace
from datetime import date, datetime, timezone
import json
import re

from .social_portal import ba_fields, Signal
from .social_regional import REGION
from .social_transport import BA_AREAS, BA_TERMS, BA_SIZE, Reader, ba_url

REQUEST_LIMIT = 12
# Only locations with a known municipality are included. A radius alone
# also returns neighbouring districts and even another federal state.
SCHAUMBURG = {
    'Stadthagen':'31655', 'Bückeburg':'31675', 'Rinteln':'31737', 'Bad Nenndorf':'31542',
    'Obernkirchen':'31683', 'Bad Eilsen':'31707', 'Nienstädt':'31688',
    'Seggebruch':'31691', 'Helpsen':'31691', 'Lindhorst':'31698', 'Rodenberg':'31552',
    'Sachsenhagen':'31553', 'Hagenburg':'31558', 'Lauenau':'31867', 'Auetal':'31749',
    'Niedernwöhren':'31712', 'Lauenhagen':'31714', 'Pollhagen':'31718', 'Wölpinghausen':'31556',
}
ALIASES = {
    'Gehrden, Han':'Gehrden','Lehrte bei Hannover':'Lehrte','Laatzen bei Hannover':'Laatzen',
    'Langenhagen, Han':'Langenhagen', 'Hemmingen, Han':'Hemmingen',
    'Burgdorf, Kreis Hannover':'Burgdorf','Gehrden / Hannover':'Gehrden',
    'Lindhorst bei Stadthagen':'Lindhorst','Nienstädt bei Stadthagen':'Nienstädt',
    'Lauenhagen bei Stadthagen':'Lauenhagen','Hagenburg bei Wunstorf':'Hagenburg',
    'Rodenberg, Deister':'Rodenberg','Bückeburg, Niedersachsen':'Bückeburg',
}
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
    codes = REGION.get(place) or SCHAUMBURG.get(place)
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
    from .social_preview import save_review,save_ba_fields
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
        if ref in protected or old and (stats.get('continuation') or old[3]!=PENDING or old[4]!='review' or old[5]>=stamp):
            stats['retained'] += 1
            continue
        multiple = 'Mehrere Arbeitsorte' in dict(signal.sensor_fields)
        save_review(conn,'BA',ref,signal,stamp,MULTIPLE if multiple else PENDING)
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
