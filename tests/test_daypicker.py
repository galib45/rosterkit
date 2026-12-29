import pytest

from constraint_solver.daypicker import DayPicker, apply_click


def test_click_toggles():
    assert apply_click(set(), None, 5, False) == ({5}, 5)
    assert apply_click({5}, 5, 5, False) == (set(), 5)


def test_shift_click_range():
    assert apply_click({3}, 3, 7, True)[0] == {3, 4, 5, 6, 7}
    assert apply_click({3, 9}, 9, 7, True)[0] == {3, 7, 8, 9}


def test_shift_click_without_anchor_acts_as_click():
    assert apply_click(set(), None, 4, True) == ({4}, 4)


def test_text_roundtrip(qapp):
    w = DayPicker(2027, 2, "2, 21-25")
    assert w.text() == "2, 21-25"
    assert w.days() == [2, 21, 22, 23, 24, 25]
    with pytest.raises(ValueError):
        w.set_text("29")  # February 2027 has 28 days


def test_empty_means_all_days(qapp):
    assert DayPicker(2027, 1, "").text() == ""


def test_drag_selects_range(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    w = DayPicker(2027, 1, "")
    w.show()
    qapp.processEvents()
    c = lambda d: w._buttons[d].geometry().center()  # noqa: E731
    QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=c(12))
    QTest.mouseMove(w, c(15))
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=c(15))
    assert w.days() == [12, 13, 14, 15]


def test_constructor_drops_days_beyond_month(qapp):
    assert DayPicker(2027, 2, "1, 30-31").text() == "1"
