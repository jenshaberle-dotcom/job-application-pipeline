"""Offline observation graph. No URL or identity leaves the aggregate report."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
import json
import re
from urllib.parse import urlsplit

from src.search_intelligence import social_census as census, social_daily as daily
from src.search_intelligence import social_discovery as discovery, social_members as members
from src.search_intelligence import social_registry as registry, social_search as search


@dataclass(frozen=True)
class Edge:
    group: int
    publisher: str
    relation: str
    literal: str
    observed: str


@dataclass(frozen=True)
class Relationship:
    """A publisher assertion, not a transitive inference or permission."""
    subject: int
    predicate: str
    target: str
    publisher: str
    family: str
    snapshot: str | None
    observed: str | None


def assertions(edges):
    for edge in edges:
        source = edge.publisher
        family = {'wikidata': 'osm', 'directory': 'membership_directory'}.get(source, source)
        snapshot = registry.SOURCES[source][0] if source in ('overture', 'osm') else None
        observed = edge.observed
        if source == 'archive':
            snapshot, observed = observed, None
        yield Relationship(edge.group, 'links_to_site', edge.literal, source, family, snapshot, observed)
        if source == 'directory' and edge.relation == 'member_home':
            yield Relationship(edge.group, 'member_of', 'membership_directory',
                               source, family, snapshot, observed)


def relation_index(facts):
    """Do not turn funding into operation, a backlink into hiring or mirrors into votes."""
    index = defaultdict(set)
    for fact in facts:
        if fact.predicate not in {'funds', 'operates', 'member_of', 'links_to_site', 'hires_via'}:
            raise ValueError('unknown relationship')
        if not fact.family or not fact.publisher or not (fact.snapshot or fact.observed):
            raise ValueError('missing provenance')
        index[(fact.subject, fact.predicate, fact.target)].add(fact.family)
    return index


def object_row(raw):
    if not isinstance(raw, str) or len(raw) > 262144:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


# Broader historical observations must never enter the member URL validator
# as approved addresses. Only root literals, never guessed schemes or paths.
ROOT = re.compile(r'https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:de|eu|org|net|com)/?')


def observations(db, frozen, live, now):
    """Join local publisher evidence by the original token, location and observation."""
    if not members.permitted(db) or db.execute('PRAGMA query_only').fetchone() != (1,):
        raise ValueError('requires read-only Preview or fixture')
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    prior = defaultdict(list)
    present = defaultdict(list)
    for pool, index in ((frozen, prior), (live, present)):
        for i, group in enumerate(pool['groups']):
            for obs in group['observations']:
                index[obs['token']].append((i, group, obs))
    result = set()

    def link(origin, key, name, town, table, stamp, relation, address):
        token = registry.observation_token(origin, key)
        if len(prior[token]) != 1 or len(present[token]) != 1:
            return
        i, group, obs = prior[token][0]
        _, current, other = present[token][0]
        if (registry.lineage(current) != registry.lineage(group)
                or group['label'] != members.legal_key(name) or group['town'] != town
                or any(v['conflict'] for v in group['observations'])):
            return
        for item in (obs, other):
            if (item['origin'] != origin or members.legal_key(item['name']) != group['label']
                    or not any(f['source'] == table and f['checked'] == stamp for f in item['evidence'])):
                return
        if origin != 'CensusOrg':
            try:
                when = datetime.fromisoformat(stamp)
            except (ValueError, TypeError):
                return
            if when.tzinfo is None or when > now:
                return
        result.add(Edge(i, table, relation, address, stamp))

    if 'directory_hint' in tables:
        for name, place, home, stamp in db.execute("SELECT employer,place,home,checked FROM directory_hint"):
            postal, _, town = place.partition(' ')
            if (postal in daily.land.postal_codes(town).split() and isinstance(home, str) and registry.host_key(home)
                    and ROOT.fullmatch(home)):
                key = members.key_for((name, place, home))
                link('Directory', key, name, town, 'directory', stamp, 'member_home', home)
    if 'social_census' in tables:
        for key, raw in db.execute("SELECT company_key,evidence FROM social_census WHERE population=?",
                                   (census.POPULATION,)):
            row = object_row(raw)
            if (row.get('key') != key or row.get('origin') != 'census'
                    or row.get('population') != census.POPULATION
                    or row.get('source_run') != '37284528867' or row.get('source_date') != '2026-10-05'
                    or not isinstance(row.get('memberships'), list)
                    or ['REGION_HANNOVER', 'SOCIAL'] not in row['memberships']
                    or not isinstance(row.get('employer'), str)
                    or not isinstance(row.get('unverified_sites'), list)):
                continue
            for site in row['unverified_sites']:
                if isinstance(site, str) and len(site) <= 240 and ROOT.fullmatch(site):
                    link('CensusOrg', key, row['employer'], '', 'archive', row['source_date'],
                         'historical_region', site)
    if 'daily_source' in tables:
        for key, name, url, attempt, success in db.execute(
                "SELECT id,employer,office,attempted,success FROM daily_source"):
            if (success and success == attempt and isinstance(url, str) and daily.land.OFFICE.fullmatch(url)
                    and daily.identity(url, name) == key):
                link('StateOffice', key, name, '', 'office', attempt, 'publisher_office', url)
    if 'social_direct' in tables:
        for ref, name, town, listing, detail, stamp in db.execute(
                "SELECT ref,employer,city,listing,url,checked FROM social_direct"):
            if (listing and isinstance(detail, str) and search.DIRECT.get(name) == listing
                    and discovery.candidate(listing) and discovery.candidate(detail) == discovery.candidate(listing)
                    and detail.startswith(listing.rstrip('/') + '/')):
                link('BA', ref, name, town, 'social_direct', stamp, 'reviewed_listing', listing)
    if {'social_reviews', 'linked_routes'} <= tables:
        for ref, name, town, stamp, raw in db.execute("""
                SELECT r.ref,r.employer,r.city,r.checked,l.data FROM social_reviews r
                JOIN linked_routes l ON l.ref=r.ref AND l.checked=r.checked
                WHERE r.origin='BA' AND r.status='review'"""):
            ev = object_row(raw)
            entry, legal = ev.get('entry'), ev.get('legal')
            if (ev.get('sensor') == discovery.SENSOR + ref and ev.get('kind') == 'portal'
                    and ev.get('verification') == discovery.PORTAL and ev.get('disposition') == discovery.REVIEW
                    and not any(k in ev for k in ('partner','profile_proof','regional_proof'))
                    and not ev.get('obstacle') and isinstance(entry, str) and isinstance(legal, str)
                    and discovery.candidate(entry) and discovery.candidate(entry) == discovery.candidate(legal)
                    and discovery.LEGAL.fullmatch(urlsplit(legal).path)
                    and discovery.CAREER.fullmatch(urlsplit(entry).path)):
                link('BA', ref, name, town, 'social_reviews', stamp, 'historical_board', entry)
    return result


def atlas_edges(staged, frozen, live):
    """Read the already pin-checked rebuild only. Hold audit labels out entirely."""
    groups = registry.group_index(live)
    position = {registry.lineage(g):i for i,g in enumerate(frozen['groups'])}
    version = registry.pool_version(frozen)[0]
    for channel in ('overture', 'osm', 'wikidata'):
        for key, identity, domain, url, grade, role, stamp in staged.execute(
                f"SELECT placement,lineage,domain,url,grade,relation,observed FROM registry_{channel} "
                "WHERE version=? AND url!=''", (version,)):
            registry.validate(channel, domain, url, grade, role, stamp)
            current = groups.get(key, [])
            if (len(current) != 1 or identity not in position or registry.lineage(current[0]) != identity
                    or any(o['conflict'] for o in current[0]['observations'])):
                continue
            # A place link, an operator website and an organization listing
            # must not be interchangeable just because the domains coincide.
            yield Edge(position[identity], channel, role + '_' + grade, url, stamp)


def summarize(frozen, historical, edges):
    """Invert public links into publisher and domain neighborhoods without merging groups."""
    if registry.pool_version(frozen)[0] != historical['version']:
        raise ValueError('unexpected graph version')
    by_name, by_host, by_group = defaultdict(set), defaultdict(set), defaultdict(set)
    gaps = set()
    for i, (group, row) in enumerate(zip(frozen['groups'], historical['groups'], strict=True)):
        if registry.lineage(group) != row['lineage']:
            raise ValueError('unexpected graph placement')
        if not row['addresses']:
            gaps.add(i)
    for edge in edges:
        by_group[edge.group].add(edge)
        by_host[urlsplit(edge.literal).hostname.removeprefix('www.')].add(edge.group)
        by_name[frozen['groups'][edge.group]['label']].add(edge.group)
    peers = defaultdict(set)
    for i in gaps:
        target = frozen['groups'][i]
        for j in by_name[target['label']] - {i}:
            source = frozen['groups'][j]
            if not target['town'] or not source['town']:
                reason = 'missing_town'
            elif target['town'] != source['town']:
                reason = 'different_town'
            elif not target['postal'] or not source['postal']:
                reason = 'missing_postcode'
            elif target['postal'] != source['postal']:
                reason = 'different_postcode'
            else:
                reason = 'different_lineage'
            peers[reason].add(i)
    facts = set(assertions(edges))
    index = relation_index(facts)
    kinds = Counter(predicate for _, predicate, _ in index)
    evidence = dict(assertions=len(facts), distinct_by_type=dict(kinds),
                    publisher_snapshot_known=sum(bool(f.snapshot) for f in facts),
                    observation_time_known=sum(bool(f.observed) for f in facts),
                    same_family_repetitions=len(facts)-sum(map(len, index.values())),
                    independent_confirmations=0)
    return dict(
        relationships=evidence, scope='offline_observations_only', groups=len(frozen['groups']), gaps=len(gaps),
        represented_groups=len(by_group),
        publisher_domains={p:len({urlsplit(e.literal).hostname.removeprefix('www.')
                                  for e in edges if e.publisher == p})
                           for p in sorted({e.publisher for e in edges})},
        publisher_groups=dict(Counter(publisher for items in by_group.values()
                                      for publisher in {e.publisher for e in items})),
        domains=len(by_host), shared_domains=sum(len(ids)>1 for ids in by_host.values()),
        historical_only_in_gaps=len(gaps.intersection(by_group)),
        gap_relations={role:sorted({e.group for e in edges if e.relation==role and e.group in gaps})
                       for role in sorted({e.relation for e in edges if e.group in gaps})},
        relation_groups=dict(Counter(role for items in by_group.values()
                                     for role in {e.relation for e in items})),
        same_label_without_transfer={k: sorted(v) for k, v in peers.items()},
        distinct_unresolved_peer_groups=len(set().union(*peers.values())),
        requests=0, access_grants=0)


def inspect(db, staged, frozen, historical, live, now):
    edges = observations(db, frozen, live, now)
    edges.update(atlas_edges(staged, frozen, live))
    result = summarize(frozen, historical, edges)
    # Score audit observations only after all edges are built. Never add an
    # audit URL to the graph or count a hostname hit as portal discovery.
    candidates = defaultdict(set)
    for edge in edges:
        candidates[registry.lineage(frozen['groups'][edge.group])].add(edge.literal)
    score = Counter()
    for identity, url in staged.execute(
            "SELECT lineage,url FROM registry_audit WHERE version=? AND lineage!=''",
            (historical['version'],)):
        sites = candidates.get(identity, set())
        host = urlsplit(url).hostname
        score['controls'] += 1
        score['same_hostname'] += any(urlsplit(s).hostname == host for s in sites)
        score['exact_link'] += url in sites
    result['audit_overlap'] = dict(score)
    return result


# Private, manually reviewed observations. Never parse markup or dispatch a URL.
def publication_review(row, identity_ok):
    anchors = row['anchors']
    if not isinstance(anchors, list) or len(anchors) > 80:
        raise ValueError('invalid anchor review')
    root = urlsplit(row['imprint']).netloc
    home = 'https://' + root + '/'
    legal, entries, documents = set(), set(), set()
    contexts = set()
    for edge in anchors:
        if (not isinstance(edge, dict) or set(edge) != {'source', 'target', 'label', 'visible', 'context'}
                or type(edge['visible']) is not bool
                or any(not isinstance(edge[k], str) or len(edge[k]) > 240
                       for k in ('source', 'target', 'label', 'context'))
                or edge['context'] not in {'navigation', 'document', 'past_news', 'past_pdf',
                                           'training', 'volunteer', 'internship', 'participant',
                                           'empty_notice', 'unknown'}):
            raise ValueError('invalid anchor evidence')
        url, source = edge['target'], edge['source']
        if not edge['visible'] or source not in (home, row['career']):
            continue
        label = ' '.join(edge['label'].casefold().split())
        context = edge['context']
        if context == 'navigation' and source == home:
            # Count competing destinations before checking ownership.
            if label in ('impressum', 'imprint', 'legal notice'):
                legal.add(url)
            elif re.fullmatch(r'wir suchen|mitarbeit|karriere|jobs|(?:alle |aktuelle )?'
                              r'(?:stellenangebote|offene stellen|stellenausschreibungen)', label):
                entries.add(url)
        elif context == 'document' and source == row['career']:
            if not url and re.fullmatch(r'(?:20[0-9]{2}[_-])?stellenausschreibung\.pdf', label):
                # Observed caption without a destination: never construct one.
                contexts.add('unlocated_pdf_label')
            elif (re.fullmatch(r'https://[a-z0-9.-]+\.de/(?:[a-zA-Z0-9_-]+/)*'
                             r'(?:20[0-9]{2}[_-])?stellenausschreibung\.pdf', url, re.I)
                    and urlsplit(url).netloc == root
                    and label in ('stellenausschreibung', 'anzeige als pdf', url.rsplit('/',1)[1].casefold())):
                documents.add(url)
        elif (context not in ('navigation', 'document') and url.startswith(home)
              and re.fullmatch(r'[a-zA-Z0-9/_-]+(?:\.pdf)?', url[len(home):])):
            contexts.add(context)

    unbound = contexts & {'unlocated_pdf_label'}
    if not identity_ok:
        return 'identity_hold', 0, unbound
    if legal != {row['imprint']} or row['imprint'] == home:
        return 'legal_hold', 0, unbound
    if entries != {row['career']} or row['career'] == home:
        return 'navigation_hold', 0, contexts
    if 'empty_notice' in contexts and documents:
        return 'conflicting_notice', 0, contexts
    return 'navigation_hint', len(documents), contexts


def operator_review(staged, pool, packet, today, *, private_cards=None):
    """Trusted private annotations only, never inferred from page text or a host.

    One complete assertion per placement. Keep the annotated input outside
    the release. Even the positive partition is only for offline review.
    """
    version = registry.pool_version(pool)[0]
    if (not isinstance(packet, dict) or set(packet) != {'version', 'rows'} or packet['version'] != version
            or not isinstance(packet['rows'], list) or len(packet['rows']) > 1000
            or staged.execute('PRAGMA query_only').fetchone() != (1,)):
        raise ValueError('invalid review context')
    groups = {registry.lineage(g): g for g in pool['groups']}
    placements = registry.group_index(pool)
    owners = defaultdict(set)
    for channel in registry.SOURCES:
        for identity, domain in staged.execute(
                f'SELECT lineage,domain FROM registry_{channel} WHERE version=?', (version,)):
            owners[domain].add(groups[identity]['label'] if identity in groups else None)

    fields = {'lineage', 'legal_name', 'alias', 'alias_source', 'imprint', 'career',
              'role', 'location_source', 'town', 'postal', 'observed', 'relation'}
    roles = {'office', 'branch', 'own_site', 'job', 'brand', 'service', 'unknown'}
    issuers = defaultdict(set)
    claims = {}
    routes = defaultdict(set)
    for row in packet['rows']:
        if (not isinstance(row, dict) or set(row) - {'anchors'} != fields
                or any(not isinstance(row[k], str) or len(row[k]) > 240 for k in fields)
                or row['role'] not in roles or row['relation'] not in {'own_entry', 'unconfirmed'}
                or not re.fullmatch(r'\d{4}-\d\d-\d\d', row['observed'])
                or datetime.fromisoformat(row['observed']).date() > today):
            raise ValueError('invalid operator observation')
        key = row['lineage']
        if key not in groups or key in claims:
            raise ValueError('unknown or repeated lineage')
        sites = [row['imprint'], row['career'], row['location_source']]
        if row['alias'] or row['alias_source']:
            if not row['alias'] or not row['alias_source'] or row['alias_source'] in sites:
                raise ValueError('missing alias evidence')
            sites.append(row['alias_source'])
        if any(not re.fullmatch(r'https://[a-z0-9.-]+\.de/[a-zA-Z0-9/_-]*', u)
               or not registry.observed_host(u) for u in sites):
            raise ValueError('invalid source locator')
        legal = members.legal_key(row['legal_name'])
        label = members.legal_key(row['alias']) if row['alias'] else legal
        label = re.sub(r' gemeinnützige gmbh$', ' ggmbh', label)
        domain = registry.host_key(row['imprint'])
        owners[domain].add(label)
        issuers[domain].add(legal)
        routes[legal].add(row['career'])
        claims[key] = row, sites, legal, label, domain

    counts = Counter()
    candidates = set()
    hints, contexts = Counter(), Counter()
    cards = []
    document_count = 0
    for key, (row, sites, legal, label, domain) in claims.items():
        group = groups[key]
        role = row['role']
        if (len(placements[registry.atlas_key(group)]) != 1
                or any(o['conflict'] for o in group['observations'])):
            reason = 'ambiguous_placement'
        elif (not re.fullmatch(r'[\w .&-]+ (?:g?gmbh|gmbh & co\. kg|e\.v\.|stiftung)', legal)
              or label != group['label']
              or (row['alias'] and (legal[:1] != label[:1] or legal.partition(' ')[2] != label.partition(' ')[2]
                                   or not re.fullmatch('[a-z]{2,8}', label.split(' ')[0])))):
            reason = 'identity'
        elif (not re.fullmatch('[0-9]{5}', row['postal']) or not row['town']
              or registry.location(group) != [label, row['town'], row['postal']]):
            reason = 'location'
        elif role not in {'office', 'branch', 'own_site'}:
            reason = 'unproven_role'
        elif (row['relation'] != 'own_entry' or len({urlsplit(u).netloc for u in sites}) != 1
              or row['career'] in (row['imprint'], row['location_source'])):
            reason = 'unproven_entry'
        elif owners[domain] != {label} or len(issuers[domain]) != 1 or len(routes[legal]) != 1:
            reason = 'ambiguous_source'
        else:
            reason = role
            candidates.add(legal)
        counts[reason] += 1
        if 'anchors' in row:
            kind, documents, signals = publication_review(row, reason == role)
            hints[kind] += 1
            document_count += documents
            contexts.update(signals)
            if private_cards is not None:
                pattern = 'unknown'
                if kind == 'navigation_hint':
                    if 'empty_notice' in signals:
                        pattern = 'empty_notice'
                    elif signals & {'past_pdf', 'past_news'}:
                        pattern = 'historical'
                # Never export a locator, free-text anchor, job location or assumed employer.
                cards.append(dict(channel='site' if kind == 'navigation_hint' else 'unknown',
                                  employer=row['legal_name'] if kind == 'navigation_hint' else '',
                                  publisher=urlsplit(row['career']).hostname if kind == 'navigation_hint' else '',
                                  place='', observed=row['observed'], proof=kind, pattern=pattern,
                                  format='pdf' if documents else 'caption' if 'unlocated_pdf_label' in signals else 'web'))
    if private_cards is not None:
        from src.search_intelligence.social_atlas import publication_rows
        private_cards.extend(publication_rows(dict(schema='publication-review.v1', rows=cards), today))
    result = dict(review_only=True, groups=len(pool['groups']), assessed=len(claims),
                  outcomes=dict(counts), operators=len(candidates))
    if hints:
        result['publication_review'] = dict(placements=dict(hints), document_hints=document_count,
                                            contexts=dict(contexts))
    return result
