# Porting the roster solver to Zig + a C wrapper + OR-Tools C++ + CUI

A guide for the person (or small team) who will do the port. It is written to be read once from top to
bottom, then used as a reference. It assumes you know Zig and C reasonably well, have seen C++ build
systems before, and have never looked at this codebase. Nothing in here has been compiled; where I am
unsure of an exact API or version I say so, and you should check it against the versions you actually use.

Read `docs/DEVELOPERS.md` first (20 minutes). It explains the Python app this guide is porting.

The Python app is itself an AI-written feasibility prototype (see the README). Treat it as the reference for
*behaviour*, verified by its tests and the oracle in section 3, not as a polished design to copy line by line.
The internal config key `doctors` means employees; it keeps its historical name so old project files load.

---

## 1. What you are building, and whether to build it

**The target stack**

| Layer | Python app today | Port |
|---|---|---|
| Application, data model, file formats, report | Python | **Zig** |
| Constraint solving | OR-Tools CP-SAT via `ortools.sat.python` | **OR-Tools C++** (same engine) behind a thin **C wrapper** |
| UI | PySide6 (Qt) | **CUI** (<https://github.com/yappologistic/CUI>), an immediate-mode C99 UI library |
| PDF export | Qt `QPdfWriter` + HTML | Something you pick, see section 11 |

**What you gain:** one small native binary (CUI apps are a few hundred KB; OR-Tools adds tens of MB),
no Python runtime or Qt to ship, fast startup.

**What you lose, honestly:**

- CUI is new (1.0 came out in November 2026; at the time of writing the current release is 1.5) and
  much of it was written with AI assistance, according to its own README. Expect rough edges and
  budget time to read its source.
- CUI has **no screen reader support** and only partial IME/complex-script support (see its README,
  "Limitations"). If anyone who uses this app needs accessibility, stop here and consider Qt (C++)
  or Dear ImGui plus a different plan. Non-Latin text (for example Bangla, Arabic or CJK) matters if rosters will contain such names; test
  that in week one (section 10.6).
- You rebuild things Qt gave you free: PDF writing, file dialogs (CUI has some), undo/redo plumbing,
  rich-text table cells.
- The solver does not get faster. CP-SAT is the same engine in both languages. The Python app is not
  slow because of Python; model building is a tiny fraction of the solve time.

If the real goal is "a single executable", the port is reasonable. If the goal is "faster solves", it
will not help.

---

## 2. The shape of the port

```text
                    ┌──────────────────────────────────────────────┐
                    │                  Zig app                     │
                    │                                              │
   project.rsproj ─►│ project.zig ─► Cfg (one month) ─► validate   │
                    │                   │                          │
                    │        ┌──────────┼──────────────┐           │
                    │        ▼          ▼              ▼           │
                    │   ui/ (CUI)   solver.zig     report.zig      │
                    │                   │        (independent!)    │
                    └───────────────────┼──────────────────────────┘
                                        │  C ABI (cpsat.h)
                            ┌───────────▼───────────┐
                            │  cpsat_wrap.cc (C++)  │
                            └───────────┬───────────┘
                                        ▼
                               OR-Tools C++ (CP-SAT)
```

Three rules keep the port sane:

1. **Keep the `Cfg` concept.** The Python app has one plain dict (`cfg`) for the *active month*; the solver,
   report and PDF export only ever see that. Do the same: one Zig struct for one month, built from the
   project file on load. See `project.py` (`to_cfg` / `store_cfg`).
2. **The C wrapper is dumb.** It knows about variables, linear constraints and a solve call. It knows
   nothing about employees, rosters or rules. All roster knowledge stays in Zig.
3. **Port in this order, and prove each step against the Python app** (section 12). UI comes last.

---

## 3. Before you write code: build an oracle

The Python app is your test oracle. Spend the first day producing fixtures you will check the port
against for the next two months.

1. Install the Python app (`uv sync`) and make sure `uv run pytest` passes.
2. Write a small script (outside the repo's `src/`) that, for each of a handful of configs, saves:
   - the `cfg` as JSON (take them from `project.to_cfg`, or from `defaults.default_config()`),
   - the **solver result**: status, objective, and the roster,
   - the **report**: `report.check(cfg, roster)` as JSON and `report.stats(...)`,
   - `model.describe(cfg, rule)` for every rule (these strings are shown in the UI),
   - `model.parse_days` / `format_days` / `select_days` outputs for tricky inputs.
3. Make configs on purpose: the demo template; a config with each rule type alone; a
   deliberately infeasible one (to test conflict diagnosis); one with a `not_joined` employee; one in a
   28-day February; one with a covered-employee pair (`pair_same_day`).

CP-SAT is not deterministic across versions or worker counts, so do **not** compare rosters
cell-for-cell. Compare: status, objective value (exactly, when the status is OPTIMAL), and "does the
independent report pass on the Zig-produced roster". Section 12 explains.

---

## 4. Building OR-Tools C++ and linking it from Zig

This is the part that eats the first week. Plan for it.

### 4.1 Getting OR-Tools

Two routes:

- **Prebuilt C++ archives** from the OR-Tools GitHub releases. Fastest. You get headers plus
  `libortools.so` (or `.dylib` / `.dll`) and its dependencies bundled alongside.
- **Build from source with CMake** (`-DBUILD_DEPS=ON` fetches abseil, protobuf and friends). Slow
  (long compile, several GB of disk), but you control the compiler and flags.

Pin an exact OR-Tools version in your repo (a `third_party/ortools-VERSION` note is enough). The Python
app's `pyproject.toml` asks for `ortools>=9.10`; pick one version and keep the Python oracle on the
same one so objective values agree. Recent releases require a modern C++ standard (C++17 for older ones,
C++20 for newer, check the release notes of the one you pick).

### 4.2 The C++ standard library trap (read this twice)

Zig links `libc++` (LLVM's) when you call `linkLibCpp()`. Prebuilt OR-Tools on Linux is normally built
against **libstdc++** (GCC's). Mixing the two in one process gives either link errors or, worse, crashes
that only appear at runtime. There are three ways out:

| Option | How | Verdict |
|---|---|---|
| **A. Isolate behind a shared library (recommended for v1)** | Build `cpsat_wrap.cc` + OR-Tools with your system compiler (g++ or clang++) into `libcpsat_wrap.so`. Zig only ever sees the **C** header and links that one `.so`. No C++ ABI crosses the boundary. | Simplest, most robust. |
| B. Compile everything with `zig c++` | Build OR-Tools from source with `CC="zig cc" CXX="zig c++"`, so the whole stack uses libc++. | Gives one static-ish binary and easy cross-compiles, but you own OR-Tools build breakage. Try it only after A works. |
| C. Link libstdc++ from Zig | `exe.linkSystemLibrary("stdc++")` with a `gnu` target. | Works on Linux if your Zig target's glibc matches; fragile on other OSes. |

Start with **A**. The cost is shipping `libcpsat_wrap.so` and `libortools.so` next to your executable
(set an rpath like `$ORIGIN`). You can revisit later.

### 4.3 A build layout that works

```text
roster/
  build.zig
  src/              (Zig)
  native/
    cpsat.h         (the C API, section 5)
    cpsat_wrap.cc   (C++ implementation)
    CMakeLists.txt  (builds libcpsat_wrap.so against OR-Tools)
  third_party/ortools/   (unpacked OR-Tools, or your build of it)
```

`native/CMakeLists.txt` finds OR-Tools (`find_package(ortools CONFIG REQUIRED)`) and builds one shared
library linking `ortools::ortools`. Have `build.zig` call it as a build step (`b.addSystemCommand` running
`cmake --build`) or, while you iterate, just build it by hand and point Zig at the output.

In `build.zig`, the Zig side is short:

```zig
// Sketch only: the build API changes between Zig releases; check yours.
exe.addIncludePath(b.path("native"));
exe.addLibraryPath(b.path("native/build"));
exe.linkSystemLibrary("cpsat_wrap");
exe.addRPath(.{ .cwd_relative = "$ORIGIN" });   // Linux; macOS uses @executable_path
exe.linkLibC();
```

CUI is plain C, so Zig can compile it directly, which is its biggest convenience:

```zig
exe.addIncludePath(b.path("third_party/cui/include"));
exe.addCSourceFiles(.{ .root = b.path("third_party/cui/src"),
    .files = &cui_sources,   // every src/*.c except the platform backends you don't want
    .flags = &.{"-std=c99"} });
```

CUI ships a CMake build and also says you can drop in `cui.h` and `cui.c` from a release; the release
single-file form is easier from Zig than listing ~60 source files. Prefer that. Check CUI's "Getting
started" page for the exact platform defines and, on Linux, the X11 dev package (`libx11-dev`).

### 4.4 Windows and macOS

Plan for Linux first. Both others add work: on Windows the wrapper must be a DLL with exported symbols
(`__declspec(dllexport)`), and OR-Tools wants MSVC unless you build it yourself. On macOS set
`@rpath`/`@executable_path` and expect to sign/notarize if you distribute. Do not promise all three
platforms until one works end to end.

---

## 5. The C wrapper

### 5.1 Design

Expose CP-SAT as **opaque model handle + integer variable handles + a handful of constraint calls**.
Variables are plain `int32_t` (CP-SAT's own variable index), so Zig never touches a C++ object. There
are no exceptions across the boundary: every call returns an error code or a status, and the C++ side
wraps its body in `try { } catch (...)`.

Everything in `solver.py` reduces to these operations:

| Python (`solver.py`) | Needed in the wrapper |
|---|---|
| `NewBoolVar` | `cpsat_new_bool` |
| `NewIntVar(lo, hi)` | `cpsat_new_int` |
| `Add(sum(...) == / <= / >= k)` with optional `.OnlyEnforceIf(g)` | `cpsat_add_linear` with bounds and optional enforcement literal |
| `AddAtMostOne` | `cpsat_add_at_most_one` |
| `AddMaxEquality`, `AddMinEquality`, `AddAbsEquality` | three calls |
| `Minimize(sum of weighted terms)` | `cpsat_add_objective_term`, `cpsat_set_objective_offset` |
| `AddHint` | `cpsat_add_hint` |
| `AddAssumptions` / `ClearAssumptions` | `cpsat_set_assumptions` |
| solver parameters | a few setters |
| `StopSearch`, solution callback | stop flag and progress callback |
| `Value`, `ObjectiveValue`, `SufficientAssumptionsForInfeasibility` | result accessors |

### 5.2 The header (`cpsat.h`)

```c
#ifndef CPSAT_H
#define CPSAT_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

typedef struct cpsat_model  cpsat_model;
typedef struct cpsat_result cpsat_result;

#define CPSAT_NO_LIT INT32_MIN   /* "no enforcement literal" (negative values mean negation in CP-SAT) */

cpsat_model *cpsat_model_new(void);
void         cpsat_model_free(cpsat_model *);

int32_t cpsat_new_bool(cpsat_model *);
int32_t cpsat_new_int (cpsat_model *, int64_t lo, int64_t hi);
int32_t cpsat_not     (int32_t bool_var);               /* literal for "not x" */

/* lo <= sum(coeffs[i] * vars[i]) <= hi, only enforced when `enforce` is true (or always if CPSAT_NO_LIT).
   Use INT64_MIN / INT64_MAX for an open side. */
int cpsat_add_linear(cpsat_model *, const int32_t *vars, const int64_t *coeffs, int n,
                     int64_t lo, int64_t hi, int32_t enforce);
int cpsat_add_at_most_one(cpsat_model *, const int32_t *lits, int n);
int cpsat_add_max_eq(cpsat_model *, int32_t target, const int32_t *vars, int n);
int cpsat_add_min_eq(cpsat_model *, int32_t target, const int32_t *vars, int n);
int cpsat_add_abs_eq(cpsat_model *, int32_t target, int32_t var);   /* target == |var|; see 5.4 for expressions */

int cpsat_add_objective_term(cpsat_model *, int32_t var, int64_t coeff);
void cpsat_set_objective_offset(cpsat_model *, int64_t offset);  /* constants from w*(1 - work) */

void cpsat_add_hint(cpsat_model *, int32_t var, int64_t value);
void cpsat_set_assumptions(cpsat_model *, const int32_t *lits, int n);   /* replaces previous */

typedef struct {
  double  max_seconds;
  int32_t workers;            /* 0 = solver default */
  int32_t linearization_level;/* the app uses 2 */
} cpsat_params;

typedef void (*cpsat_progress_fn)(void *user, double elapsed, double best, double bound, int solutions);

/* `stop_flag` may be NULL. If non-NULL, setting *stop_flag = 1 from another thread ends the search. */
cpsat_result *cpsat_solve(cpsat_model *, const cpsat_params *, volatile int32_t *stop_flag,
                          cpsat_progress_fn cb, void *user);

/* status: 0 UNKNOWN, 1 MODEL_INVALID, 2 FEASIBLE, 3 INFEASIBLE, 4 OPTIMAL (verify the numbering you map) */
int     cpsat_result_status(const cpsat_result *);
double  cpsat_result_objective(const cpsat_result *);
double  cpsat_result_wall_time(const cpsat_result *);
int64_t cpsat_result_value(const cpsat_result *, int32_t var);
int     cpsat_result_core(const cpsat_result *, int32_t *out, int cap);   /* returns count */
const char *cpsat_result_error(const cpsat_result *);                     /* NULL when fine */
void    cpsat_result_free(cpsat_result *);

#ifdef __cplusplus
}
#endif
#endif
```

Treat that as a sketch to adapt, not a finished header.

### 5.3 The C++ side: what to call

Check these against the OR-Tools version you vendor; names have moved between releases.

- Model building: `operations_research::sat::CpModelBuilder` (header `ortools/sat/cp_model.h`). It
  gives you `NewBoolVar()`, `NewIntVar(Domain)`, `AddLinearConstraint`, `AddAtMostOne`,
  `AddMaxEquality`, `AddMinEquality`, `AddAbsEquality`, `AddHint`, `AddAssumptions`,
  `ClearAssumptions`, `Minimize`, and `Constraint::OnlyEnforceIf`. Store it inside your
  `cpsat_model` struct. You will probably prefer to keep your own arrays of `BoolVar`/`IntVar` and
  index into them, because `int32_t` handles need to map back to C++ objects. `BoolVar::index()` and
  `IntVar::index()` give the proto index directly.
- Solving: `SolveCpModel(model.Build(), &sat_model)` (header `ortools/sat/cp_model_solver.h`) with an
  `operations_research::sat::Model` you configure first:
  - parameters: `sat_model.Add(NewSatParameters(params_proto))`
    (`max_time_in_seconds`, `num_workers`, `linearization_level`; older versions call the worker
    parameter `num_search_workers`),
  - live progress: `sat_model.Add(NewFeasibleSolutionObserver(fn))` where `fn` receives the
    `CpSolverResponse` (it has objective value, best bound, wall time),
  - stopping: `sat_model.GetOrCreate<TimeLimit>()->RegisterExternalBooleanAsLimit(&flag)`.
- Results come back as a `CpSolverResponse`: `status()`, `objective_value()`, `wall_time()`,
  `solution(var_index)`, and `sufficient_assumptions_for_infeasibility()` (a list of literal indices).

The callback is invoked from a CP-SAT worker thread. The Zig callback you pass must be thread-safe
(write numbers into an atomic/mutex-protected struct, section 8.4).

### 5.4 Two gotchas

- **Objective constants.** `solver.py` builds penalties like `w * (1 - work)`, which has a constant part.
  The Python solver reports `ObjectiveValue() / obj_scale`, constant included. If you drop constants,
  the optimum roster is the same but the **objective number shown to users changes**, and your
  differential tests (section 12) will fail. Sum the constants on the Zig side and call
  `cpsat_set_objective_offset` (CP-SAT supports an objective offset).
- **`AddAbsEquality(dev, k*n[d] - sum_full)`** takes an *expression* in Python. In C++ the builder
  accepts `LinearExpr`. Easiest through a C ABI: in Zig create an `IntVar t` with a linear equality
  `t == expr`, then call `abs_eq(dev, t)`. Same for the max/min equalities if you ever pass expressions.

### 5.5 Alternative: use OR-Tools' own C API

Some OR-Tools releases ship a C entry point for CP-SAT that takes a **serialized `CpModelProto`** and
returns a serialized response (look under `ortools/sat/c_api/`). It sounds attractive, but you would need
to write protobuf bytes from Zig, and the version I know of has no solution callback or stop hook. Write
your own wrapper unless you have a reason not to.

---

## 6. Module map: Python to Zig

Port in this order. Each row is a reasonably self-contained unit.

| # | Python | Zig | Notes |
|---|---|---|---|
| 1 | `model.py` days/weeks helpers (`parse_days`, `format_days`, `select_days`, `weeks`, `num_days`, `weekday`) | `days.zig` | Pure functions. Port with tests first. Weekday: Monday = 0. Needs a small civil-calendar function (days in month, weekday of a date); Zig has no date library you want to trust, write ~30 lines. |
| 2 | `model.py` schema, `RULE_TYPES`, `describe`, `validate` | `cfg.zig`, `rules.zig` | See 6.1. |
| 3 | `model.py` `load`/`save`, `project.py` | `project.zig` | `std.json`. See 6.2. |
| 4 | `importer.py` | `importer.zig` | Shift-name matching, `Dr.` prefix stripping. |
| 5 | `solver.py` | `solver.zig` + `native/` | Section 7. The big one. |
| 6 | `report.py` | `report.zig` | Section 9. Keep it independent of the solver. |
| 7 | `defaults.py` | `defaults.zig` or a JSON file | Embed the demo template as a JSON file with `@embedFile`. Much simpler than porting the Python helper code. |
| 8 | `pdf_export.py` | `pdf.zig` | Section 11. |
| 9 | `gui.py`, `daypicker.py`, `welcome.py`, `recents.py` | `ui/*.zig` | Section 10. |

### 6.1 Representing rules

Rules in Python are free-form dicts, with `RULE_TYPES` describing which keys each type has. In Zig do
**not** reproduce a dict. Use a tagged union:

```zig
const Rule = struct {
    enabled: bool = true,
    note: []const u8 = "",
    body: Body,
    const Body = union(enum) {
        unavailable: Unavailable,
        require: Require,
        prefer: Prefer,
        max_per_week: MaxPerWeek,
        max_on_days: MaxOnDays,
        forbid_sequence: ForbidSequence,
        shift_count: ShiftCount,
        pair_same_day: PairSameDay,
        group_hours: GroupHours,
        hours_range: HoursRange,
    };
};
```

Keep the JSON field names exactly as in `RULE_TYPES` (`doctors`, `days`, `weekdays`, `shifts`, `mode`,
`weight`, ...) so existing project files load unchanged. Write a custom `jsonParse` that reads the
`"type"` string and dispatches. Unknown rule types: keep the raw JSON and show it as a disabled, read-only
rule rather than dropping it, so you never lose a user's data.

An employee/shift selector appears in many rules ("empty list means everyone / any shift"). Store the
lists as given and resolve "empty means all" in one helper (`ruleEmployees`, `ruleShifts`), as
`model.rule_employees` and `rule_shifts` do. Getting this wrong silently changes constraints.

### 6.2 Project file and ids

Follow `project.py` closely (it is 280 lines and tested). Points where Zig differs:

- UUIDs: generate version-4 UUIDs with `std.crypto.random`; format as text. There is no `uuid` in `std`.
- Employees are matched by **name** on `store_cfg`, not id. Do the same, or the rename and deletion bugs
  that were fixed late in the Python port (renames silently emptying other months) will come back.
- Keep unknown JSON fields. Use `std.json.Value` for the parts of an employee/shift/roster you do not
  model, and write them back. The Python code preserves them by updating dicts in place; in Zig you must
  do it on purpose.
- Duplicate assignment records in roster-app files are merged on read.
- **Plan for sync (see `docs/plan.md`, Plan A).** Cloud sync of projects is planned for the Python app. Write
  the Zig project code so it can follow: save atomically (temp file, then rename), keep JSON key order
  stable, and keep the merge and migration logic as pure functions over JSON values with no UI or file
  access. The planned design needs only HTTP and JSON (`std.http.Client`, `std.json`) and deliberately
  avoids CRDT libraries, whose Rust cores you would have to wrap in C.
- `weekend` is an organisation-level extension key: a list of one or two weekday numbers (Mon=0 .. Sun=6),
  stored next to `balance`. Files without it mean Friday only (`[4]`); the demo template uses Saturday +
  Sunday (`[5, 6]`). Read it through one helper (`weekend_days`) so the default lives in one place.

### 6.3 Memory strategy

Use arenas, and use them boldly:

- one arena for the loaded **project** (freed on close),
- one **per-solve** arena (model build indices, result copy), freed when the solve finishes,
- a **frame** arena reset every UI frame for temporary strings.

The Python app deep-copies `cfg` before solving so the GUI thread can keep editing. In Zig, do the
same: serialize or clone the month's `Cfg` into the per-solve arena and hand the solver thread only that
copy. The solver thread must never read the live `Cfg`.

---

## 7. Porting the solver

Read `solver.py` once end to end, then port it in the same order as the file, because later parts
depend on earlier ones. The structure is simple even though the file is long.

### 7.1 Variables

One boolean `x[employee][day][shift]` for every employee, day and shift code. Index them in a flat array:
`idx = (employee * ndays + (day-1)) * nshifts + shift`. Per employee per day: at most one shift
(`AddAtMostOne`), always on.

### 7.2 Hard constraints are *grouped*

Every hard constraint belongs to a **group** with its own enforcement boolean `g`, and each constraint
is added as "enforced if `g`". Normal solving then fixes all `g = true`. For diagnosis, the groups
become *assumptions* so CP-SAT can say which ones conflict. This is the reason rules keep labels
(`"Rule 3: ..."`). Keep it: your wrapper needs `enforce` on linear constraints and `set_assumptions`.

Groups the solver creates: daily coverage; each fixed assignment; the hours-spread cap; and one per
hard rule. Soft rules and `prefer` create no group.

### 7.3 The rules, in plain language

| Rule | Hard version | Soft version |
|---|---|---|
| `unavailable` | `x == 0` for each selected employee/day/shift (all shifts if `not_joined`; `not_joined` is always hard) | penalty `weight * x` |
| `require` | for each employee and selected day: sum of the listed shifts `== 1` | penalty `weight * (1 - sum)` |
| `prefer` | (always soft) | penalty `weight * (1 - sum)` per selected day |
| `max_per_week` | per employee, per week (week start day configurable): sum of listed shifts `<= max` | none |
| `max_on_days` | per employee: sum of listed shifts over all selected days `<= max` | none |
| `forbid_sequence` | `first`-shift on day t plus `then`-shift on t+1 `<= 1`, for t in 1..n-1 | bool `v >= a + b - 1`, penalty `weight * v` |
| `shift_count` | `min <= count <= max` | `under`/`over` int vars, penalty `weight * (under + over)` |
| `hours_range` | `min <= hours <= max` | none |
| `pair_same_day` | for every pair of shifts not in the allowed combos (for that weekday): `x[a,t,sa] + x[b,t,sb] <= 1`; plus a soft "busy" boolean per day with weight | (soft part only) |
| `group_hours` | combined full-month-equivalent hours within `n * lo ..n * hi` of the balanced employees | none |

"Selected days" always means `select_days`: a day is selected if it is in the `days` list (or the list
is empty) **and** its weekday is in `weekdays` (or that list is empty).

### 7.4 Hours balance, the hard part

This is the most intricate piece, so port it line by line and test it separately.

- Employees flagged `balanced` split into **full-month** (active every day) and **part-month** (some days
  blocked by `not_joined` rules) groups. Employees with zero active days are dropped.
- Every balanced employee gets `h = total hours worked` and a **normalised** `n = h * factor`, where
  `factor = L / active_days` and `L` is the least common multiple of the month length and all relevant
  active-day counts. This turns "hours per active day" into integers so CP-SAT can compare employees who
  worked different numbers of days. Use `i64` and check for overflow; the Python app has arbitrary
  precision integers and Zig does not.
- Among **full-month** employees (needs at least two): `hi = max(n)`, `lo = min(n)`, `spread = hi - lo`.
  If a spread cap exists, add the hard constraint `spread <= cap * f0` as its own group. If the balance
  weight is nonzero, add `weight * spread` to the objective.
- If there is *no* full-month employee but at least two part-month ones, balance them only softly.
- If both groups exist, each part-month employee gets `dev = |k * n - sum(n of full)|` (k = number of full
  employees), penalised by the weight. That is the soft "prorated target".
- All other soft penalties are multiplied by the same scale factor `obj_scale` so trade-offs stay the
  same, and the reported objective is divided by `obj_scale` at the end.

When you are unsure what a number means, run the Python solver on a small config and print the
intermediate values. Do this for scaling especially.

### 7.5 Solve, warm start, diagnose

The flow in `Solver.solve`:

1. `validate(cfg)`; if there are errors, return `INVALID` with the messages. Do not call the solver.
2. Build the model.
3. **Warm start:** if a roster already exists (previous solve or an import) and you are not diagnosing,
   add a hint for every `x` (true if that employee is on that shift that day).
4. **Normal solve:** fix every group literal to true (`g == 1`), run with the configured workers (the
   app's default is 8) and time limit (default 30 s), `linearization_level = 2`.
5. **Diagnose:** do not fix the group literals; pass them as **assumptions** and use **one worker**.
   CP-SAT only returns a reliable infeasibility core single-threaded.
6. If a normal solve says `INFEASIBLE`, the UI automatically re-runs in diagnose mode.
7. The core from CP-SAT is sufficient but not minimal. The Python code then **shrinks** it: repeatedly
   try removing one group and re-solving (5 s, 1 worker); if the rest is still infeasible, keep it removed.
   Port `_shrink` and `_infeasible_with` exactly. Expect diagnosis to be the slowest operation.

### 7.6 Threads, progress and cancel

- Run the solve on a `std.Thread`. Give it its own copy of the config and its own arena.
- Cancel: a shared `std.atomic.Value(i32)` whose pointer you hand to the wrapper as `stop_flag`. The UI
  sets it to 1 on Esc/Stop.
- Progress: the wrapper calls your callback on a CP-SAT worker thread. Store `elapsed`, `best`,
  `bound`, `solutions` under a mutex (or in atomics). The UI thread reads them every ~200 ms (the Python
  app uses a timer).
- Result handoff: the solver thread puts a finished result in a mutex-guarded slot and **wakes the UI
  loop**. CUI is event-driven and sleeps when nothing happens, so the UI will not notice a result unless
  something wakes it. Look in `cui_app.h` for a wake/post-event function (I did not verify the name); if
  there is none, request periodic frames while a solve is running.

---

## 8. Other logic worth knowing

### 8.1 `describe()` strings

`model.describe` renders each rule as a sentence shown in the Rules table and in the report. Users read
these, so port them faithfully (copy the Python strings and test against the oracle output from
section 3).

### 8.2 `validate()`

Returns a list of human-readable errors. Port it as a function returning a list of owned strings. The UI
shows them; the solver refuses to run if the list is non-empty. One of the checks: `weekend`, when present,
must be one or two different integers in 0..6.

### 8.3 Fixed assignments, "lock" and the roster

Pinned cells (`fixed`) become hard groups. "Lock employee from roster" and "lock selected days" are UI
conveniences that turn the *current roster* into `fixed` entries. Port the UI actions later; the solver
only sees `fixed`.

### 8.4 Importer

`importer.py` converts the roster app's `data.json` into a roster for the active month: strip a leading
title (`Dr`, `Mr`, `Mrs`, `Ms`, `Mx`, `Prof`, with or without a dot) from names, map shift names (exact match, then "Early Morning" to "Morning", then by
hours), skip unknown employees/shifts and report warnings. Port with the user's real sample file as a
fixture.

---

## 9. The report

`report.zig` must remain **independent** of the solver: it re-checks the finished roster against the
rules using its own code and never imports `solver.zig`. That independence is the whole point; the
report is what tells you the solver model is right. Do not "share" helper code between them, other than
the day-selection functions from step 1.

Gotcha: `report.py` uses Python `Fraction` for full-month-equivalent hours. Zig has no rational type.
Write a tiny `Frac { num: i128, den: i128 }` with normalise/compare, or compare by cross-multiplication.
Do not use floats; the Python checks assert exact equality at range edges.

---

## 10. The UI with CUI

### 10.1 The mental shift

Qt is **retained**: you create widgets once and update them. CUI is **immediate-mode**: every frame you
call functions that describe the screen, and your own variables are the state.

```c
// CUI, as in its own hello example
while (cui_app_frame(app)) {
    cui_ctx *ui = cui_app_ui(app);
    cui_column(ui, .pad = 32, .gap = 16, .width = CUI_FILL) {
        if (cui_button(ui, "Click me", .variant = CUI_BUTTON_PRIMARY)) clicks++;
        cui_textf(ui, "Clicked %d times", clicks);
    }
}
```

What that means for the port:

- There is no `refresh_all()`. Do not port the Python code that rebuilds tables after each change. Draw
  from the data every frame and the table is always current.
- "Signals and slots" disappear. A button call returns `true` on the frame it is clicked; handle the
  action right there.
- Your app state is one big struct (`App`): the open project, the active `Cfg`, selection indices,
  open-dialog flags, text buffers. Components take pointers into it (`bool *open`, `int *index`).
- CUI is C and you call it from Zig through `@cImport`. Many of its calls are macros using designated
  initialisers (`.pad = 32`). `@cImport` cannot expand those macros, so you will call the `_ex`
  functions with an options struct yourself (for example `cui_button_ex(ui, label, &opts)`), or write a
  small C shim file with `static inline` helper functions that take plain arguments and let Zig call
  the shim. Plan a `ui_shim.c` from day one; it saves a lot of friction.
- Text fields write into fixed `char[N]` buffers you own (`cui_input_ex(ui, id, buf, cap, &opts)`).
  Allocate buffers inside your `App` state; copy into/out of your data structures when a field is
  committed.

### 10.2 Qt-to-CUI map

These names come from the CUI header; confirm exact signatures there.

| Python app | CUI |
|---|---|
| `QMainWindow`, `QTabWidget` | `cui_app_create`, `cui_tabs` (`cui_tabs_ex` with an `int *index`) |
| menu bar | `cui_menu_bar_begin`, `cui_menu_bar_menu_*`, `cui_menu_item_ex` |
| toolbar | a `cui_row` of buttons |
| `QTableWidget` (rules, employees, shifts, fixed) | `cui_table_begin_ex` with `cui_table_column`s, `cui_table_row(selected)`, `cui_table_cell_text` |
| `QDialog` (rule dialog etc.) | `cui_dialog_begin(ui, title, &open, ...)` / `cui_dialog_end`, with `cui_dialog_footer_begin` for OK/Cancel |
| `QLineEdit` | `cui_input_ex` |
| `QComboBox` | `cui_select_ex` |
| `QCheckBox` | `cui_checkbox_ex` |
| `QSpinBox` | `cui_number_ex` |
| employee check list | `cui_multi_select_ex` (takes `bool *selected`) |
| toast / status bar messages | `cui_toast_ex`, status-bar components |
| `QFileDialog` | `cui_file_picker` or `cui_app_file_dialog` (see `cui_app.h`) |
| `QMessageBox` yes/no | a small `cui_dialog` you write once and reuse |
| `QProgressBar` | CUI progress components |

### 10.3 The rule dialog's day selection

The Python app uses a custom list with "Add date" and "Add date range" buttons (stored as the text
`"2, 21-25"`). CUI already has what you need, so you do not have to port `daypicker.py`:

- `cui_date_picker_ex` for a single date, `cui_date_range_picker_ex` for a range, or `cui_calendar` /
  `cui_range_calendar` embedded inline. Dates are `cui_date { year, month, day }`.
- Keep the stored value as a **bitmask or sorted list of day numbers** (`u32` is enough: bit 1..31), and
  convert to/from the `"2, 21-25"` text only when reading/writing project files, using `days.zig`.
- UI: show the chosen entries as chips or a list; "Add date" and "Add date range" open a picker, and the
  result's days are OR'd into the mask. Constrain the pickers to the rule's month (CUI date pickers
  may not support min/max; if not, clamp the result yourself and tell the user).
- When a rule has days beyond the current month's length (rules are shared across months), drop them
  with a note, as the Python picker does.

### 10.4 Undo/redo

The Python app snapshots the whole `cfg` on every change. In Zig, an equivalent that is cheap and hard to
get wrong: keep a ring of **serialized JSON snapshots** of the active `Cfg` (a few KB each). Undo =
parse the previous snapshot into a fresh arena. Do not try to build a command-pattern undo system;
snapshots match the existing behaviour and are much less code.

A change is "one undo step" per user action. In immediate mode that means: take the snapshot *before*
you mutate, in the same code path as the mutation (for example when the dialog's OK is pressed), not
every frame.

### 10.5 Things CUI does not give you

- **PDF.** See section 11.
- **Rich-text table cells** (the Python app colours and dims employee names with `RichTextDelegate`). Use
  CUI's own per-cell drawing components; check the table docs and gallery examples.
- **Weekend tint that works in dark themes.** The Roster tab tints weekend rows (and the empty weekend cells
  of the employee calendar). A fixed pastel with the theme's light text is unreadable in a dark theme, so the
  Python app picks a light or a dark tint from the palette. Do the same: choose the tint from the theme's
  background lightness and keep the normal text colour.
- **Screen reader support.** None. Decide up front whether that is acceptable.
- **Inline IME composition.** The text being composed appears in the system's candidate window, not
  inline in the field (per its README).

### 10.6 Test Bangla text on day one

If employee names or notes will ever be Bangla (or other complex scripts), build a ten-line CUI program
that shows a text field and a label, load a font with Bangla coverage, and type conjuncts. CUI's README
says complex-script shaping is partial and experimental, and CJK only works once you add a fallback
font. Finding out in week one is cheap; finding out after the UI is built is not. If it fails, your
options are another UI toolkit or restricting names to Latin.

### 10.7 CUI risk management

- Vendor a specific CUI release (the single-file `cui.h`/`cui.c` or a git tag); do not track `master`.
- Wrap the handful of components you use behind your own small functions (`ui.button(...)`), so a
  later swap (to Dear ImGui, say) touches one file instead of every screen.
- Read the CUI example apps first (`examples/todo.c`, `examples/tracker.c`, `examples/settings.c`);
  they are the best documentation of idiomatic use.

---

## 11. PDF and CSV export

CSV is trivial. For PDF, the Python app renders an A4 landscape document: page 1 roster by day (a table),
page 2 an employee calendar with counts, hours and off days. The configured weekend days are tinted on both
pages (the date row on page 1, the day header on page 2); nothing else is tinted.

Options:

1. **Hand-written minimal PDF writer in Zig.** Tables of text with fixed fonts are within reach: a PDF
   is a text file with objects, a cross-reference table and content streams. Use the built-in
   Helvetica/Courier base fonts and you need no embedding. Cheapest if names are Latin-only. Bangla
   needs embedded fonts and shaping, which is a lot of work.
2. **libharu** (C, easy to call from Zig). Handles fonts and pages, no shaping for complex scripts.
3. **Cairo + Pango** (C). Handles complex scripts and layout properly, but pulls in big dependencies and
   makes static distribution hard.
4. **Write HTML and ask the user's browser to print.** Almost no code, worse experience.

Make the layout a pure function of `(Cfg, roster) -> []DrawOp` (text at x,y, rectangles, colours) and
keep the PDF encoder separate. Then you can test the layout without PDF and change encoders later.

---

## 12. Testing: how you know the port is right

Do these in order. Each one is a milestone with a visible pass/fail.

**M1: pure functions.** Port `parse_days`, `format_days`, `select_days`, `weeks`, calendar helpers. Run
the same input vectors you captured from Python. Use Zig's `test` blocks.

**M2: JSON round trip.** Load every fixture `cfg`/project, write it back, compare as JSON (ignoring key
order and whitespace). Add the user's real roster-app `data.json` and the legacy single-month configs.

**M3: solver CLI.** A small command-line program: `solve cfg.json --time 20` that prints status,
objective and the roster as JSON. No UI. This is the hardest milestone; get it right before anything
else. Pass criteria, per fixture:

- status matches the oracle (OPTIMAL vs FEASIBLE can differ if you hit the time limit; give both the
  same generous limit, or use a small config),
- objective equals the oracle's when both are OPTIMAL (exactly; if it differs by a constant you dropped
  an objective offset, section 5.4),
- `report` (the Zig one, then also the **Python** one fed with the Zig roster) shows no failures,
- the infeasible fixture produces the same set of conflicting rule labels (the minimal core may be
  one of several equally valid sets; compare against the Python output, and accept any set that is
  itself infeasible and minimal when re-checked).

**M4: report.** Feed the *Python* solver's rosters into the Zig report and the Zig solver's rosters into
the Python report. Both directions must agree with each fixture's expected pass/fail list.

**M5: UI skeleton.** Welcome page, open/save project, tabs showing read-only tables. Then editing.

**M6: full parity checklist.** Walk the README's feature list item by item: rules add/edit/duplicate/
delete/reorder/enable, employees rename/delete (check that other months follow), shifts and coverage,
fixed assignments, import, solve/diagnose/stop, roster by-day and by-employee views, highlight employees,
PDF/CSV, recents, new month, unsaved-changes prompts, undo/redo.

A tip: keep the Python app around as a development tool even after the port ships. It is the quickest
way to answer "is this a bug in my port, or does the original do that too?"

---

## 13. Suggested order and rough effort

Rough figures for one experienced developer; they assume the OR-Tools build goes smoothly.

| Phase | Work | Estimate |
|---|---|---|
| 0 | Oracle fixtures; OR-Tools built and linking; hello-world wrapper call from Zig | 3 to 7 days |
| 1 | Days/calendar/JSON/project/importer | 4 to 6 days |
| 2 | Wrapper + solver (rules, balance, diagnose, cancel) | 8 to 12 days |
| 3 | Report | 3 to 5 days |
| 4 | UI (tables, dialogs, tabs, roster views, undo) | 15 to 25 days |
| 5 | PDF, polish, packaging | 5 to 10 days |

The UI is the biggest uncertainty, mostly because of CUI's age and the rich table views (roster calendar
with colours and highlighting).

---

## 14. Pitfalls checklist

Print this and tick it off.

- [ ] OR-Tools and your wrapper built with the same C++ standard library; Zig sees only the C header.
- [ ] Project save is atomic, and project/merge code does not touch the UI, so planned sync and rule
      simplification (`docs/plan.md`) can be ported or added without a rewrite.
- [ ] Pinned OR-Tools version, same as the Python oracle.
- [ ] Objective offset included, objective divided by `obj_scale`.
- [ ] Group literals fixed true for normal solves, assumptions only in diagnose mode (single worker).
- [ ] All integer maths in `i64` (or `i128` in the report) with overflow checks around the LCM scaling.
- [ ] Rules/solves/report agree on what "selected days" means (one shared function).
- [ ] "Empty employee list = everyone" and "empty shift list = any shift" handled in one place.
- [ ] Solver thread works on a copy; the UI never reads solver state without a lock.
- [ ] UI wakes up when a solve finishes.
- [ ] Employee/shift renames and deletes update **all months** of a project, not just the active one.
- [ ] Unknown JSON fields survive a load/save cycle.
- [ ] Opening an old file never overwrites it; conversion needs a new file name on save.
- [ ] Bangla (or other) text tested in CUI before the UI is built.
- [ ] CUI vendored at a specific version, with your own thin wrappers around the components you use.
- [ ] Days beyond the month length (rules are shared across months) are dropped safely in the editor.

---

## 15. Licences and distribution

- OR-Tools: Apache 2.0. CUI: MIT. Zig: MIT. Fonts bundled with CUI have their own licences; keep the
  notices (CUI ships a `THIRD_PARTY.md`).
- Ship `libortools` and its dependencies' licences with your binary.
- OR-Tools' shared library is large (tens of MB). If size matters, look at a static link or at stripping
  unused solver components after you have a working build, not before.

---

## 16. Where to look when stuck

- This repo: `docs/DEVELOPERS.md`, `docs/plan.md` (planned sync and rule simplification), `src/rosterkit/solver.py` (the source of truth for the model),
  `report.py`, `project.py`, and `tests/`.
- OR-Tools CP-SAT C++ docs and the `ortools/sat/` headers (`cp_model.h`, `cp_model_solver.h`).
- CUI: `include/cui/cui.h` (it is heavily commented), `include/cui/cui_app.h`, the `examples/` folder,
  and the live component gallery on its site.
- Zig: the language reference and the build-system documentation for your exact Zig version (the build
  API changes often).
