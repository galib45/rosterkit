"""Import rosters from the roster app's data.json export.

Format: {"organizations": [{"employees": [{id, name}], "shifts": [{id, name, duration}],
          "rosters": [{name, start, end, assignments: [{date, shift_id, employee_ids}]}]}]}
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from . import model as m


def _clean_name(name: str) -> str:
    return re.sub(r"^\s*(?:dr|mr|mrs|ms|mx|prof)\.?\s+", "", name, flags=re.IGNORECASE).strip()


def list_rosters(path: str | Path) -> list[dict]:
    """Return [{"label", "org", "roster"}] for every roster in the file."""
    data = json.loads(Path(path).read_text())
    out = []
    for org in data.get("organizations", []):
        for r in org.get("rosters", []):
            out.append({"label": f"{r.get('name', r.get('start'))}  ({org.get('name', '')})",
                        "org": org, "roster": r})
    return out


def _map_shift(cfg: dict, shift: dict) -> str | None:
    name = shift.get("name", "").strip().lower()
    for s in cfg["shifts"]:  # exact name, then "Early Morning" -> "Morning"
        if s["name"].lower() == name:
            return s["code"]
    for s in cfg["shifts"]:
        if name.endswith(s["name"].lower()) or s["name"].lower() in name.split():
            return s["code"]
    same = [s["code"] for s in cfg["shifts"] if float(s["hours"]) == float(shift.get("duration", -1))]
    return same[0] if len(same) == 1 else None


def convert(cfg: dict, entry: dict) -> tuple[int, int, dict, list[str]]:
    """Convert one listed roster to (year, month, roster dict, warnings)."""
    org, r = entry["org"], entry["roster"]
    start = dt.date.fromisoformat(r["start"])
    emp = {e["id"]: _clean_name(e["name"]) for e in org.get("employees", [])}
    shifts = {s["id"]: s for s in org.get("shifts", [])}
    known = set(m.doctor_names(cfg))
    warnings: list[str] = []
    roster: dict = {}
    unknown_docs, unknown_shifts, other_month = set(), set(), 0
    for a in r.get("assignments", []):
        date = dt.date.fromisoformat(a["date"])
        if (date.year, date.month) != (start.year, start.month):
            other_month += 1
            continue
        sh = shifts.get(a["shift_id"])
        code = _map_shift(cfg, sh) if sh else None
        if code is None:
            unknown_shifts.add(sh["name"] if sh else a["shift_id"])
            continue
        slot = roster.setdefault(str(date.day), {c: [] for c in m.shift_codes(cfg)})[code]
        for eid in a.get("employee_ids", []):
            name = emp.get(eid, eid)
            if name not in known:
                unknown_docs.add(name)
            elif name not in slot:  # the export can contain duplicate records
                slot.append(name)
    if unknown_docs:
        warnings.append("Not in the employee list (skipped): " + ", ".join(sorted(unknown_docs)))
    if unknown_shifts:
        warnings.append("Unmatched shifts (skipped): " + ", ".join(sorted(unknown_shifts)))
    if other_month:
        warnings.append(f"{other_month} record(s) outside {start:%B %Y} skipped")
    return start.year, start.month, roster, warnings
