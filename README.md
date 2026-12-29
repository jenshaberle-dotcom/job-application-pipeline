# JAP Classic — Job Application Pipeline

**Target · SOCIAL local** — one private profile, one local Windows application.
Discover through market sensors and the regional employer census. Open verified
vacancy detail pages from the existing Classic UI.

Start with [agent instructions](AGENTS.md), [scope and acceptance](docs/current/SOCIAL.md)
and [evidence rules](docs/current/REENTRY.md). The following inventory describes
the inherited implementation. The redesign has not passed live acceptance.

Project character: **A — Intent Locked**. Theme: **Deep Ocean / Search Intelligence**.

## Why this project exists

This is a portfolio project and a personal job-search product. It addresses false negatives:
relevant vacancies lost behind aggregators, missing employer evidence or overly strict stops.
It turns verified Employer-Origin jobs into explainable Candidate Fit, Affinity, Top 5,
application preparation and tracking. Jens owns product intent.

## Current implementation

| Area | Repository implementation |
|---|---|
| UI | React/TypeScript Control Center in `frontend/control-center/`. |
| Local service | Python product service and HTTP API in `scripts/` and `src/search_intelligence/`. |
| Persistence | PostgreSQL; ordered migrations in `db/migrations/`. |
| Windows app | .NET 8/WebView2 shell; Python/private environment through WSL. |
| Updates | Immutable desktop/runtime assets; staged verification, consent, transactional cutover. |
| CI and packaging | RCC General Pool; JAP declares demand and verifies exact assignment. |
| Migration gap | Remove hosted product dependencies and RCC coupling from the local delivery path. |

Desktop product version: **1.2.6** in this repository (not proof of the installed operator build). Published packages are listed in
[GitHub Releases](https://github.com/jenshaberle-dotcom/job-application-pipeline/releases).
`windows/JAP.ControlCenter.Desktop/VERSION` defines the build version.
The root `VERSION` and frontend package version identify other components; they are not
interchangeable release authorities. A version file never proves an installed runtime.

Existing repository CI targets are RCC-dispatched workflows. A pull request does not itself prove a running
validation job; admission and execution evidence come from RCC. Automatic PR validation
uses `pr-validation.yml` with the exact `source_sha` and RCC-assigned facade/assignment.
It requires JAP registration in RCC's CI consumer catalog. Windows release and Product
assessment remain separately authorized workloads.

## Start here

- [Documentation](docs/README.md)
- [Product and boundaries](docs/current/product.md)
- [Architecture](docs/current/architecture.md)
- [Windows install and updates](docs/guides/jap_control_center_windows_app.md)
- [Operation and recovery](docs/guides/operator-runbook.md)
- [Development workflow](docs/guides/development-workflow.md)
- [Current engineering evidence](docs/current/REENTRY.md)

## Repository map

| Path | Purpose |
|---|---|
| `src/` | Product, acquisition and domain code. |
| `scripts/` | Local API, CLI commands, diagnostics and validation. |
| `frontend/control-center/` | React UI and build. |
| `windows/` | Native desktop host and updater. |
| `db/` | Ordered PostgreSQL migrations. |
| `tests/` | Product, runtime, safety and contract regression checks. |
| `.rcc/` | Consumer demand and dependency declaration; RCC owns runners. |
| `docs/current/` | Current product and architecture facts. |
| `docs/guides/` | Practical operation and engineering instructions. |
| `docs/reference/` | Product contracts and technical lookup. |
| `docs/decisions/` | Decisions and their current/superseded status. |
| `docs/planning/` | Active planning only. |
| `docs/archive/` | Historical machine/code evidence; obsolete prose is in Git history. |
| `exports/` | Generated review output; never hidden pipeline authority. |

## Working boundaries

**ARCH-001-SAFETY-SECURITY-STATE**: evidence before effects, explicit transitions,
dry-run before apply, private facts protected, no automatic application submission.
Candidate Fit and Affinity retain separate authority. A test pass or published package
is not live acquisition, Top-5 or fleet proof.

- No commits on `main`.
- Reports and exports are outputs, not source-of-truth inputs.
- Dry-run before apply.

- [Governance foundation](docs/reference/governance/governance_foundation.md)
- [Documentation evidence rules](docs/reference/governance/documentation_drift_baseline.md)
