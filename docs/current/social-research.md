# SOCIAL vacancy search · U5

[Scope](SOCIAL.md) governs. This view describes the intended product path.
Freeze-II and employer-specific restrictions still apply.

```mermaid
flowchart TD
    BA[BA signal] --> Known{Known URL?}
    Census[Census employer] --> List[Inspect public listings]
    List --> Known
    Known -->|Yes| Page[Check current page and final URL]
    Known -->|No| Search[Employer, title, town or portal terms]
    Search --> Rank[Assess first five results]
    Rank --> Page
    Page -->|Bound portal| Links[Inspect observed vacancy links]
    Links --> Page
    Page -->|Detail| Verify{Employer, role and activity proven?}
    Page -->|Gap| Retry{Budget and permission remain?}
    Verify -->|Yes| UI[Classic detail with evidence]
    Verify -->|No| Retry
    Retry -->|Yes| Search
    Retry -->|No| Review[Unresolved with reason]
```

## Implemented read-only preview

Call `research_social_vacancy` in
`src/search_intelligence/product_e2e_origin_url_bridge.py` with public fields,
an authorized search callback and an observation callback. The legacy company
planner still owns its existing persistence path. Preview results never grant
activation, application or publication rights. There is no automatic production
dispatch yet. The preview needs a vacancy signal even for census sources.

The search port yields ranked Link records. The observation port must verify
all requests and redirects before network access, enforce transport limits,
deny private endpoints, stop challenges, and classify the observed final URL
independently. Only bind an employer site or a tenant with a verified employer
delegation chain. Page flags must come from trusted extraction and current
evidence, never from model output. No credentials or private profile in queries.

The loop tries the known URL, then up to three query variants, first five
results per query, at most ten page opens. Optional local Qwen may choose only
an observed index. Missing inference falls back to label ranking.
An exact match requires active, employer-bound detail, matching employer, role,
town and explicit employer reference. A BA ID cannot replace that reference.
Missing references stay in review until independent evidence rules are tested.
Retain signal URL, verified final URL, evidence, timestamp and reason separately.
Inspect traces privately. Do not persist whole pages or raw query strings in Git.

## Evidence still required

Run `python3 -B -m unittest discover -s tests -p test_social_research.py`.
Synthetic fixtures exercise the loop and mock Ollama. Live search, permitted
browser navigation, actual Ollama execution, persistent storage, UI handoff and
Windows acceptance are open. No result here demonstrates live recall.

Freeze the cohort before tuning. Compare A existing retrieval, B fresh research
without stored shortcuts, C verified route reuse plus research. Apply the same
final vacancy checks across arms. Report portal coverage, exact original recall,
false confirmations, unresolved cases, elapsed time, actions and model calls.
Count unavailable arms explicitly. Record census-only discoveries separately.
