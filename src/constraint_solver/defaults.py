"""January 2027 configuration extracted from the roster summary and data.json.

Shift hours come from data.json: Morning 7 h, Night 17 h, Outdoor 6 h.

Atiya is sick; Galib actually performs her duties. This is modelled with rules
(derived from the January data.json roster) instead of locked assignments:
  - Atiya: no Nights. Galib: no Night on Saturdays, Nights preferably on Mon/Wed.
  - They may only share a day as Atiya Morning + Galib Night, or both Outdoor on
    Saturdays (Galib sees double patients). On Galib's off days Atiya may work.
  - Their combined hours lie within 2 x the balanced doctors' range (e.g. 262-264 h).
"""

import copy
import datetime as dt

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)
MOVABLE = ["Sohan", "Zakaria", "Khushi", "Sharnali", "Toukir", "Kushal"]


def _r(rtype, note="", **kw):
    base = {"type": rtype, "enabled": True, "note": note}
    base.update(kw)
    return base


DEFAULT_CONFIG = {
    "year": 2027,
    "month": 1,
    "shifts": [
        {"code": "M", "name": "Morning", "hours": 7},
        {"code": "N", "name": "Night", "hours": 17},
        {"code": "O", "name": "Outdoor", "hours": 6},
    ],
    # Mon..Sun
    "coverage": {
        "M": [1, 1, 1, 1, 1, 1, 1],
        "N": [1, 1, 1, 1, 1, 1, 1],
        "O": [2, 2, 2, 2, 0, 2, 2],
    },
    "doctors": [
        {"name": "Galib", "balanced": False},
        {"name": "Atiya", "balanced": False},
        {"name": "Sohan", "balanced": True},
        {"name": "Zakaria", "balanced": True},
        {"name": "Khushi", "balanced": True},
        {"name": "Sharnali", "balanced": True},
        {"name": "Toukir", "balanced": True},
        {"name": "Kushal", "balanced": True},
    ],
    "balance": {"max_spread": 1, "weight": 100},
    "fixed": [],
    "rules": [
        # --- leave and eligibility ---
        _r("unavailable", "Sohan off Jan 15-19", doctors=["Sohan"], days="15-19", weekdays=[], shifts=[]),
        _r("unavailable", "Zakaria off Jan 1-15 (except Night Jan 2)", doctors=["Zakaria"],
           days="1, 3-15", weekdays=[], shifts=[]),
        _r("unavailable", "Zakaria only Night on Jan 2", doctors=["Zakaria"], days="2", weekdays=[],
           shifts=["M", "O"]),
        _r("require", "Zakaria Night Jan 2", doctors=["Zakaria"], days="2", weekdays=[], shifts=["N"]),
        _r("unavailable", "Zakaria off Jan 23", doctors=["Zakaria"], days="23", weekdays=[], shifts=[]),
        _r("unavailable", "Khushi off Jan 2 and Jan 21-25", doctors=["Khushi"], days="2, 21-25",
           weekdays=[], shifts=[]),
        _r("unavailable", "Khushi no Fridays", doctors=["Khushi"], days="", weekdays=[FRI], shifts=[]),
        _r("unavailable", "Khushi no Night on Sat/Mon/Wed", doctors=["Khushi"], days="",
           weekdays=[MON, WED, SAT], shifts=["N"]),
        _r("max_per_week", "NEW: Khushi at most 1 Night per week (Sat-Fri)", doctors=["Khushi"],
           shifts=["N"], max=1, week_start=SAT),
        _r("prefer", "Khushi prefers Night on Tuesdays", doctors=["Khushi"], days="",
           weekdays=[TUE], shifts=["N"], weight=5),
        _r("unavailable", "Sharnali off Jan 1, 10 and 15", doctors=["Sharnali"], days="1, 10, 15",
           weekdays=[], shifts=[]),
        _r("unavailable", "Sharnali no Nights", doctors=["Sharnali"], days="", weekdays=[], shifts=["N"]),
        _r("unavailable", "Kushal off Jan 1, 10 and 15", doctors=["Kushal"], days="1, 10, 15",
           weekdays=[], shifts=[]),
        _r("unavailable", "Toukir off Jan 16-17", doctors=["Toukir"], days="16-17", weekdays=[], shifts=[]),
        _r("unavailable", "Toukir no Thursdays", doctors=["Toukir"], days="", weekdays=[THU], shifts=[]),
        # --- additional scheduling rules ---
        _r("prefer", "Sohan prefers Friday Nights (on leave Jan 15)", doctors=["Sohan"], days="",
           weekdays=[FRI], shifts=["N"], weight=10),
        _r("max_on_days", "At most 1 Friday Morning per doctor", doctors=[], days="", weekdays=[FRI],
           shifts=["M"], max=1),
        _r("forbid_sequence", "No consecutive Nights for anyone", doctors=[], first=["N"], then=["N"],
           mode="hard", weight=10),
        _r("forbid_sequence", "No Morning immediately after Night (movable doctors)", doctors=MOVABLE,
           first=["N"], then=["M"], mode="hard", weight=10),
        _r("forbid_sequence", "Minimise any duty following a Night (movable doctors)", doctors=MOVABLE,
           first=["N"], then=[], mode="soft", weight=10),
        # --- Atiya is sick: Galib covers her duties ---
        _r("unavailable", "Atiya no Nights", doctors=["Atiya"], days="", weekdays=[], shifts=["N"],
           mode="hard", weight=5),
        _r("unavailable", "Galib no Night on Saturdays", doctors=["Galib"], days="", weekdays=[SAT],
           shifts=["N"], mode="hard", weight=5),
        _r("prefer", "Galib prefers Nights on Mon/Wed", doctors=["Galib"], days="",
           weekdays=[MON, WED], shifts=["N"], weight=5),
        _r("pair_same_day", "Galib covers Atiya (same day: Atiya M + Galib N; Sat: both Outdoor)",
           a="Atiya", b="Galib", combos=[{"a": "M", "b": "N", "weekdays": []},
                                         {"a": "O", "b": "O", "weekdays": [SAT]}],
           workday_weight=10),
        _r("group_hours", "Galib + Atiya balanced as two doctors (combined = 2 x balanced range)",
           doctors=["Galib", "Atiya"], tolerance=0),
    ],
    "solver": {"time_limit": 60, "workers": 8},
    "roster": {},
}


def default_config() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def blank_config(year: int | None = None, month: int | None = None) -> dict:
    """Start-from-scratch configuration: standard shift scaffold, no doctors, rules or coverage."""
    today = dt.date.today()
    cfg = default_config()
    cfg["year"] = int(year if year is not None else today.year)
    cfg["month"] = int(month if month is not None else today.month)
    cfg["doctors"] = []
    cfg["rules"] = []
    cfg["fixed"] = []
    cfg["roster"] = {}
    cfg["coverage"] = {s["code"]: [0] * 7 for s in cfg["shifts"]}
    cfg["balance"] = {"max_spread": None, "weight": 100}
    return cfg
