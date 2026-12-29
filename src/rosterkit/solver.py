"""CP-SAT model for the roster."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from . import model as m


@dataclass
class SolveResult:
    status: str
    roster: dict = field(default_factory=dict)  # {"day": {"M": [names], ...}}
    objective: float | None = None
    wall_time: float = 0.0
    conflicts: list[str] = field(default_factory=list)  # labels of conflicting groups
    message: str = ""


class _Builder:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.mdl = cp_model.CpModel()
        self.ndays = m.num_days(cfg)
        self.days = list(range(1, self.ndays + 1))
        self.docs = m.doctor_names(cfg)
        self.codes = m.shift_codes(cfg)
        self.hours = {s["code"]: int(s["hours"]) for s in cfg["shifts"]}
        self.x = {
            (d, t, s): self.mdl.NewBoolVar(f"x_{d}_{t}_{s}")
            for d in self.docs for t in self.days for s in self.codes
        }
        self.penalties: list = []
        self.groups: dict[int, str] = {}  # literal index -> label
        self.lits: dict = {}
        self.assumptions: list = []
        self.hi = self.lo = None  # highest/lowest normalized balanced hours if a range exists
        self.obj_scale = 1
        self._norm_scale = 1
        self._norm_factor: dict[str, int] = {}

    # each hard group gets an enforcement literal (used for infeasibility diagnosis)
    def group(self, label: str):
        lit = self.mdl.NewBoolVar(f"g{len(self.assumptions)}")
        self.groups[lit.Index()] = label
        self.lits[lit.Index()] = lit
        self.assumptions.append(lit)
        return lit

    def work(self, d, t, shifts):
        return sum(self.x[d, t, s] for s in shifts)

    def build(self):
        cfg, mdl, x = self.cfg, self.mdl, self.x

        # coverage
        g = self.group("Daily coverage (General tab)")
        for t in self.days:
            wd = m.weekday(cfg, t)
            for s in self.codes:
                need = int(cfg["coverage"].get(s, [0] * 7)[wd])
                mdl.Add(sum(x[d, t, s] for d in self.docs) == need).OnlyEnforceIf(g)

        # one shift per employee per day (structural, always on)
        for d in self.docs:
            for t in self.days:
                mdl.AddAtMostOne(x[d, t, s] for s in self.codes)

        # fixed assignments
        for f in cfg.get("fixed", []):
            key = (f["doctor"], int(f["day"]), f["shift"])
            if key in x:
                g = self.group(f"Fixed: {f['doctor']} {m.shift_name(cfg, f['shift'])} day {f['day']}")
                mdl.Add(x[key] == 1).OnlyEnforceIf(g)

        # hours balance
        # Full-month balanced employees share the hard spread cap and spread objective.
        # Part-month (not_joined) balanced employees are excluded from that hard spread:
        # their fractional active-day load makes a 1-hour FTE cap brittle. They instead
        # get a soft target matching the full-month group's average FTE rate.
        active = m.active_days(cfg)
        active_count = {d: len(active.get(d, [])) for d in self.docs}
        bal_all = [d["name"] for d in cfg["doctors"] if d.get("balanced")]
        bal = [d for d in bal_all if active_count.get(d, 0) > 0]
        full = [d for d in bal if active_count[d] == self.ndays]
        part = [d for d in bal if active_count[d] < self.ndays]
        # Employees considered in the integer scaling: balanced employees plus group_hours members.
        relevant = set(bal_all)
        for r in cfg["rules"]:
            if r.get("enabled", True) and r["type"] == "group_hours":
                relevant.update(m.rule_doctors(cfg, r))
        scale_lcm = self.ndays
        for d in relevant:
            if active_count.get(d, 0) > 0:
                scale_lcm = math.lcm(scale_lcm, active_count[d])
        f0 = scale_lcm // self.ndays
        self._norm_scale = f0
        self._norm_factor = {d: (scale_lcm // c if c > 0 else 0) for d, c in active_count.items()}
        w = int(cfg.get("balance", {}).get("weight", 100))
        max_shift_h = max(self.hours.values()) if self.hours else 0
        if bal:
            h, n, hmax, nmax = {}, {}, {}, {}
            for d in bal:
                hmax[d] = max_shift_h * active_count[d]  # at most one shift per active day
                factor = self._norm_factor[d]
                nmax[d] = hmax[d] * factor
                h[d] = mdl.NewIntVar(0, hmax[d], f"h_{d}")
                mdl.Add(h[d] == sum(self.hours[s] * x[d, t, s] for t in self.days for s in self.codes))
                n[d] = mdl.NewIntVar(0, nmax[d], f"n_{d}")
                mdl.Add(n[d] == h[d] * factor)
            dom = max(nmax.values())

            balance_terms: list = []
            # When both groups exist, scale the common objective by k so the soft
            # target can compare k * n_part against sum(n_full) with integer coefficients.
            target_k = len(full) if (full and part) else 1

            if len(full) >= 2:
                norms = [n[d] for d in full]
                hi, lo = mdl.NewIntVar(0, dom, "hi"), mdl.NewIntVar(0, dom, "lo")
                mdl.AddMaxEquality(hi, norms)
                mdl.AddMinEquality(lo, norms)
                spread = mdl.NewIntVar(0, dom, "spread")
                mdl.Add(spread == hi - lo)
                cap = cfg.get("balance", {}).get("max_spread")
                if cap is not None and str(cap).strip() != "":
                    g = self.group(f"Balance: hours spread <= {cap}")
                    mdl.Add(spread <= int(cap) * f0).OnlyEnforceIf(g)
                if w:
                    balance_terms.append(w * spread * target_k)
                self.hi, self.lo = hi, lo
            elif not full and len(part) >= 2:
                # No full-month anchor: softly balance part-month employees against
                # each other, but do not make their fractional spread a hard cap.
                norms = [n[d] for d in part]
                hi, lo = mdl.NewIntVar(0, dom, "hi"), mdl.NewIntVar(0, dom, "lo")
                mdl.AddMaxEquality(hi, norms)
                mdl.AddMinEquality(lo, norms)
                spread = mdl.NewIntVar(0, dom, "spread")
                mdl.Add(spread == hi - lo)
                if w:
                    balance_terms.append(w * spread)
                self.hi, self.lo = hi, lo

            if full and part and w:
                k = len(full)
                sum_full = sum(n[d] for d in full)
                sum_full_max = sum(nmax[d] for d in full)
                for d in part:
                    ub = max(k * nmax[d], sum_full_max)
                    dev = mdl.NewIntVar(0, ub, f"dev_{d}")
                    mdl.AddAbsEquality(dev, k * n[d] - sum_full)
                    balance_terms.append(w * dev)

            if balance_terms:
                self.obj_scale = f0 * target_k
                self._balance_terms = balance_terms
            else:
                self._balance_terms = []

        # rules (after balance: group_hours refers to self.hi/lo)
        for i, r in enumerate(cfg["rules"], 1):
            if r.get("enabled", True):
                getattr(self, "_r_" + r["type"])(r, f"Rule {i}: {r.get('note') or m.describe(cfg, r)}")

        # Balance terms are measured in 1/(f0 * target_k) FTE hours. Scale the other soft
        # penalties by the same factor so their trade-off against the balance objective is unchanged.
        if getattr(self, "_balance_terms", None):
            if self.obj_scale != 1:
                self.penalties = [p * self.obj_scale for p in self.penalties]
            self.penalties.extend(self._balance_terms)
        if self.penalties:
            mdl.Minimize(sum(self.penalties))

    # ---- rule implementations -------------------------------------------
    def _r_unavailable(self, r, label):
        not_joined = m.is_not_joined(r)
        soft = r.get("mode") == "soft" and not not_joined
        g = None if soft else self.group(label)
        w = int(r.get("weight", 5))
        shifts = self.codes if not_joined else m.rule_shifts(self.cfg, r)
        for d in m.rule_doctors(self.cfg, r):
            for t in m.select_days(self.cfg, r):
                for s in shifts:
                    if soft:
                        self.penalties.append(w * self.x[d, t, s])
                    else:
                        self.mdl.Add(self.x[d, t, s] == 0).OnlyEnforceIf(g)

    def _r_pair_same_day(self, r, label):
        g = self.group(label)
        a, b = r["a"], r["b"]
        for t in self.days:
            wd = m.weekday(self.cfg, t)
            allowed = {(c["a"], c["b"]) for c in r.get("combos", [])
                       if not c.get("weekdays") or wd in c["weekdays"]}
            for sa in self.codes:
                for sb in self.codes:
                    if (sa, sb) not in allowed:
                        self.mdl.Add(self.x[a, t, sa] + self.x[b, t, sb] <= 1).OnlyEnforceIf(g)
            w = int(r.get("workday_weight", 0))
            if w:  # the coverer really works on any day either of them is working: minimise those days
                busy = self.mdl.NewBoolVar("")
                wa, wb = self.work(a, t, self.codes), self.work(b, t, self.codes)
                self.mdl.Add(busy >= wa)
                self.mdl.Add(busy >= wb)
                self.mdl.Add(busy <= wa + wb)  # tight link gives a much stronger LP bound
                self.penalties.append(w * busy)

    def _r_group_hours(self, r, label):
        if self.hi is None:
            return  # needs at least two balanced employees to define the range
        g = self.group(label)
        docs = m.rule_doctors(self.cfg, r)
        n, tol = len(docs), int(r.get("tolerance", 0)) * self._norm_scale
        total = 0
        for d in docs:
            factor = self._norm_factor.get(d, 0)
            if factor:
                total += factor * sum(self.hours[s] * self.x[d, t, s]
                                      for t in self.days for s in self.codes)
        # per-head FTE hours of the group must fall inside the balanced employees' [lowest, highest] band
        self.mdl.Add(total >= n * self.lo - tol).OnlyEnforceIf(g)
        self.mdl.Add(total <= n * self.hi + tol).OnlyEnforceIf(g)

    def _r_require(self, r, label):
        soft = r.get("mode") == "soft"
        g = None if soft else self.group(label)
        w = int(r.get("weight", 10))
        shifts = m.rule_shifts(self.cfg, r)
        for d in m.rule_doctors(self.cfg, r):
            for t in m.select_days(self.cfg, r):
                work = self.work(d, t, shifts)
                if soft:  # penalise each required day the employee does not work
                    self.penalties.append(w * (1 - work))
                else:
                    self.mdl.Add(work == 1).OnlyEnforceIf(g)

    def _r_prefer(self, r, label):
        w = int(r.get("weight", 5))
        shifts = m.rule_shifts(self.cfg, r)
        for d in m.rule_doctors(self.cfg, r):
            for t in m.select_days(self.cfg, r):
                self.penalties.append(w * (1 - self.work(d, t, shifts)))

    def _r_max_per_week(self, r, label):
        g = self.group(label)
        shifts = m.rule_shifts(self.cfg, r)
        for d in m.rule_doctors(self.cfg, r):
            for wk in m.weeks(self.cfg, int(r.get("week_start", 5))):
                self.mdl.Add(sum(self.work(d, t, shifts) for t in wk) <= int(r["max"])).OnlyEnforceIf(g)

    def _r_max_on_days(self, r, label):
        g = self.group(label)
        shifts = m.rule_shifts(self.cfg, r)
        days = m.select_days(self.cfg, r)
        for d in m.rule_doctors(self.cfg, r):
            self.mdl.Add(sum(self.work(d, t, shifts) for t in days) <= int(r["max"])).OnlyEnforceIf(g)

    def _r_forbid_sequence(self, r, label):
        first = m.rule_shifts(self.cfg, r, "first")
        then = m.rule_shifts(self.cfg, r, "then")
        soft = r.get("mode") == "soft"
        g = None if soft else self.group(label)
        w = int(r.get("weight", 10))
        for d in m.rule_doctors(self.cfg, r):
            for t in self.days[:-1]:
                a, b = self.work(d, t, first), self.work(d, t + 1, then)
                if soft:
                    v = self.mdl.NewBoolVar("")
                    self.mdl.Add(v >= a + b - 1)
                    self.penalties.append(w * v)
                else:
                    self.mdl.Add(a + b <= 1).OnlyEnforceIf(g)

    def _r_shift_count(self, r, label):
        shifts = m.rule_shifts(self.cfg, r)
        lo, hi = int(r["min"]), int(r["max"])
        soft = r.get("mode") == "soft"
        g = None if soft else self.group(label)
        w = int(r.get("weight", 5))
        for d in m.rule_doctors(self.cfg, r):
            cnt = sum(self.work(d, t, shifts) for t in self.days)
            if soft:
                under = self.mdl.NewIntVar(0, self.ndays, "")
                over = self.mdl.NewIntVar(0, self.ndays, "")
                self.mdl.Add(cnt + under >= lo)
                self.mdl.Add(cnt - over <= hi)
                self.penalties.append(w * (under + over))
            else:
                self.mdl.Add(cnt >= lo).OnlyEnforceIf(g)
                self.mdl.Add(cnt <= hi).OnlyEnforceIf(g)

    def _r_hours_range(self, r, label):
        g = self.group(label)
        for d in m.rule_doctors(self.cfg, r):
            h = sum(self.hours[s] * self.x[d, t, s] for t in self.days for s in self.codes)
            self.mdl.Add(h >= int(r["min"])).OnlyEnforceIf(g)
            self.mdl.Add(h <= int(r["max"])).OnlyEnforceIf(g)


class _LiveCallback(cp_model.CpSolverSolutionCallback):
    """Feeds improving-solution info back to the owning Solver for status display."""

    def __init__(self, owner: "Solver"):
        super().__init__()
        self.owner = owner

    def on_solution_callback(self):
        try:
            best = self.ObjectiveValue()
        except Exception:  # noqa: BLE001 - model may have no objective
            best = None
        try:
            bound = self.BestObjectiveBound()
        except Exception:  # noqa: BLE001
            bound = None
        self.owner._live_update(self.WallTime(), best, bound)


class Solver:
    """Runs CP-SAT; can be stopped from another thread."""

    def __init__(self):
        self._solver: cp_model.CpSolver | None = None
        self._lock = threading.Lock()
        self._live_lock = threading.Lock()
        self._live = {"elapsed": 0.0, "best": None, "bound": None,
                      "solutions": 0, "status": "idle"}

    def stop(self):
        with self._lock:
            if self._solver is not None:
                self._solver.StopSearch()

    def _live_update(self, elapsed, best, bound):
        with self._live_lock:
            self._live["elapsed"] = float(elapsed)
            self._live["best"] = best
            self._live["bound"] = bound
            self._live["solutions"] += 1
            self._live["status"] = "running"

    def live_progress(self) -> dict:
        """Thread-safe snapshot of the running solve (used by the GUI status bar)."""
        with self._live_lock:
            return dict(self._live)

    def solve(self, cfg: dict, diagnose: bool = False) -> SolveResult:
        errs = m.validate(cfg)
        if errs:
            return SolveResult("INVALID", message="\n".join(errs))
        with self._live_lock:
            self._live = {"elapsed": 0.0, "best": None, "bound": None,
                          "solutions": 0, "status": "running"}
        b = _Builder(cfg)
        b.build()
        # warm start from the current roster (previous solution or an imported one)
        cur = cfg.get("roster") or {}
        if cur and not diagnose:
            for (d, t, s), var in b.x.items():
                b.mdl.AddHint(var, d in cur.get(str(t), {}).get(s, []))
        if diagnose:
            b.mdl.AddAssumptions(b.assumptions)
        else:
            # Assumptions force CP-SAT into single-threaded sequential search. For normal
            # solving, fix the group literals true so multi-worker search is available; the
            # GUI re-runs with diagnose=True to extract a conflict core on infeasibility.
            for lit in b.assumptions:
                b.mdl.Add(lit == 1)
        solver = cp_model.CpSolver()
        p = cfg.get("solver", {})
        solver.parameters.max_time_in_seconds = float(p.get("time_limit", 30))
        # infeasibility cores are only reliable with a single worker
        solver.parameters.num_workers = 1 if diagnose else int(p.get("workers", 8))
        solver.parameters.linearization_level = 2
        with self._lock:
            self._solver = solver
        status = solver.solve(b.mdl, solution_callback=_LiveCallback(self))
        with self._lock:
            self._solver = None
        with self._live_lock:
            self._live["elapsed"] = solver.WallTime()
            self._live["status"] = solver.StatusName(status)
        res = SolveResult(solver.StatusName(status), wall_time=solver.WallTime())
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            res.objective = (solver.ObjectiveValue() / b.obj_scale) if b.penalties else 0
            for t in b.days:
                res.roster[str(t)] = {
                    s: [d for d in b.docs if solver.Value(b.x[d, t, s])] for s in b.codes
                }
        elif status == cp_model.INFEASIBLE:
            core = [i for i in solver.SufficientAssumptionsForInfeasibility() if i in b.groups]
            if diagnose:
                core = self._shrink(b, core)
            res.conflicts = [b.groups[i] for i in core]
        return res

    def _infeasible_with(self, b: _Builder, lits: list[int]) -> list[int] | None:
        """Solve with only `lits` enforced. Returns a core if infeasible, else None."""
        b.mdl.ClearAssumptions()
        b.mdl.AddAssumptions([b.lits[i] for i in lits])
        s = cp_model.CpSolver()
        s.parameters.num_workers = 1
        s.parameters.max_time_in_seconds = 5
        with self._lock:
            self._solver = s
        st = s.Solve(b.mdl)
        with self._lock:
            self._solver = None
        if st == cp_model.INFEASIBLE:
            return [i for i in s.SufficientAssumptionsForInfeasibility() if i in lits]
        return None  # feasible or unknown: treat as needed

    def _shrink(self, b: _Builder, core: list[int]) -> list[int]:
        """Deletion-based reduction to a minimal conflicting set of rule groups."""
        core = list(core)
        i = 0
        while i < len(core):
            trial = core[:i] + core[i + 1:]
            sub = self._infeasible_with(b, trial)
            if sub is not None:
                core = [c for c in trial if c in sub] if sub else trial
            else:
                i += 1
        return core
