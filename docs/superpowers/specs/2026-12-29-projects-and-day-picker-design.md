# Projects, blank startup, and day picker - design

## Intent
The app currently launches pre-loaded with the January 2027 template (`MainWindow.__init__` sets
`self.cfg = default_config()`). It should launch blank, with a welcome screen offering recent projects.
Work is organised as *projects*: one organization with shared positions/doctors/shifts/rules and many
monthly rosters. Separately, the rule dialog's "Days of month" text box becomes a visual multi-select
day picker.

## Goals
- Launch to a welcome screen: Recent projects, Open project, New project, Import roster app data.json,
  New from January 2027 template (optional).
- Versioned project file `.rsproj.json` based on the roster app's `data.json` layout
  (organization: positions, employees, shifts, rosters with assignments) plus our extras: `rules`,
  `coverage`, `balance`, `solver`, per-roster `fixed`.
- Multiple months per project; a roster picker in the main window. Doctors, shifts and rules are shared.
- Recents stored in `QSettings`; missing files pruned; unsaved-changes check before switching.
- Old single-month `.json` configs open and are converted (migration on load).
- Day picker: calendar of the rule's month; click toggles single days, drag or shift-click selects a range;
  shows live summary text like `2, 21-25`. Stored value stays the existing `days` string, so
  `parse_days`/`format_days` and the solver do not change.
- Basic tests (pytest): load/save/migration, parse/format days, solver smoke, report agrees with solver.

## Non-goals
- No change to solver constraints or rule semantics.
- No cloud/sync, no multi-organization UI (a project is one organization; importing picks one).
- Rule simplification and splitting `gui.py` are out of scope (noted as follow-ups).

## Anti-goals
- Never auto-load any roster, doctor or rule at startup.
- Never lose data opening an old config.

## Constraints
- Python 3.11+, PySide6, existing plain-dict `cfg` as the working model; the project layer converts
  project <-> the active-month `cfg` so solver/report/pdf code stays untouched.
- Roster-app compatibility: the shared sections keep the same keys (`id`, `name`, `position_id`,
  `start`, `end`, `assignments`...). Extra keys are ignored by the roster app.

## Approaches considered
1. **Extend existing cfg file, add recents only** - smallest, but no multi-month and ignores the format offered.
2. **Project file = roster-app format + extension blocks, active month projected into `cfg`** (chosen,
   recommended) - compatible with the user's format, solver untouched, multi-month.
3. **Rewrite the model around the project** - cleanest long term, but touches solver/report/pdf; too risky.

## Decisions
- Format: `{"format": "rsproj", "version": 1, "organizations": [ one org ]}`; org gains `rules`,
  `coverage`, `balance`, `solver`; each roster gains `year/month` derived from `start`, and `fixed`.
- Doctor identity: employee `id` (UUID) in the file; `cfg` keeps names (as now), mapped at the boundary.
- Day picker widget is reusable (`DayPicker`), used for the rule dialog's `days` field and the day dialog
  at `gui.py:436` if suitable.

## Left to the builder
Exact welcome-screen layout, picker styling, handling of employee renames across rosters, filename
conventions, and test fixtures (use the user's sample data).
