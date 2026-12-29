# Rule simplification — feasibility analysis

This is a design note, not shipped functionality. It records why rule simplification is feasible and how it would be built. For how the app works today, see [DEVELOPERS.md](DEVELOPERS.md).

Rule simplification is feasible and low risk. Rules are plain data, and the day selector is already parsed by `parse_days()` and displayed by `format_days()` in `model.py`. Merging `days="1-2"` and `days="3"` into `days="1-3"` needs **no solver changes** — just a canonicalisation pass over `cfg["rules"]`.

**Example:** two rules `Devon: off – day 1, 3-15` and `Devon: off – day 23` that are identical except for `days` merge into one rule `Devon: off – day 1, 3-15, 23`.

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

A separate optional transform could combine rules with **identical days but different doctors** (e.g. two doctors both off on days 1, 10, 15). That is semantically sound too, but it reduces per-rule control, so it should stay off by default.

### UX and side effects

- Add a "Simplify rules…" button in the Rules tab that opens a preview dialog (`#2 + #5 → merged rule`) with Apply/Cancel, then mark the config dirty.
- Hard rules are grouped by enforcement literal for conflict diagnosis, so after merging, an infeasible problem will name the merged rule instead of the two original ones — semantically fine.

### Effort

~100–150 lines in `model.py` plus a preview dialog and tests:

- union/format round-trips,
- equivalence of solutions/objectives before and after simplification,
- overlap and empty-days cases.
