from rosterkit import model as m
from rosterkit.daypicker import DayPicker
from rosterkit.gui import FixedDialog, RuleDialog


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


def test_combos_editor_has_room(qapp, sample_cfg):
    rule = next(r for r in sample_cfg["rules"] if r["type"] == "pair_same_day")
    dlg = RuleDialog(None, sample_cfg, rule)
    dlg.show()
    qapp.processEvents()
    ed = dlg.widgets["combos"][1]
    assert ed.width() > 0.8 * dlg.width(), (ed.width(), dlg.width())  # not squeezed into the field column
    assert ed.value() == rule["combos"]  # values still round-trip
    dlg.close()
