import copy
import json
from pathlib import Path

import pytest

from constraint_solver import importer, project
from constraint_solver.defaults import blank_config

KEYS = ["year", "month", "shifts", "coverage", "doctors", "balance", "rules", "fixed", "roster"]
DATA = Path(__file__).parent / "data" / "sample_data.json"


def _cfg(sample_cfg):
    sample_cfg["roster"] = {"1": {"M": ["Galib"], "N": ["Sohan"], "O": []},
                            "2": {"M": [], "N": ["Galib"], "O": ["Sohan", "Zakaria"]}}
    return sample_cfg


def test_roundtrip_preserves_cfg(sample_cfg):
    c = _cfg(sample_cfg)
    p = project.from_cfg(c)
    rid = project.roster_ids(p)[0][0]
    out = project.to_cfg(p, rid)
    for k in KEYS:
        assert out[k] == c[k], k


def test_store_then_to_cfg(sample_cfg):
    p = project.from_cfg(_cfg(sample_cfg))
    rid = project.roster_ids(p)[0][0]
    c = project.to_cfg(p, rid)
    c["rules"].pop()
    c["doctors"].append({"name": "NewDoc", "balanced": True})
    project.store_cfg(p, rid, c)
    out = project.to_cfg(p, rid)
    assert out["rules"] == c["rules"]
    assert out["doctors"][-1] == {"name": "NewDoc", "balanced": True}


def test_add_roster_second_month_shares_rules(sample_cfg):
    p = project.from_cfg(_cfg(sample_cfg))
    first = project.roster_ids(p)[0][0]
    rid = project.add_roster(p, 2027, 2)
    a, b = project.to_cfg(p, first), project.to_cfg(p, rid)
    assert a["rules"] == b["rules"] and b["month"] == 2 and b["roster"] == {}
    with pytest.raises(ValueError):
        project.add_roster(p, 2027, 2)


def test_load_legacy_and_garbage(tmp_path, sample_cfg):
    legacy = tmp_path / "old.json"
    legacy.write_text(json.dumps(sample_cfg))
    assert project.is_legacy(legacy)
    assert project.load(legacy)["format"] == "rsproj"
    for text in ("{}", "not json", ""):
        bad = tmp_path / "bad.json"
        bad.write_text(text)
        with pytest.raises(ValueError):
            project.load(bad)


def test_save_load_roundtrip(tmp_path, sample_cfg):
    p = project.from_cfg(_cfg(sample_cfg))
    f = tmp_path / "x.rsproj.json"
    project.save(p, f)
    assert not project.is_legacy(f)
    assert project.load(f) == p


def test_assignments_dedupe_and_float_hours(sample_cfg):
    p = project.from_cfg(_cfg(sample_cfg))
    org = p["organizations"][0]
    org["shifts"][0]["duration"] = 7.0
    r = org["rosters"][0]
    r["assignments"] = r["assignments"] + copy.deepcopy(r["assignments"])
    out = project.to_cfg(p, r["id"])
    assert out["shifts"][0]["hours"] == 7
    assert out["roster"]["1"]["M"] == ["Galib"]


def test_sample_data_json_importable():
    cfg = blank_config(2026, 12)
    cfg["doctors"] = [{"name": n, "balanced": True} for n in ("Khushi", "Sohan", "Toukir")]
    entry = importer.list_rosters(DATA)[0]
    y, mo, roster, _w = importer.convert(cfg, entry)
    assert (y, mo) == (2026, 12)
    assert roster["1"]["O"] == ["Sohan", "Toukir"]


def _two_months(sample_cfg):
    p = project.from_cfg(_cfg(sample_cfg))
    r1 = project.roster_ids(p)[0][0]
    r2 = project.add_roster(p, 2027, 2)
    c2 = project.to_cfg(p, r2)
    c2["roster"] = {"1": {"M": ["Galib"], "N": [], "O": []}}
    c2["fixed"] = [{"day": 2, "shift": "M", "doctor": "Galib"}]
    project.store_cfg(p, r2, c2)
    return p, r1, r2


def test_rename_doctor_applies_to_other_months(sample_cfg):
    p, r1, r2 = _two_months(sample_cfg)
    project.rename_doctor(p, "Galib", "Gx")
    c1 = project.to_cfg(p, r1)
    c1["doctors"] = [{**d, "name": "Gx"} if d["name"] == "Galib" else d for d in c1["doctors"]]
    project.store_cfg(p, r1, c1)
    c2 = project.to_cfg(p, r2)
    assert c2["roster"]["1"]["M"] == ["Gx"]
    assert c2["fixed"][0]["doctor"] == "Gx"


def test_rename_shift_code_applies_to_other_months(sample_cfg):
    p, r1, r2 = _two_months(sample_cfg)
    project.rename_shift(p, "M", "X")
    c1 = project.to_cfg(p, r1)
    assert [s["code"] for s in c1["shifts"]][0] == "X"
    project.store_cfg(p, r1, c1)
    c2 = project.to_cfg(p, r2)
    assert c2["roster"]["1"]["X"] == ["Galib"] and c2["fixed"][0]["shift"] == "X"


def test_store_prunes_stale_fixed_in_other_months(sample_cfg):
    p, r1, r2 = _two_months(sample_cfg)
    c1 = project.to_cfg(p, r1)
    c1["doctors"] = [d for d in c1["doctors"] if d["name"] != "Galib"]
    project.store_cfg(p, r1, c1)
    assert project.to_cfg(p, r2)["fixed"] == []


def test_month_taken(sample_cfg):
    p, r1, r2 = _two_months(sample_cfg)
    assert project.month_taken(p, r1, 2027, 2) is True
    assert project.month_taken(p, r2, 2027, 2) is False
    assert project.month_taken(p, r1, 2027, 3) is False


def test_store_keeps_unknown_fields(sample_cfg):
    p = project.from_cfg(_cfg(sample_cfg))
    org = p["organizations"][0]
    org["employees"][0]["phone"] = "123"
    org["shifts"][0]["start"] = "08:00:00"
    rid = project.roster_ids(p)[0][0]
    project.store_cfg(p, rid, project.to_cfg(p, rid))
    assert org["employees"][0]["phone"] == "123" and org["shifts"][0]["start"] == "08:00:00"
