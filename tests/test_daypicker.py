import pytest

from constraint_solver.daypicker import DayPicker


def test_text_roundtrip(qapp):
    w = DayPicker(2027, 2, "2, 21-25")
    assert w.text() == "2, 21-25"
    assert w.days() == [2, 21, 22, 23, 24, 25]
    assert [w.list.item(i).text() for i in range(w.list.count())] == ["2", "21-25"]
    with pytest.raises(ValueError):
        w.set_text("29")  # February 2027 has 28 days


def test_empty_means_all_days(qapp):
    assert DayPicker(2027, 1, "").text() == ""


def test_constructor_drops_days_beyond_month(qapp):
    assert DayPicker(2027, 2, "1, 30-31").text() == "1"


def test_add_days_merges_ranges_and_emits(qapp):
    w = DayPicker(2027, 1, "2")
    seen = []
    w.changed.connect(lambda: seen.append(1))
    w.add_days([21, 22, 23, 24, 25])
    w.add_days([3])
    assert w.text() == "2-3, 21-25" and len(seen) == 2


def test_remove_selected_entry(qapp):
    w = DayPicker(2027, 1, "2, 21-25")
    w.list.setCurrentRow(1)
    w.remove_selected()
    assert w.text() == "2"


def test_clear(qapp):
    w = DayPicker(2027, 1, "2, 21-25")
    w.clear()
    assert w.days() == []
