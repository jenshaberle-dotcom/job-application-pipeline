# Freeze-II Connector Activation Authority

status: withheld
sensor_expansion_complete: false
expanded_cohort_frozen: false
activation_allowed: false

This file is the product effect boundary for generic Employer-Origin activation. Execution is not owned by a repository-local runner workflow.

While any value above is false, any future RCC-assigned activation workload must fail closed before runtime/database access or source activation. The previous project-local activation workflow is physically absent and must not return.

Generic non-Preview activation may be authorized only by a reviewed repository change after:

1. LinkedIn/Indeed conservative market-sensor evidence has been collected;
2. genuinely new employer/source candidates have been resolved to direct Employer-Origin/ATS sources;
3. the expanded candidate cohort has been frozen as the connector denominator; and
4. the next connector/live-search slice explicitly requires productive activation.

Historical proof-pass sources and prior successful activation runs are evidence only. They do not override the current Freeze-II sequence.

## Scoped Product Owner decision · 2026-12-31

local_preview_scope: classic-social-readonly-v1
production_allowed: false
rcc_allowed: false

The general hold remains. Only the local Classic SOCIAL Preview may automatically
register and invoke a data-only employer recipe through a reviewed reader. Require
a freshly observed public directory binding, unique legal identity and location,
first-party delegation, a corroborated current vacancy and negative checks for
ambiguity, conflicting facts and stale evidence. An isolated test database may
exercise the same constraints. Unknown channel or unverified recipe fails closed.
Never take network authority from SQLite, a model, a client or the recipe itself.

Recheck public access, terms, robots, HTTPS, public DNS with address pinning, TLS,
redirect scope, size and time limits on every path. Stop at a barrier. Never send
private data, execute generated code or call application endpoints. No RCC, cloud
service or production activation. A partial check may prove a single advert.
Only complete successful comparable snapshots authorize changes or disappearance.

## Preview access pilot · 2026-12-31

preview_policy_pilot: offline-fixtures-only
pilot_live_access: false

The pilot may evaluate synthetic documents, transport results and independent
terms evidence in isolation. It cannot activate a live reader, authorize a host,
consume additional visits, alter a blocked record or enter the release archive.
Keep the reviewed read-only Preview boundary and all other holds in force.

## Direct employer identity decision · 2027-01-01

alternative_identity_mode: isolated-evidence-only

The Product Owner approved evaluation of a second identity chain outside
the directory. Require an exact legal entity and site, independently traced
public observations, technical access review for every resource, first-party
legal disclosure, observed portal delegation and a current original vacancy.
Keep this alternative outside the executable Preview and all live scheduling
until independent technical approval and reconciled shared capacity exist.
No dataset, database entry, fingerprint, model decision, offline receipt or
Product Owner decision alone confers access to a source. The existing live
directory requirement and the global hold remain in force.
