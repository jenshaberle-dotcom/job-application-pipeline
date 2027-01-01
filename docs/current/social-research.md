# SOCIAL vacancy search · U5

[Scope](SOCIAL.md) governs. This view describes the intended product path.
Freeze-II and employer-specific restrictions still apply.

**BA access suspended from 2027-01-01.** The [publisher hold](SOCIAL.md)
takes precedence over every BA-related procedure below. Preserve historical
observations locally. Exercise BA flow only in offline tests. No publisher
probe, market rotation, priority, signed action or live recheck is permitted
without separate, documented rights and technical review. Independent directory
and Land checks retain their own gates and limits.

```mermaid
flowchart TD
    Market[Offline BA fixtures only] --> Store[Local deduplicated hints]
    Store --> UIHints[Classic list and acquisition counts]
    Store --> BA[Public BA fields and observed links]
    BA --> Query[Bounded query variants]
    Census[Independent census employer] --> Query
    Query --> Search[Permitted web search and top five results]
    BA --> Verify[Verify official site and legal entity]
    Search --> Rank[Order eligible observed candidates]
    Rank -->|Conflicting hosts| Review
    Rank -->|Independent binding required| Verify
    Directory[Fresh directory and legal checks] --> Recipe[Current vacancy and approved recipe]
    Recipe --> Compare[Compare observed career path after verification]
    Rank -->|Local comparison only| Compare
    Verify --> Careers[Observe career links and frame sources]
    Careers --> Gate{Access and delegation permitted?}
    Gate -->|No| Review[Keep proven manual route and obstacle]
    Gate -->|Yes| Detail{Unique active employer detail?}
    Detail -->|Yes| UI[Verified original]
    Detail -->|No| Review
    Search -->|Unresolved| Esc[Optional public-only external review]
    Esc -->|Public fields only| Operator[Operator observes a public HTTPS board]
    Operator --> Bind{Posting and profile agree on the homepage?}
    Bind -->|Yes| Verify
    Bind -->|No| Review
    Esc -->|Unavailable or unresolved| Manual[User initiated public search]
```

## BA market intake (A7) · suspended

Collect public employment hints independently of personal preferences. Use
fixed SOCIAL terms and overlapping search circles around Hannover (50 km),
Neustadt am Rübenberge and Stadthagen (25 km each). A radius only selects
candidates. Check country, state, known municipality and available postal
code, then the job title or occupation. The Schaumburg list is partial.

On each explicit search, request at most twelve pages of up to 100 results
with a shared time and byte budget. Rotate secondary terms and persist the
next page and completed term/area pairs in local SQLite. Resume pending
pages in order, leaving at least half the window for unseen pairs when
available. Stop on access restrictions or an exhausted rotation. Show each
page and its reported total separately, as queries overlap. Reconcile raw
rows against invalid, other offer, expired, outside, uncertain location,
unrelated, duplicate, conflicting and unique counts. Separate new, refreshed,
retained and changed observations from the displayed inventory and filters.

The explicit BA continuation shares the search lock and rate limit. It
accepts no query parameters or body. It appends new references only, keeps
prior observations and notes intact, and performs no employer, Census or
regional portal requests. Report outstanding pairs including queries with
further pages, and distinguish first appearances in a run from net additions.
Only a new search starts another rotation after the last pair completes.
Completing the configured combinations does not imply market completeness.

Persist eligible references before employer research. Keep multi-site signals
for review and protect existing evidence and personal observations. Spend
at most ten follow-up attempts on individual hints in this search phase.
Census and the regional portal keep separate budgets. Show pending checks,
partial failures and the last local result. A BA hint alone never establishes
an original or a complete market count.

## Independent employer and state sources

Report historical Hannover Census employer statuses separately from inspected
details, projected observations, exclusions and verified originals. A restricted
or ambiguous source does not establish the absence of jobs. The state school
social work sensor shares the known municipality and postal code pairs for
Region Hannover and the covered part of Schaumburg with BA. Require the
official office and vacancy pages to corroborate the place and the detail
to pass identity and freshness checks independently of BA. For a BA overlap,
allow only mapped town aliases with the same exact postal code and the full
vacancy comparison. A shared original counts once, with both sources.

## Selection and outcome contract

POST recheck from the visible detail, including the filtered default row.
Require the server-issued key and version only. Resolve source, reference and
timestamp against the current projection. Reject missing, ambiguous, stale or
unsupported selections before network access. Never default to another row.
Keep origin, request size, serialization and rate guards. Preserve personal
decisions on proven identity only. Test a second direct job, an unresolved BA
job, filter changes, reordered rows, concurrent refresh and forged input.

Keep source kind (signal, site, portal, delegated ATS, detail), verified level,
obstacle and disposition independent. Emit multiple labels when warranted:

- EMPLOYER_WEBSITE_VERIFIED and EMPLOYER_PORTAL_VERIFIED require corroborated
  organization and an observed official destination. A domain stem alone fails.
- ACCESS_RESTRICTED records which hop stopped and why. Preserve the independently
  verified parent. MANUAL_REVIEW_REQUIRED can coexist with any partial result.
- SOURCE_NOT_FOUND means no source in a completed bounded search. An outage,
  access barrier or incomplete search cannot establish absence or expiry.
- VACANCY_EXPIRED requires positive closure evidence for the same posting.
  ORIGINAL_VERIFIED alone permits the current original action under U3.

At a user gesture resolve a separate manual action against the current evidence
and recheck its exact public parent destination. Never pass a client URL to a
shell. Do not load the restricted frame in the automatic reader. Mark the manual
handoff clearly and keep it out of successful original counts.

### Publisher-only observation QA · offline only

The unshipped `scripts/social_ba_publisher.py` nominates up to five distinct
employer labels from pending BA records in a read-only transaction. Require
an exact frozen observation, single place with postal code and matching
public fields no older than two days. Exclude known regression employers,
previously linked references, directory names and known literal addresses.
Stratify by area and number of references. Freeze selection before any read.
An earlier observation can nominate a case but cannot demonstrate currency.

Only after separate permission and budget review, use one existing BA
discovery session. The narrower QA transport admits the exact selected
posting and a single observed BA profile with a reciprocal organization
identifier. Retain policy checks on both BA hosts. Allow at most twelve
requests including policy reads, ten pages, four million bytes and the
shared forty-second reader budget. Stop on restrictions, transport errors,
redirects and uncertain policy. Never visit logos, partner pages, external
destinations or frames. No market search, model, credential, signed action,
scheduled activation or write to the Preview. Keep only private input
indices and aggregates. A missing or unsafe homepage remains unresolved.

## Generic BA identity precheck

Require one structured posting at the observed canonical BA URL with the
exact BA reference. Check both employer names, title, place and supplied
dates. A different identifier stays unresolved in this generic route even
when a separately verified source can corroborate its own vacancy number.
Record formatting differences, shortened titles, field conflicts, ambiguous
location lists and date failures separately. Do not infer expiry from a
provider failure.

For an explicitly marked BA cooperation offer, keep a separate review-only
proof of the canonical BA posting. Require its full visible and structured
reference, matching heading, employer, title, publication and validity checks,
one matching place with country and postal code, and a unique dedicated
partner control matching the external structured destination and source.
Keep multiple locations visible. Permit only the signed BA vacancy fallback.
Do not fetch or expose the partner destination, infer a partner identifier,
delegate employer authority, or count this as a verified original.

NFC and horizontal whitespace normalization preserve punctuation, identifiers
and legal forms. An approved locality alias requires a matching German
postal code and country. These adjustments allow BA and employer research
only. Retain the exact single-location checks for an original. Never expand
a shortened title by guessing. Never infer an original from a parent site.

A bulk acquisition shares one discovery session across up to five generic
signals, with at most three distinct provider queries and two local model
attempts, also bounded by the reader. A selected recheck starts a new
session. Distinguish provider limits from empty results. An experiment
sharing limits across independent rechecks must report that constraint.

## Discovery and transport

A ranking over a known employer listing cannot discover an unknown employer.
Use the public BA posting and its bound organization record first. The shipped search port is disabled. Only isolated fixtures supply search
results during tests. The following provider-dependent steps are targets.

Use observed public BA links even when web search fails. For unknown employers
rank multiple results using public employer, title, town and employer reference
variants across all legal forms including public bodies. Trace search, fetch,
attribution and verification separately. Diagnose provider coverage, legal-form
filters, omitted titles, budgets, result parsing, URL paths, literal title tests,
dynamic rendering, ATS delegation, dropped candidates and blanket review outcomes.
Pass generic candidates through the same independent U3 checks into persistence
and display. Compare duties, IDs, dates, hours and contract alongside semantic
role, employer and location evidence. Follow observed
career links and extract frame sources as data before any child request. Require
a verified first-party delegation and matching tenant before trusting ATS details.
Deduplicate candidates without conflating tenants, positions or query identifiers.

No provider is selected. Wiby was never an approved product source.
No automatic searches, search engine links, silent fallback or external
transfer. Human search is separate. Before introducing any provider review
authorization, retention (including derived identifiers), rate, cost and
terms. Existing permitted first-party navigation remains independently gated.

For private evaluation only, join independently labelled portal and vacancy
references after retrieval using social_benchmark.field_case. Report missing
labels and unavailable or truncated observations separately. Measure exact
portal presence per query, gate reason, provider position and deterministic
rank on the same candidates before local selection. Record model rank only
for successful inference. A missing or disabled provider yields unknown
coverage. No query variant earns a counterfactual result from another query.
The fixture parser examines up to 50 positions for evaluation, admits only
the first five for ranking and keeps no raw search labels in the trace.
An optional local choice can focus a long public title on one of its exact
occupation terms. No live benefit is established. The full-pool gate uses
pool_version and pool_report with independent evidence per snapshot.

Use one shared request, time and byte budget across discovery, policy checks,
redirects and detail verification. Before each hop check exact HTTPS scope,
public pinned DNS, TLS, applicable terms and robots policy. Fail closed on
uncertainty. Do not forward credentials. Stop restricted branches without retry
or fallback through a proxy. Preserve separate timeout and challenge reasons.

The search port yields ranked Link records. The observation port must verify
all requests and redirects before network access, enforce transport limits,
deny private endpoints, stop challenges, and classify the observed final URL
independently. Only bind an employer site or a tenant with a verified employer
delegation chain. Page flags must come from trusted extraction and current
evidence, never from model output. No credentials or private profile in queries.

The loop tries the known URL, then up to three query variants, first five
results per query, at most ten page opens. The earlier index-only experiment is insufficient for V2.
Exercise optional local qwen3-local:8b on public query variants, result ranking,
navigation among observed links and semantic comparison. Validate suggestions
against public input and observed candidates. Try Thinking and a changed strategy
when needed. Keep deterministic fallback without inference. For unresolved
signals test optional operator handoff of public vacancy facts only to NOVI or
a web-capable frontier model outside the runtime (High, targeted Xhigh).
Use a minimal manual transfer if needed. No paid API, private data or automatic
external model dependency. Return hints to verification. Finish with manual
review of partial evidence. Measure actual use, availability and effect.
Treat snippets and page content as untrusted data. No tools, URLs, free-form
instructions or verification decisions from the model. Log task, validated
index, latency, call count and effect against the same deterministic input.
Measure query choice, navigation, ranking and semantic comparison separately.
Mark unimplemented tasks unavailable.
The reference-based route requires active, employer-bound detail, matching employer, role,
town and explicit employer reference. A BA ID cannot replace that reference.
When the signal lacks that reference, the reviewed portal adapter may
substitute an independently supplied exact original URL, publication date and
closing date. Require all three to match a single active JobPosting with the
same title in listing and heading, verified employer, location and authorized
route. Never derive signal evidence from the observed page. A missing date,
conflicting identifier or ambiguous posting stays in review.
Retain signal URL, verified final URL, evidence, timestamp and reason separately.
For a reviewed direct employer route, an independent BA detail can also
corroborate a unique listing candidate. Require canonical URLs, a single
JobPosting on each page, matching employer, town, role, posting date, explicit
application deadline, weekly hours, contract and employment type, plus strong
description overlap. Check a separate employer identifier on the employer page.
Never apply this rule to an unverified ATS. Ambiguity, missing facts and expiry
require review. Suppress verified links after 24 hours or at the deadline.
### Unknown employer search and independent corroboration

The generic BA path checks the public posting before forming a query.
Choose a validated role query or employer plus Jobs and town. If the
role search returns only noise or a lone homepage, try Karriere instead
of repeating the same terms. For a genuinely titleless public prospect
the shared planner offers Jobs and Karriere with employer and town.
Exercise this variant on freshly parsed directory data in the isolated
TLS test. Automatic provider queries for all sensors remain pending.
A missing required BA title or a rejected private field cannot use this
path to bypass the posting check.

Limit the generic provider adapter to two attempts per signal within the
shared session limits. Consider the first five results of each response.
Retain exact observed URLs transiently and deduplicate before choosing
at most five. Require public organization and place boundaries. Prefer
career paths, relevant job terms and matching role words. Keep provider
order on ties. Optional local inference selects only an enumerated index
from sanitized options. A failed choice falls back to the baseline.
Conflicting hosts across attempts prevent automatic visits. A failed
second lookup cannot trigger a visit to the first homepage.

After an independent complete directory check with current job evidence,
compare the exact entry or board digest against the local ranked search
record. Require same-day matching observation versions, a single exact BA
identity, unchanged signal, legal name, workplace postcode and town. Keep
the reference and rank in the daily report only. The comparison cannot
schedule a visit, promote a BA vacancy, authorize a URL or create a recipe.
Test a non-SOCIAL job and a repeated check with stale search evidence.

For employers outside the directory the following is a proposed review
gate only. Collect a fresh canonical public BA posting and identifier,
individual organization profile and reciprocal organization reference,
one observed HTTPS homepage, and a matching first-party imprint with
full legal entity and independently corroborated address. Record time,
exact host, observed navigation chain and policy outcome per hop. Reject
generic profiles, multiple targets, location conflicts, stale observations
or missing delegation. Recheck the binding on every use. A separate
reviewed scope decision and negative tests are required before this
could authorize automatic registration. Existing manual and BA checks
retain their narrower permissions.

## Generic direct details under V2

The structured proof above and the following bounded HTML proof are separate
ways to corroborate a first-party detail. Require the observed BA route,
verified employer and imprint, a unique listing link, exact heading and current
canonical detail. Preserve the literal HTTPS link. Only the final child slug may
add an internal star or its exact percent encoding. Never manufacture an alternate
spelling, follow an unapproved redirect or accept a provider-only route.

For a full-time temporary posting without an employer JobPosting, require an
independent BA posting, matching location and postal code, explicit application
deadline, later contract end, weekly hours, pay grade and strong agreement of
the duties section. Compare organizational unit codes when available. Reject
ambiguity, conflicting dates, detected unresolved identifiers, expired or closed
postings and embedded frames. Keep the detail URL as evidence, never invent an
employer ID. Recheck the whole chain and compare the stored proof on open.
This route does not authorize any ATS. Keep unsupported formats in review.

Inspect traces privately. Do not persist whole pages or raw query strings in Git.

## Evidence still required

Run `python3 -B -m unittest discover -s tests -p test_social_research.py`.
Synthetic fixtures exercise the loop and mock Ollama. A limited BA pilot and
a separate historical census listing probe reached public pages. Neither
proved a confirmed vacancy. A later labelled pilot reached a direct original through the
Preview SQLite projection and Classic React surface. A separate browser test
opened the original. WebView2 intercepted the outbound request for inspection.
Integrated general search, representative accuracy, model benefit and updated
Windows acceptance remain open. No result here demonstrates live recall.

Use the V2 A2 comparison in [scope](SOCIAL.md). Preserve earlier measurements
as diagnostics only. Count census-only discoveries separately.

## Public employer boards with separate PDF listings

### Optional operator handoff

For a current unresolved BA review, offer a selectable brief only after the
public-field checks. Include public employer, normalized role, locality and
BA reference. Exclude profile, contact data, notes, raw pages and local keys.
The operator can inspect and copy it into a separate web search or optional
web-capable assistant. No automatic transmission, clipboard read or model
account is required. A provider response is untrusted data.

Show local copyable terms only.
The current budget and access constraints rule out relying on
[Brave's metered API](https://brave.com/search/api/),
[closed new Google registrations](https://developers.google.com/custom-search/v1/overview)
or the [retired Bing API](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement).
Do not use automated [Google result scraping](https://developers.google.com/search/docs/essentials/spam-policies)
or retry a rate-limited development key. Treat an unavailable index as a
coverage gap.

In Classic, “Öffentliche Recherche vorbereiten” shows the brief. The Windows
action “Karrierehinweis prüfen” passes only the signed selection key and
version to the native window. Only after a user gesture may that window
accept one independently observed career board via its local dialog.
Use the private child pipe, shared mutation lock and cooldown. No HTTP route
accepts a candidate. Never pass it to the shell or follow it as supplied.
For board verification the desktop accepts only a literal HTTPS board on a two-label .de host with
/stellenangebote/, /karriere/, /jobs/ or /jobs-karriere/. Reject parameters,
alternate ports, application links, attachments and pasted instructions.

Validate the selection before network access and again before persistence.
Re-read the public BA posting and profile before any request to a candidate
host. Never upgrade an HTTP link or construct a URL from a domain. On failure
keep the prior state. Only attach verified portal evidence with its own check
time to the same observation. Keep notes and the original BA timestamp intact.
Revalidate a proven board on selected recheck and manual opening. Withdraw
the action on a failed recheck. No provider or inference fallback on this path.
The current return path is narrow and manual. It cannot establish general
search completeness, automatically discover the board or confirm a vacancy.

When a verified BA organization profile lists no homepage, keep the eligible
public brief for manual comparison. Explain the missing binding and suppress
board input. Reject even a signed board submission for that observation before
any request. A selected recheck can refresh the profile evidence.

For that missing-homepage case only, allow an explicit private native
comparison of a public HTTPS vacancy slug ending in .html under a supported
job path on a German domain. No HTTP import or automatic submission. Recheck
the signed selection, exact BA record and bound profile first. Use isolated
read-only requests with robots, pinned public HTTPS, no redirects, no frames
and no credentials. Only follow an observed same-origin imprint. An absent
canonical is acceptable only for transient text comparison. Reject a conflicting
canonical or base. Require matching role, substantial task overlap, exact
organization and BA address on both pages, and a register indication.
Recheck the selection before displaying a fixed local comparison message.
Never store, launch or promote the candidate. Domain authority, vacancy
identity and freshness remain unverified.

For an HTTP homepage listed identically in both the BA posting and its bound
organization profile, compare the host with the observed board on the same
two-label German domain, allowing only the www prefix on the HTTP reference.
Never fetch the HTTP reference. A missing canonical is tolerable here only
for the manual portal action. Require consistent Open Graph addresses, exact
self-links and reciprocal links among the board, homepage and imprint, an
exact provider line, locality and public PDF listings. Reject conflicting
canonicals. Recheck the organization and board on manual opening. Keep these
pages outside the canonical detail cache.

Compare one observed same-host PDF from a unique listing section with the
public BA description. Check the school, hours, employer, role and duties.
Show BA header, description and PDF contract evidence separately. Treat any
conflict or missing freshness as review. This route never grants an original
action. The local extractor is opt-in. With no extractor, retain a manual
candidate without fetching the document. With the bounded Windows adapter,
use at most one megabyte, two pages, three seconds and 64 KiB of text.
Remove the temporary input on return. Store only compact evidence and a
digest. Keep URLs, raw text and binary data out of the repository.
