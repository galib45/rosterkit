"""Roster configuration model: data layout, rule types and helpers.

A configuration is a plain JSON-serialisable dict:

{
  "year": 2027, "month": 1,
  "shifts":   [{"code": "M", "name": "Morning", "hours": 7}, ...],
  "coverage": {"M": [1,1,1,1,1,1,1], ...},      # required count per weekday, Mon..Sun
  "doctors":  [{"name": "Casey", "balanced": true}, ...],
  "balance":  {"max_spread": 1, "weight": 100},  # hours balance among balanced employees
  "weekend":  [4],                               # 1 or 2 weekdays (Mon=0..Sun=6) marked as weekend
  "fixed":    [{"day": 1, "shift": "M", "doctor": "Avery"}, ...],
  "rules":    [{"type": "unavailable", "enabled": true, "note": "", ...}, ...],
  "solver":   {"time_limit": 30, "workers": 8},
  "roster":   {"1": {"M": ["Avery"], "N": ["Casey"], "O": []}, ...}   # last solution
}
"""

from __future__ import annotations

import calendar
import copy
import datetime as dt
import json
from pathlib import Path

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# --------------------------------------------------------------------------
# Rule types. Each field: (key, kind, label, default)
# kinds: employees, shifts, weekdays (multi-select; empty = all),
#        days (text like "1-15, 23"; empty = all), int, weekday, mode, absence,
#        employee (single employee), combos (list of {"a": code, "b": code, "weekdays": [...]})
# Days and weekdays combine as a filter: a day is selected when it is in
# `days` (or days is empty) AND its weekday is in `weekdays` (or empty).
# --------------------------------------------------------------------------
ABSENCE_KINDS = ("leave", "not_joined")

RULE_TYPES: dict[str, dict] = {
    "unavailable": {
        "label": "Unavailable / off",
        "help": "Employees cannot work the given shifts on the selected days "
                "(empty shifts = any shift, empty days+weekdays = every day). "
                "Soft mode turns it into a preference: each such assignment is penalised. "
                "Absence type 'Not yet joined / onboarding' blocks all shifts on those days and "
                "gives the employee a soft workload target prorated to their active days (leave keeps "
                "the normal full-month hard balance).",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("absence", "absence", "Absence type", "leave"),
            ("days", "days", "Days of month", ""),
            ("weekdays", "weekdays", "Weekdays", []),
            ("shifts", "shifts", "Shifts", []),
            ("mode", "mode", "Mode", "hard"),
            ("weight", "int", "Soft weight", 5),
        ],
    },
    "require": {
        "label": "Required assignment",
        "help": "Each listed employee must work one of the given shifts on every selected day. "
                "Soft mode makes it a preference: days where the requirement is not met are penalised.",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("days", "days", "Days of month", ""),
            ("weekdays", "weekdays", "Weekdays", []),
            ("shifts", "shifts", "Shifts (any of)", []),
            ("mode", "mode", "Mode", "hard"),
            ("weight", "int", "Soft weight", 10),
        ],
    },
    "prefer": {
        "label": "Prefer assignment (soft)",
        "help": "Preference, not a requirement: on each selected day the listed employees should work one "
                "of the given shifts. Every selected day they do not is penalised by the weight, so the "
                "solver meets as many as it can without breaking hard rules.",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("shifts", "shifts", "Preferred shifts (any of)", []),
            ("days", "days", "Days of month", ""),
            ("weekdays", "weekdays", "Preferred weekdays", []),
            ("weight", "int", "Weight", 5),
        ],
    },
    "max_per_week": {
        "label": "Max shifts per week",
        "help": "For each listed employee: at most N of the given shifts in every week "
                "(week starts on the chosen weekday; partial weeks at month edges count too).",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("shifts", "shifts", "Shifts", []),
            ("max", "int", "Max per week", 1),
            ("week_start", "weekday", "Week starts on", 5),
        ],
    },
    "max_on_days": {
        "label": "Max shifts on selected days",
        "help": "For each listed employee: at most N of the given shifts over the selected days "
                "(e.g. at most 1 Friday Morning per employee).",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("days", "days", "Days of month", ""),
            ("weekdays", "weekdays", "Weekdays", []),
            ("shifts", "shifts", "Shifts", []),
            ("max", "int", "Max count", 1),
        ],
    },
    "forbid_sequence": {
        "label": "Forbidden sequence (day -> next day)",
        "help": "An employee working a 'first' shift must not work a 'then' shift on the next day. "
                "Soft mode only penalises it (minimise occurrences).",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("first", "shifts", "First-day shifts", []),
            ("then", "shifts", "Next-day shifts", []),
            ("mode", "mode", "Mode", "hard"),
            ("weight", "int", "Soft weight", 10),
        ],
    },
    "shift_count": {
        "label": "Shift count (shift mix)",
        "help": "For each listed employee: total of the given shifts in the month must be "
                "between min and max (soft mode penalises each unit outside the range).",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("shifts", "shifts", "Shifts", []),
            ("min", "int", "Min", 0),
            ("max", "int", "Max", 31),
            ("mode", "mode", "Mode", "hard"),
            ("weight", "int", "Soft weight", 5),
        ],
    },
    "pair_same_day": {
        "label": "Covered employee (shared days)",
        "help": "The covering employee actually does the covered employee's work. They may only both "
                "work on the same day in one of the allowed combinations (e.g. covered Morning + "
                "covering Night; both Afternoon on Saturdays). On the covering employee's off days the "
                "covered employee may work any shift. The soft weight minimises the covering employee's real "
                "working days (own work + covered work), favouring shared days.",
        "fields": [
            ("a", "doctor", "Covered employee", ""),
            ("b", "doctor", "Covering employee", ""),
            ("combos", "combos", "Allowed same-day combinations", []),
            ("workday_weight", "int", "Soft weight per real working day of the covering employee", 10),
        ],
    },
    "group_hours": {
        "label": "Group workload",
        "help": "The listed employees are balanced together, as if they were that many full-month "
                "balanced employees: their combined full-month-equivalent hours must lie between N x the "
                "lowest and N x the highest hours among full-month balanced employees (e.g. 262-264 h "
                "for 2 employees when the others work 131-132 h), widened by the tolerance.",
        "fields": [
            ("doctors", "doctors", "Employees in the group", []),
            ("tolerance", "int", "Tolerance (h, on combined hours)", 0),
        ],
    },
    "hours_range": {
        "label": "Total hours range",
        "help": "For each listed employee: total hours in the month between min and max.",
        "fields": [
            ("doctors", "doctors", "Employees", []),
            ("min", "int", "Min hours", 0),
            ("max", "int", "Max hours", 999),
        ],
    },
}


def new_rule(rtype: str) -> dict:
    rule = {"type": rtype, "enabled": True, "note": ""}
    for key, _kind, _label, default in RULE_TYPES[rtype]["fields"]:
        rule[key] = copy.deepcopy(default)
    return rule


# --------------------------------------------------------------------------
# Calendar helpers
# --------------------------------------------------------------------------
DEFAULT_WEEKEND = [4]  # Friday


def weekend_days(cfg: dict) -> list[int]:
    """The 1-2 weekdays (Mon=0..Sun=6) marked as weekend; Friday when the config has none."""
    wk = sorted({int(d) for d in cfg.get("weekend") or DEFAULT_WEEKEND if 0 <= int(d) <= 6})
    return wk[:2] or list(DEFAULT_WEEKEND)


def num_days(cfg: dict) -> int:
    return calendar.monthrange(int(cfg["year"]), int(cfg["month"]))[1]


def weekday(cfg: dict, day: int) -> int:
    return dt.date(int(cfg["year"]), int(cfg["month"]), day).weekday()


def parse_days(text: str, ndays: int) -> list[int]:
    """Parse '1-15, 23' into a sorted list of days. Raises ValueError on bad input."""
    out: set[int] = set()
    for part in str(text).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = (int(p) for p in part.split("-", 1))
            if a > b:
                a, b = b, a
            rng = range(a, b + 1)
        else:
            rng = range(int(part), int(part) + 1)
        for d in rng:
            if not 1 <= d <= ndays:
                raise ValueError(f"day {d} outside 1..{ndays}")
            out.add(d)
    return sorted(out)


def format_days(days: list[int]) -> str:
    days = sorted(set(days))
    parts, i = [], 0
    while i < len(days):
        j = i
        while j + 1 < len(days) and days[j + 1] == days[j] + 1:
            j += 1
        parts.append(str(days[i]) if i == j else f"{days[i]}-{days[j]}")
        i = j + 1
    return ", ".join(parts)


def select_days(cfg: dict, rule: dict) -> list[int]:
    n = num_days(cfg)
    days = parse_days(rule.get("days", ""), n) or list(range(1, n + 1))
    wds = set(rule.get("weekdays") or [])
    if wds:
        days = [d for d in days if weekday(cfg, d) in wds]
    return days


def is_not_joined(rule: dict) -> bool:
    return rule.get("type") == "unavailable" and rule.get("absence", "leave") == "not_joined"


def not_joined_days(cfg: dict) -> dict[str, set[int]]:
    """Selected days per employee covered by enabled 'Not yet joined' absence rules."""
    out: dict[str, set[int]] = {d: set() for d in doctor_names(cfg)}
    for r in cfg.get("rules", []):
        if not r.get("enabled", True) or not is_not_joined(r):
            continue
        days = select_days(cfg, r)
        for d in rule_doctors(cfg, r):
            out.setdefault(d, set()).update(days)
    return out


def active_days(cfg: dict) -> dict[str, list[int]]:
    """Days each employee is active for workload balancing (excludes not-joined days)."""
    nj = not_joined_days(cfg)
    n = num_days(cfg)
    return {d: [t for t in range(1, n + 1) if t not in nj.get(d, set())]
            for d in doctor_names(cfg)}


def weeks(cfg: dict, week_start: int) -> list[list[int]]:
    """Split the month into weeks starting on `week_start` (0=Mon .. 6=Sun)."""
    out: list[list[int]] = []
    for d in range(1, num_days(cfg) + 1):
        if not out or weekday(cfg, d) == week_start:
            out.append([])
        out[-1].append(d)
    return out


def doctor_names(cfg: dict) -> list[str]:
    return [d["name"] for d in cfg["doctors"]]


def shift_codes(cfg: dict) -> list[str]:
    return [s["code"] for s in cfg["shifts"]]


def rule_doctors(cfg: dict, rule: dict) -> list[str]:
    names = doctor_names(cfg)
    return [d for d in (rule.get("doctors") or names) if d in names]


def rule_shifts(cfg: dict, rule: dict, key: str = "shifts") -> list[str]:
    codes = shift_codes(cfg)
    return [s for s in (rule.get(key) or codes) if s in codes]


def shift_name(cfg: dict, code: str) -> str:
    for s in cfg["shifts"]:
        if s["code"] == code:
            return s["name"]
    return code


# --------------------------------------------------------------------------
# Human-readable description of a rule
# --------------------------------------------------------------------------
def _join_doctors(cfg, rule):
    docs = rule.get("doctors") or []
    if not docs or set(docs) >= set(doctor_names(cfg)):
        return "Everyone"
    return ", ".join(docs)


def _join_shifts(cfg, rule, key="shifts", empty="any shift"):
    s = rule.get(key) or []
    if not s:
        return empty
    return "/".join(shift_name(cfg, c) for c in s)


def _days_text(rule):
    parts = []
    if str(rule.get("days", "")).strip():
        parts.append(f"day {rule['days']}")
    if rule.get("weekdays"):
        parts.append("on " + "/".join(WEEKDAYS[w] for w in sorted(rule["weekdays"])))
    return " ".join(parts) or "every day"


def describe(cfg: dict, rule: dict) -> str:
    t = rule["type"]
    who = _join_doctors(cfg, rule)
    if t == "unavailable":
        if is_not_joined(rule):
            return f"{who}: not yet joined / onboarding - {_days_text(rule)}"
        soft = " [soft/avoid]" if rule.get("mode") == "soft" else ""
        if not rule.get("shifts"):
            return f"{who}: off - {_days_text(rule)}{soft}"
        return f"{who}: no {_join_shifts(cfg, rule)} - {_days_text(rule)}{soft}"
    if t == "pair_same_day":
        combos = "; ".join(
            f"{rule['a']} {shift_name(cfg, c['a'])} + {rule['b']} {shift_name(cfg, c['b'])}"
            + (" (" + "/".join(WEEKDAYS[w] for w in sorted(c["weekdays"])) + ")" if c.get("weekdays") else "")
            for c in rule.get("combos", [])) or "never"
        return f"{rule['b']} covers {rule['a']}: same day only as {combos}"
    if t == "group_hours":
        n = len(rule.get("doctors") or [])
        tol = f" +/- {rule['tolerance']} h" if rule.get("tolerance") else ""
        return (f"{' + '.join(rule.get('doctors') or [])}: combined hours within {n} x balanced range"
                f" (lowest..highest){tol}")
    if t == "prefer":
        w = f", weight {rule.get('weight', 5)}" if rule.get("weight", 5) != 5 else ""
        return f"{who}: prefer {_join_shifts(cfg, rule, empty='any shift')} - {_days_text(rule)}{w}"
    if t == "require":
        soft = " [soft/prefer]" if rule.get("mode") == "soft" else ""
        return f"{who}: must work {_join_shifts(cfg, rule)} - {_days_text(rule)}{soft}"
    if t == "max_per_week":
        ws = WEEKDAYS[int(rule.get('week_start', 5))]
        we = WEEKDAYS[(int(rule.get('week_start', 5)) + 6) % 7]
        return f"{who}: <= {rule['max']} {_join_shifts(cfg, rule, empty='shifts')} per week ({ws}-{we})"
    if t == "max_on_days":
        return f"{who}: <= {rule['max']} {_join_shifts(cfg, rule, empty='shifts')} - {_days_text(rule)}"
    if t == "forbid_sequence":
        m = "soft/minimise" if rule.get("mode") == "soft" else "hard"
        return (f"{who}: no {_join_shifts(cfg, rule, 'first')} followed by "
                f"{_join_shifts(cfg, rule, 'then')} next day [{m}]")
    if t == "shift_count":
        m = "soft" if rule.get("mode") == "soft" else "hard"
        rng = str(rule["min"]) if rule["min"] == rule["max"] else f"{rule['min']}-{rule['max']}"
        return f"{who}: {rng} x {_join_shifts(cfg, rule, empty='all shifts')} [{m}]"
    if t == "hours_range":
        return f"{who}: {rule['min']}-{rule['max']} hours"
    return t


# --------------------------------------------------------------------------
# Validation and I/O
# --------------------------------------------------------------------------
def validate(cfg: dict) -> list[str]:
    errs = []
    n = num_days(cfg)
    names, codes = set(doctor_names(cfg)), set(shift_codes(cfg))
    if len(names) != len(cfg["doctors"]):
        errs.append("Duplicate employee names")
    if len(codes) != len(cfg["shifts"]):
        errs.append("Duplicate shift codes")
    for i, r in enumerate(cfg["rules"], 1):
        if r["type"] not in RULE_TYPES:
            errs.append(f"Rule {i}: unknown type {r['type']}")
            continue
        try:
            parse_days(r.get("days", ""), n)
        except ValueError as e:
            errs.append(f"Rule {i}: bad days ({e})")
        for d in r.get("doctors") or []:
            if d not in names:
                errs.append(f"Rule {i}: unknown employee {d}")
        for key in ("shifts", "first", "then"):
            for s in r.get(key) or []:
                if s not in codes:
                    errs.append(f"Rule {i}: unknown shift {s}")
        if r["type"] == "pair_same_day":
            if r.get("a") not in names or r.get("b") not in names or r.get("a") == r.get("b"):
                errs.append(f"Rule {i}: choose two different employees")
            for c in r.get("combos", []):
                if c.get("a") not in codes or c.get("b") not in codes:
                    errs.append(f"Rule {i}: unknown shift in combination {c}")
        if r["type"] == "unavailable" and r.get("absence", "leave") not in ABSENCE_KINDS:
            errs.append(f"Rule {i}: unknown absence type {r.get('absence')}")
        if r["type"] == "group_hours" and len(r.get("doctors") or []) < 1:
            errs.append(f"Rule {i}: group needs at least one employee")
    wk = cfg.get("weekend")
    if wk is not None and not (isinstance(wk, list) and 1 <= len(set(wk)) <= 2
                               and all(isinstance(d, int) and 0 <= d <= 6 for d in wk)):
        errs.append("Weekend must be one or two different weekdays")
    for f in cfg.get("fixed", []):
        if f["doctor"] not in names or f["shift"] not in codes or not 1 <= int(f["day"]) <= n:
            errs.append(f"Bad fixed assignment {f}")
    return errs


def load(path: str | Path) -> dict:
    cfg = json.loads(Path(path).read_text())
    cfg.setdefault("fixed", [])
    cfg.setdefault("rules", [])
    cfg.setdefault("balance", {"max_spread": None, "weight": 100})
    cfg.setdefault("weekend", list(DEFAULT_WEEKEND))
    cfg.setdefault("solver", {"time_limit": 30, "workers": 8})
    cfg.setdefault("roster", {})
    return cfg


def save(cfg: dict, path: str | Path) -> None:
    Path(path).write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
