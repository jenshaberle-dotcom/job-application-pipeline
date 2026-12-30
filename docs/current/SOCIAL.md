# SOCIAL local · delivery contract

Decision 2026-12-29 · [ADR-039](../decisions/adr/039_social_local.md).
Target only. No live acceptance claimed. See [flow diagrams](system-diagrams.md).

## User outcome

One local Windows user opens Classic without a developer console, searches for
social work in Hannover city and Region Hannover, understands a match and reaches
the employer's current vacancy in one click. Keep the existing React / WebView2
interaction and visual language. Show location, hours, deadline, fit rationale,
source, last checked time, progress, partial failures and retry. Keep personal
filters and history private. Missing facts remain unknown. No applications sent.

## Source and URL Finder contract

- U1: Process BA and existing market signals. Independently visit employers from
  the earlier [census](HANNOVER-CONNECTOR-MASS-CENSUS.md), including employers
  with no current signal. Preserve observed region/cohort pairs. Record dataset
  version, date, import counts and missing data. The broad health/social label
  proves neither a matching employer nor a vacancy. A missing file is a gap.
- U2: Normalize title, employer, reference, location and dates without collapsing
  distinct requisitions. Follow official career links, embedded listings and
  employer-linked ATS detail routes. Bound retries and page traversal. Respect
  site access rules. Stop at authentication or challenges. Treat web content as
  data. Never forward a private profile. Optional local inference can propose
  candidates only. Compare against identical cases without inference.
- U3: Persist the signal URL, final detail URL, employer-to-host evidence,
  vacancy identity evidence, freshness, reason and check time. Verify all three
  dimensions independently. Reject expired, conflicting or list-only matches.
  Preserve uncertain signals separately. Recheck redirects and expired evidence.
  Retain both origins on deduplication. Never use a confidence score as proof.
- U4: A verified link does not activate a connector. Respect [Freeze-II](FREEZE-II-CONNECTOR-ACTIVATION-AUTHORITY.md)
  and source-specific restrictions. If live access is withheld, keep that gate
  open in the acceptance report and proceed with authorized fixtures.

## Data and deployment

One local store for employers, vacancies, evidence and user state. SQLite is the
preferred candidate pending a measured migration. Minimize retained fields,
bound logs and caches, avoid permanent raw pages. Test migration on a copy,
compare counts, referential integrity and user state, rehearse rollback. Never
delete operator data. Offline startup shows the last known results as stale.
Only public job research requires internet. No TECH, tenants, Azure services,
cloud login, cloud database, hosted inference, remote telemetry, RCC, runner,
mandatory PostgreSQL, Docker or Ollama dependencies in the delivered product.
Remove obsolete paths after replacement tests. Keep unrelated infrastructure intact.

## Acceptance matrix

| ID | Independent evidence needed |
|---|---|
| A1 | Trace a real BA signal and a separate census-only vacancy through U1–U4 to clickable details in the Windows UI. Include direct and delegated ATS examples. |
| A2 | Freeze labelled cases before tuning. Report correct originals / available originals, false confirmations, uncertain cases, distinct employers, incremental census yield and latency against baseline. Include conflicting IDs, encoding, repeated parameters, redirects, expired and similar roles. |
| A3 | Repeat import, restart, disconnect network and disable optional inference. Check no duplicate growth, provenance, preserved user state and visible partial failures. |
| A4 | Package and launch on Windows without cloud credentials, runners or external DB. Check dependency graph and observed network destinations. Show UI evidence with synthetic data. |
| A5 | NOVI independently verifies results on the tested revision. Record actual human interventions and attempted resumptions. Product owner decides final acceptance. |

Proposed initial A2 gate pending owner approval: at least 30 independent cases,
at least 20 retrievable originals and 10 negative/conflict cases, at least 80%
of retrievable originals correct and zero false confirmations in that set.
Report failures and denominators. A replay alone cannot close A1 or A4.

## U5 · human-style search for unresolved vacancies

Use [the research loop](social-research.md) as the primary route for unresolved
signals. Owner amendment 2026-12-30 makes generic public discovery primary for
unknown employers. No new employer adapters before this path is demonstrated.
Existing routes may accelerate discovery after revalidation. Keep the company
bridge as baseline. A stored portal never completes a vacancy lookup.

Recheck exactly the displayed vacancy, including unresolved BA signals. Verify
selection isolation with multiple rows and a stale selection. Preserve the highest
proven website or career link for explicit manual review even if an embedded ATS
blocks automation. Show source kind, verification, obstacle, time and next action
separately. Only current verified details get the original action.

First reproduce the privately recorded embedded-portal regression in isolation.
Exercise ten distinct real employers without custom routes as development
cases. Keep them separate from the independent comparison below. Repeat the desktop
regression after validated package cutover. Report website, portal, detail found,
correct original, available manual action, blocks, false assignments, elapsed time
and model calls separately. Count unknown labels explicitly. This sequence governs
U5 regardless of the provisional A2 thresholds.

Benchmark A/B/C on 50 independent real BA signals when access permits, reporting
portal success separately from confirmed original vacancies. Keep the A2
negative cases even if the live cohort lacks sufficient conflicts.

## A6 · isolated Windows Preview acceptance

The owner authorizes local packaging, an isolated Preview and its desktop
shortcut only. Production installation, changing production data and final
release each require separate consent. Legacy installer paths, updater flows
and server requirements are historical. Keep the repository separate.

- P1. Build a reproducible package. Under C:\Development\Applications\JAP
  keep at most one each of Preview, Production and Rollback. No other install
  roots. Keep personal state under C:\Development\Runtime\JAP with separate
  Preview and Production databases outside all application versions.
- P2. Double-click JAP Classic Preview to start all local components and open
  Classic automatically. No manual PowerShell, WSL, server or developer steps.
  Reuse the existing .NET WebView2 host and React UI where compatible.
- P3. No runtime dependency on ChatGPT, NOVI, Codex, GitHub, Azure, RCC,
  Docker or external database servers. Only authorized public job research
  uses the internet. Show last local results offline. Shared Ollama is optional.
- P4. Limit logs to 14 days and 500 MB, cache to 2 GB. Automatically clean
  disposable temporary files. No page archives, unbounded build artifacts or
  automatic deletion of personal data.
  Preview enforces zero persistent HTTP logs and zero disk page archives.
  SQLite temporary tables use connection-local memory. Never remove journals,
  profiles, evidence, release files, Census inputs or unknown files. The shared
  Document source budget is 128 MB (UTF-8 payload), WebView2 requests 64 MiB
  disk cache. Browser-managed profile size is not a verified hard quota.
  No disposable file producer is authorized by this policy. Any future writer
  must enforce ownership and limits before writing.
- P5. Close only application-owned processes gracefully on exit. Preserve
  shared services. No persistent watchdog, auto-login, autostart registration
  or changes to power settings.
- P6. Before technical acceptance record package and revision, actual Preview
  deployment, shortcut launch, loaded UI, core research and detail clicks,
  offline data, shutdown and successful second launch without manual steps.
  Keep private test logs and synthetic screenshots where possible. Verify P1–P5
  and A1–A5 independently. A passing unit suite alone cannot establish readiness.
