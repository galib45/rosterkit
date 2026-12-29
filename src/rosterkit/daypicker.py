"""Day selection for a month: a list of chosen days/ranges with 'Add date' and 'Add date range' buttons
that open standard Qt calendar dialogs. Reads/writes the 'days' text used by rules ('2, 21-25')."""

from __future__ import annotations

import calendar
import datetime as dt

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (QCalendarWidget, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget)

from . import model as m


def _bounds(year: int, month: int) -> tuple[QDate, QDate]:
    return QDate(year, month, 1), QDate(year, month, calendar.monthrange(year, month)[1])


def pick_date(parent, year: int, month: int) -> int | None:
    """Simple single-date dialog restricted to the month; returns the day number or None."""
    dlg = QDialog(parent)
    dlg.setWindowTitle("Add date")
    cal = QCalendarWidget()
    cal.setMinimumDate(_bounds(year, month)[0])
    cal.setMaximumDate(_bounds(year, month)[1])
    cal.setGridVisible(True)
    cal.activated.connect(lambda _d: dlg.accept())  # double-click picks
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    v = QVBoxLayout(dlg)
    v.addWidget(cal)
    v.addWidget(bb)
    return cal.selectedDate().day() if dlg.exec() == QDialog.DialogCode.Accepted else None


def pick_range(parent, year: int, month: int) -> tuple[int, int] | None:
    """Date-range dialog (from / to, each with a calendar popup) restricted to the month."""
    lo, hi = _bounds(year, month)
    dlg = QDialog(parent)
    dlg.setWindowTitle("Add date range")
    edits = []
    form = QFormLayout()
    for label, default in (("From", lo), ("To", hi)):
        e = QDateEdit(default)
        e.setCalendarPopup(True)
        e.setDisplayFormat("ddd d MMM yyyy")
        e.setMinimumDate(lo)
        e.setMaximumDate(hi)
        form.addRow(label, e)
        edits.append(e)
    note = QLabel()

    def check():
        ok = edits[0].date() <= edits[1].date()
        note.setText("" if ok else "'From' must not be after 'To'")
        bb.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)

    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    for e in edits:
        e.dateChanged.connect(lambda _d: check())
    v = QVBoxLayout(dlg)
    v.addLayout(form)
    v.addWidget(note)
    v.addWidget(bb)
    check()
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return edits[0].date().day(), edits[1].date().day()


class DayPicker(QWidget):
    changed = Signal()

    def __init__(self, year: int, month: int, text: str = "", parent=None):
        super().__init__(parent)
        self._year, self._month = year, month
        self._n = calendar.monthrange(year, month)[1]
        self._sel: set[int] = set()

        self.list = QListWidget()
        self.list.setMinimumHeight(64)
        self.list.setMaximumHeight(110)
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda _i: self.remove_selected())
        self.status = QLabel()
        buttons = []
        for label, slot in (("Add date...", self._add_date), ("Add date range...", self._add_range),
                            ("Remove selected", self.remove_selected), ("Clear", self.clear)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            buttons.append(b)
        row = QHBoxLayout()
        for b in buttons:
            row.addWidget(b)
        row.addStretch(1)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.list)
        v.addLayout(row)
        v.addWidget(self.status)
        self.set_text(text, clamp=True)
        self.setMinimumHeight(self.sizeHint().height())

    # ------------------------------------------------------------ API
    def days(self) -> list[int]:
        return sorted(self._sel)

    def text(self) -> str:
        return m.format_days(self.days())

    def set_text(self, text: str, clamp: bool = False) -> None:
        """Strict by default (ValueError for days outside the month); clamp=True drops them."""
        days = m.parse_days(text, 31 if clamp else self._n)
        kept = {d for d in days if d <= self._n}
        self._set(kept, notify=False)
        if len(kept) != len(days):
            self.status.setText(self.status.text() + " (days beyond this month were dropped)")

    def add_days(self, days) -> None:
        self._set(self._sel | {d for d in days if 1 <= d <= self._n})

    def remove_selected(self) -> None:
        gone: set[int] = set()
        for it in self.list.selectedItems():
            gone |= set(m.parse_days(it.text(), self._n))
        if gone:
            self._set(self._sel - gone)

    def clear(self) -> None:
        if self._sel:
            self._set(set())

    # ------------------------------------------------------------ internals
    def _set(self, sel: set[int], notify: bool = True) -> None:
        self._sel = sel
        self.list.clear()
        for part in self.text().split(", "):
            if part:
                self.list.addItem(part)
        month = dt.date(self._year, self._month, 1).strftime("%B %Y")
        self.status.setText(f"{month}: " + (f"{len(sel)} day(s) selected" if sel else "no days = every day"))
        if notify:
            self.changed.emit()

    def _add_date(self) -> None:
        d = pick_date(self, self._year, self._month)
        if d is not None:
            self.add_days([d])

    def _add_range(self) -> None:
        r = pick_range(self, self._year, self._month)
        if r is not None:
            self.add_days(range(r[0], r[1] + 1))
