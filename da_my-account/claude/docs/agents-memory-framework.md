# Agents Memory framework (design)

Status: design, 2026-12-12. Nothing in this document is built. Every part P1..P9 below is "designed, not built".
Ticket: #2098 in cloud-me-pvt-tasks (session 0172rQF2sCRHaeMtr1E7pzQ8). Builds on #556 (oci-apps agents use the memory system), #546 (by-repo layout) and #881 (decisions engine).
Evidence tags: **[read]** read in a file during this design, **[inferred]** concluded from what was read, **[proposal]** new design.

## 1. Summary

One memory model for the whole agent fleet. Today only Claude Code has a written memory rule, and two layouts for it are alive at once. The design keeps what is measured and working (a small index that is always loaded, entries read on demand, entries outside the auto-loaded directory) and adds five things: a declared schema with scopes and types, one generated index per consumer profile, one write path with provenance and a ledger, a lifecycle (supersede, expire, dispute, archive; nothing is ever deleted), and an audit page.

Principles, in priority order:

1. Nothing is lost. Entries are never deleted or blanked; superseded and expired entries are archived and stay readable. Migration is additive and proven by a parity test (rule 16).
2. The index is paid for on every session, so it is generated, capped and measured. Entries are paid for only when read.
3. One declaration. The schema, scopes, types, budgets and writer permissions live in one file in `0_claude-sot/`; every consumer (hooks, the oci-apps nix module, the UI) is rendered from it, never retyped per container.
4. Data and rules are separate. Rules and tooling flow from `0_claude-sot/` to mirrors through `deploy-all.sh`. Data stays in one private repo and is never mirrored into other repos.
5. The owner's corrections win. Decisions stay with the agent by default (rule 4), so writes are not blocked on approval; instead every write is attributable, reversible and reviewable on the audit page.
6. No secrets, no verbatim owner quotes, in any entry.

## 2. Research: what exists today

### 2.1 Agents and how each stores and recalls memory

| Agent / surface | Memory today | Recall today | Evidence |
|---|---|---|---|
| Claude Code, local machines (desktop, termux) | `~/.claude/projects/<slug>/memory/MEMORY.md` (index) and `memory-entries/` are symlinks into the private repo cloud-me-pvt-my-ai, `4___ASSETS___/4.3.Memory/home-diego/` and `4.3.Memory/<repo>/<child>/<type>_<name>.md`. About 170 entries. Layout guard `check-memory-layout.sh` (rule M6 rejects a real `memory-entries/<type>/` directory). | MEMORY.md auto-loaded; entries read on demand with Read. Measured 2026-07-30: any subfolder under `memory/` is auto-loaded (about 4.5k to 87k tokens). | [read] plugin fragment `memory-system.md`, `agent-memory.nix`, my-ai `layout.json` |
| Claude Code, cloud sessions | No plugin install; rules and hooks arrive as repo mirrors (`.claude/skills/c3-infra`, `.claude/hooks/c3`). The private memory repo is not part of the checkout. | Not stated anywhere I read; cloud sessions most likely start with no memory index. | [read] SKILL.md Delivery; the absence is [inferred] |
| Claude Code subagents (`0_claude-sot/agents`: build, explore, general-purpose, infra, ops, review) | No memory declaration in any definition. All pin sonnet and medium effort; lean types list no MCP server; start budget 20k tokens (rule 13). | They inherit whatever the parent project context loads; no hand-back channel for memory exists. | [read] agents/*.md, rules/agents.md; inheritance [inferred] |
| oci-apps `my-ai_claude-api` (user-ai_cloudy-ai-claude-api), dispatched `claude -p` | `AGENT_MEMORY_DIR` etc. from `_shared/agent-memory.nix` (one declaration published by engine.nix to every container that mounts the git tree). | SessionStart hook `a-context-inject-memory.sh` cats the index; absence is announced loudly ("running WITHOUT memory"). | [read] |
| oci-apps goose and hermes (served by cloudy-ai-agents-api, `AGENT_MEMORY_BRIEFING`) | Same store, mounted. No session hook and no CLAUDE.md. | A system-prompt briefing gives the pointer to the index, not its content; the agent reads with file tools. A warning is logged if the briefing is unset. Hermes also advertises its own native persistent memory; where it keeps it was not read. | [read] server.mjs, hermes-agent service page; native store [inferred, unverified] |
| Other `user-ai_*` containers (openclaw, antigravity, db-agent) | Not read. | Unknown. | [read] directory names only; P1 inventories them |
| cloudy-ai-memory-api (oci-apps, mesh, port 3108) | Central SQLite store of Claude Code session transcripts so a session can resume on another device. Not curated memory. | push / list / fetch. | [read] build.json |
| my-ai repo `a_sessions/<instance>/` | Transcripts, file history, history.jsonl; `~/.claude/tasks` links to the backlog through it. | Resume tooling (`check-session-resume.sh`). | [read] repo registry doc, ticket #556 |
| c3-bot relay (Telegram inbox) | Not memory. Lease, cursor and pending-message files in `~/.claude` are per-host ephemeral state. | Hook polls and injects new owner messages. | [read] rules/relay-inbox.md |
| Decisions engine (#881, libs:decisions-engine, Jev) | Stateless calibrated scoring through the OpenRouter Decisions API; per-use consent, budget, redaction, journal to OpenObserve. Not an on-device model. | None needed; it never stores or recalls context. | [read] ticket #881, jev-fleet-usage spec |
| Android apps | No on-device LLM was found in the files I searched; the apps use the decisions engine and fleet chat APIs. Phones reach private data through cloud-me-api / the mesh gateway. | n/a | [read] searches; absence [inferred] |
| Backlog (cloud-me-pvt-tasks) | The shared task ledger: tickets are JSON files per session id, built by `build.js`, guarded by hooks; session start injects the open-ticket index. | Index at session start; ticket files on demand. | [read] rules/backlog.md |

### 2.2 Findings that shape the design

- **Two layouts are alive.** The plugin fragment (SoT, `memory-system-cloud-ai-plugin`) still teaches `memory-entries/<type>/<name>.md`. The real store since #546 (2026-09-24) is `4.3.Memory/<repo>/<child>/<type>_<name>.md`, where `<type>` is only a file-name prefix, and a real by-type directory fails the guard (M6). `agent-memory.nix` teaches the by-repo form; ticket #556 was flagged on 2026-09-24 as contradicting #546. The design makes by-repo the S1 axis and type a front-matter field plus prefix, and rewrites the plugin fragment (P1).
- **Path drift.** `0_registry/repos.json` still says the state repo holds `b_projects/` and `a_sessions/`; `layout.json` says curated memory moved to `4___ASSETS___/4.3.Memory` (#541, 2026-10-21). The archived repo My-ai-memory is not a source. Registry text to be corrected through `projects-repos.json` (P1).
- **Repo names in `layout.json` are pre-rename** (cloud-infra, cloud-u-android, ...). The parity test must map renamed repos through `renamed_from` in the registry [inferred need].
- **Containers hold no GitHub token by design** (hermes harvested one from a gateway environment; ticket #439 treats that as a sealed-shell defect). So a container write path cannot rely on a token in the agent shell.
- **Memory must not duplicate the ledger.** Ticket state lives only in the backlog; memory entries reference ticket ids.
- **Owner wording appears in some tickets** (ticket text quotes the owner). The migration lints entries for the same pattern and flags, never rewrites silently.

## 3. Scopes and types

Scopes (who the memory is about / who may need it):

| Scope | Meaning | Example content |
|---|---|---|
| S0 owner | Facts and standing preferences about the owner and global working rules | working style, publication rule, hard rules not already in c3-infra |
| S1 repo / project | One folder per repo and child (today's by-repo layout, `_repo` for whole repo) | build quirks, ticket outcomes, layout facts |
| S2 agent-role | What one role or runtime must know about itself | hermes sealed-shell constraints, goose tool limits, review-agent refutation habits |
| S3 session | Ephemeral working notes of one session and its subagents; never auto-promoted | scratch, proposals not yet merged |
| S4 shared (cross-agent) | Facts every agent needs that belong to no repo | fleet topology, decision log, hand-off board |

Types (front-matter `type`, also the file-name prefix):

| Type | Holds | Default expiry |
|---|---|---|
| feedback | Rules the owner gave or corrected (paraphrased) | none; superseded only by a newer owner statement |
| project | Current state of a project or repo | review after 90 days (proposal) |
| reference | Where things are, how to reach them (no secrets) | review after 180 days (proposal) |
| user | Owner profile and preferences | none |
| decision (new) | Episodic: a decision, the reason, the ticket and commit; also episodes worth reusing | none; archived when superseded |

`decision` is the only new type. The four existing types, prefixes and the by-repo path are unchanged.

## 4. Architecture

```
cloud-me-pvt-my-ai  (DATA, private; the only copy of entries)
  4___ASSETS___/4.3.Memory/
    OWNER-RULES.md                       existing, kept
    home-diego/                          one HOME per consumer profile (today: one)
      memory/MEMORY.md                   GENERATED index, the ONLY file under memory/
      memory-entries/<repo> -> ../../<repo>   existing relative-symlink view
    <repo>/<child>/<type>_<name>.md      S1 entries (existing, ~170)
    _owner/ _roles/<role>/ _shared/      S0, S2, S4 entries (new folders, underscore = not a repo)
    _ledger/YYYY-MM.jsonl                append-only audit ledger (new)
    _index/entries.json                  GENERATED lookup (frontmatter, tokens), never loaded into context
  a___SESSIONS___/a_sessions/<instance>/ transcripts + S3 scratch/<tag>/ (existing + new scratch)

_git-repos-master/0_claude-sot/  (RULES + TOOLING, source; mirrors generated)
  agents-memory/memory.schema.json       THE declaration: scopes, types, budgets, writer matrix, expiry
  agents-memory/am                       CLI: add | index | recall | supersede | lint | parity
  agents-memory/hooks/                   SessionStart briefing, Stop sync (modelled on backlog hooks)
  cloud-marketplace/memory-system-cloud-ai-plugin   fragment rewritten from the schema
  docs/agents-memory-framework.{html,md}  this document
        |  deploy-all.sh renders -->  every repo: .claude/{skills,hooks/c3,agents,settings.json}   (rules only, no data)

cloudy-u-containers  (consumers rendered from the schema)
  _shared/agent-memory.nix               reads memory.schema.json instead of retyping paths/types
  infra-ai_am-api (new, mesh-only)       SINGLE WRITER + read API: GET /index /entry /recall, POST /entry (bearer, mesh first)
  user-ai_cloudy-ai-claude-api | hermes-agent | goose (cloudy-ai-agents-api)   read index; write only through am-api
  infra-obs_dagu  ops_memory-lifecycle   nightly dedupe / expiry / contradiction sweep
  cgc / cloudy-ai-embeddings-api         optional semantic index over entries (opt-in)

UI: Cloud C3 console "Memory" page (reads am-api over the mesh; public c3-pvt bearer fallback)
```

Why the data repo and the tooling are separate: the SoT rule makes `0_claude-sot` the origin of every rule, hook and generated mirror; copying private memory into about every repo would publish it to public repos and multiply drift. Rules are mirrored; data is read through the mesh.

## 5. Scopes x types x store x reader x writer

| Scope | Type | Store (path under 4.3.Memory) | Reader | Writer | Review |
|---|---|---|---|---|---|
| S0 owner | user | `_owner/user_<name>.md` | all agents (index line) | main session only, from owner statements, paraphrased | owner sweep on the audit page |
| S0 owner | feedback | `_owner/feedback_<name>.md` | all agents (index line) | main session; owner corrections supersede at once | none blocking; ledger |
| S1 repo | project / reference / feedback / decision | `<repo>/<child>/<type>_<name>.md` | agents working in that repo (view includes it); others on demand | main session of that repo, orchestrator on subagent hand-back, container agents through am-api | ledger; stale sweep |
| S2 role | feedback / reference | `_roles/<role>/<type>_<name>.md` | agents of that role (role view) | the role itself through am-api, or the orchestrator | owner sweep (agent-written role rules are not trusted blindly) |
| S3 session | any | `a_sessions/<instance>/scratch/<tag>/` | the session and its subagents | any subagent (its own file), orchestrator (merge) | none; not indexed; promoted only by `am add` |
| S4 shared | reference / decision | `_shared/<type>_<name>.md` | all agents (index line) | orchestrator or container agent through am-api | ledger; contradiction sweep |

Rule of thumb: a subagent never writes S0, S1, S2 or S4 itself; it writes S3 and proposes.

## 6. Entry format and provenance

One Markdown file per entry. Front matter (existing fields `name`, `description`, `type` are kept; the rest is additive with defaults so old entries stay valid):

```
name, description (the one-line hook shown in the index), type
scope: S0|S1|S2|S4, repo, child, role
created, updated (ISO timestamps), review_after, expires
status: active | superseded | stale | disputed | archived
supersedes: [entry ids], superseded_by
author: <runtime>/<role> and session tag (first 6 characters, as in rules/relay-inbox.md)
source: ticket id, commit, or "owner-session"
owner_confirmed: true|false
tags: [..]
```

Body rules: neutral third-person prose, never a verbatim owner quote, never a secret value (names of secret files and variables are fine). `am lint` enforces both: the secret scan reuses the patterns of the `no-secrets-commit` hook and gitleaks; the quote check flags attribution-plus-quotation patterns for review rather than rejecting.

## 7. Write rules

1. Single write path: `am add|supersede` (local machines, committing to the memory repo with rebase-retry) or `POST /entry` on am-api (containers, cloud sessions, phone). The am-api is the only committer for remote clients, so there is no per-container token and no git conflict storm. [proposal; fits ticket #439]
2. Who: the main session writes S0/S1; the orchestrator writes on behalf of subagents; container agents write S1/S2/S4 through am-api; subagents write S3 only.
3. Consent: no blocking approval (rule 4). Safeguards instead: provenance on every write, the ledger, the audit page review queue, and rollback by git. Owner-stated content is flagged `owner_confirmed: true` and always wins on conflict.
4. Never: secrets, tokens, verbatim owner quotes, personal data beyond the user profile, copies of ticket state, transcripts.
5. Every write updates `updated`, appends a ledger line (ts, op, entry id, author, session tag, ticket, content hash before/after) and regenerates the index in the same commit.
6. Hand-editing `MEMORY.md` is banned; it is generated. (Today agents append index lines by hand, which is how drift and duplicates arise [inferred].)

## 8. Read and recall rules

1. Index first. Each consumer profile has one generated index (a HOME): S0 and S4 lines, plus the S1 lines of the repo in the profile, plus role lines. One line per entry: title, hook, relative pointer. Entries are never listed by content.
2. Budgets (all [proposal], to be measured in P3 with a probe):

| Consumer | Index cap | Entry reads per task |
|---|---|---|
| Claude Code interactive (local, cloud) | 6k tokens hard cap; today's measured baseline is about 4.5k | up to 5 |
| Lean subagent (build, explore, general-purpose, review) | 1.5k tokens, role + repo view, so the 20k start budget holds | up to 2, only if the brief names them |
| ops / infra subagents | 1.5k tokens (their MCP schemas already cost about 45k) | up to 2 |
| goose / hermes / claude-api containers | pointer briefing as today, plus `recall` | up to 5 |
| Phone / UI | no index; search and detail on demand | n/a |

3. `memory/` holds only `MEMORY.md`; entries stay outside it (measured blowup). The guard M6 stays and gains a budget check.
4. Recall tiers: (a) index scan in context; (b) `am recall <query>` / `GET /recall`: lexical search over `_index/entries.json` (description, tags, repo), returns pointers and hooks, never bodies; (c) optional semantic recall, section 11.
5. Entries marked `superseded`, `archived` or `disputed` are not in the index; `stale` entries stay with a `[stale]` marker so the reader knows to verify.

## 9. Lifecycle

| Event | Rule |
|---|---|
| Duplicate | On write, `am` compares scope+repo+child+slug and the description (lexical; semantic if enabled). A hit turns an add into an update (merge): `updated` moves, body is merged, history stays in git. |
| Supersede | New entry carries `supersedes`; the old one becomes `superseded`, leaves the index, stays on disk and in the audit view. |
| Expiry | `review_after` passes: entry becomes `stale` (marked in the index). 60 days later without a refresh it is `archived`. Never deleted. |
| Contradiction | The lifecycle sweep finds entries with the same key and opposing claims; both become `disputed` unless one is `owner_confirmed`. Precedence: owner correction, then newer, then older. An agent entry never overrides an owner-confirmed one. |
| Owner correction | Always supersedes immediately, regardless of age or author. |
| Rollback | A bad write is reverted from the audit page (a superseding write that restores the previous body); git keeps both. |

## 10. Sync

- Machines: git is the sync layer. SessionStart pulls (fast-forward only) and Stop commits and pushes the memory repo, modelled on `backlog-session-start.sh` and `backlog-stop-push.sh` (push main, never force). Existing symlinks into the repo stay.
- Cloud sessions: no home and no private repo. They read the generated index and entries through am-api (public c3-pvt route with the fleet bearer from the cloud environment's own secrets, mesh first where reachable) via a SessionStart hook mirrored by `deploy-all.sh`; they write only through am-api. The hook always exits 0 and says loudly when memory is unreachable, like the container hook does today.
- Containers: the existing shared git-tree mount stays for reads (path declared once in `agent-memory.nix`); writes go to am-api so no agent shell holds a credential.
- Phone: read and search only in the first version, through am-api behind the existing mesh gateway; capture (propose) is an open question.
- Conflicts: markdown entries are one file each, so merges are rare; the generated index and `_index` are regenerated after any merge, never hand-merged.

## 11. Optional semantic index

`cloudy-ai-embeddings-api` and the cgc graph services (cloud-me-cgc-pvt-graph-api for private repos) already exist [read]. The proposal indexes only `4.3.Memory/**` entries (description plus first lines, status active), excluding anything marked `sensitivity: private`, and exposes it as `GET /recall?mode=semantic`. It is opt-in per consumer, and the result is the same pointer list as lexical recall. Embedding stays on the owner's own fleet service; no third-party egress without a decision (open question 5). The a_commits tree is already excluded from indexing and stays so.

## 12. Parallel subagents: share and hand back

1. Brief: the orchestrator passes the 1 to 3 relevant entry pointers (not content) in the subagent's brief; the subagent reads them. This keeps lean agents under 20k.
2. Share during a run: files under `a_sessions/<instance>/scratch/<tag>/` in the one shared checkout (rule: one checkout per repo). Agents may use SendMessage for pointers.
3. Hand back: the final report ends with a fenced block `MEMORY-PROPOSALS` listing, per proposal: scope, repo/child, type, hook line, body, source. Nothing else in the report is memory.
4. Merge: the orchestrator dedupes proposals against the index, runs `am lint`, writes accepted ones with `author` set to the subagent role and session tag, and drops the rest into the ledger as `rejected` with a reason.
5. Containers dispatched as agents follow the same protocol over am-api (`POST /entry` with `status: proposed` is allowed; the orchestrator promotes).

## 13. Audit and observability

- The ledger (`_ledger/YYYY-MM.jsonl`) records every add, update, supersede, archive, reject and rollback with author, session tag, ticket, source and hashes. It is append-only and checked by the guard (no line removed).
- UI: a **Memory** page in the Cloud C3 console (the Cloud C3 console is served at `/cloudy-c3/` by cloudy-h-webapps-desk [read: registry text]; the page host is [inferred]). Cloud Me is the alternative (open question 7). Reuse the dark operations palette used by the repo's own HTML (bg `#0b0f14`, panel `#10161d`, line `#243040`, accent `#3daee9`, warn `#e5c07b`, danger `#ed5565`), dense tables, filters and detail drawers. Tabs:
  1. Entries: table with scope, type, repo/child, status, author, updated, age, source ticket; filter by every column, free-text search, sort, saved views; row detail with body, front matter, history diff, backlinks to tickets and commits, rollback.
  2. Ledger: who remembered what and when, filter by author runtime, role, session tag, op.
  3. Review queue: proposed, disputed, stale, owner-sweep items with accept, supersede, archive.
  4. Health: per-consumer index size against its cap (token gauges), orphan pointers, entries missing from the index, duplicate candidates, lint findings, parity status, last sync per machine.
  5. Declarations: the rendered schema, so the owner sees the rules the agents obey.
- Because the data lives in files, the page shows nothing the files do not contain, and the status gauges come from real measurements (index tokens measured, sync state from real commits), not proxies.

## 14. Security

- Entries never hold secrets; `am lint` and CI gitleaks enforce it. A leak found later is handled as in rules/security.md (rotate, then supersede the entry; history rewrite is an owner call).
- Encryption at rest: the memory repo is private. Secrets files elsewhere are sops-encrypted per the vault rules; memory has none, so plaintext in the private repo matches the current store. A `sensitivity: private` tier encrypted with sops/age for personal facts is an option (open question 4).
- Mesh first: am-api answers on a mesh name in the mesh namespace (for example `am-api.mesh.diegonmarcos.com`, never a public TLD) with the public c3-pvt bearer route as fallback (rules/addressing.md). Exposure is WG-only unless listed on the explicit public allowlist, which am-api will not be on; the c3-pvt path needs the fleet bearer. No token in a URL, none on a command line.
- Least privilege: read scope and write scope are separate bearers (as the relay's read token is); containers get the write bearer through their own environment, never inside an agent tool shell (ticket #439 lesson).
- Role isolation: S2 role entries are readable only by that role's view; an untrusted runtime cannot write S0.
- The vault is never put behind an edge gate its client cannot satisfy; am-api has no vault client, so this is not touched.

## 15. Migration from the current layout (no entry lost)

Current state [read]: one HOME (`home-diego`), `MEMORY.md` of about 170 pointer lines, about 170 entries in `4.3.Memory/<repo>/<child>/`, `OWNER-RULES.md`, layout guard M6, the plugin fragment (by-type text), `agent-memory.nix` (by-repo text).

Steps (all additive):
1. Snapshot: tag the memory repo and write `parity-before.json` listing every entry path, sha256, front matter keys, every index line and every `OWNER-RULES.md` rule line.
2. Add front-matter fields with defaults; the body is byte-identical. Unknown existing front-matter keys are preserved verbatim.
3. Generate the index with `am index`; hand-written hooks in the old index lines are carried into `description` where an entry lacks one.
4. Nothing moves in S1. New folders `_owner`, `_roles`, `_shared`, `_ledger`, `_index` are added; the guard learns them.
5. Rewrite the plugin fragment from the schema; teach `agent-memory.nix` to read the schema; fix the registry text.
6. Parity test (`am parity before after`, run in CI of the memory repo and in `test-claude-sot.sh`): (a) every old entry path exists; (b) body hash equal; (c) every old front-matter key and value present; (d) every old index line has a counterpart (same pointer, same hook text in `description`); (e) `OWNER-RULES.md` unchanged or only appended; (f) no entry count decrease; (g) index tokens at or under the cap; (h) M6 still green. Any failure blocks the push.
7. Cutover: containers and local profiles switch to the generated index in one `deploy-all.sh` run (`--check` exit 0), then the old fragment text is removed from the SoT in the same commit.

## 16. Phased rollout

All parts: designed, not built.

| Part | Content | Done-criterion (visible where the owner checks) |
|---|---|---|
| P1 | Inventory and declaration: `memory.schema.json`, inventory of every place naming a memory path (including `user-ai_*` containers and Hermes native memory), plugin fragment and registry text corrected | Ticket lists the inventory with commits; `test-claude-sot.sh` and `deploy-all.sh --check` green; the plugin fragment states one layout |
| P2 | `am` CLI, front-matter migration, generated index, parity test | Parity test green in the memory repo CI; ticket shows before/after entry counts equal and index tokens against the cap |
| P3 | Read path: per-profile views, budgets, hook for local and cloud sessions, lean-agent briefings | A probe shows lean agents under 20k and interactive index under the cap, recorded on the ticket |
| P4 | Write path: am-api (single writer, mesh), secret and quote lint, ledger, container wiring from the schema (claude-api, goose, hermes) | A fresh oci-apps agent writes an entry that appears in the ledger and the index, and preload does not grow by the entry size (this is #556's DoD 3, now through the schema) |
| P5 | Lifecycle: dagu job for dedupe, expiry, contradictions, supersede | Dagu run visible in the ops console; a seeded contradiction becomes `disputed` |
| P6 | Audit UI: Memory page (entries, ledger, review queue, health, declarations) | The page is open in the C3 console with live data and field-parity against the files |
| P7 | Optional semantic recall through the embeddings and cgc services | `recall?mode=semantic` returns pointers; opt-in flag per consumer |
| P8 | Phone and cloud-session access (read and search; capture if approved) | Cloud session recalls an entry through am-api; phone check stays pending until the owner confirms (rule 9) |
| P9 | Cutover and cleanup: old text removed, mirrors regenerated, session-end sync hook | `deploy-all.sh --check` exit 0 across `mirror-repos.txt`; parity test green after cutover |

Order: P1, P2, P3, P4 first (they replace #556's open follow-up); P5 to P9 after. Each part is a ticket line and is reported as shipped only when its criterion is visible.

## 17. Risks

- The generated index can hide an entry if a hook line is poor; the health tab flags entries whose description is empty or over a length cap.
- Single-writer am-api is a single point of failure for remote writes; clients queue proposals under S3 and retry. Local machines keep working through git.
- Hermes native memory may overlap this store; P1 decides whether it is read-only mirrored or left alone.

## 18. Open questions for the owner

1. Confirm the S1 axis: by repo with type as a prefix (as landed by #546), and retire the by-type text in the plugin fragment and ticket #556's wording.
2. Trust tier for container agents (hermes, goose, openclaw): may they write directly as `active`, or only as `proposed` until the orchestrator or an owner sweep promotes them?
3. Single-writer service am-api for all remote writes (no credential in any agent shell), or a scoped deploy key per container?
4. Is plaintext in the private memory repo acceptable for the owner profile (`user` entries), or should a sops/age-encrypted tier exist for them?
5. Semantic index: confirm it stays on the fleet's own embeddings service with no third-party egress.
6. Expiry defaults: 90 days for project state and 180 for reference, then archive after 60 more days; confirm or change.
7. Where the Memory page lives: Cloud C3 console (proposed) or Cloud Me.
8. Phone: read-only, or may the owner capture a `feedback`/`user` entry by voice or text from the phone?
