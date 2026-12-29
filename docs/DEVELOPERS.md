# Developer & Contributor Guide

This document explains how the roster solver works, how to extend it, and what to watch out for. It also records the feasibility analysis for rule simplification and the options for reimplementing the app in another language/framework.

---

## 1. Rule simplification — feasibility analysis

Rule simplification is feasible and low risk. Rules are plain data, and the day selector is already parsed by `parse_days()` and displayed by `format_days()` in `model.py`. Merging `days="1-2"` and `days="3"` into `days="1-3"` needs **no solver changes** — just a canonicalisation pass over `cfg["rules"]`.

**Example from the current defaults:** rules #2 `Zakaria: off – day 1, 3-15` and #5 `Zakaria: off – day 23` are identical except for `days`, so they merge into `day 1, 3-15, 23` (25 rules → 24).

### Safe merge rule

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

### Merge algorithm

1. Parse each rule's days. Empty string means all days; if either rule is empty, the merged rule stays empty.
2. Union the day sets and format with `format_days()` (handles overlaps and ranges).
3. Keep `weekdays` unchanged — don't expand weekday-only rules into explicit date lists, or they stop following month changes.
4. Keep the first rule's position, join the notes, and drop the later rules.
5. Leave disabled rules alone. Don't merge hard with soft or different weights — that changes the objective. Also dedupe exact duplicates (same fields and same day set).
6. Run `validate()` before and after.

A separate optional transform could combine rules with **identical days but different doctors** (e.g. Sharnali and Kushal both off on 1, 10, 15). That is semantically sound too, but it reduces per-rule control, so it should stay off by default.

### UX and side effects

- Add a "Simplify rules…" button in the Rules tab that opens a preview dialog (`#2 + #5 → merged rule`) with Apply/Cancel, then mark the config dirty.
- Hard rules are grouped by enforcement literal for conflict diagnosis, so after merging, an infeasible problem will name the merged rule instead of the two original ones — semantically fine.

### Effort

~100–150 lines in `model.py` plus a preview dialog and tests:

- union/format round-trips,
- equivalence of solutions/objectives before and after simplification,
- overlap and empty-days cases.

---

## 2. Developer / contributor guide

### 2.1 Big picture

```text
*.rsproj.json ──► project.py ──► cfg (plain dict, one month) ──► model.validate()
                                    │
              ┌─────────────────────┼──────────────────────┐
              ▼                     ▼                      ▼
           gui.py              solver.py              report.py
        edits cfg in place   builds CP-SAT model    independent verifier
              │                     │                      │
              ▼                     ▼                      ▼
     store_cfg -> .rsproj.json  cfg["roster"] ◄──────── stats/check
                                    │
                           pdf_export.py / CSV
importer.py: roster app data.json ──► roster dict (into cfg["roster"] of the active month)
project.py: project file (many months) <──► cfg (one month); welcome.py/recents.py: startup screen
```

`cfg` is the single source of truth for the **active month**: a JSON-serialisable dict, documented at the top of `model.py`. Everything else reads or writes it. A *project* (`project.py`, section 2.10) holds many months and shared rules; the GUI projects the active month into `cfg` and writes it back on save and on month switch.

### 2.2 Files

| File | Lines | Responsibility |
|---|---:|---|
| `model.py` | 413 | Config schema, `RULE_TYPES` metadata, day/weekday parsing, active/not-joined days, rule descriptions, validation, load/save |
| `solver.py` | 430 | `_Builder` (CP-SAT variables/constraints, full-month hard balance + part-month soft target), `Solver` (run, warm start, multi-worker solve, stop, live progress, infeasibility core) |
| `report.py` | 249 | Independent pass/fail checks (full-month balance plus part-month soft target), workload stats, text report. Never imports the solver |
| `defaults.py` | 123 | January 2027 config (`default_config`) and empty starter config (`blank_config`); `_r()` helper builds rules |
| `importer.py` | 77 | Converts roster-app `data.json` into a roster dict |
| `pdf_export.py` | 104 | Qt `QPdfWriter` + HTML: page 1 by day, page 2 by doctor |
| `gui.py` | 1969 | PySide6 `MainWindow` (welcome page, projects, month switching), tabs, dialogs, background solving, undo/redo, roster changes view, progress status, highlighting |
| `project.py` | 281 | Project file (`.rsproj.json`) load/save, legacy/`data.json` conversion, `to_cfg`/`store_cfg`, `add_roster`, cross-month `rename_doctor`/`rename_shift`, `month_taken` |
| `daypicker.py` | 157 | `DayPicker` widget: list of chosen days/ranges with "Add date" / "Add date range" dialogs; reads/writes the `days` text |
| `welcome.py` | 64 | `WelcomePage`: recent projects and New/Open/Import/Template buttons |
| `recents.py` | 18 | `push`/`prune` helpers for the recent-projects list (stored in `QSettings`) |
| `__init__.py` / `__main__.py` | 8 / 3 | `constraint-solver [project.rsproj.json]` entry point |
| `tests/` | | pytest suite (`uv run --group dev pytest`; `RS_SKIP_SLOW=1` skips the solver test) |

### 2.3 Config layout

```json
{
  "year": 2027, "month": 1,
  "shifts": [{"code": "M", "name": "Morning", "hours": 7}],
  "coverage": {"M": [1, 1, 1, 1, 1, 1, 1]},
  "doctors": [{"name": "Sohan", "balanced": true}],
  "balance": {"max_spread": 1, "weight": 100},
  "fixed": [{"day": 1, "shift": "M", "doctor": "Galib"}],
  "rules": [{"type": "unavailable", "enabled": true, "note": "", "...": "..."}],
  "solver": {"time_limit": 60, "workers": 8},
  "roster": {"1": {"M": ["Khushi"], "N": [], "O": []}}
}
```

Important conventions:

- Days are 1-based integers in Python, string keys `"1"` in `roster`.
- Coverage arrays are Mon→Sun.
- Empty `doctors` / `shifts` / `weekdays` mean **everyone / all shifts / all weekdays**.
- Empty `days` means all days.
- `select_days()` combines days and weekdays as AND.

### 2.4 Rule system

`RULE_TYPES` is the schema. Each field is `(key, kind, label, default)` with kinds: `doctors`, `shifts`, `weekdays`, `doctor`, `combos`, `days`, `int`, `weekday`, `mode`, `absence`.

- `new_rule(type)` creates defaults.
- `describe(cfg, rule)` produces the human text shown in the Rules tab and report.
- `validate(cfg)` checks unknown types/doctors/shifts, bad days, etc.
- The GUI rule dialog is **generated from `RULE_TYPES`**, so most field changes need no GUI code. It handles the known `kind`s in `RuleDialog._build()` / `collect()`.

Rule types: `unavailable` (default shifts = all), `require`, `prefer` (always soft), `max_per_week`, `max_on_days`, `forbid_sequence`, `shift_count`, `pair_same_day`, `group_hours`, `hours_range`.

**Unavailable rule absence types:** `unavailable` has an `absence` field (`ABSENCE_KINDS`), defaulting to `leave` (missing field in old configs is treated as leave). The two values are:
- `leave`: blocks duty on selected days but keeps the doctor full-month active for the hard workload balance.
- `not_joined`: "Not yet joined / apprenticeship". Blocks **all** shifts on the selected days regardless of the rule's `shifts`/`mode`, and those days are removed from the doctor's active workload basis. A balanced part-month doctor is excluded from the hard spread cap and gets a soft workload target prorated to active days instead. Helpers:
  - `m.is_not_joined(rule)` checks the field.
  - `m.not_joined_days(cfg)` returns `{doctor: set(days)}` from enabled `not_joined` rules.
  - `m.active_days(cfg)` returns the remaining active days per doctor (`ndays - not_joined` days). Leave days remain active.
  The GUI adds a dropdown for the `absence` kind in `RuleDialog`; rule descriptions read `Doctor: not yet joined / apprenticeship - day ...`.

### 2.5 Solver (`solver.py`)

- Variables: `x[(doctor, day, shift)]` boolean.
- Structural (always on): one shift per doctor per day.
- Hard constraints are wrapped in `OnlyEnforceIf(g)`, where `g` is a group literal stored in `self.assumptions`. For normal solving (`diagnose=False`), every group literal is fixed true with `Add(g == 1)`, which allows CP-SAT to use all configured workers. For `diagnose=True`, the same literals are passed as `AddAssumptions(...)` with 1 worker so CP-SAT can return a conflicting core on infeasibility; this is important because assumptions force CP-SAT into single-threaded sequential search. The GUI re-runs with `diagnose=True` after an `INFEASIBLE` result from a normal solve.
- Soft rules append linear expressions to `self.penalties`; the objective is their sum. No penalties → objective 0.
- Balance: for `balanced` doctors with at least one active day, builds `h[d]` (actual hours) and normalized `n[d] = h[d] * L / active_days[d]`. `L = lcm(ndays, active days of balanced/group doctors)`, so full-month doctors' normalization factor is `f0 = L / ndays` and `n[d] / f0` is full-month-equivalent (FTE) hours. When everyone is active all month, `L = ndays`, `f0 = 1` and this is identical to the old actual-hours balance.
  - A leave day does not reduce active days; a not-joined day does. Balanced doctors are split into **full-month** (`active_days == ndays`) and **part-month** (`0 < active_days < ndays`). A doctor not joined all month has zero active days and is excluded from balance.
  - **Full-month doctors:** when ≥2 are present, `hi`/`lo` are their normalized min/max, `spread = hi - lo`, the optional hard cap is `spread <= max_spread * f0`, and the weighted objective term is `weight * spread`. This keeps the tight 1-hour spread among full-month doctors.
  - **Part-month doctors:** never enter the hard spread cap. If full-month balanced doctors exist, each part-month doctor gets a soft absolute-deviation term `dev[d] = |k * n[d] - sum(n[full])|` where `k = len(full)`. This is equivalent to matching the full-month group's average FTE rate: `weight * dev[d]` penalises deviation after objective unscaling. If no full-month balanced doctor exists and ≥2 part-month balanced doctors do, they are softly balanced against each other with `weight * spread` and no hard cap.
  - `self.hi` / `self.lo` exist when ≥2 full-month balanced doctors exist (or, with none, ≥2 part-month balanced doctors). `_r_group_hours` normalizes group members the same way and compares `sum(factor * actual hours)` against `n * lo/hi` with `tolerance * f0` (`_norm_scale`).
  - Objective scaling: when any balance term is present, `obj_scale = f0` for full-month-only balance, or `f0 * k` when part-month soft targets compare against `k` full-month doctors. Other soft penalties are multiplied by `obj_scale`, full-month spread terms are multiplied by `k`, `dev` terms are already in `k`-scaled units, and the reported objective is divided by `obj_scale`.
- **Ordering matters:** rules are built after balance because `_r_group_hours` uses `self.hi` / `self.lo`; it silently does nothing if no balanced range exists. Balance terms are appended after rules so the objective scaling applies to all other soft penalties and not only to balance.
- Warm start: if `cfg["roster"]` exists, each `x` gets `AddHint` from it (skipped during diagnosis).
- Solve: `linearization_level = 2`; workers from config; diagnosis uses 1 worker. On `INFEASIBLE`, it extracts `SufficientAssumptionsForInfeasibility()`, maps indices back to labels, and in diagnose mode shrinks it by deletion with 5-second sub-solves (`_shrink`).
- Live progress: `solve()` attaches `_LiveCallback` (a `cp_model.CpSolverSolutionCallback`) via `solver.solve(model, solution_callback=...)`. Each improving solution records wall time, best objective, best bound and solution count under a separate lock; `live_progress()` returns a thread-safe snapshot for the GUI status bar.
- `stop()` is thread-safe and calls `StopSearch()`.

### 2.6 Report (`report.py`)

`stats()` counts shifts/hours/off days per doctor, plus `active_days` and `not_joined` from `m.active_days()`. `check()` re-derives everything independently of the solver: coverage, double-booking, fixed assignments, every enabled rule type, and the balance spread. Soft rules report informational text instead of failing. When you add a rule type, **you must add a branch here too**.

For `not_joined` unavailable rules, `check()` verifies no duty on those days and reports `not joined N day(s), M active day(s)`. The hours-balance check applies the cap/spread only to **full-month** balanced doctors; part-month balanced doctors are reported as a soft prorated target against the full-month group's average FTE (target/actual hours, FTE, active-day count) and never cause a FAIL by themselves. `group_hours` compares FTE values (`hours * ndays / active_days` as exact `Fraction`s) against the full-month balanced range, falling back to the part-month range only when no full-month balanced doctor exists. Balanced doctors with zero active days are excluded.

### 2.7 GUI (`gui.py`)

- Tabs (indices): 0 Rules, 1 Doctors, 2 Shifts & Coverage, 3 Fixed assignments, 4 Roster, 5 Report.
- State: `self.project` / `self.roster_id` (open project and active month; `None` on the welcome page), `self.cfg` (active month), `self.path` (native project file, `None` for converted/new), `self.dirty`, `self.busy`, `self.roster_prev`; `changed()` records history and dirty state, `refresh_all()` rebuilds every tab after load.
- Startup / projects:
  - The app starts on `WelcomePage` (central `QStackedWidget`: welcome page / tabs) with `self.cfg = blank_config()` and no project; project-bound actions are disabled until one is open (`_project_widgets`).
  - **New project** (Ctrl+N) asks for a name and creates `project.new_project`; **New project from January 2027 template** uses `project.from_cfg(default_config())`. Both start dirty until saved.
  - **Open project** (Ctrl+O, Open recent, welcome list, **Import roster app data.json**) goes through `open_project()` -> `project.load`; failures show an error and leave the current state untouched (`_activate` projects first and only then assigns state). Legacy single-month configs and plain `data.json` are converted, opened dirty with `path=None`, kept out of recents, and Save refuses to overwrite the original (`_legacy_source`).
  - **Month box / New month** (toolbar, Ctrl+M): `switch_roster()` stores the active month into the project and loads another (dirty state is preserved, undo history reset). Changing the month in the Shifts tab is refused if another roster already has that month. Month, project and open actions are disabled while a solve runs.
  - **Save** stores the active month and writes the project (`.rsproj.json`); recents are kept in `QSettings` (`recent_projects`, max 10, missing files pruned).
  - Undo/redo history resets on open/new/switch; saving updates the clean-state snapshot.
- Day fields (rule dialog, fixed-assignment dialog) use `DayPicker`: nothing selected means every day; days beyond the month length are dropped (with a note) when a rule is loaded into the picker.
- Undo/redo (Edit menu, Ctrl+Z / Ctrl+Shift+Z or Ctrl+Y): `changed()` snapshots `(cfg, roster_prev)` into `_undo_stack` when the state really differs and clears `_redo_stack`. Undo/redo restores the snapshot, refreshes all tabs and recomputes dirty state against `_saved_state`. Solve results and roster overwrites are part of history, so undoing after a solve restores the previous roster. Actions are disabled while solving.
- Rules tab: table + add/edit/duplicate/delete/toggle/move/filter.
- Doctor rename propagates to rules, fixed assignments, and `pair_same_day` fields; shift rename propagates to coverage, rules, fixed, roster. Both also call `project.rename_doctor` / `project.rename_shift` so the other months' roster assignments and pins follow; deleting a doctor or shift prunes other months' pins in `store_cfg`.
- Solving runs in a background thread, emits `_Bridge.done`, and updates UI in `_solved()` on the main thread. `cfg` is deep-copied before solving. Infeasible results trigger a second diagnose solve automatically. Success switches to the Roster tab (index 4). Import switches to Report (index 5).
- Progress status: while busy a 200 ms `QTimer` calls `_tick_progress()`, showing elapsed seconds plus `best obj`, `bound` and solution count from `solver.live_progress()`. The final status message replaces it when `_solved()` runs; the timer stops when busy ends.
- Roster tab: Day/Date/Weekday + shift table with interactive tight columns (`_fit_day_columns`, re-run on resize), doctor calendar table, highlighting using `RichTextDelegate` for rich-text cells, pin-day dialog, lock/unlock selected days, PDF checkbox mirrored to the File action, QSettings for `open_pdf_after_export`.
- Roster changes view: `roster_prev` is set to the old roster before each successful solve/import (cleared on open/new/month switch and for first solve). The **Show changes (old → new)** checkbox on the Roster tab compares `roster_prev` with `cfg["roster"]` in the by-day table and renders changed cells as `old → new` (empty side shown as `—`); unchanged cells show the current value. Toggling it off shows only the latest roster. It is disabled when there is no previous roster and respects doctor highlighting.
- `export_pdf` uses `QDesktopServices.openUrl` when the checkbox is on. CSV export is plain Python.
- `closeEvent` prompts for unsaved changes (also for unsaved new/template/converted projects) and stops the solver.

### 2.8 Adding a new rule type — checklist

1. Add an entry to `RULE_TYPES` in `model.py` with fields/help/defaults.
2. Add a `describe()` branch for readable text.
3. Add validation in `validate()` if the type has special constraints.
4. Add `_r_<type>(self, r, label)` in `solver.py`. Use `m.rule_doctors`, `m.rule_shifts`, `m.select_days`; hard constraints go through `self.group(label)` + `OnlyEnforceIf(g)`; soft ones append to `self.penalties`.
5. Add a check branch in `report.check()`.
6. Add a default rule only if the January scenario needs it; run `uvx -q pyflakes src` and a real solve.

If the rule needs a **new field kind** (not one of the existing eleven, e.g. `absence`), add widget creation in `RuleDialog._build()` and extraction in `RuleDialog.collect()`.

### 2.9 Gotchas

- Don't mutate `cfg` from the solver thread; it gets a copy.
- `parse_days` raises `ValueError` for days outside the month; `validate()` catches it for the UI, but the simplifier should handle it too.
- Changing the month clears the roster but keeps day-numbered rules/fixed assignments — invalid days are caught at solve time. Rules are shared by all months of a project, so a rule with day 31 stays in February; `DayPicker` drops such days when you edit it.
- Rules, `fixed` and `roster` refer to doctors by **name**; any new code path that renames or deletes doctors/shifts must also update the project (see `rename_doctor`, `rename_shift`, `store_cfg`).
- `pair_same_day` and `group_hours` aren't standard per-day/per-doctor rules; read `_r_pair_same_day` and the report branch before touching them.
- Any new cfg mutation that should be undoable must end with `self.changed()`; if a mutation is followed by `changed()` only once, all edits inside that action form one undo step.
- Run/lint: `uv sync`, `uv run constraint-solver`, `uvx -q pyflakes src`. Tests: `uv run --group dev pytest` (offscreen Qt via `tests/conftest.py`; the slow solver test is skipped with `RS_SKIP_SLOW=1`).

### 2.10 Project files (`project.py`)

`project.load/save` read and write `.rsproj.json` (`{"format": "rsproj", "version": 1, "organizations": [org]}`), which follows the roster app's `data.json` layout (`positions`, `employees`, `shifts`, `rosters` with `assignments`) plus extension keys: employee `balanced`, shift `code`, organization `rules`, `coverage`, `balance`, `solver`, roster `fixed`.

- `to_cfg(project, roster_id)` projects one monthly roster into the single-month `cfg` that `solver.py`, `report.py` and `pdf_export.py` use; `store_cfg` writes it back, updating employee/shift dicts in place (ids and unknown fields survive; employees match by name, shifts by code).
- Rules, `fixed` and `roster` use doctor **names**; only roster `assignments` use employee ids. Duplicate assignment records from the roster app are merged on read.
- `load` also accepts legacy single-month configs and plain roster-app `data.json` (missing extension keys are filled in, shift codes derived from names); `is_legacy(path)` tells the GUI to ask for a new path on Save.
- Only the first organization of a multi-organization file is kept, and all employees are assigned to the first position.

---

## 3. Reimplementation in another language/framework

A detailed guide for the Zig + C wrapper + OR-Tools C++ + CUI route is in [`PORTING-GUIDE-ZIG.md`](PORTING-GUIDE-ZIG.md).

The main constraint is **CP-SAT bindings**: OR-Tools ships official CP-SAT for C++, Python, Java and .NET. There is no mature official JS/Go CP-SAT, so a web frontend would still need a native solver service.

### Options

1. **C# / .NET 8 + Avalonia UI + Google.OrTools NuGet (recommended).**
   Closest 1:1 desktop port, cross-platform native window, official CP-SAT, strong typing; PDF via QuestPDF. Rough mapping:
   - `model.py` → `Model.cs` (records + `JsonSerializer`, day parsing, validation)
   - `solver.py` → `RosterSolver.cs` (`CpModel`, `NewBoolVar`, `OnlyEnforceIf`, `AddAssumption`, `SufficientAssumptionsForInfeasibility`, `StopSearch` via `CancellationToken`)
   - `report.py` → `Report.cs`
   - `importer.py` → `DataJsonImporter.cs`
   - `pdf_export.py` → QuestPDF document
   - `gui.py` → Avalonia views + view models
   - Same JSON config schema, so existing `.json` files remain compatible. Background solve via `Task.Run`, marshal result back with `Dispatcher.UIThread`.
2. **Java 21 + JavaFX + OR-Tools Java (Maven).**
   Also official CP-SAT and desktop-first; similar size, more boilerplate, PDF via PDFBox.
3. **TypeScript/React web UI + Python (or Java) solver API.**
   Best for multi-user/browser access, but it's two runtimes and the solver stays in another language — more moving parts than a desktop port.

For a true "another language/framework" desktop reimplementation, **C# / Avalonia** is the recommended choice. A full port is a substantial separate project (the Qt GUI alone is ~1,600 lines), so the target stack and destination should be confirmed first (e.g. a sibling folder such as `../constraint-solver-dotnet`).
