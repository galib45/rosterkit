"""Demo template: a small January 2027 roster that shows every rule type and feature.

Every employee name below is invented. What each part demonstrates:

  * Shifts and coverage: Morning 7 h, Night 17 h, Afternoon 6 h; Afternoon is not staffed on the weekend.
  * Balancing: balanced employees share the hours evenly (spread cap 1 h); Avery and Blake are not
    balanced individually but as a pair (see "Group workload").
  * unavailable: leave as a day range, a day list, whole weekdays, single shifts, a soft
    ("rather not") variant, and "not yet joined" (blocks the days, prorates the soft workload target).
  * require / prefer: a hard requirement, a soft requirement, and weighted preferences.
  * max_per_week, max_on_days, shift_count (hard and soft), hours_range.
  * forbid_sequence: hard and soft, for everyone or for a subset of employees.
  * pair_same_day + group_hours: Blake covers Avery's work.
  * fixed: two pinned assignments.
"""

import copy
import datetime as dt

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)
MOVABLE = ["Casey", "Devon", "Emery", "Frankie", "Gray", "Harper"]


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
        {"code": "A", "name": "Afternoon", "hours": 6},
    ],
    # Mon..Sun
    "coverage": {
        "M": [1, 1, 1, 1, 1, 1, 1],
        "N": [1, 1, 1, 1, 1, 1, 1],
        "A": [2, 2, 2, 2, 2, 0, 0],
    },
    "doctors": [
        {"name": "Avery", "balanced": False},
        {"name": "Blake", "balanced": False},
        {"name": "Casey", "balanced": True},
        {"name": "Devon", "balanced": True},
        {"name": "Emery", "balanced": True},
        {"name": "Frankie", "balanced": True},
        {"name": "Gray", "balanced": True},
        {"name": "Harper", "balanced": True},
    ],
    "balance": {"max_spread": 1, "weight": 100},
    "weekend": [SAT, SUN],  # 1 or 2 weekdays, tinted in the Roster tab and PDF (Shifts & Coverage)
    # Pinned cells (Fixed assignments tab)
    "fixed": [
        {"day": 5, "shift": "A", "doctor": "Harper"},
        {"day": 20, "shift": "M", "doctor": "Gray"},
    ],
    "rules": [
        # --- unavailable / off: every way to say "not available" ---
        _r("unavailable", "Casey on leave Jan 15-19 (a day range)", doctors=["Casey"], days="15-19",
           weekdays=[], shifts=[]),
        _r("unavailable", "Devon not yet joined: work starts Jan 10 (soft, prorated target)",
           doctors=["Devon"], absence="not_joined", days="1-9", weekdays=[], shifts=[]),
        _r("unavailable", "Emery off Jan 2 and Jan 21-25 (a day list with a range)", doctors=["Emery"],
           days="2, 21-25", weekdays=[], shifts=[]),
        _r("unavailable", "Emery never works Sundays (weekday filter)", doctors=["Emery"], days="",
           weekdays=[SUN], shifts=[]),
        _r("unavailable", "Emery no Night on Mon/Wed/Sat (weekdays + shift)", doctors=["Emery"], days="",
           weekdays=[MON, WED, SAT], shifts=["N"]),
        _r("unavailable", "Frankie never works Nights (shift filter)", doctors=["Frankie"], days="",
           weekdays=[], shifts=["N"]),
        _r("unavailable", "Gray off Jan 10", doctors=["Gray"], days="10", weekdays=[], shifts=[]),
        _r("unavailable", "Gray would rather avoid Thursdays (soft: penalised, not forbidden)",
           doctors=["Gray"], days="", weekdays=[THU], shifts=[], mode="soft", weight=8),
        _r("unavailable", "Harper off Jan 16-17", doctors=["Harper"], days="16-17", weekdays=[],
           shifts=[]),
        # --- required assignment ---
        _r("require", "Casey must work Morning on Jan 4 (hard)", doctors=["Casey"], days="4",
           weekdays=[], shifts=["M"], mode="hard"),
        _r("require", "Harper should work Morning on Jan 12 (soft)", doctors=["Harper"], days="12",
           weekdays=[], shifts=["M"], mode="soft", weight=6),
        # --- preferences (soft, weighted) ---
        _r("prefer", "Emery prefers Night on Tuesdays", doctors=["Emery"], days="", weekdays=[TUE],
           shifts=["N"], weight=5),
        _r("prefer", "Casey prefers Sunday Nights (Jan 17 is on leave, so it is missed)",
           doctors=["Casey"], days="", weekdays=[SUN], shifts=["N"], weight=10),
        # --- limits ---
        _r("max_per_week", "Emery at most 1 Night per week (weeks run Mon-Sun)", doctors=["Emery"],
           shifts=["N"], max=1, week_start=MON),
        _r("max_on_days", "At most 2 weekend Mornings per doctor", doctors=[], days="", weekdays=[SAT, SUN],
           shifts=["M"], max=2),
        _r("shift_count", "Gray works 3 to 6 Nights in the month (hard range)", doctors=["Gray"],
           shifts=["N"], min=3, max=6, mode="hard"),
        _r("shift_count", "Harper should have 4 to 8 Afternoon shifts (soft range)", doctors=["Harper"],
           shifts=["A"], min=4, max=8, mode="soft", weight=5),
        _r("hours_range", "Gray's monthly hours stay between 120 and 140", doctors=["Gray"], min=120,
           max=140),
        # --- rest rules: day -> next day ---
        _r("forbid_sequence", "No consecutive Nights for anyone", doctors=[], first=["N"], then=["N"],
           mode="hard", weight=10),
        _r("forbid_sequence", "No Morning right after a Night (movable doctors)", doctors=MOVABLE,
           first=["N"], then=["M"], mode="hard", weight=10),
        _r("forbid_sequence", "Minimise any shift after a Night (movable doctors, soft)",
           doctors=MOVABLE, first=["N"], then=[], mode="soft", weight=10),
        # --- Blake covers Avery's work ---
        _r("unavailable", "Avery no Nights (the covered doctor)", doctors=["Avery"], days="",
           weekdays=[], shifts=["N"]),
        _r("unavailable", "Blake no Night on Saturdays", doctors=["Blake"], days="", weekdays=[SAT],
           shifts=["N"]),
        _r("pair_same_day", "Blake covers Avery (same day: Avery M + Blake N; Wed: both Afternoon)",
           a="Avery", b="Blake", combos=[{"a": "M", "b": "N", "weekdays": []},
                                         {"a": "A", "b": "A", "weekdays": [WED]}],
           workday_weight=10),
        _r("group_hours", "Avery + Blake balanced together as two doctors (combined = 2 x range)",
           doctors=["Avery", "Blake"], tolerance=0),
    ],
    "solver": {"time_limit": 60, "workers": 8},
    "roster": {},
}


def default_config() -> dict:
    """The demo template as a fresh, independent config."""
    return copy.deepcopy(DEFAULT_CONFIG)


def blank_config(year: int | None = None, month: int | None = None) -> dict:
    """Start-from-scratch configuration: standard shift scaffold, no employees, rules or coverage."""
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
