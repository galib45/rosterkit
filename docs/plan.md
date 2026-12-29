# Rosterkit plan

Two planned features, in the order they should be built:

1. **Plan A: cloud storage and sync**, so one project can be edited from several devices.
2. **Plan B: rule simplification**, merging redundant rules.

Neither is implemented. This file records the research, the recommended design, the phases and the open
decisions. For how the app works today, read [DEVELOPERS.md](DEVELOPERS.md).

---

## Plan A: cloud storage and sync

### A.1 Goal, non-goals

**Goal.** Open the same project on a laptop, a desktop and later a phone/tablet app, edit it on any of
them (including offline), and have the changes come together without anyone emailing files around or
losing work.

**Non-goals (for the first version).**

- Live, keystroke-level co-editing with cursors. Editors take turns or edit different parts; they are
  rarely in the file at the same second.
- A public web app. The first client is the existing desktop app.
- Replacing the local `.rsproj.json` file. The file stays the source of truth on each device; the cloud
  copy is a replica.

**Anti-goals (this would be a failure even if it technically worked).**

- Silently dropping someone's edit (what plain last-write-wins does).
- A merged project that looks fine but breaks a hard rule, or a roster that no longer matches the rules,
  without telling anyone.
- Making the app unusable offline.

### A.2 What we are syncing (facts from the code)

| Fact | Consequence for sync |
|---|---|
| One JSON file per project, about 36 KB for a one-month project. | Whole-file snapshots are cheap to upload and store. No need for streaming deltas. |
| Employees, shifts, rosters (months) and assignments already have UUIDs. | Those collections can be merged by id. |
| **Rules, `fixed` pins and `coverage` have no ids.** Rules are an ordered list of dicts, `coverage` is keyed by shift code. | Rules cannot be merged safely yet. Adding an id to every rule is the first task (A.8, phase 0). |
| Rules and pins refer to employees by **name** and shifts by **code**. | A rename on one device and a new rule on another can leave a dangling name after a merge. Needs a post-merge repair step (A.5). |
| The roster (assignments) is mostly **derived**: the solver rewrites a whole month at once. | Merging two rosters cell by cell is rarely meaningful. Treat a month's roster as one value, unless pins make parts of it intentional. |
| `project.save` writes with a plain `write_text` (not atomic). | A crash or a sync client reading mid-write can see a half file. Fix first (phase 0). |
| Project files keep unknown fields (`store_cfg` updates dicts in place). | Sync metadata can live next to the file, and old files keep loading. |
| Few editors per project (a department), low write rate. | Optimistic concurrency (compare-and-swap on a revision) is enough. No lock server needed. |

### A.3 Research summary

Searched in December 2026. These are summaries of vendor and blog pages, not benchmarks we ran, and
prices change, so re-check them before committing to a provider (sources in A.12).

**Conflict-resolution strategies**

| Strategy | What happens on a concurrent edit | Loses data? | Fit here |
|---|---|---|---|
| Last-write-wins on the whole file | Newest upload overwrites | Yes, silently | Rejected as the only mechanism. |
| Optimistic concurrency (revision or ETag check on upload) + **three-way merge** against the common ancestor | The loser re-reads, merges, retries. Disjoint edits merge automatically; the rest become explicit conflicts | No (conflicts are shown) | **Recommended.** The data is small, structured and keyed. |
| Pessimistic lock or "editing now" lease | Second editor is blocked or warned | No | Useful as an advisory warning on top (A.6), not as the mechanism (breaks offline). |
| Operational transformation | Server transforms concurrent ops | No | Needs a coordinating server and is built for text. Rejected. |
| CRDT document (Automerge, Yjs, Loro) | Converges automatically | No, but it merges *syntax*, not meaning | Possible later. See below. |

**Why not a CRDT now.** They shine for live text and offline peer-to-peer editing. Here:

- Merging structure automatically does not make the merge *valid*: two devices can each add a legal rule
  and together make the month infeasible. We need a validate-and-solve gate after any merge anyway.
- They add metadata (history, tombstones) and a native dependency: Automerge and Loro ship Rust/WASM
  cores, with Python bindings (`automerge`, `loro`, `pycrdt` for Yjs). That is a real cost for a Python app
  and a blocker for the planned Zig port (see PORTING-GUIDE-ZIG.md), which would need the C API of a Rust
  library.
- The solver rewrites the roster wholesale, which a CRDT cannot make meaningful at cell level.

A CRDT stays the upgrade path if real-time co-editing becomes a requirement. The `SyncBackend` interface
(A.4) keeps that choice open.

**Where the cloud copy can live**

| Option | Accounts and auth | Atomic revision check | Effort | Notes |
|---|---|---|---|---|
| **Synced folder** (Dropbox, Drive, OneDrive, iCloud, Syncthing) | Provided by the sync tool | No. Tools create "conflicted copy" files | Lowest | Good first step and fallback. Detect conflicted copies and offer a merge. No history, no sharing control. |
| **S3-compatible object storage** (S3, Cloudflare R2, Backblaze B2, MinIO) | Needs a token service or pre-signed URLs | Yes: `If-Match` on ETag and `If-None-Match` (S3 added conditional writes in 2024; other vendors differ, so test each) | Low-medium | Cheap, serverless. Per-user auth and sharing are the hard part. |
| **Small self-hosted API** (PocketBase, or FastAPI + SQLite/Postgres) | Built in or simple to add | Yes (a revision column, `UPDATE ... WHERE rev = ?`) | Medium | Full control, easy history and roles. You run a server (about the price of a small VPS). |
| **Managed BaaS** (Supabase, Firebase) | Built in | Yes (Supabase: SQL; Firestore: transactions) | Medium | Less ops, but a vendor and a bill. Supabase is Postgres underneath and can be self-hosted. |

**Python and Zig support.** Plain HTTP and JSON everywhere. Python: `requests`/`httpx` or `boto3`. Zig:
`std.http.Client` and `std.json`. A design built on JSON snapshots and a revision check ports cleanly.

### A.4 Recommended design

1. **Local first.** Each device keeps its own `.rsproj.json`. The app works fully offline. Sync is a
   background job that never blocks editing or solving.
2. **Server stores snapshots, not operations.** For each project: the latest snapshot, a monotonically
   increasing `rev`, and a short history of past snapshots (for restore).
3. **Optimistic concurrency.** `push(project_id, snapshot, expected_rev)` succeeds only if the server is
   still at `expected_rev`; otherwise it answers "conflict" with the current snapshot.
4. **Three-way merge on conflict.** The client keeps a **base** copy (the last snapshot both sides agreed
   on). On a conflict it merges `base`, `ours`, `theirs` with a pure function `merge3(base, ours, theirs)
   -> merged | conflicts`, then validates, then pushes again.
5. **A backend interface.** Everything above sits behind a small interface so the storage can change:

   ```python
   class SyncBackend(Protocol):
       def list_projects(self) -> list[RemoteProject]: ...
       def pull(self, project_id) -> tuple[int, bytes]: ...               # (rev, snapshot)
       def push(self, project_id, snapshot: bytes, expected_rev: int | None) -> PushResult: ...
       def history(self, project_id) -> list[RemoteVersion]: ...
   ```

   `PushResult` is either `ok(new_rev)` or `conflict(current_rev, snapshot)`.
6. **Sidecar state, not file changes.** Per project, next to the file (or in the app data folder), keep
   `remote project id`, `base rev`, `base snapshot` and `last synced`. The project file format stays
   compatible; old files open unchanged and new files open in old versions.

**Recommendation for the first backend.** Build the **local-folder backend first** (it needs no server and
is how the sync logic gets tested), then a **reference HTTP backend** (small FastAPI + SQLite, or PocketBase)
because it gives accounts, per-project sharing, history and the revision check in one place. Add an
S3-compatible backend afterwards if people want to bring their own bucket. This is a recommendation; see the
open decisions in A.10.

### A.5 Merge rules (`merge3`)

`merge3` is a pure function (no I/O, no Qt) so it is easy to test and to port to Zig.

| Part of the project | Rule |
|---|---|
| Scalars (`balance`, `weekend`, `solver`, project name, month year/month) | Field-level three-way: if only one side changed it, take that; if both changed it to the same value, fine; if both changed it differently, **conflict**. |
| Coverage cells (shift x weekday) | Per cell, same as scalars. |
| Employees, shifts (keyed by id) | Added on one side: kept. Removed on one side and untouched on the other: removed. Removed on one side and edited on the other: **conflict** (default: keep the edit). Edited on both: merge by field, conflict only on the same field. |
| Rules (keyed by the new rule id) | Same as employees. Order is a separate list of ids: start from the order on our side and append rules that only they added. |
| Fixed pins (keyed by day + shift + employee) | Union of additions; a pin removed on one side and untouched on the other is removed. |
| Months (rosters, keyed by roster id) | Merged by id. Two *new* months for the same year/month (created on two devices) are a **conflict**, resolved by keeping one (the project already forbids two rosters for one month). |
| A month's roster (assignments) | Treated as **one value**: take the side that changed; if both changed, **conflict** with the choices "keep mine", "keep theirs" or "re-solve". Optional later: per-day merge. |

**After every merge (always, even with no conflicts):**

1. Repair references. If an employee or shift was renamed on one side, rewrite references on the other
   (rules and pins use names and codes today; this is the reason to consider id references in the long term).
2. Run `model.validate()`. Report errors to the user instead of saving a broken project.
3. If the roster changed or the rules changed, mark the roster **stale** and show the Report tab warning
   (the independent `report.check` already tells whether the roster still satisfies the rules).
4. Never auto-solve. Solving can take a minute and changes the roster; the user chooses.

### A.6 Client behaviour (UX)

- **Status** in the status bar: `Synced`, `Syncing...`, `Offline`, `Needs attention` (conflict or error), and
  the time of the last sync.
- **Triggers.** On open, after Save (debounced), when the window regains focus, and a manual **Sync now**.
  Not while the solver is running (the same `busy` flag that blocks navigation today).
- **Work on a worker thread** (same pattern as the solver bridge), so the UI never waits on the network.
- **Conflict dialog.** Lists each conflict with *mine / theirs / base*, a choice per item and "apply to all".
  Everything else is already merged. Cancel leaves both sides untouched.
- **Open from cloud / Share / Version history.** A project list from `list_projects`, a share dialog (invite by
  email or link, role owner/editor/viewer), and restore of an earlier snapshot (becomes a new revision).
- **Advisory presence.** An optional "Alex is editing" lease with a short expiry shown in the status bar,
  to avoid avoidable conflicts. It is a hint, never a lock.
- **Undo.** A pull that changes the open project is one undoable step in the existing undo stack.

### A.7 Security and privacy

The files contain personal data (staff names, leave days). Treat them as sensitive.

- TLS for all traffic. Encrypted storage at rest on the server.
- Authenticated users and per-project roles (owner, editor, viewer). Share links must be revocable.
- Optional **end-to-end encryption**: encrypt the snapshot on the device with a per-project key before
  upload. Then the server cannot do server-side merge or history diffs (merging happens on the clients),
  which fits this design because merging is already client-side.
- A retention setting for history, and a way to delete a project and all its snapshots.
- Credentials are stored in the OS keyring, not in the project file or `QSettings`.
- Log sync errors but never log project contents.

### A.8 Phases

| Phase | Work | Rough effort |
|---|---|---|
| **0. Prepare the data** | Add stable ids to rules (and to employees/shifts/pins where missing) with a migration that is idempotent for old files; atomic save (write to a temp file, then rename); canonical JSON key order so snapshots diff cleanly; no format version bump, old files keep loading. Tests for migration and round trips. | 2-3 days |
| **1. Merge engine** | `merge3(base, ours, theirs)` as a pure module with the rules in A.5, the post-merge repair and a conflict data model. Property-style tests: disjoint edits commute, merging with itself is a no-op, no edit is lost, conflicts are reported not hidden. | 4-5 days |
| **2. Sync core + local-folder backend** | `SyncBackend` protocol, sidecar state, pull/merge/push loop with retries, a fake backend for tests (including simulated races), and the local-folder backend (also detects "conflicted copy" files). | 4-6 days |
| **3. Reference server** | Small HTTP API (accounts, projects, revision check, history, sharing roles) and an `HttpBackend` client. Run its test suite against the same contract tests as the fake backend. | 4-6 days |
| **4. GUI** | Connect dialog, status bar, Sync now, conflict dialog, open-from-cloud, share, history/restore, settings. Screenshots for the README. | 5-7 days |
| **5. Hardening** | Optional E2E encryption, retention, rate limits, keyring storage, backup/restore of the server, user documentation. | 3-5 days |
| **Later** | S3-compatible backend (test `If-Match` per vendor), per-day roster merge, real-time presence, mobile client. | as needed |

Efforts are rough, for one developer who knows the code.

**Testing.** The merge and sync core are pure Python and run without Qt: unit tests, plus a "two devices"
simulation (two local copies and a fake backend, scripted edits, assert the merged result). Backend contract
tests run the same scenarios against every backend (fake, folder, HTTP). The existing GUI tests cover the
status bar and dialogs with the offscreen platform.

### A.9 Risks

| Risk | Mitigation |
|---|---|
| A merged project is valid JSON but breaks the schedule | Always validate after merge; mark the roster stale; never auto-solve (A.5). |
| Name-based references break on rename races | Post-merge repair pass; consider id references later. |
| Sync bugs lose data | Keep the base copy and the last N snapshots locally and on the server; "restore version" is one click. |
| Users on different app versions | Add a `schema` number to the sidecar and server; refuse to push from an older schema. |
| Running a server is a burden | Start with the folder backend; keep the server tiny (one process, one SQLite file) with a documented backup. |
| Over-building | Phase 0-2 already give safe multi-device use through a shared folder. Stop there if that is enough. |

### A.10 Open decisions (needs the project owner)

1. **Backend first:** shared folder only, a small self-hosted server, an S3-compatible bucket, or a managed
   service (Supabase/Firebase)? Recommendation: folder backend first, then the small server.
2. **Who hosts it,** and who pays for it? This decides the server and storage choices.
3. **Accounts or links:** named accounts with roles, or one secret per project (simplest)?
4. **End-to-end encryption:** required from day one, or later?
5. **Mobile or web client** planned? If yes, keep the merge engine and API language-neutral (JSON, HTTP).

### A.11 Effect on other docs and the Zig port

- Keep `merge3`, the repair pass and the rule-id migration as **pure functions over JSON** so they can be
  ported like `project.py` (see PORTING-GUIDE-ZIG.md, sections 6.2 and 14).
- Do not adopt a CRDT library unless the port is dropped: the Rust bindings would have to be wrapped in C.
- The Zig port needs `std.http.Client` for the HTTP backend and an OS keyring wrapper.

### A.12 Sources

- Local-first conflict strategies and CRDT trade-offs: https://aadan.app/blog/conflict-resolution-sync ,
  https://stepto.net/blog/local-first-sync-engine-architecture-decision-2026 ,
  https://www.back4app.com/glossary/offline-first-data-sync
- CRDT libraries (Yjs, Automerge, Loro) and Python bindings: https://devvpro.com/blog/crdt-yjs-automerge-loro-comparison ,
  https://github.com/loro-dev/loro-py , https://context7.com/automerge/automerge-py
- Conditional writes (`If-Match`, `If-None-Match`) on S3-compatible storage:
  https://files-sdk.dev/guides/s3-conditional-upload-conflicts ,
  https://github.com/seaweedfs/seaweedfs/wiki/S3-Conditional-Operations
- Backend options (Supabase, Firebase, PocketBase): https://zeroraised.com/blog/pocketbase-vs-supabase-for-indie-developers ,
  https://thefrontkit.com/blogs/supabase-alternatives-2026
- Three-way merge of keyed JSON: http://bitsquid.blogspot.com/2010/06/avoiding-content-locks-and-conflicts-3.html ,
  https://datatracker.ietf.org/doc/draft-jurkovikj-json-three-way-merge

---

## Plan B: rule simplification

Status: feasibility analysis, not built.

Rule simplification is feasible and low risk. Rules are plain data, and the day selector is already parsed by `parse_days()` and displayed by `format_days()` in `model.py`. Merging `days="1-2"` and `days="3"` into `days="1-3"` needs **no solver changes** — just a canonicalisation pass over `cfg["rules"]`.

**Example:** two rules `Devon: off – day 1, 3-15` and `Devon: off – day 23` that are identical except for `days` merge into one rule `Devon: off – day 1, 3-15, 23`.

### B.1 Safe merge rule

Only merge rules where:

- `type`, `enabled`, `mode`, `weight`, `doctors`, `shifts`, `weekdays`, `max`, `min`, etc. are **identical** (everything except `days` and `note`), and
- the rule type is **per-day independent**:

| Type | Can merge across days? | Why |
|---|---|---|
| `unavailable` | Yes (hard and soft) | Each selected day is an independent constraint/penalty |
| `require` | Yes (hard and soft) | Same |
| `prefer` | Yes | Penalty is additive per selected day |
| `max_on_days` | **No** | "≤1 M on day 1" + "≤1 M on day 2" ≠ "≤1 M on days 1-2" |
| `max_per_week` | No | No `days` field; weeks are structural |
| `forbid_sequence` | No | Depends on adjacent days; no `days` field |
| `shift_count`, `hours_range`, `pair_same_day`, `group_hours` | No | No day selector / non-independent semantics |

### B.2 Merge algorithm

1. Parse each rule's days. Empty string means all days; if either rule is empty, the merged rule stays empty.
2. Union the day sets and format with `format_days()` (handles overlaps and ranges).
3. Keep `weekdays` unchanged — don't expand weekday-only rules into explicit date lists, or they stop following month changes.
4. Keep the first rule's position, join the notes, and drop the later rules.
5. Leave disabled rules alone. Don't merge hard with soft or different weights — that changes the objective. Also dedupe exact duplicates (same fields and same day set).
6. Run `validate()` before and after.

A separate optional transform could combine rules with **identical days but different employees** (e.g. two employees both off on days 1, 10, 15). That is semantically sound too, but it reduces per-rule control, so it should stay off by default.

### B.3 UX and side effects

- Add a "Simplify rules…" button in the Rules tab that opens a preview dialog (`#2 + #5 → merged rule`) with Apply/Cancel, then mark the config dirty.
- Hard rules are grouped by enforcement literal for conflict diagnosis, so after merging, an infeasible problem will name the merged rule instead of the two original ones — semantically fine.

### B.4 Effort

~100–150 lines in `model.py` plus a preview dialog and tests:

- union/format round-trips,
- equivalence of solutions/objectives before and after simplification,
- overlap and empty-days cases.

### B.5 Interaction with Plan A

- Simplification replaces several rules with one. With rule ids (Plan A, phase 0) it must keep the id of the
  first rule and drop the others, so a device that has not synced yet merges cleanly: a rule it edited
  that was merged away shows up as a normal **edit vs delete** conflict.
- Do it as an ordinary local edit (one undo step). Never apply it automatically during a sync merge.
- Build it after phase 0 of Plan A, so the rules it creates already carry ids.

---

## Suggested order

1. Plan A, phase 0 (ids, atomic save). Small, safe, and useful on its own.
2. Plan B (rule simplification): ~100-150 lines plus a dialog and tests, and it benefits from the ids.
3. Plan A, phases 1-2 (merge engine, local-folder backend): multi-device use through a shared folder.
4. Plan A, phases 3-5, once the open decisions in A.10 are answered.
