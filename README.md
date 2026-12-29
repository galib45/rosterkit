# Rosterkit

Employee shift scheduling for any organisation: shops, factories, clinics, restaurants, call centres, security
teams. A Qt (PySide6) desktop app where you describe your staff, shifts and rules (leave, preferences, rest
between shifts, limits, fairness) and let OR-Tools CP-SAT build a roster that satisfies them, then check it and
export it as PDF or CSV.

## AI disclosure and project status

- **This application was written entirely by AI.** All source code, tests, documentation and screenshots were
  produced by AI coding assistants (including Anthropic's Claude) working from the owner's instructions. No
  part of it was written by hand. Review it before relying on it for real schedules.
- **It is a feasibility prototype.** Its purpose was to find out which features can be implemented and how well
  the CP-SAT model handles them, not to be a finished product.
- **The owner plans to rewrite it in Zig, using this version as the reference.** The plan for that is in
  [docs/PORTING-GUIDE-ZIG.md](docs/PORTING-GUIDE-ZIG.md). Expect this Python version to be a working reference
  and test oracle rather than a long-term, supported product. Further plans are in [docs/plan.md](docs/plan.md).

```sh
uv sync                          # creates ./.venv (this folder is its own uv workspace)
uv run rosterkit         # starts blank: welcome screen with recent projects
uv run rosterkit my.rsproj.json   # open a project directly
uv run --group dev pytest        # run the tests (RS_SKIP_SLOW=1 skips the solver test)
```

## Screenshots
All taken from the [demo template](#demo-template) after solving it (regenerate with
`uv run python scripts/screenshots.py`).

| | |
|---|---|
| **Welcome** ![Welcome](docs/screenshots/01-welcome.png) | **Rules** ![Rules](docs/screenshots/02-rules.png) |
| **Employees** ![Employees](docs/screenshots/03-employees.png) | **Shifts & Coverage** ![Shifts and coverage](docs/screenshots/04-shifts-coverage.png) |
| **Fixed assignments** ![Fixed assignments](docs/screenshots/05-fixed-assignments.png) | **Roster** (two employees highlighted) ![Roster](docs/screenshots/06-roster.png) |
| **Report** ![Report](docs/screenshots/07-report.png) | **Pin a day** ![Pin day dialog](docs/screenshots/10-pin-day-dialog.png) |
| **Rule dialog** (day list, weekdays, shifts, hard/soft) ![Rule dialog](docs/screenshots/08-rule-dialog.png) | **Covered employee rule** ![Covered employee rule](docs/screenshots/09-rule-dialog-covered-employee.png) |
| **PDF page 1** (roster by day) ![PDF page 1](docs/screenshots/11-pdf-page-1.png) | **PDF page 2** (employee calendar) ![PDF page 2](docs/screenshots/12-pdf-page-2.png) |

## Projects
The app starts empty. The welcome screen offers **Recent projects**, **New project**, **Open project**,
**Import roster app data.json** and an optional **demo template**.

A project (`.rsproj.json`) is one organization with shared employees, shifts, rules, coverage and
balance settings, plus one roster per month (toolbar **Month** box, **New month...**). The file uses the
roster app's `data.json` layout (`organizations` -> `positions`, `employees`, `shifts`, `rosters` with
`assignments`) plus extra keys: employee `balanced`, shift `code`, organization `rules`, `coverage`,
`balance`, `weekend`, `solver`, and roster `fixed`. Old single-month `.json` configs and plain roster-app
`data.json` files open as projects; saving asks for a new `.rsproj.json` so the original is never
overwritten.

Day fields in rules and fixed assignments show the chosen days as a list with **Add date** and **Add date range** buttons (standard calendar dialogs), giving
entries like `2, 21-25`; nothing selected means every day.

## Tabs
- **Rules**: add, edit, duplicate, enable/disable and reorder constraints. Rule types:
  unavailable/off, required assignment, max shifts per week (you choose the week start day),
  max shifts on selected days, forbidden day->next-day sequence (hard or soft/minimised),
  shift count (shift mix, hard or soft), and total hours range.
- **Employees**: add/rename/delete (renames propagate to rules and fixed assignments), and toggle
  whether an employee takes part in hours balancing. Full-month balanced employees obey the hard spread
  cap; part-month (not yet joined/onboarding) balanced employees get a soft target prorated to
  their active days instead.
- **Shifts & Coverage**: month, shifts and hours, required headcount per shift per weekday,
  the weekend (one or two weekdays: Saturday + Sunday in the demo template, Friday for older files; tinted in the Roster tab and the PDF, in light and
  dark themes), and the hours-spread cap and weight for full-month balanced employees.
- **Fixed assignments**: pinned cells. "Lock employee from roster" freezes an employee's whole schedule.
- **Import roster from data.json** (File menu, Ctrl+I): loads a roster exported by the roster app into the
  Roster tab and checks it against the current rules. Lock whole employees or single days from it to keep
  parts of the existing schedule.
- **Roster**: by-day view (Day / Date / Weekday, shift columns sized to content and stretched to the
  window) and a colour-coded by-employee calendar. Double-click a day to pin employees, lock/unlock
  selected days. **Highlight employees** (two selectors, orange and blue): the chosen employees are
  coloured and bold while everyone else is dimmed, in both views.
- **Export PDF** (Ctrl+P, toolbar, or Roster tab): A4 landscape, page 1 = roster by day (days 1-15 and 16-n side by side, larger font), page 2 = employee
  calendar with counts, hours and off days. Opens in your PDF viewer afterwards by default; turn this
  off with File > "Open PDF after export" or the "Open PDF after export" checkbox next to Export PDF
  on the Roster tab.
- **Report**: an independent pass/fail check of every constraint, plus workload and off days.

If the problem is infeasible, the app automatically finds a **minimal set of conflicting rules**.

## Demo template
**New project from demo template** (welcome screen or File menu) loads a small January 2027 roster with
eight invented employees, built to show every feature. Shifts: Morning 7 h, Night 17 h, Afternoon 6 h
(no Afternoon shift on the weekend, Saturday and Sunday). Open the Rules tab to see each example, then press Solve.

| Feature | Example in the template |
|---|---|
| Unavailable / off | Casey on leave Jan 15-19 (range); Emery off "2, 21-25" (list + range) and never Sundays (weekday filter); Frankie never works Nights (shift filter) |
| Not yet joined / onboarding | Devon starts Jan 10: blocks Jan 1-9 and prorates the soft workload target |
| Soft unavailable | Gray would rather avoid Thursdays (penalised, not forbidden) |
| Required assignment | Casey must work Morning Jan 4 (hard); Harper should work Morning Jan 12 (soft) |
| Prefer assignment | Emery prefers Tuesday Nights (weight 5); Casey prefers Sunday Nights (weight 10) |
| Max shifts per week | Emery at most 1 Night per week, weeks running Mon-Sun |
| Max shifts on selected days | At most 2 weekend Mornings per employee |
| Shift count | Gray works 3-6 Nights (hard); Harper should have 4-8 Afternoon shifts (soft) |
| Total hours range | Gray stays within 120-140 h |
| Forbidden sequence | No consecutive Nights (everyone); no Morning after Night and a soft "minimise any shift after Night" (selected employees) |
| Covered employee + group workload | Blake covers Avery's work; the pair is balanced together as two employees |
| Fixed assignments | Harper Afternoon on Jan 5 and Gray Morning on Jan 20 are pinned |
| Weekend | Saturday and Sunday are the weekend: tinted in the Roster tab and the PDF (set one or two days in Shifts & Coverage) |
| Balancing | Six balanced employees share hours within a 1 h spread |

The template is a normal project: edit anything, or use it as a starting point.
