from constraint_solver import model as m
from constraint_solver.daypicker import DayPicker
from constraint_solver.gui import FixedDialog, RuleDialog


def test_rule_dialog_days(qapp, sample_cfg):
    rule = m.new_rule("unavailable")
    rule["days"] = "2, 21-25"
    rule["doctors"] = [sample_cfg["doctors"][0]["name"]]
    dlg = RuleDialog(None, sample_cfg, rule)
    assert isinstance(dlg.widgets["days"][1], DayPicker)
    assert dlg.collect()["days"] == "2, 21-25"


def test_fixed_dialog_requires_a_day(qapp, sample_cfg):
    dlg = FixedDialog(None, sample_cfg)
    assert [f["day"] for f in dlg.collect()] == [1]
    dlg.days.set_text("")
    import pytest
    with pytest.raises(ValueError):
        dlg.collect()
