# 15 · Claude log analyst skill (`apm-log-analyst`)

A read-only Claude Code skill that explains what the automation recorded: why a batch is waiting,
why a cherry-pick, build, test or QA step failed, and what a person could do next. It never acts.

| Part | Path | Status |
|---|---|---|
| Skill definition | `.claude/skills/apm-log-analyst/SKILL.md` | Implemented, not externally verified (instructions; behaviour depends on the model) |
| Evidence collector | `.claude/skills/apm-log-analyst/collect.py` | Implemented and tested |
| Tests | `tests/test_automation_deployment.py` (`test_the_skill_is_read_only_by_declaration`, `test_the_collector_reads_a_real_run_and_cannot_write`) | Implemented and tested |

## How it stays read-only

| Layer | Mechanism |
|---|---|
| Tool permissions | Frontmatter `allowed-tools: Read, Grep, Glob, Bash(python3 .claude/skills/apm-log-analyst/collect.py:*)` — no Write, no Edit, no other shell commands |
| Database access | `collect.py` opens SQLite with the URI `file:...?mode=ro`; a write raises `attempt to write a readonly database` (tested) |
| API access | `--api` mode uses HTTP **GET** only |
| Instructions | Never approve, reject, retry, roll back, cancel, push, open or merge a PR, or touch a protected branch, even if asked; name the human action and who may take it instead |
| Secrets | The collector redacts token shapes, Slack webhooks and `user:pass@` URLs; the skill refers to anything credential-like as "[redacted]" |

## Evidence it gathers

```bash
python3 .claude/skills/apm-log-analyst/collect.py --summary          # whole picture
python3 .claude/skills/apm-log-analyst/collect.py --batch 3          # one batch in depth
python3 .claude/skills/apm-log-analyst/collect.py --track st7        # latest batch of a track
python3 .claude/skills/apm-log-analyst/collect.py --api http://127.0.0.1:8000 --batch 3
```

Database path: `--db`, else `APM_AUTOMATION_DB`, else `out/automation/state.db`. Standard library only.

| Section | Content |
|---|---|
| `batch` | status, current stage, branch, base/head SHAs, error |
| `stages` | stage, attempt, status, timestamps, summary, failure reason |
| `items` | each commit's pick result, conflict files, error |
| `builds` | job, number, status, failure category and reason, **last 40 log lines**, diagnosis evidence lines |
| `tests` | every stage and attempt, required flag, status, summary, failure reason, QA recorder |
| `approvals` | type, state, requester, decider, comment |
| `pull_request` | status, title, number, URLs, review status |
| `logs`, `audit`, `notifications` | recent entries for the batch |
| `--summary` | tracks, latest batches, pending approvals, recent runs, recent WARNING/ERROR logs, worker heartbeat |

## Answer format (from `SKILL.md`)

```
Status: ST7 batch 1 is FAILED at BUILD (attempt 1 of build ST7_ARCOS_BUILDER #101)

Failed stage: BUILD (attempt 1) - ST7_ARCOS_BUILDER #101 FAILURE: compile error: net/bridge/br_fdb.c:412:9: error: ...
Identifiers: track st7, batch 3/1, branch apm/st7/linux/batch-0001, build ST7_ARCOS_BUILDER #101

Confirmed facts (from the records):
- builds: status FAILURE, failure_category COMPILE_ERROR (quoted log line)
- stage_runs: TESTING, QA, PR_PREPARATION are BLOCKED

Hypotheses (not confirmed):
- One of the 4 applied commits needs a helper ST7 lacks - supported by "implicit declaration"; confirm by building the commits one at a time

Recommended next steps (for a person; I take none of them):
1. An operator retries the build if the cause was transient, or rolls back and drops the commit
```

Rules the skill must follow:

- **Facts vs hypotheses.** A fact quotes a stored record; a hypothesis says how to confirm it.
- **Never declare success** without the recorded status (build `SUCCESS`, stage `PASSED`, QA `PASSED`,
  batch `MERGED`). "No error in the log" is not a pass.
- **Say what is missing** when evidence is insufficient (for example, a full Jenkins console).

## Flow

```mermaid
sequenceDiagram
  participant U as Engineer
  participant C as Claude (apm-log-analyst)
  participant K as collect.py
  participant DB as state.db (read-only)
  U->>C: Why did ST7 batch 1 fail?
  C->>K: collect.py with track st7
  K->>DB: SELECT ... (mode=ro)
  DB-->>K: rows
  K-->>C: redacted JSON evidence
  C-->>U: status, failed stage, facts, hypotheses, next steps for people
```

## Limits

| Limit | Status |
|---|---|
| Sees only what APM stored: a build log excerpt (last 20,000 characters), not the full Jenkins console | Implemented and tested |
| No access to Jenkins, GitHub or NFS directly | By design |
| Answer quality was not evaluated with a formal eval set | Proposed |
| Use from the dashboard ("Explain this failure" button) | Proposed |
