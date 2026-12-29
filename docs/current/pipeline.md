# Pipeline State Machine

Status: inherited connector lifecycle. [SOCIAL](SOCIAL.md) U1–U4 govern vacancy verification independently of activation.
Scope: employer-origin candidate lifecycle and Search Intelligence transitions

## Purpose

The pipeline needs one lifecycle truth. Local scripts must not invent new state transitions without updating this contract.

## Candidate lifecycle

| State | Meaning | Allowed next states | Automatic transition |
|---|---|---|---:|
| discovered | candidate was observed by sensors or benchmark input | promotion_recommended, rejected_or_parked | yes |
| promotion_recommended | Türsteher recommends further inspection | origin_url_required, manual_review_required, rejected_or_parked | no |
| origin_url_required | candidate needs source URL discovery | origin_url_candidate_found, manual_review_required | yes |
| origin_url_candidate_found | URL Finder selected a plausible URL | origin_url_validated, manual_review_required | no |
| origin_url_validated | bounded probe or trusted evidence validated origin URL | detail_evidence_required, connector_candidate | no |
| detail_evidence_required | concrete job/detail evidence is needed | detail_evidence_found, manual_review_required | yes |
| detail_evidence_found | detail evidence is available | connector_candidate, manual_review_required | no |
| connector_candidate | source is a plausible connector candidate | build_approval_required, manual_review_required | no |
| build_approval_required | connector artifact generation needs approval | connector_artifact_generated, manual_review_required | no |
| connector_artifact_generated | generated artifacts exist for review | validation_required, manual_review_required | no |
| validation_required | connector behavior needs validation | approval_required, manual_review_required | no |
| approval_required | source activation decision is required | active_controlled, manual_review_required | no |
| active_controlled | source is active under controlled operation | monitor, deactivation_review_required | no |
| manual_review_required | automatic path stopped | previous safe stage or rejected_or_parked | no |
| rejected_or_parked | candidate intentionally stopped | manual_review_required | no |

## Transition rules

- Unapproved automatic progression is limited to analysis/evidence-request states.
  Any effectful transition must satisfy the separate A1/apply/activation contract.
- Activation requires current authorization, exact readiness and an audited apply path.
  A1 standing authorization can replace a per-connector token only within its approved
  envelope; Freeze-II currently withholds generic activation.
- Any transition affecting active_controlled entities requires explicit opt-in.
- Reset and reprocess flows must show selected targets before apply.
- Gate stops must include `stop_reason`, stop taxonomy category and `next_safe_action` context.

<!-- BEGIN CAND-001-STATE-TRANSITION -->
## CAND-001 State Transition

CAND-001 operationalizes the transition:

    origin_url_candidate_found -> origin_url_validated

for candidates where a live bounded URL-Finder run selected an A/B-tier origin URL and `candidate_url` is empty.

The transition is SZ1_CANDIDATE_METADATA and requires dry-run, explicit apply and audit review.
<!-- END CAND-001-STATE-TRANSITION -->


<!-- BEGIN STOP-002-STOP-TAXONOMY -->
## STOP-002 Stop Taxonomy

Gate stops are interpreted through the shared stop taxonomy and repair strategy
registry in `docs/reference/search-intelligence/stop_taxonomy_and_repair_registry.md`.
The taxonomy distinguishes good fail-closed stops from review stops, repairable
stops and false-negative-risk stops. This does not weaken gates; it prevents
repairable evidence gaps from being treated as silent terminal pipeline exits.
<!-- END STOP-002-STOP-TAXONOMY -->

<!-- BEGIN REPAIR-001-STOP-REPAIR-AUDIT -->
## REPAIR-001 Stop Review and Repair Candidate Audit

REPAIR-001 operationalizes STOP-002 as a read-only repair-candidate audit. The
existing pipeline stop reassessment agent now reports dominant stop category,
lifecycle class, repair strategy, safety zone and repair-audit order. It may emit
Stage 2 dry-run/apply command suggestions, but it does not execute repair, write
gate/candidate state, generate connector artifacts or activate sources.
<!-- END REPAIR-001-STOP-REPAIR-AUDIT -->


<!-- BEGIN DIAG-001-GENERIC-REPAIR-DIAGNOSIS -->
## DIAG-001 Generic Repair Diagnosis

DIAG-001 turns employer-specific repair failures into generic pipeline diagnosis.
A company such as adesso, HDI or VHV may be used as a representative case, but
any resulting change must improve reusable pipeline capability rather than push a
single candidate through the gates.

The diagnosis is read-only, performs no external requests, discovers relevant
schema surfaces through `information_schema`, and writes JSON/Markdown reports to
`exports/` when requested. DIAG-001B adds portfolio matrix mode so representative
employer cases can be compared before any generic repair capability is changed.
<!-- END DIAG-001-GENERIC-REPAIR-DIAGNOSIS -->

## Product decision path

Controlled connectors acquire Bronze records. Silver canonicalization and evidence projection
feed Candidate Fit, normal hard filters and ranking. Affinity remains a separate view; it
cannot compensate for failed Fit. Top 5 comes from ranking authority, followed by private
application preparation and tracking. Mailbox outcomes do not grant send authority.

Recurring ingestion is a separate admission from controlled first ingestion. Connector
artifacts, zero-job previews and healthy request transport do not prove recurring fleet or
productive job coverage. See `config/connector_fleet_policy.json` and the current effect boundary
in `docs/current/FREEZE-II-CONNECTOR-ACTIVATION-AUTHORITY.md`.
