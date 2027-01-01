# Current system architecture

**Target** — [SOCIAL local](SOCIAL.md). [Diagrams](system-diagrams.md) distinguish
product and development. Below is the implementation inherited from Classic.

## Windows Preview target

[Acceptance A6](SOCIAL.md) governs installation and lifecycle. Adapt the
.NET WebView2 host to open the bundled Classic React UI with a local runtime
and isolated Preview database. Resolve paths from the application channel,
never the checkout. Exclude the inherited remote updater and external database.
The host owns startup and shutdown. Shared optional inference stays independent.

## Selected research · target boundary

The displayed React detail sends an opaque selection key and observation version
to the loopback host. The host resolves the current source and reference in SQLite,
runs the same [U5 search](social-research.md) as acquisition and checks the version
again before committing. Keep the result tied to that source even if the list changes.
Reject arbitrary destinations and stale selections. Resolve clicks from evidence
by action kind in the native bridge. Separate manual public navigation from
the locked original viewer. Neither browser input nor inference grants trust.

## V2 evidence boundary

Keep the [SOCIAL contract](SOCIAL.md) authoritative. Recheck trusted routes first.
Send public signals to bounded generic discovery. Separate candidate generation
from employer, tenant, vacancy and freshness checks. Store proven detail,
partial source evidence and obstacles independently in channel-specific SQLite.
Only verified current originals enter original counts. Apply the BA hold at
the scheduler, search and recheck boundaries and before each HTTPS hop or DNS
lookup. The separate registered BA connector also refuses dispatch. Preserve
local historical observations without issuing action tokens. Join local Fit, Affinity and history after verification.
Optional local advice and operator-assisted public escalation cannot activate
connectors, override access controls or decide identity. Preserve local operation
when both are unavailable. Keep the existing host model store and status monitor.

## Inherited components

| Component | Responsibility | Source |
|---|---|---|
| React Control Center | Operator presentation and API calls | `frontend/control-center/` |
| Python product runtime | API, assessment, ranking, drafting and tracking orchestration | `scripts/run_product_v1_control_center.py`, `src/search_intelligence/` |
| PostgreSQL | Persisted product state, evidence and read models | `db/migrations/` |
| Acquisition modules | Bounded sensors, origin/detail evidence, reusable connectors | `src/ingestion/`, `src/search_intelligence/` |
| Windows host | WebView2, product-local update staging, consent and rollback | `windows/JAP.ControlCenter.Desktop/` |
| WSL bridge | Run immutable product code with local private environment | `scripts/run_jap_windows_control_center.sh` |
| RCC | General Pool admission, toolchain materialization, assignment and cleanup | `.rcc/workload-demands.json` declares JAP demand only |

Jinja2 is an earlier presentation decision, superseded for the current React product surface.
Python/database boundaries retain business authority; templates and UI components do not.

## Evidence and acquisition

Market sensors discover candidates; a signal is not an active source or verified job.
Origin/detail evidence, validation, approval and activation are separate stages.
Bronze retains raw acquisition and lineage; Silver canonicalizes jobs; Gold/read models
support decisions and observability. Reports are output, never hidden input authority.

Connector registration, controlled first ingestion and recurring admission are distinct.
The fleet design in `config/connector_fleet_policy.json` defines health/yield separation,
cadence and bounded execution. Its presence does not prove live fleet closure; proposed
fleet-health changes must be distinguished from merged implementation.

## Product decision boundary

Approved Candidate Facts support Candidate Fit. Affinity remains a separate projection.
Hard filters and ranking own eligibility and Top 5. Drafting uses template authority and
fact provenance. Tracking/mailbox evidence does not send applications.

## Installed runtime and releases

The desktop and runtime archives bind exact source identities. The installed updater stages
and verifies before consent, then applies a frozen target with transactional rollback.
Product runtime execution is local; CI and release packaging use RCC-assigned General Pool
members. No JAP-owned pool, physical member selection or hosted fallback is supported.
See [execution contract](ci-max-execution.md) and [Windows guide](../guides/jap_control_center_windows_app.md).

## Local transition

Preserve the React and Windows interaction model. Replace mandatory external
persistence with one local store. Compare read models, provenance, saved status
and deduplication before cutover. Remove old runtime paths only after an isolated
migration, rollback and absence check. See [ADR-039](../decisions/adr/039_social_local.md).

## Historical URL-Finder factory reconciliation

The reviewed candidate shares URL/ATS evidence rules under `src/connectors/portal_discovery/`
and reuses the repository compiler. JAP owns evidence and extraction; RCC owns
execution. See the [arc42 supplement](urlfinder-factory-arc42.md) and
[exact source review](URLFINDER-SOURCE-INTEGRATION.md). This is not deployment
or daily delivery acceptance; Classic GUI changes are outside this integration.

## Versioned source register

The offline adapter accepts the reviewed regional manifest and exact observed
HTTPS roots. Separate local SQLite tables retain Overture, OpenStreetMap,
Wikidata and independent audit provenance. Keep source releases and licences
with rows. No raw corpora, search responses, profiles or application records
enter this import. Only explicit local preparation can supply it. There is no
HTTP import or automatic dataset download.

The Classic API joins these facts to the existing public research pool by
placement and observation lineage. It returns counts and closed status fields
under `source_connector_overview.registry`, without candidate URLs. Clock or
evidence changes can change the version. Earlier observations remain historical.
A comparison with an older audit requires the same lineage and fresh verification.
Only the existing guarded member reader chooses destinations. The register is
never an allowlist.

The managed release supplies a separate immutable snapshot. On native startup
before the daily runner, the Preview server checks its compiled manifest
digest, input schema, pool version, release and licence metadata, bounded
regular files and observation keys. Local preparation validates placement
and lineage against the full frozen pool before pinning. All four inputs
commit together into existing source-specific tables. Missing or rejected
files leave the previous import available. The browser and model have no
import action. Updating the pin requires a reviewed release.

When another group changes the pool version, retain a pending address count
only for a unique unchanged placement and observation lineage without conflict.
No prior observation can drive navigation, verification or a connector.
Compare current literal roots with fresh directory observations using strict
equality. Every independent access and employer check still runs in the
directory reader. An Atlas-only route lacks that authority and stays pending.

The desktop host forwards the exact review flag on the private process
channel and requires the review handshake before showing the page. No daily
worker is started. The server separately refuses daily callbacks, POST,
observations and opening routes. Its read projection issues no signed actions.
The host allows only local GET resources and rejects new windows and downloads.
An isolated combined smoke command binds to a temporary fixture and returns
success only after the offline indicator and loaded register appear.

### From a planning group to a recurring inventory

The offline replay rebuilds the pinned release from source-separated regional
extracts and compares the installed records in one read transaction. Its
version-bound group indices and reasons are diagnostic. Recompute them when
the input changes. Do not export destinations to the reader. A non-unique
placement or changed observation lineage blocks historical transfer. Reject
ambiguous hosts, variants and missing authority independently of name matching.

After a fresh directory observation and imprint check, the reader can prefer
one matching direct list on both documents when the local advisor makes no
selection. Require identical link and label, one eligible list and one host
across the root choices. Never add an imprint-only link. Keep the stored
recipe recheck path exact. Neither independent evaluation labels nor historical
addresses may determine navigation.

At 342 hypothetical distinct employers, 80 percent rounded up would require
274 confirmations. Even with no failures, no rechecks and one visit each,
twenty visits per day require at least fourteen days. Daily inventory would
still lack 254 slots. With twenty or more daily rechecks, discovery may have
no slots at all. The true legal employer count remains unresolved.

A sustainable extension needs explicitly licensed, complete multi-employer
inventories with observed publisher delegation, stable employer and tenant
identifiers, dated completeness and pagination evidence, per-source permission
and a separately reviewed capacity budget. A partial, missing or failed feed
keeps the last comparable inventory. Do not infer disappearance from merged
partial windows. No such additional network route is enabled.

The member reader uses only the already permitted board response for its
list census. It cross-checks the existing card parser against balanced
static markup, one heading, the legal link, same-host job links and explicit
locality labels. Unsupported descriptions, script-driven boards, unexplained
links, mixed employers, identifier conflicts and pagination withhold list
completeness. A matching count describes that board only. Unread details
can still be inactive or ambiguous.

Keep one bounded route-to-title fingerprint map and pending keys per
member. Bind comparisons to the exact directory seed and recipe. The API
returns counts and dates, never these planning keys. Retain up to two
known SOCIAL routes and prioritize up to two changed or newly listed
routes, then rotate within five slots. Select only from newly observed
links. Never treat stored fingerprints as navigation targets. An unchanged
list still requires fresh detail checks. Source posting identity and
comparable inventory remain separate from route identity.

The frozen offline queues in `tests/test_social_capacity_replay.py` exercise
the native server's daily entry point after reopening SQLite. Compare both
releases with identical input digests. In the small queue the ninth visit
requires a fifth batch. In the 274-due scenario, two stopped responses and
one partial response leave at most 17 comparable inventories out of 20 visits.
Count scheduler deferrals separately from failures. Continue oldest due first.

Ten batches need at least 45 minutes of waits while the desktop is running,
plus visits, sensor work and polling delays. A 40-second reader budget per
visit gives 10,960 seconds for 274 sequential visits at that budget, before
pauses or other work. It is neither a throughput guarantee nor a wall-clock
limit on the entire process. The fixture advances a virtual clock. Its
request counts include policy checks and separate directory refreshes.
Measure actual open time separately. In review mode no daily work runs.

A shared ATS origin would need one pacing and backoff policy across tenants,
with each legal identity and inventory independently bound. Shared roots
remain excluded. A 429 stops access. Never retry earlier than Retry-After.
A 304 still costs a request and cannot prove a new inventory. This reader
stops on 304. Future conditional checks would require the exact retained
complete representation with matching scope and validator.

### Alternative identity trial and daily proof

The read-only reconciliation counts literal Atlas groups, exact directory
lineages and postcode conflicts separately. Domain fingerprints can contradict
exclusivity even when the original URL is unavailable. Test competing domains
before shared domains, then check every other registered origin. Matching
channel labels and matching addresses establish no independent provenance.

The unshipped `scripts/social_identity_replay.py` rebuilds the full fixture
pool in a read transaction. It requires at least two independently traced
same-day exact observations. Eligible evidence types are reviewed Overture
places, OSM organizations and an individually bound BA organization profile.
Only profile records that pass the existing registry joins can contribute.
Multiple BA references for that profile constitute one publisher. Restricted
or inconsistent profile records cannot supply a witness. A linked Wikidata
entry, an audit label or a job reference alone cannot supply another origin.

The trial receives independent mock attestations for row fingerprints,
disjoint upstream histories, employer name, town and postcode. Unknown
ancestry fails closed. The versioned evidence fingerprint covers the pool,
placement lineage, literal root, names and reviewed histories. It checks
consistency only. A separate current fixture review binds that fingerprint
to a legal register record and the purpose and rights for each resource.
No register identifier is inferred from a dataset or a BA profile. The
observed imprint must match that distinct record before board evaluation.
Live use would require trusted issuers of complete lineage and review
evidence. The current minimized register contains neither. Only in-memory replies can enter the trial.
The transport evidence is simulated. The existing member robots veto,
canonical checks, page parser, observed links, recipe validation and current
posting checks still apply. This narrow trial accepts one employer heading,
one explicit legal address with matching register entry and one same-host
board linked directly from the observed root. Redirects, missing policy and
other tenants stop the trial. Return an offline comparison fingerprint only
after a matching current detail. No live reader, model, issuer or persistent
registration consumes this receipt. A live design needs separate technical
approval, actual site-specific access review and shared reservations before
any visit. Preserve all existing denial, budget and transport checks.

For established directory members the full audit retains its pool version.
After a new check the Preview also fingerprints the member, exact group
lineage, its non-directory evidence, recipe, observed job proof or complete
empty board, snapshot and delta. Revalidate against the original version
and today's unique directory entry when projecting local counts. A change
elsewhere can invalidate the audit without losing the local count. A failed
attempt drops both bindings. Never synthesize a new local binding on read
or backfill one from old rows. Neither counter grants dispatch rights.
