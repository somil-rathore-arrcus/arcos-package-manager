# ARCoS Linux Update Verification Platform (APM): consolidated architecture

All architecture views in one place. Detail and evidence are in the numbered documents. Scope:
the application side. Jenkins, build/SIT execution, scheduled runs, CI/CD and notifications are
future integrations.

## 1. Context

```mermaid
flowchart LR
  eng["Linux engineers, track owners"] --> apm["APM (dashboard, API, CLI, worker)"]
  apm -->|"git over SSH: read, push only new branches when allowed"| gh[("GitHub: arrcus_rel, Arrcus/linux, package forks")]
  apm -->|"git / HTTPS read"| up[("Upstream: kernel.org linux-stable, project repositories")]
  apm -->|"HTTPS read"| deb[("Debian archive, salsa.debian.org, OSV.dev")]
  owners["Owners review and merge on GitHub"] --> gh
```

APM reads, analyses, prepares branches and records decisions. Merging happens outside APM.

## 2. Containers and processes

```mermaid
flowchart TB
  subgraph host["Team VM - Docker Compose (track worker: opt-in overlay, not deployed)"]
    app["app: uvicorn - FastAPI /api + React dashboard / (port 8080)"]
    wk["worker: apm automation worker"]
    out[("out/ files")]
    db[("SQLite state.db")]
    ws[("git workspaces and clones")]
  end
  app --> out & ws & db
  wk --> db & ws & out
```

## 3. Components

```mermaid
flowchart TB
  subgraph api["API layer (src/apm/api)"]
    r1["Package routes: catalog, upstream, comparison, patches, upstream_md, publish_status, reports, health"]
    r2["Track routes: /automation/*"]
  end
  subgraph pkg["Package workflow (src/apm/services, discovery, upstream, gitio, debian)"]
    d1["Manifest discovery"]
    d2["Upstream resolution + ancestry + content base"]
    d3["Comparison + patch-id + backport tiers"]
    d4["Criticality + security evidence"]
    d5["Preview + push-only cherry-pick"]
    d6["upstream.md publishing + ledger"]
  end
  subgraph trk["Release-track layer (src/apm/automation)"]
    t1["Track config (tracks.py)"]
    t2["Discovery (discovery.py)"]
    t3["Analysis (analysis.py)"]
    t4["Orchestrator: batch state machine"]
    t5["Approvals + auth"]
    t6["Git provider: apm/ branches only"]
    t7["StateStore (SQLite), redaction"]
    t8["Worker: leases, recovery"]
    t9["Out of scope: build, tests, QA, PR, notifications (mock)"]
  end
  r1 --> d1 & d2 & d3 & d4 & d5 & d6
  r2 --> t1 & t2 & t4 & t5 & t7
  t3 -->|"reuses"| d4
  t2 -->|"reuses patch-id"| d3
  t6 -->|"reuses GitWorkspace"| d5
  t8 --> t2 & t4
  t4 --> t5 & t6 & t7 & t9
```

## 4. Data flow: from upstream commit to prepared branch (track layer)

```mermaid
flowchart LR
  u["Upstream commit"] --> a["Analysed: priority, CVEs, relevance, duplicate status"]
  a -->|"CANDIDATE / NEEDS_REVIEW / DISCOVERED"| s["Selected into a batch (operator)"]
  a -->|"DUPLICATE / NOT_RELEVANT / RELEASE_MARKER"| x["Not proposed (visible, reviewable)"]
  s --> g1{"UPDATE_SELECTION approved?"}
  g1 -->|no| rej["Batch REJECTED"]
  g1 -->|yes| g2{"CHERRY_PICK approved?"}
  g2 -->|no| rej
  g2 -->|yes| wb["apm/track/component/batch-NNNN from the protected tip"]
  wb --> cp["cherry-pick -x each commit: APPLIED, CONFLICT (parked), EMPTY, ERROR"]
  cp --> rv["Human review of the branch (outside APM in phase 1)"]
```

## 5. RT3 and ST7 isolation

```mermaid
flowchart TB
  up[("linux-6.1.y")]
  up --> R["RT3: own updates, batches, approvals, clone, lease, apm/rt3/... branches"]
  up --> S["ST7: own updates, batches, approvals, clone, lease, apm/st7/... branches"]
  R -.->|"read only"| RP[("RT3 protected")]
  S -.->|"read only"| SP[("ST7 protected")]
```

Enforced by:
- config validation (no shared protected branch; protected branches never under `apm/`);
- unique keys per track;
- batch creation refusing mixed tracks;
- per-track owners;
- per-track leases and clones.

See [07](07-rt3-st7-track-management.md).

## 6. Batch state machine (application scope highlighted)

```mermaid
stateDiagram-v2
  [*] --> SELECTION_APPROVAL
  SELECTION_APPROVAL --> BRANCH_PREP: approved
  SELECTION_APPROVAL --> REJECTED: rejected
  BRANCH_PREP --> CHERRY_PICK: CHERRY_PICK approved, branch created
  BRANCH_PREP --> REJECTED: rejected
  CHERRY_PICK --> BLOCKED: conflict with on_conflict stop
  BLOCKED --> CHERRY_PICK: skip conflicts
  CHERRY_PICK --> BRANCH_PREP: rollback
  CHERRY_PICK --> OUT_OF_SCOPE: done (park leaves warnings)
  OUT_OF_SCOPE --> MERGE: build, tests, QA, PR, owner review (mock today)
  MERGE --> MERGE_APPROVED: MERGE approved
  MERGE_APPROVED --> MERGED: a person merges and records it
  SELECTION_APPROVAL --> CANCELLED: cancel
  BRANCH_PREP --> CANCELLED: cancel
  CHERRY_PICK --> CANCELLED: cancel
```

The diagram combines the batch's current stage (`SELECTION_APPROVAL`, `BRANCH_PREP`,
`CHERRY_PICK`, `MERGE`) with its status (`BLOCKED`, `REJECTED`, `CANCELLED`, `MERGE_APPROVED`,
`MERGED`). `OUT_OF_SCOPE` stands for the stages BUILD, TESTING, QA, PR_PREPARATION and OWNER_REVIEW. They
are present as mock-only scaffolding. Phase 1 proposes ending the application workflow after
CHERRY_PICK plus human review ([16](16-implementation-status-and-roadmap.md)).

## 7. Package workflow sequence (deployed)

```mermaid
sequenceDiagram
  participant E as Engineer
  participant UI as Dashboard (#/packages)
  participant API as API
  participant G as Git workspace
  E->>UI: pick release, package, branch
  UI->>API: GET /upstream/{package}
  API-->>UI: VERIFIED upstream + evidence
  E->>UI: Compare
  UI->>API: POST /comparison
  API->>G: fetch both sides, merge-base, rev-list, patch-id
  API-->>UI: missing / backported / ARCoS-only + criticality
  E->>UI: select commits, Preview
  UI->>API: POST /patches/preview
  API->>G: throwaway workspace, cherry-pick -x until first conflict
  API-->>UI: CLEAN or CONFLICT, base_sha
  E->>UI: Cherry-pick (push only if allowed)
  UI->>API: POST /patches/cherry-pick (expected_base_sha)
  API->>G: new branch upstream/pkg/ts, push never forced
  API-->>UI: branch + compare link (a person opens the PR)
```

## 8. Persistence

| Layer | Store | Main content |
|---|---|---|
| Package workflow | Files in `out/` | Catalogue, mapping, comparison snapshots, content-base approvals, publish plans and ledgers, reports |
| Track layer | SQLite `out/automation/state.db` | tracks, runs, updates, batches, batch_items, stage_runs, approvals, logs, audit, locks, idempotency, workers (plus out-of-scope tables) |

See [10](10-data-model-and-state-management.md) for the schema and ER diagram.
