# Rosterkit

Qt (PySide6) GUI for editing duty-roster constraints and solving them with OR-Tools CP-SAT.

```sh
uv sync                          # creates ./.venv (this folder is its own uv workspace)
uv run rosterkit         # starts blank: welcome screen with recent projects
uv run rosterkit my.rsproj.json   # open a project directly
uv run --group dev pytest        # run the tests (RS_SKIP_SLOW=1 skips the solver test)
```

## Projects
The app starts empty. The welcome screen offers **Recent projects**, **New project**, **Open project**,
**Import roster app data.json** and an optional **January 2027 template**.

A project (`.rsproj.json`) is one organization with shared doctors, shifts, rules, coverage and
balance settings, plus one roster per month (toolbar **Month** box, **New month...**). The file uses the
roster app's `data.json` layout (`organizations` -> `positions`, `employees`, `shifts`, `rosters` with
`assignments`) plus extra keys: employee `balanced`, shift `code`, organization `rules`, `coverage`,
`balance`, `solver`, and roster `fixed`. Old single-month `.json` configs and plain roster-app
`data.json` files open as projects; saving asks for a new `.rsproj.json` so the original is never
overwritten.

Day fields in rules and fixed assignments show the chosen days as a list with **Add date** and **Add date range** buttons (standard calendar dialogs), giving
entries like `2, 21-25`; nothing selected means every day.

## Tabs
- **Rules**: add, edit, duplicate, enable/disable and reorder constraints. Rule types:
  unavailable/off, required assignment, max shifts per week (you choose the week start day),
  max shifts on selected days, forbidden day->next-day sequence (hard or soft/minimised),
  shift count (shift mix, hard or soft), and total hours range.
- **Doctors**: add/rename/delete (renames propagate to rules and fixed assignments), and toggle
  whether a doctor takes part in hours balancing. Full-month balanced doctors obey the hard spread
  cap; part-month (not yet joined/apprenticeship) balanced doctors get a soft target prorated to
  their active days instead.
- **Shifts & Coverage**: month, shifts and hours, required headcount per shift per weekday,
  and the hours-spread cap and weight for full-month balanced doctors.
- **Fixed assignments**: pinned cells. "Lock doctor from roster" freezes a doctor's whole schedule.
- **Import roster from data.json** (File menu, Ctrl+I): loads a roster exported by the roster app into the
  Roster tab and checks it against the current rules. Lock whole doctors or single days from it to keep
  parts of the existing schedule.
- **Roster**: by-day view (Day / Date / Weekday, shift columns sized to content and stretched to the
  window) and a colour-coded by-doctor calendar. Double-click a day to pin doctors, lock/unlock
  selected days. **Highlight doctors** (two selectors, orange and blue): the chosen doctors are
  coloured and bold while everyone else is dimmed, in both views.
- **Export PDF** (Ctrl+P, toolbar, or Roster tab): A4 landscape, page 1 = roster by day (days 1-15 and 16-n side by side, larger font), page 2 = doctor
  calendar with counts, hours and off days. Opens in your PDF viewer afterwards by default; turn this
  off with File > "Open PDF after export" or the "Open PDF after export" checkbox next to Export PDF
  on the Roster tab.
- **Report**: an independent pass/fail check of every constraint, plus workload and off days.

If the problem is infeasible, the app automatically finds a **minimal set of conflicting rules**.

## January 2027 template
Taken from the roster summary and data.json. Shift hours: Morning 7 h, Night 17 h, Outdoor 6 h.
The defaults include Doctor A's rule: **at most 1 Night per week, weeks running Sat-Fri**.
Unavailable/off rules can be either **Leave / day off** or **Not yet joined / apprenticeship**;
the latter blocks all duty on those days and prorates the doctor's soft workload target to active days.

Preferences are positive rules of type **Prefer assignment (soft)**: choose the doctor(s), shift(s),
preferred weekdays (or days) and a weight. Each selected day the doctor does not work that shift is
penalised, so the solver meets as many as it can without breaking hard rules.
- Doctor A prefers Night on Tuesdays (weight 5).
- Doctor B prefers Friday Nights (weight 10); Jan 15 is missed because they are on leave Jan 15-19.
- Doctor C prefers Nights on Mon/Wed (weight 5).

Doctor D is sick and Doctor C actually does their duties. This is modelled with rules rather than locked
assignments:
- Doctor D: no Nights. Doctor C: no Nights on Saturdays.
- **Covered doctor (shared days)**: Doctor D + Doctor C may share a day only as Doctor D Morning + Doctor C Night,
  or both Outdoor on Saturdays. On Doctor C's off days Doctor D may work. The soft weight (10) minimises
  Doctor C's real working days, so the solver aligns Doctor D's duties with theirs.
- **Group workload**: Doctor C + Doctor D are balanced together as two doctors, so their combined hours sit
  inside 2 x the balanced range (e.g. 262-264 h when the others work 131-132 h).

The solver starts from the current/imported roster when one is present, and falls back to finding a
minimal conflicting set of rules when no roster satisfies the hard constraints.
