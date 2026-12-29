"""Project files: one organization with shared employees/shifts/rules and many monthly rosters.

The file follows the roster app's data.json layout (organizations -> positions, employees, shifts,
rosters with assignments) plus extension keys: employee ``balanced``, shift ``code``, org ``rules``,
``coverage``, ``balance``, ``weekend``, ``solver`` and roster ``fixed``.

The solver, report and PDF code keep working on the single-month ``cfg`` dict (see ``model``);
``to_cfg`` projects one roster into it and ``store_cfg`` writes it back.
"""

from __future__ import annotations

import calendar
import copy
import datetime as dt
import json
import uuid
from pathlib import Path

FORMAT = "rsproj"
VERSION = 1
EXTENSION = ".rsproj.json"

_DEFAULT_SHIFTS = [("M", "Morning", "08:00:00", "15:00:00", 7), ("N", "Night", "15:00:00", "08:00:00", 17),
                   ("A", "Afternoon", "12:00:00", "18:00:00", 6)]


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _num(x):
    x = float(x)
    return int(x) if x == int(x) else x


def _org(project: dict) -> dict:
    return project["organizations"][0]


def _month_label(year: int, month: int) -> str:
    return f"{calendar.month_name[month]} {year}"


def _new_roster(position_id: str, year: int, month: int) -> dict:
    last = calendar.monthrange(year, month)[1]
    now = _now()
    return {"id": _id(), "name": _month_label(year, month), "position_id": position_id,
            "start": f"{year:04d}-{month:02d}-01", "end": f"{year:04d}-{month:02d}-{last:02d}",
            "created_at": now, "updated_at": now, "fixed": [], "assignments": []}


def _find_roster(project: dict, roster_id: str) -> dict:
    for r in _org(project)["rosters"]:
        if r["id"] == roster_id:
            return r
    raise KeyError(roster_id)


def _ym(roster: dict) -> tuple[int, int]:
    d = dt.date.fromisoformat(roster["start"])
    return d.year, d.month


# --------------------------------------------------------------------------
def new_project(name: str = "Untitled", year: int | None = None, month: int | None = None) -> dict:
    today = dt.date.today()
    year = int(year if year is not None else today.year)
    month = int(month if month is not None else today.month)
    pos = {"id": _id(), "name": "Employee"}
    org = {
        "id": _id(), "name": name, "positions": [pos], "employees": [],
        "shifts": [{"id": _id(), "name": n, "code": c, "start": s, "end": e, "duration": h}
                   for c, n, s, e, h in _DEFAULT_SHIFTS],
        "roster_templates": [],
        "rules": [], "coverage": {c: [0] * 7 for c, *_ in _DEFAULT_SHIFTS},
        "balance": {"max_spread": None, "weight": 100}, "weekend": [4],
        "solver": {"time_limit": 30, "workers": 8},
        "rosters": [_new_roster(pos["id"], year, month)],
    }
    return {"format": FORMAT, "version": VERSION, "organizations": [org]}


def from_cfg(cfg: dict, name: str = "Imported") -> dict:
    p = new_project(name, int(cfg["year"]), int(cfg["month"]))
    org = _org(p)
    org["shifts"] = []
    store_cfg(p, org["rosters"][0]["id"], cfg)
    return p


def roster_ids(project: dict) -> list[tuple[str, str]]:
    return [(r["id"], r["name"]) for r in sorted(_org(project)["rosters"], key=lambda r: r["start"])]


def add_roster(project: dict, year: int, month: int) -> str:
    org = _org(project)
    if any(_ym(r) == (year, month) for r in org["rosters"]):
        raise ValueError(f"{_month_label(year, month)} already exists in this project")
    r = _new_roster(org["positions"][0]["id"], year, month)
    org["rosters"].append(r)
    return r["id"]


def to_cfg(project: dict, roster_id: str) -> dict:
    org, r = _org(project), _find_roster(project, roster_id)
    year, month = _ym(r)
    codes = [s["code"] for s in org["shifts"]]
    by_shift = {s["id"]: s["code"] for s in org["shifts"]}
    by_emp = {e["id"]: e["name"] for e in org["employees"]}
    roster: dict = {}
    for a in r.get("assignments", []):
        code = by_shift.get(a["shift_id"])
        if code is None:
            continue
        day = roster.setdefault(str(dt.date.fromisoformat(a["date"]).day), {c: [] for c in codes})
        for eid in a.get("employee_ids", []):
            name = by_emp.get(eid)
            if name and name not in day[code]:  # exports can contain duplicate records
                day[code].append(name)
    return {
        "year": year, "month": month,
        "shifts": [{"code": s["code"], "name": s["name"], "hours": _num(s["duration"])} for s in org["shifts"]],
        "coverage": copy.deepcopy(org["coverage"]),
        "doctors": [{"name": e["name"], "balanced": bool(e.get("balanced", True))} for e in org["employees"]],
        "balance": copy.deepcopy(org["balance"]),
        "weekend": list(org.get("weekend") or [4]),
        "fixed": copy.deepcopy(r.get("fixed", [])),
        "rules": copy.deepcopy(org["rules"]),
        "solver": copy.deepcopy(org["solver"]),
        "roster": roster,
    }


def store_cfg(project: dict, roster_id: str, cfg: dict) -> None:
    org, r = _org(project), _find_roster(project, roster_id)
    # update existing dicts in place so ids and fields from other apps (start/end, extras) survive
    old_shift = {s["code"]: s for s in org["shifts"]}
    shifts = []
    for s in cfg["shifts"]:
        sh = old_shift.get(s["code"]) or {"id": _id(), "start": "", "end": ""}
        sh.update(name=s["name"], code=s["code"], duration=s["hours"])
        shifts.append(sh)
    org["shifts"] = shifts
    old_emp = {e["name"]: e for e in org["employees"]}
    pos = org["positions"][0]["id"]
    employees = []
    for d in cfg["doctors"]:
        e = old_emp.get(d["name"]) or {"id": _id(), "position_id": pos}
        e.update(name=d["name"], balanced=bool(d.get("balanced", True)))
        employees.append(e)
    org["employees"] = employees
    names, codes = {e["name"] for e in employees}, {s["code"] for s in shifts}
    for other in org["rosters"]:  # drop other months' pins for deleted employees/shifts
        other["fixed"] = [f for f in other.get("fixed", []) if f["doctor"] in names and f["shift"] in codes]
    org["coverage"] = copy.deepcopy(cfg["coverage"])
    org["balance"] = copy.deepcopy(cfg["balance"])
    org["weekend"] = list(cfg.get("weekend") or [4])
    org["solver"] = copy.deepcopy(cfg.get("solver") or {"time_limit": 30, "workers": 8})
    org["rules"] = copy.deepcopy(cfg["rules"])

    year, month = int(cfg["year"]), int(cfg["month"])
    last = calendar.monthrange(year, month)[1]
    r.update(start=f"{year:04d}-{month:02d}-01", end=f"{year:04d}-{month:02d}-{last:02d}",
             name=_month_label(year, month), fixed=copy.deepcopy(cfg.get("fixed", [])),
             updated_at=_now())
    emp_id = {e["name"]: e["id"] for e in org["employees"]}
    shift_id = {s["code"]: s["id"] for s in org["shifts"]}
    assignments = []
    for day, slots in sorted((cfg.get("roster") or {}).items(), key=lambda kv: int(kv[0])):
        date = f"{year:04d}-{month:02d}-{int(day):02d}"
        for code, names in slots.items():
            if code in shift_id:
                assignments.append({"date": date, "shift_id": shift_id[code],
                                    "employee_ids": [emp_id[n] for n in names if n in emp_id]})
    r["assignments"] = assignments


def month_taken(project: dict, roster_id: str, year: int, month: int) -> bool:
    """True when a roster other than `roster_id` already covers that month."""
    return any(r["id"] != roster_id and _ym(r) == (year, month) for r in _org(project)["rosters"])


def rename_doctor(project: dict, old: str, new: str) -> None:
    """Rename in the project (keeps the employee id, so every month's assignments follow)."""
    org = _org(project)
    for e in org["employees"]:
        if e["name"] == old:
            e["name"] = new
    for r in org["rosters"]:
        for f in r.get("fixed", []):
            if f["doctor"] == old:
                f["doctor"] = new


def rename_shift(project: dict, old: str, new: str) -> None:
    org = _org(project)
    for s in org["shifts"]:
        if s["code"] == old:
            s["code"] = new
    if old in org["coverage"]:
        org["coverage"][new] = org["coverage"].pop(old)
    for r in org["rosters"]:
        for f in r.get("fixed", []):
            if f["shift"] == old:
                f["shift"] = new


# --------------------------------------------------------------------------
def _code_for(name: str, used: set[str]) -> str:
    base = (name.split()[-1][:1] if name.split() else "X").upper()
    code, i = base, 2
    while code in used:
        code, i = f"{base}{i}", i + 1
    return code


def _normalize(data: dict) -> dict:
    """Fill the extension keys so a plain roster-app data.json is usable as a project."""
    orgs = data.get("organizations")
    if not isinstance(orgs, list) or not orgs or not isinstance(orgs[0], dict):
        raise ValueError("No organization found in this file")
    data["organizations"] = [orgs[0]]
    org = orgs[0]
    org.setdefault("name", "Untitled")
    org.setdefault("positions", [{"id": _id(), "name": "Employee"}])
    org.setdefault("employees", [])
    org.setdefault("shifts", [])
    org.setdefault("rosters", [])
    used: set[str] = {s["code"] for s in org["shifts"] if s.get("code")}
    for s in org["shifts"]:
        if not s.get("code"):
            s["code"] = _code_for(s.get("name", "X"), used)
            used.add(s["code"])
    for e in org["employees"]:
        e.setdefault("balanced", True)
    org.setdefault("rules", [])
    org.setdefault("coverage", {})
    for s in org["shifts"]:
        org["coverage"].setdefault(s["code"], [0] * 7)
    org.setdefault("balance", {"max_spread": None, "weight": 100})
    org.setdefault("weekend", [4])
    org.setdefault("solver", {"time_limit": 30, "workers": 8})
    for r in org["rosters"]:
        r.setdefault("fixed", [])
        r.setdefault("assignments", [])
    if not org["rosters"]:
        today = dt.date.today()
        org["rosters"].append(_new_roster(org["positions"][0]["id"], today.year, today.month))
    data.setdefault("format", FORMAT)
    data.setdefault("version", VERSION)
    return data


def load(path: str | Path) -> dict:
    """Load a project file, a legacy single-month config, or a roster app data.json."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Not a roster project file")
    if "organizations" in data:
        return _normalize(data)
    if all(k in data for k in ("shifts", "doctors", "year", "month")):
        cfg = copy.deepcopy(data)
        cfg.setdefault("fixed", [])
        cfg.setdefault("rules", [])
        cfg.setdefault("balance", {"max_spread": None, "weight": 100})
        cfg.setdefault("weekend", [4])
        cfg.setdefault("coverage", {s["code"]: [0] * 7 for s in cfg["shifts"]})
        return from_cfg(cfg, Path(path).stem)
    raise ValueError("Not a roster project file")


def is_legacy(path: str | Path) -> bool:
    """True when the file is not a native project file (saving must not overwrite it)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("format") != FORMAT
    except (OSError, ValueError, AttributeError):
        return True


def save(project: dict, path: str | Path) -> None:
    Path(path).write_text(json.dumps(project, indent=2, ensure_ascii=False), encoding="utf-8")
