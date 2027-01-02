# SOCIAL local · target diagrams

Read [acceptance criteria](SOCIAL.md) and [implementation inventory](architecture.md).
Arrows describe intended behavior. Current activation restrictions still apply.

## U1–U4 · two paths to one vacancy

```mermaid
flowchart TD
    BA[BA historical only] --> Hold[Local record without actions]
    Other[Permitted sensors] --> S[Vacancy signal]
    C[Regional SOCIAL census] --> E[Employer career pages]
    S --> F[URL Finder]
    E --> F
    F --> V{Employer, role and freshness verified?}
    V -->|Yes| D[Deduplicate and retain both origins]
    V -->|Unclear or blocked| R[Review with obstacle and timestamp]
    R -->|Verified public site or portal| M[Manual check only]
    V -->|Expired| X[Exclude and record reason]
    D --> U[Classic UI with direct vacancy link]
```

## A3–A4 · local runtime

```mermaid
flowchart TD
    UI[Windows Classic UI] <--> API[Local Python service]
    API <--> DB[(Channel SQLite)]
    API -->|Selected key and version| Check{Current observation?}
    Check -->|No| Reload[Reject and refresh selection]
    Check -->|Yes| Search[Source discovery and verification]
    API -->|New search| Search
    Search --> Web[Public job sites]
    Search -. Optional candidate hints .-> LLM[Local Ollama]
    Search --> Candidates[Observed public candidates]
    Candidates --> Gate{Identity and freshness proven?}
    Gate -->|Yes| Original[Current original]
    Gate -->|No| Partial[Partial evidence and obstacle]
    Original --> DB
    Partial --> DB
    Partial -. Public fields only .-> Operator[Optional independent operator research]
    Operator -. Observed hints only .-> Candidates
    DB --> Fit[Private local matching]
    Fit --> API
```

## A5 · development only

```mermaid
flowchart TD
    Order[Approved scope and private order] --> N[NOVI checks active work]
    N --> C[Single Codex context]
    C --> T[Implement, test and checkpoint]
    T --> Q{Independent checks pass?}
    T -->|Session end| Privacy{NOVI outgoing privacy check}
    Privacy -->|Clear| Backup[Feature branch backup only]
    Privacy -->|Unclear| Hold[Keep local and record blocker]
    Q -->|Gap| C
    Q -->|Blocked| B[Record blocker and remaining work]
    B -->|Authorized retry| N
    Q -->|All criteria evidenced| A[Human acceptance]
```

## A6 · isolated Preview target

```mermaid
flowchart LR
    Shortcut[JAP Classic Preview] --> Host[.NET WebView2 host]
    Host --> UI[Classic React UI]
    Host --> Runtime[Local research runtime]
    UI <--> Runtime
    Runtime <--> DB[(Preview state only)]
    Runtime -. optional .-> Model[Shared Ollama]
    Runtime --> Public[Permitted job sources]
    Close[Close window] --> Stop[Stop owned processes only]
```

## Inherited implementation diagrams

The views below document inherited code and earlier execution arrangements.
Bronze, Silver, RCC and factory components are not target dependencies.
Verify actual behavior against the tested revision.

### End-to-end Search Intelligence control surface

```mermaid
flowchart TD
    Sensor[Market sensors] --> Candidate[Employer candidates]
    Candidate --> Evidence[Origin and detail evidence]
    Evidence --> Gate[Validation and approval]
    Gate -->|authorized| Connector[Controlled connector]
    Gate -->|blocked| Review[Repair or operator review]
    Review --> Evidence
    Connector --> Bronze[Bronze raw records]
    Bronze --> Silver[Silver canonical jobs]
    Silver --> Product[Fit and ranking]
    Product --> UI[React Control Center]
```

### Product decisions

```mermaid
flowchart TD
    Jobs[Verified jobs] --> Fit[Candidate Fit]
    Facts[Approved private facts] --> Fit
    Jobs --> Affinity[Affinity view]
    Fit --> Filter[Hard filters]
    Filter --> Ranking[Ranking authority]
    Ranking --> Top[Top 5]
    Top --> Draft[Application preparation]
    Facts --> Draft
    Template[Approved template] --> Draft
    Draft --> Track[Application tracking]
```

Affinity is separately explained; no combined-score edge exists. Preparation is not sending.

### Learning and repair loops

```mermaid
flowchart TD
    Health[Health and yield evidence] --> Diagnose[Reusable gap diagnosis]
    Diagnose -->|evidence gap| Repair[Bounded repair]
    Diagnose -->|uncertain| Review[Operator review]
    Repair --> Validate[Validation]
    Review --> Validate
    Validate -->|supported| Health
    Validate -->|blocked| Diagnose
```

Health and yield are separate dimensions. Zero relevant jobs is not a technical failure.
Promotion Gatekeeper and Origin URL Detective describe discovery/evidence responsibilities,
not an autonomous approval loop.

### Runtime and presentation

```mermaid
flowchart TD
    Host[Windows WebView2 host] --> UI[React bundle]
    UI --> API[Local Python API]
    API --> DB[PostgreSQL]
    API --> Private[Private facts and documents]
    Update[Verified immutable release] --> Stage[Staged frozen target]
    Stage --> Consent[Operator consent]
    Consent --> Host
```

The installed updater owns transactional cutover/rollback. WSL supplies the private local
execution environment. Runtime identity, not checkout location, proves installed source.

### RCC assignment boundary

```mermaid
flowchart TD
    Demand[JAP workload demand] --> RCC[RCC admission and reservation]
    RCC --> Linux[General Linux member]
    RCC --> Windows[General Windows member]
    Linux --> Verify[Exact assignment verification]
    Windows --> Verify
    Verify --> Work[JAP workload]
    Work --> Cleanup[RCC result and cleanup]
    Cleanup --> RCC
```

JAP supplies requirements and exact product source; RCC chooses capacity and owns lifecycle.
No fixed members, cardinality or hosted fallback are implied.

### URL finder and factory integration

C4 container and component views for the reviewed candidate. Dashed paths are
not yet admitted production flows for these candidates.

#### Container view (C2)

```mermaid
flowchart LR
  user["Jens / Christina\nNutzer und Abnahme"]
  employers["Arbeitgeber-Websites und ATS\nExternes System: HTTPS / XML / JSON / HTML"]
  providers["Tavily / Codex\nOptionale externe Eskalation, hier nicht aufgerufen"]
  github["GitHub\nQuellcode, Review und Sicherung"]
  rcc["RCC\nExternes Ausführungssystem: Aufträge, Leases, Isolation"]
  subgraph jap["JAP – Container-Sicht, Integrationsentwurf"]
    sensors["Sensor-/Census-Prozess\nPython: Arbeitgeber und beobachtete Metadaten"]
    worker["URL-Finder / Factory-Prüfprozess\nPython: Identität, ATS-Inhalt, Rezepte"]
    evidence[("Belegspeicher\nZeitstempel, Antwortinhalt, SHA-256")]
    registry[("Kandidaten-/Rezeptkatalog\nFachliche Daten, Zulassung separat")]
    db[("JAP PostgreSQL\nProduktstellen und Profile")]
    api["JAP Reader/API\nPython: profilgebundene Anzeige"]
    cc["Classic CC\nWindows / WebView2, GUI-Basis 1.2.7"]
    delivery["Produktiver Connector-Worker\nGetrennt zuzulassende Runtime"]
    sensors -->|"Arbeitgeber + Herkunft"| worker
    worker -->|"Prüfbelege"| evidence
    worker -->|"Noch inaktive Rezepte"| registry
    registry -.->|"Qualifikation und Zulassung offen"| delivery
    delivery -.->|"Produktive Übernahme offen"| db
    db -->|"Begrenzte Leseprojektion"| api
    api -->|"HTTP-Vertrag"| cc
  end
  user -->|"Profil / Review"| cc
  worker -->|"Begrenzte öffentliche GETs"| employers
  worker -.->|"Separate Budgetfreigabe"| providers
  rcc -.->|"Geplante Ausführung zugelassener Rezepte"| delivery
  github -.->|"Geprüfter Code; kein automatisches Deployment behauptet"| worker
  user -->|"Aktueller Operator-Prüflauf, kein Broker-Dispatch"| worker
```

#### URL-Finder/Factory components (C3)

```mermaid
flowchart LR
  input["Sensor-/Census-Metadaten und Firmenverzeichnis\nExterne Eingaben zum Prüfprozess"]
  source["Arbeitgeber / ATS\nExterne öffentliche Websites"]
  store[("Belegspeicher\nOriginalantworten mit Beobachtungszeit")]
  output[("Inaktiver Rezeptkatalog\nKeine Produktionsregistrierung")]
  subgraph process["URL-Finder / Factory-Prüfprozess – C3-Komponentenentwurf"]
    hints["Hinweisnormalisierung\ndirectory_match / family_contracts"]
    transport["Begrenzter Lesetransport\nfield_transport / resume_transport"]
    identity["Arbeitgeber- und Delegationsnachweis\nidentity_contract / field_html"]
    parsers["ATS-Familienparser\nJOIN, Personio, Greenhouse, d.vinci, SmartRecruiters"]
    classify["Konkrete Stellenprobe\nAllgemeine Bewerbung getrennt zählen"]
    compiler["Generischer Factory-Compiler\njap_connector_factory / field_factory"]
    metrics["Ergebnis und Herkunft\nFester Nenner, Lücken, Budgets, alte/neue Belege"]
    hints --> transport
    transport --> identity
    identity -->|"Belegte Arbeitgeberzuordnung"| parsers
    parsers --> classify
    classify --> compiler
    identity --> metrics
    classify --> metrics
    compiler --> metrics
  end
  input --> hints
  transport -->|"HTTPS GET"| source
  store -->|"Wiederverwendung; Zeit bleibt erhalten"| transport
  transport -->|"Neue Antworten und Hashes"| store
  compiler -->|"Rezept + Stellenprobe; noch nicht zugelassen"| output
```

## Core chain · K1–K5

```mermaid
flowchart TD
    Desktop[Desktop startup and active session] --> Due{Local day due?}
    Due -->|Yes| Sensors[Bounded public sensors]
    Sensors --> Leads[Separate employer and vacancy hints]
    Leads -->|Fresh independent directory| Queue[Oldest due recipes then directory leads]
    BA[BA hold] --> Historical[No dispatch or priority]
    Due -->|Continuation due| Queue
    Queue --> Binding{Fresh directory and policy binding?}
    Binding -->|No| Review
    Binding -->|Yes| Choice[Local Qwen ranks observed routes]
    Choice --> Proof{Independent portal and current job proof?}
    Proof -->|No| Review[Open or restricted]
    Proof -->|Proven empty without recipe| Health
    Proof -->|Yes| Channel{Isolated Classic Preview and policy valid?}
    Channel -->|No| Review
    Channel -->|Yes| Recipe[Versioned data only, rebind each read]
    Recipe --> Individual[Verified individual advert]
    Individual --> Role{SOCIAL role?}
    Role -->|No| Health
    Recipe --> Snapshot{Complete successful check?}
    Snapshot -->|Yes| Diff[Atomic snapshot and job changes]
    Snapshot -->|No| Retain[Keep last good snapshot]
    Role -->|Yes| Fit[Local formal check then preferences]
    Retain --> Health[Connector status and next due]
    Diff --> Health
    Review --> Health
```

### Preview policy pilot · isolated from the desktop scheduler

```mermaid
flowchart LR
    Fixture[Controlled offline responses] --> Rules[Evaluate robots directives]
    Terms[Independent path and use evidence] --> Gate
    Rules --> Gate{Transport and access checks pass?}
    Gate -->|No| Stop[Keep previous snapshot]
    Gate -->|One observed same-host redirect| Recheck[Repeat all checks once]
    Recheck -->|Denied or another hop| Stop
    Recheck -->|Allowed| Page
    Gate -->|Direct| Page{Canonical and unchanged link resolution?}
    Page -->|No| Stop
    Page -->|Yes| Bind{Directory owner and effective page agree?}
    Bind -->|No| Stop
    Bind -->|Yes| QA[Fixture-only legal notice and job identity checks]
    QA -->|First complete observation| Baseline[Record initial inventory]
    QA -->|Partial or failed| Stop
    Baseline --> Again[Reobserve directory and original route]
    Again -->|Verified complete replay| Compare[Compare stable job identities]
    Again -->|Unconfirmed| Stop
```

## Local BA first checks in Connectors · suspended, synthetic replay only

```mermaid
flowchart TD
    Batch[Latest local BA batch] --> Eligible{Successful today and current?}
    Eligible -->|No| Hold[No active priority list]
    Eligible -->|Yes| Rows[Unique pending references with one workplace]
    Rows --> Group[Group by legal spelling and workplace]
    Directory[Existing exact directory evidence per reference] --> Group
    Group --> Show[Show open groups and existing source states]
    Show --> Filter[Select local rows by ID and observation]
    Filter -->|Explicit single selection| Check[Existing versioned recheck]
    Check -->|Newer observation| Store[Save result for that reference alone]
    Check -->|Stale or conflicting| Stop[Keep existing observation]
```

The local plan schedules no requests. An employer inventory is separate from
the evidence needed to confirm one of its vacancies against a BA reference.

## Directory employer · independent stops

```mermaid
flowchart TD
    Seed[Full observed name, place and website] --> Unique{Unique with no competing spelling?}
    Unique -->|No| Stop
    Unique -->|Yes| Bound[Current directory identity]
    Bound --> Policy{Existing rules permit this path?}
    Policy -->|No or unknown| Stop[Stop and retain prior inventory]
    Policy -->|Yes| Veto{Additional local veto?}
    Veto -->|Yes or ambiguous| Stop
    Veto -->|No| Read[Existing pinned HTTPS request and budgets]
    Read --> Check{Complete response without restrictions?}
    Check -->|No| Stop
    Check -->|Yes| Parse[Strict page and identity checks]
    Parse -->|Unresolved or blocked| Stop
    Parse -->|Verified| Inventory{Full comparable inventory in one observation?}
    Inventory -->|No| Partial[Keep baseline and suppress delta]
    Inventory -->|Yes| Diff[First snapshot or complete comparison]
```

The offline self-base comparison uses synthetic HTTP responses only. It adds
no route to the runtime graph.

### Registry observation and verification boundaries

```mermaid
flowchart LR
    Atlas[Regional organization observations] --> Import[Offline licence-separated import]
    Import --> Registry[Local evidence register]
    Sensors[BA, Census and directory observations] --> Pool[Versioned placement and lineage]
    Pool --> Registry
    Due[Oldest due recipes] --> Slots[Shared reservations, ten paced pairs at most]
    Discovery[New and delayed directory candidates] --> Slots
    Slots --> Directory[Fresh directory binding]
    Directory --> Gate[Reader policy and legal identity]
    Gate --> Choices[Allowed root links and corroborating imprint labels]
    Choices --> Model[Local index selection or fallback]
    Model --> Board[Verify portal and current board]
    Board --> Census[Bounded list fingerprints]
    Census --> Window[Prioritize only current links]
    Board --> Window
    Window --> Verify[Check up to five details]
    Census --> Classic
    Verify --> Recipe[Member recipe and inventory]
    Recipe --> Compare[Compare proof to version and prior observations]
    Registry --> Compare
    Compare --> Classic[Classic API]
```

### Isolated direct employer trial and independent day counts

```mermaid
flowchart TD
    Pool[Full read-only fixture pool] --> Identity[Exact legal identity and unique site]
    BA[Reciprocal BA profile, one publisher] --> History
    Places[Observed public organization records] --> History
    History[Reviewed disjoint origin histories] --> Identity
    Record[Separate legal record] --> Terms
    Identity --> Terms[Separate technical and per-resource review]
    Terms --> Fixture[Only controlled replies with existing member checks]
    Fixture --> Legal[Observed imprint and registration identity]
    Legal --> Board[Single observed same-host board]
    Board --> Detail[Current matching detail]
    Detail --> Receipt[Offline receipt only]
    Member[Existing daily directory check] --> Global[Exact pool audit]
    Member --> Local[Same-day member evidence]
    Global --> Counts[Separate Classic counts]
    Local --> Counts
```

No edge connects a trial receipt to a live reader, reservation or registration.
