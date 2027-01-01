"""Rank observed public domains only. Never assign a source or create a URL."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import math
import re
import unicodedata

from src.search_intelligence.social_members import legal_key


def fold(value, expand=True):
    text = unicodedata.normalize('NFC', value.casefold())
    if expand:
        for char, spelling in zip('\u00e4\u00f6\u00fc', ('ae', 'oe', 'ue')):
            text = text.replace(char, spelling)
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    return re.findall('[a-z0-9]+', text)


def grams(text):
    return {text[i:i+n] for n in (3, 4) for i in range(len(text)-n+1)}


STOP = frozenset(('gmbh ggmbh mbh ev kg ag ug co ohg e v gbr eingetragener '
                  'der die das von im und fuer in am an mit zu zur des auf vom bei den dem').split())


def variants(name, town):
    out = set()
    for expanded in (True, False):
        city = set(fold(town, expanded))
        words = [w for w in fold(name, expanded) if w not in STOP]
        core = [w for w in words if w not in city]
        for tokens in (words, core):
            if not tokens:
                continue
            out.add(''.join(tokens))
            if len(tokens) >= 3:
                out.add(''.join(t[0] for t in tokens))
            if len(tokens[0]) >= 4:
                out.add(tokens[0])
        for token in re.findall(r'\b[A-Z]{3,9}\b', name):
            if token.lower() not in STOP:
                out.add(token.lower())
    return {s for s in out if len(s) >= 3}


@dataclass(frozen=True)
class Document:
    domain: str
    length: int
    key: str


class DomainIndex:
    """Compressed postings. Corpus membership and rank are independent of labels."""
    def __init__(self, domains, vocabulary=None):
        self.postings = defaultdict(list)
        self.docs = []
        for domain in sorted(set(domains)):
            if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,18}', domain) or len(domain) > 253:
                continue
            key = ''.join(fold(domain.rsplit('.', 1)[0]))
            features = grams(key)
            if not features:
                continue
            subset = features if vocabulary is None else features & vocabulary
            if not subset:
                continue
            index = len(self.docs)
            self.docs.append(Document(domain, len(features), key))
            for feature in subset:
                self.postings[feature].append(index)
        self.weights = {k: math.log1p(len(self.docs) / len(postings)) for k, postings in self.postings.items()}

    def score(self, name, town):
        scores = {}
        for key in sorted(variants(name, town)):
            feats = grams(key)
            counts = Counter()
            weight = Counter()
            total = 0
            for feature in sorted(feats):
                idf = self.weights.get(feature, math.log1p(len(self.docs)))
                total += idf
                for doc in self.postings.get(feature, ()):
                    counts[doc] += 1
                    weight[doc] += idf
            for i, count in counts.items():
                doc = self.docs[i]
                if doc.key == key:
                    value = 1.0
                elif count >= 2 and 2*count >= .36*(len(feats)+doc.length):
                    value = .55*(weight[i]/total)+.45*2*count/(doc.length+len(feats))
                else:
                    continue
                # A partial brand or acronym is weaker than a complete name.
                factor = .74 if len(key)<5 else .88 if len(key)<8 else 1.
                scores[doc.domain] = max(scores.get(doc.domain, 0), value*factor)
        return scores


def order(scores, limit=10):
    return sorted(scores, key=lambda k: (-scores[k], k))[:limit]


def feature(value):
    """Comparable text feature only, never an identity or a permission."""
    return sha256(value.encode()).hexdigest()[:24] if value else ''


def tokens(name):
    return frozenset(feature(w) for w in fold(name) if len(w) >= 2 and w not in STOP
                     and w not in {'zum', 'einer', 'einen', 'for', 'the', 'of', 'haftungsbeschraenkt'})


def name_key(name):
    # Use the frozen pool's existing legal-form punctuation rules. No
    # diacritic folding, short brand expansion or removal of legal forms.
    return feature(legal_key(unicodedata.normalize('NFC', name)))


def town_key(town):
    return feature(' '.join(fold(town)))


def zip_key(postcode):
    return feature(postcode) if re.fullmatch('[0-9]{5}', postcode or '') else ''


@dataclass(frozen=True)
class Observation:
    """A single published record. Keep provenance in the caller's source ledger."""
    domain: str
    name: str
    town: str
    postal: str
    terms: frozenset[str]
    single_site: bool

    @classmethod
    def from_public(cls, domain, name, town, postcode, *, single_site=False):
        return cls(domain, name_key(name), town_key(town), zip_key(postcode),
                   tokens(name), single_site)


@dataclass(frozen=True)
class Ranking:
    lexical: dict[str, float]
    with_name: dict[str, float]
    with_place: dict[str, float]
    exact_rows: dict[str, list[int]]
    review_row: int | None


class PublisherIndex:
    """Offline retrieval within one publisher family. Does not contact hosts.

    Input positions are preserved for independent review of the original
    observation. Indicators from different rows cannot complete each other.
    No URLs or labels from a reference set are needed for retrieval.
    """
    def __init__(self, observations):
        self.rows = tuple(observations)
        self.by_host = defaultdict(list)
        self.by_term = defaultdict(list)
        self.by_name = defaultdict(list)
        for i, row in enumerate(self.rows):
            if (not isinstance(row.domain, str) or len(row.domain) > 253
                    or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,14}', row.domain)
                    or row.domain.endswith(('.local', '.invalid', '.internal', '.localhost'))):
                raise ValueError('expected a public domain label')
            self.by_host[row.domain].append(i)
            if row.name:
                self.by_name[row.name].append(i)
            for term in row.terms:
                self.by_term[term].append(i)
        self.lexicon = DomainIndex(self.by_host)

    def _weight(self, items):
        return sum(math.log1p(len(self.rows)/(1+len(self.by_term.get(t, ())))) for t in sorted(items))

    def rank(self, name, town, postcode, *, unambiguous=False):
        label, place, code = name_key(name), town_key(town), zip_key(postcode)
        query = tokens(name)
        weight = self._weight(query)
        lexical = self.lexicon.score(name, town)
        named = {h: round(.40*v, 10) for h, v in lexical.items()}
        full = named.copy()
        candidates = set(self.by_name.get(label, ()))
        for term in query:
            candidates.update(self.by_term.get(term, ()))
        for host in lexical:
            candidates.update(self.by_host[host])
        exact_rows = defaultdict(list)
        for i in sorted(candidates):
            row = self.rows[i]
            host = row.domain
            exact = bool(label and label == row.name)
            same = bool(place and place == row.town)
            zip_ok = bool(code and code == row.postal)
            mismatch = ((place and row.town and not same) or (code and row.postal and not zip_ok))
            strength = 2*self._weight(query & row.terms)/max(1, weight+self._weight(row.terms))
            similarity = 1.0 if exact else strength
            if host not in lexical and similarity < .22:
                continue
            score = .40*lexical.get(host, 0)+.47*similarity+.12*exact
            named[host] = max(named.get(host, 0), round(score, 10))
            joint = score+.09*same+.07*zip_ok-.16*bool(mismatch)
            full[host] = max(full.get(host, 0), round(joint, 10))
            if exact and same and zip_ok:
                exact_rows[host].append(i)
        review = None
        if unambiguous is True and len(exact_rows) == 1:
            host = next(iter(exact_rows))
            indices = exact_rows[host]
            best = order(full, 2)
            if (len(indices) == 1 and self.rows[indices[0]].single_site is True
                    and len(self.by_host[host]) == 1 and best[0] == host
                    and (len(best) == 1 or full[host] > full[best[1]])):
                review = indices[0]
        return Ranking(lexical, named, full, dict(exact_rows), review)
