"""Independent verification of a roster against the configuration (no solver involved)."""

from __future__ import annotations

from fractions import Fraction

from . import model as m

OK, FAIL = "PASS", "FAIL"


def _assign(cfg, roster):
    """-> {(employee, day): [shift codes]}"""
    a: dict = {}
    for t in range(1, m.num_days(cfg) + 1):
        for s, docs in roster.get(str(t), {}).items():
            for d in docs:
                a.setdefault((d, t), []).append(s)
    return a


def stats(cfg, roster):
    a = _assign(cfg, roster)
    n = m.num_days(cfg)
    active = m.active_days(cfg)
    hours = {s["code"]: s["hours"] for s in cfg["shifts"]}
    out = {}
    for d in m.doctor_names(cfg):
        counts = {s: 0 for s in m.shift_codes(cfg)}
        for t in range(1, n + 1):
            for s in a.get((d, t), []):
                counts[s] = counts.get(s, 0) + 1
        out[d] = {
            "counts": counts,
            "hours": sum(hours.get(s, 0) * c for s, c in counts.items()),
            "off": sum(1 for t in range(1, n + 1) if not a.get((d, t))),
            "active_days": len(active.get(d, [])),
            "not_joined": n - len(active.get(d, [])),
        }
    return out


def check(cfg, roster):
    """Return list of (status, label, details)."""
    res = []
    n = m.num_days(cfg)
    a = _assign(cfg, roster)
    has = lambda d, t, shifts: any(s in shifts for s in a.get((d, t), []))  # noqa: E731

    # coverage
    bad = []
    for t in range(1, n + 1):
        wd = m.weekday(cfg, t)
        for s in m.shift_codes(cfg):
            need = cfg["coverage"].get(s, [0] * 7)[wd]
            got = len(roster.get(str(t), {}).get(s, []))
            if got != need:
                bad.append(f"day {t} {s}: {got}/{need}")
    res.append((FAIL if bad else OK, "Daily coverage", "; ".join(bad)))

    bad = [f"{d} day {t}: {'+'.join(s)}" for (d, t), s in a.items() if len(s) > 1]
    res.append((FAIL if bad else OK, "No employee assigned twice on the same day", "; ".join(bad)))

    bad = [f"{f['doctor']} {f['shift']} day {f['day']}" for f in cfg.get("fixed", [])
           if f["doctor"] not in roster.get(str(f["day"]), {}).get(f["shift"], [])]
    res.append((FAIL if bad else OK, f"Fixed assignments ({len(cfg.get('fixed', []))})", "; ".join(bad)))

    st = stats(cfg, roster)
    for i, r in enumerate(cfg["rules"], 1):
        label = f"#{i} " + (r.get("note") or m.describe(cfg, r))
        if not r.get("enabled", True):
            res.append(("OFF", label, "disabled"))
            continue
        docs = m.rule_doctors(cfg, r)
        bad, info = [], ""
        t_ = r["type"]
        if t_ == "unavailable":
            not_joined = m.is_not_joined(r)
            sh = m.shift_codes(cfg) if not_joined else m.rule_shifts(cfg, r)
            hits = [f"{d} day {t}" for d in docs for t in m.select_days(cfg, r) if has(d, t, sh)]
            if not_joined:
                bad = hits
                info = "; ".join(f"{d}: not joined {st[d]['not_joined']} day(s), "
                                 f"{st[d]['active_days']} active day(s)" for d in docs)
            elif r.get("mode") == "soft":
                info = f"{len(hits)} occurrence(s) (avoided where possible)" + (": " + "; ".join(hits) if hits else "")
            else:
                bad = hits
        elif t_ == "pair_same_day":
            a_, b_ = r["a"], r["b"]
            shared, alone = [], 0
            for t in range(1, n + 1):
                sa, sb = a.get((a_, t), []), a.get((b_, t), [])
                if sa and sb:
                    wd = m.weekday(cfg, t)
                    ok = any(c["a"] in sa and c["b"] in sb and (not c.get("weekdays") or wd in c["weekdays"])
                             for c in r.get("combos", []))
                    (shared if ok else bad).append(f"day {t} {a_} {'/'.join(sa)} + {b_} {'/'.join(sb)}")
                elif sa:
                    alone += 1
            real_off = sum(1 for t in range(1, n + 1) if not a.get((a_, t)) and not a.get((b_, t)))
            info = (f"{len(shared)} shared day(s), {alone} day(s) {a_} alone (on {b_}'s off days); "
                    f"{b_} actually off {real_off} day(s)")
        elif t_ == "group_hours":
            bal = [d["name"] for d in cfg["doctors"]
                   if d.get("balanced") and st[d["name"]]["active_days"] > 0]
            full = [d for d in bal if st[d]["active_days"] == n]
            part = [d for d in bal if st[d]["active_days"] < n]
            range_docs = full if full else part
            if len(range_docs) >= 2:
                fte = {d: Fraction(st[d]["hours"] * n, st[d]["active_days"]) for d in range_docs}
                hi = max(fte.values())
                lo = min(fte.values())
                k, tol = len(docs), int(r.get("tolerance", 0))
                tot = sum((Fraction(st[d]["hours"] * n, st[d]["active_days"])
                           if st[d]["active_days"] > 0 else Fraction(0)) for d in docs)
                allowed_lo, allowed_hi = k * lo - tol, k * hi + tol
                msg = (f"combined {float(tot):g} h, allowed {float(allowed_lo):g}-{float(allowed_hi):g} h "
                       f"({k} x {float(lo):g}-{float(hi):g} h), i.e. {float(tot / k):g} h per head")
                if not allowed_lo <= tot <= allowed_hi:
                    bad = [msg]
                else:
                    info = msg
        elif t_ == "require":
            sh = m.rule_shifts(cfg, r)
            hits = [f"{d} day {t}" for d in docs for t in m.select_days(cfg, r) if not has(d, t, sh)]
            if r.get("mode") == "soft":
                info = (f"{len(hits)} missed day(s) (preferred, not required)"
                        + (": " + "; ".join(hits) if hits else ""))
            else:
                bad = hits
        elif t_ == "prefer":
            sh = m.rule_shifts(cfg, r)
            total = [(d, t) for d in docs for t in m.select_days(cfg, r)]
            hits = [f"{d} day {t}" for d, t in total if not has(d, t, sh)]
            info = (f"preferred {len(total) - len(hits)}/{len(total)}"
                    + ("; missed: " + "; ".join(hits) if hits else ""))
        elif t_ == "max_per_week":
            sh = m.rule_shifts(cfg, r)
            for d in docs:
                for wk in m.weeks(cfg, int(r.get("week_start", 5))):
                    c = sum(has(d, t, sh) for t in wk)
                    if c > int(r["max"]):
                        bad.append(f"{d} days {wk[0]}-{wk[-1]}: {c}")
        elif t_ == "max_on_days":
            sh = m.rule_shifts(cfg, r)
            for d in docs:
                hit = [t for t in m.select_days(cfg, r) if has(d, t, sh)]
                if len(hit) > int(r["max"]):
                    bad.append(f"{d}: days {m.format_days(hit)}")
        elif t_ == "forbid_sequence":
            f1, f2 = m.rule_shifts(cfg, r, "first"), m.rule_shifts(cfg, r, "then")
            occ = [f"{d} {t}->{t + 1}" for d in docs for t in range(1, n)
                   if has(d, t, f1) and has(d, t + 1, f2)]
            if r.get("mode") == "soft":
                info = f"{len(occ)} occurrence(s) (minimised): " + "; ".join(occ) if occ else "0 occurrences"
            else:
                bad = occ
        elif t_ == "shift_count":
            sh = m.rule_shifts(cfg, r)
            for d in docs:
                c = sum(st[d]["counts"].get(s, 0) for s in sh)
                if not int(r["min"]) <= c <= int(r["max"]):
                    if r.get("mode") == "soft":
                        info += f"{d}: {c} (soft, outside range) "
                    else:
                        bad.append(f"{d}: {c}")
        elif t_ == "hours_range":
            bad = [f"{d}: {st[d]['hours']}h" for d in docs
                   if not int(r["min"]) <= st[d]["hours"] <= int(r["max"])]
        res.append((FAIL if bad else OK, label, "; ".join(bad) or info))

    bal = [d["name"] for d in cfg["doctors"] if d.get("balanced")]
    bal_active = [d for d in bal if st[d]["active_days"] > 0]
    if bal_active:
        cap = cfg.get("balance", {}).get("max_spread")
        full = [d for d in bal_active if st[d]["active_days"] == n]
        part = [d for d in bal_active if st[d]["active_days"] < n]
        ok = True
        pieces = []
        if full:
            hs = [st[d]["hours"] for d in full]
            spread = max(hs) - min(hs)
            if cap is not None and str(cap) != "" and spread > int(cap):
                ok = False
            if part:
                pieces.append(f"full-month {min(hs)}-{max(hs)} h, spread {spread} (cap {cap})")
            else:
                pieces.append(f"{min(hs)}-{max(hs)} h, spread {spread}")
        if part:
            fte_part = {d: Fraction(st[d]["hours"] * n, st[d]["active_days"]) for d in part}
            if full:
                fte_full = {d: Fraction(st[d]["hours"]) for d in full}
                mean_fte = sum(fte_full.values()) / len(fte_full)
                details = []
                for d in part:
                    active = st[d]["active_days"]
                    target_h = mean_fte * active / n
                    dev = fte_part[d] - mean_fte
                    details.append(
                        f"{d}: soft target ~{float(target_h):.1f} h ({float(mean_fte):.1f} FTE), "
                        f"actual {st[d]['hours']} h over {active}/{n} d "
                        f"({float(fte_part[d]):.1f} FTE, {float(dev):+.1f} FTE h)")
                pieces.append("part-month soft target: " + "; ".join(details))
            else:
                lo = min(fte_part.values())
                hi = max(fte_part.values())
                pieces.append(
                    f"part-month soft balance (no full-month anchor): FTE {float(lo):.1f}-{float(hi):.1f}, "
                    + ", ".join(f"{d} active {st[d]['active_days']}/{n} d" for d in part))
        inactive = [d for d in bal if st[d]["active_days"] == 0]
        if inactive:
            pieces.append("excluded (not joined all month): " + ", ".join(inactive))
        res.append((OK if ok else FAIL, f"Hours balance (cap {cap})", "; ".join(pieces)))
    return res


def text_report(cfg, roster) -> str:
    if not roster:
        return "No roster yet - press Solve."
    n = m.num_days(cfg)
    codes = m.shift_codes(cfg)
    st = stats(cfg, roster)
    lines = []
    results = check(cfg, roster)
    nfail = sum(1 for r in results if r[0] == FAIL)
    lines.append(f"Roster {cfg['year']}-{int(cfg['month']):02d}: "
                 + ("ALL CONSTRAINTS PASS" if nfail == 0 else f"{nfail} CONSTRAINT(S) FAIL"))
    lines.append("")
    lines.append("CONSTRAINTS")
    for status, label, det in results:
        lines.append(f"  [{status:4}] {label}" + (f"\n           {det}" if det else ""))
    lines.append("")
    lines.append("WORKLOAD")
    lines.append(f"  {'Employee':<12}" + "".join(f"{c:>5}" for c in codes) + f"{'Hours':>8}{'Off':>6}  Balanced")
    for d in cfg["doctors"]:
        s = st[d["name"]]
        lines.append(f"  {d['name']:<12}" + "".join(f"{s['counts'][c]:>5}" for c in codes)
                     + f"{s['hours']:>8}{s['off']:>6}  {'yes' if d.get('balanced') else 'no'}")
    lines.append("")
    # shifts following a Night-like shift (longest-hours shift)
    night = max(cfg["shifts"], key=lambda s: s["hours"])["code"]
    a = _assign(cfg, roster)
    rows = [f"  {d:<12} {night} day {t:>2} -> day {t + 1:>2} {'/'.join(a[(d, t + 1)])}"
            for d in m.doctor_names(cfg) for t in range(1, n)
            if night in a.get((d, t), []) and a.get((d, t + 1))]
    lines.append(f"SHIFTS FOLLOWING {m.shift_name(cfg, night).upper()}: {len(rows)}")
    lines += rows
    return "\n".join(lines)
