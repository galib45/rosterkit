# Projects, Blank Startup and Day Picker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Launch the app blank with a recent-projects welcome screen, store work as multi-month `.rsproj.json` projects, and replace the typed "Days of month" box with a visual multi-select day picker.

**Architecture:** A new `project.py` converts between the project file (roster-app `data.json` layout plus extension blocks) and the existing single-month `cfg` dict, so `solver.py`, `report.py`, `pdf_export.py` and `model.py` stay untouched. `gui.py` holds a `project` plus an active roster id and projects the active month into `self.cfg`. A reusable `DayPicker` widget keeps writing the existing `days` string (`"2, 21-25"`).

**Tech Stack:** Python 3.11+, PySide6, OR-Tools, pytest (new dev dependency, run with `QT_QPA_PLATFORM=offscreen`).

**Spec:** `docs/superpowers/specs/2026-12-29-projects-and-day-picker-design.md`

## Global Constraints

- Project file extension `.rsproj.json`; top-level `{"format": "rsproj", "version": 1, "organizations": [<exactly one org>]}`.
- Org keys keep the roster-app names: `id, name, positions[{id,name}], employees[{id,name,position_id}], shifts[{id,name,start,end,duration}], rosters[{id,name,position_id,start,end,created_at,updated_at,assignments[{date,shift_id,employee_ids}]}]`. Extensions: employee `balanced`, shift `code`, org `rules`, `coverage`, `balance`, `solver`, roster `fixed`.
- Rules, `fixed` and `roster` keep doctor *names* (as `cfg` does today); only `assignments` use employee ids.
- Never load any roster, doctor or rule at startup. Never overwrite an opened legacy `.json` config on Save.
- `days` rule field stays a string parsed by `model.parse_days`; empty = every day. No solver/rule semantics change.
- Recents: max 10, most recent first, missing files pruned.
- Python >= 3.11; no new runtime dependencies.

## Review Focus

- Opening an empty/corrupt/wrong JSON file: error dialog, stays on welcome screen, file not added to recents.
- A recent project whose file was deleted or moved: pruned, no crash.
- Opening a legacy `.json` config then pressing Save: asks for a new `.rsproj.json` path; legacy file untouched.
- Day picker in 28/30/31-day months and for text such as `"1, 3-15, 23"` round-trips exactly; no selection means every day.
- Switching roster/month with unsaved edits keeps the edits (rules, doctors) shared and the solved roster per month.
- Shift `hours` float vs int (`7.0` vs `7`) and roster-app duplicate assignment records do not produce duplicate doctors.

---

### Task 1: Test harness and day-string tests

**Files:**
- Modify: `pyproject.toml` (add `[dependency-groups] dev = ["pytest>=8"]`, `[tool.pytest.ini_options] testpaths = ["tests"]`)
- Create: `tests/test_model_days.py`, `tests/conftest.py`

**Interfaces:**
- Produces: `conftest.py` sets `os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")` and a fixture `sample_cfg()` returning `copy.deepcopy(defaults.default_config())`.

- [ ] **Step 1:** Write `test_model_days.py` with `test_parse_format_roundtrip` (`format_days(parse_days("1-15, 23", 31)) == "1-15, 23"`), `test_parse_out_of_range_raises` (`parse_days("32", 31)` raises `ValueError`), `test_parse_empty_is_empty` (`parse_days("", 31) == []`).
- [ ] **Step 2:** Run `uv sync --group dev && uv run pytest -q`. Expected: 3 passed.
- [ ] **Step 3:** Commit `pyproject.toml uv.lock tests`.

### Task 2: Project model (`project.py`)

**Files:**
- Create: `src/constraint_solver/project.py`, `tests/test_project.py`

**Interfaces:**
- Consumes: `model.load/save`-style cfg dicts; `defaults.blank_config(year, month)`.
- Produces (all in `project.py`):
  - `new_project(name: str = "Untitled", year: int | None = None, month: int | None = None) -> dict` (blank project, one empty org, one position "Doctor", standard M/N/O shifts, one empty roster for the month)
  - `from_cfg(cfg: dict, name: str = "Imported") -> dict`
  - `roster_ids(project: dict) -> list[tuple[str, str]]` (id, name; sorted by `start`)
  - `to_cfg(project: dict, roster_id: str) -> dict` (full `cfg`: year/month, shifts with `code`/`hours`, coverage, doctors with `balanced`, balance, solver, rules, fixed, roster `{day: {code: [names]}}`)
  - `store_cfg(project: dict, roster_id: str, cfg: dict) -> None` (writes shared parts back, adds/removes employees to match `cfg["doctors"]` keeping ids by name, regenerates the roster's `assignments`, bumps `updated_at`)
  - `add_roster(project: dict, year: int, month: int) -> str` (returns new id; raises `ValueError` if that month exists)
  - `load(path) -> dict` (detects: `format == "rsproj"` -> as is; a dict with `shifts` and `doctors` (legacy cfg) -> `from_cfg`; otherwise `ValueError`)
  - `save(project: dict, path) -> None`
  - `is_legacy(path) -> bool`

- [ ] **Step 1:** Tests in `test_project.py`:
  - `test_roundtrip_preserves_cfg`: `to_cfg(from_cfg(c), rid)` equals `c` on keys `year, month, shifts, coverage, doctors, balance, rules, fixed, roster` (build `c` from `default_config()` with a hand-made 2-day `roster`).
  - `test_store_then_to_cfg`: change a rule and add a doctor in cfg, `store_cfg`, `to_cfg` returns them.
  - `test_add_roster_second_month_shares_rules`: both months' `to_cfg` have equal `rules`; adding the same month raises `ValueError`.
  - `test_load_legacy_and_garbage`: legacy cfg file loads; `{}` and invalid JSON raise.
  - `test_assignments_dedupe_and_float_hours`: an `assignments` list with a repeated record and shift `duration` 7.0 gives no duplicated doctor and `hours == 7`.
- [ ] **Step 2:** Run `uv run pytest tests/test_project.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement per the signatures. Dates/ids: `uuid4` strings, ISO dates. Keep one position; new employees get its id.
- [ ] **Step 4:** Run the tests. Expected: all pass.
- [ ] **Step 5:** Also add `test_sample_data_json_importable`: a trimmed copy of the user's sample under `tests/data/sample_data.json` (2 org shifts + 3 employees + 1 roster) imports through `importer.list_rosters`/`convert` unchanged by this work.
- [ ] **Step 6:** Commit.

### Task 3: Recents helpers

**Files:**
- Create: `src/constraint_solver/recents.py`, `tests/test_recents.py`

**Interfaces:**
- Produces: `push(items: list[str], path: str, limit: int = 10) -> list[str]` (moves/prepends, de-dupes by resolved path), `prune(items: list[str]) -> list[str]` (drops non-existing files).

- [ ] **Step 1:** Tests: `test_push_moves_to_front_and_dedupes`, `test_push_respects_limit`, `test_prune_drops_missing(tmp_path)`.
- [ ] **Step 2:** Run (fail), implement, run (pass).
- [ ] **Step 3:** Commit.

### Task 4: `DayPicker` widget

**Files:**
- Create: `src/constraint_solver/daypicker.py`, `tests/test_daypicker.py`

**Interfaces:**
- Produces:
  - `apply_click(selected: set[int], anchor: int | None, day: int, extend: bool) -> tuple[set[int], int]` - plain click toggles `day` and returns it as the new anchor; `extend=True` with an anchor selects (adds) every day between anchor and `day` inclusive.
  - `class DayPicker(QWidget)`: `__init__(year: int, month: int, text: str = "", parent=None)`, `text() -> str` (via `model.format_days`), `set_text(str) -> None`, `days() -> list[int]`, `changed = Signal()`. Layout: header row Mon..Sun, one checkable button per day placed under its weekday, buttons "All", "Clear", "Weekdays only"? (no - only All and Clear), a read-only label showing the summary or "every day" when empty. Click toggles, Shift+click extends the range, dragging across buttons selects a range.

- [ ] **Step 1:** Tests: `test_click_toggles`, `test_shift_click_range` (`apply_click({3}, 3, 7, True)[0] == {3,4,5,6,7}`), `test_shift_click_without_anchor_acts_as_click`, widget test `test_text_roundtrip` (`DayPicker(2027, 2, "2, 21-25")`, `.text() == "2, 21-25"`, `.days() == [2,21,22,23,24,25]`; Feb 2027 has 28 days so `set_text("29")` raises `ValueError`).
- [ ] **Step 2:** Run (fail), implement, run (pass). Needs a `QApplication` fixture in `conftest.py` (session scoped).
- [ ] **Step 3:** Commit.

### Task 5: Use `DayPicker` in rule and fixed dialogs

**Files:**
- Modify: `src/constraint_solver/gui.py` (`kind == "days"` in `RuleDialog` build at ~line 348 and `collect` at ~line 401; `FixedDialog` at ~line 419)

**Interfaces:**
- Consumes: `DayPicker(year, month, text)`, `.text()`.

- [ ] **Step 1:** Replace the `QLineEdit` for `days` with `DayPicker(int(cfg["year"]), int(cfg["month"]), str(val))`; `collect` stores `w.text()`. Hint under it: "Click days; Shift+click or drag for a range; none selected = every day."
- [ ] **Step 2:** `FixedDialog`: same picker, default `"1"`; `collect` still errors with "Enter at least one day" when empty.
- [ ] **Step 3:** Offscreen smoke test `tests/test_dialogs.py::test_rule_dialog_days`: construct `RuleDialog(None, cfg, rule)` for an `unavailable` rule with `days="2, 21-25"`, call `.collect()["days"] == "2, 21-25"`.
- [ ] **Step 4:** Run `uv run pytest -q`; then launch the app manually, open Add rule, pick days with click, shift-click and drag, confirm saved text.
- [ ] **Step 5:** Commit.

### Task 6: Welcome screen, blank startup, project integration

**Files:**
- Create: `src/constraint_solver/welcome.py` (`class WelcomePage(QWidget)` with signals `open_path(str)`, `open_dialog()`, `new_project()`, `import_data_json()`, `new_template()`; method `set_recents(list[str])`)
- Modify: `src/constraint_solver/gui.py`, `src/constraint_solver/__init__.py` (no change expected), `README.md`

**Interfaces:**
- Consumes: `project.*`, `recents.push/prune`, `WelcomePage`.
- Produces in `MainWindow`: attributes `project: dict | None`, `roster_id: str | None`; methods `open_project(path: str | None = None) -> bool`, `new_project() -> None`, `switch_roster(rid: str) -> None`, `new_month() -> None`, `_store_active() -> None` (calls `project.store_cfg`), `_show_welcome() -> None`.

- [ ] **Step 1:** Startup: central widget becomes a `QStackedWidget` (welcome page, tabs). `self.cfg = blank_config()`, `self.project = None`; welcome page shown unless a `path` argument is given. Actions needing a project (save, solve, import, exports, rule/doctor tabs) disabled while on welcome; `_enable_project_actions(bool)`.
- [ ] **Step 2:** `open_project(path)`: unsaved check (`_confirm_discard`), `project.load`, on failure `QMessageBox.critical` and stay put (no recents change); on success set `project`, `roster_id` (latest roster), `self.cfg = project.to_cfg(...)`, `path = None` if legacy else the path, push to recents (`QSettings` key `recent_projects`), `refresh_all`, `_reset_history`, show tabs.
- [ ] **Step 3:** `new_project()` (Ctrl+N, asks name and first month via a small dialog), `new_default_cfg` becomes "New project from January 2027 template" using `project.from_cfg(default_config())`. Remove the `blank` "New" action that bypassed projects.
- [ ] **Step 4:** Toolbar: roster combo (names from `roster_ids`) plus "New month..." button -> `project.add_roster` then switch. `switch_roster` calls `_store_active()` first, then loads the other month; undo history reset.
- [ ] **Step 5:** `save_cfg`: `_store_active()` then `project.save`; if `self.path is None` or legacy, always prompt for a `.rsproj.json` path. Export defaults and window title use project name + roster name. `closeEvent` unchanged except it works with the project.
- [ ] **Step 6:** File menu: "Open Recent" submenu (from `recents.prune`), "Close project" returning to welcome (with unsaved check). Welcome page "Import roster app data.json" runs the existing importer into a new project: build `project.from_cfg(blank_config())`, then existing `import_data_json` flow.
- [ ] **Step 7:** Tests `tests/test_startup.py` (offscreen): `test_starts_blank` (`MainWindow()` has `cfg["doctors"] == []`, `cfg["rules"] == []`, welcome page visible); `test_open_garbage_file_stays_on_welcome(tmp_path, monkeypatch)` (monkeypatch `QMessageBox.critical`); `test_open_legacy_then_save_prompts_new_path` (monkeypatch `QFileDialog.getSaveFileName` to return a tmp path; legacy file bytes unchanged afterwards); `test_switch_roster_keeps_unsaved_rule_edits`.
- [ ] **Step 8:** Run `uv run pytest -q`; manually launch `uv run constraint-solver`, confirm welcome screen, template, save, reopen from recents, month switch, solve.
- [ ] **Step 9:** Update `README.md` (startup, project format, day picker) and the Defaults section wording; add file-format summary to `docs/DEVELOPERS.md`.
- [ ] **Step 10:** Commit.

### Task 7: Solver regression guard

**Files:**
- Create: `tests/test_solver_smoke.py`

- [ ] **Step 1:** Test `test_template_solves_and_report_passes`: take `default_config()`, pass through `project.from_cfg`/`to_cfg`, solve with a 20 s limit via `solver.Solver`, assert `report` shows no failed hard constraints. Mark `@pytest.mark.slow`; skip when `RS_SKIP_SLOW` is set.
- [ ] **Step 2:** Run it once; commit.

---

## Self-review notes
- Spec coverage: welcome/recents (T3, T6), format + migration (T2, T6), multi-month (T2, T6), day picker (T4, T5), tests (T1-T7), docs (T6.9).
- Out of scope per spec: rule simplification, splitting `gui.py`.
