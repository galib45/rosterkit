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
