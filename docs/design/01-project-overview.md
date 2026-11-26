# 01 · Project overview

## Purpose

The ARCoS Linux Update Verification Platform (APM) helps Linux engineers decide which upstream
Linux kernel and Debian package changes an ARCoS release should take. It then helps them prepare
those changes safely, for each release track independently.

## The problem

ARCoS ships a Linux kernel and a set of Debian-derived packages for each Debian release. The set is
read at run time from the `arrcus_rel` manifest's `.gitmodules`. Each one is an Arrcus fork.
Upstream keeps fixing bugs and vulnerabilities; the forks fall behind:

| Fact | Evidence |
|---|---|
| RT3 runs kernel 6.1.55; ST7 runs 6.1.164; both follow `linux-6.1.y` | Earlier read-only investigation (`~/apm-analysis/findings/rt3-st7.md`) |
| `linux-6.1.y` was at 6.1.192 on 2026-11-06: RT3 is about 27,015 commits behind, ST7 about 9,187 | Same, counted with `git rev-list` |
| Only 71 (RT3 gap) and 17 (ST7 gap) of those commits mention a CVE id | Same |
| Package forks often have no shared history with any upstream, so "what is the upstream?" is itself a question | `src/apm/services/content_base_service.py`, `docs/upstream-resolution.md` |

Without tooling, an engineer must:
- find the real upstream;
- list what is missing;
- spot which missing commits are security or stability fixes;
- notice fixes that were already backported under a different hash, or the same fix gets applied twice;
- apply fixes without disturbing the release branch;
- keep a record of who decided what.

## Objectives

| # | Objective | How APM addresses it |
|---|---|---|
| O1 | Discover upstream updates | Package discovery from the `arrcus_rel` manifest. Upstream resolution with git proof. Per-track commit discovery |
| O2 | Identify security and stability fixes | Evidence-only criticality: CVE ids, advisories, `Cc: stable`, `Fixes:`, Debian security patches, OSV |
| O3 | Detect patches already applied | `git patch-id --stable` equivalence, plus "commit X upstream" / "cherry picked from" references |
| O4 | Avoid duplicate applications | Unique records per track and commit. An update cannot be in two open batches. An empty cherry-pick is recorded, not committed |
| O5 | Manage RT3 and ST7 independently | One configuration entry per track. Separate batches, branches, approvals and history |
| O6 | Review and approve changes | Human approval gates with owner lists and an audit trail |
| O7 | Prepare safe working branches | New branches only (`apm/...` or `upstream/<package>/...`). Protected branches are never written |
| O8 | Track cherry-pick results and conflicts | Per-commit result (applied, conflict with file list, empty, error), stored and shown |
| O9 | Visibility into update status | Dashboard, API, reports, logs and audit |

## Expected benefits

- **Less manual searching:** commits arrive classified, with the reason for each classification.
- **Fewer double applications:** fixes already present under another hash are flagged.
- **Every change goes through a human decision,** and the record shows who made it and when.
- **Release branches are untouched until owners merge** through their normal review process.

## What APM does not do

- **It does not guarantee a fix is correct or that a release is secure.** It reports evidence. "No CVE found" means no evidence, not "safe".
- **It does not merge, and does not open pull requests** in the deployed version. In the new layer, a mock PR provider exists and the real GitHub provider is off.
- **In this phase it does not build, test or notify.** Those are future integrations; see [16](16-implementation-status-and-roadmap.md).

## Users

| User | Uses APM to |
|---|---|
| Linux engineer | Discover, analyse, select, prepare branches, resolve conflicts |
| Track owner / approver | Approve selections and working branches; record review outcomes |
| Manager | See status per track and what is blocked |

## Scope of this design

**In scope:**
- application architecture, frontend and backend;
- discovery and analysis;
- RT3/ST7 handling;
- approvals;
- Git and cherry-pick preparation;
- state;
- CLI;
- security, deployment and tests.

**Out of scope:** Jenkins, automated build and SIT execution, scheduled runs, CI/CD orchestration
and notifications. These are described only as future integrations.
