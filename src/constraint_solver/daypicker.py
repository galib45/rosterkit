"""Visual multi-select day picker for a month; reads/writes the 'days' text used by rules ('2, 21-25')."""

from __future__ import annotations

import calendar

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import model as m


def apply_click(selected: set[int], anchor: int | None, day: int, extend: bool) -> tuple[set[int], int]:
    """Plain click toggles `day`; extend (Shift) adds every day between the anchor and `day`."""
    if extend and anchor is not None:
        lo, hi = sorted((anchor, day))
        return selected | set(range(lo, hi + 1)), day
    return (selected - {day} if day in selected else selected | {day}), day


class DayPicker(QWidget):
    changed = Signal()

    def __init__(self, year: int, month: int, text: str = "", parent=None):
        super().__init__(parent)
        self._n = calendar.monthrange(year, month)[1]
        self._sel: set[int] = set()
        self._anchor: int | None = None
        self._drag: tuple[set[int], bool] | None = None  # (selection at press, adding?)
        self._buttons: dict[int, QPushButton] = {}

        grid = QGridLayout()
        grid.setSpacing(2)
        for c, name in enumerate(m.WEEKDAYS):
            lab = QLabel(name)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(lab, 0, c)
        first = calendar.monthrange(year, month)[0]
        for d in range(1, self._n + 1):
            b = QPushButton(str(d))
            b.setCheckable(True)
            b.setFixedSize(34, 26)
            b.setStyleSheet("QPushButton:checked {background:#2563EB; color:white; font-weight:bold;}")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            grid.addWidget(b, 1 + (first + d - 1) // 7, (first + d - 1) % 7)
            self._buttons[d] = b
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        row = QHBoxLayout()
        for label, slot in (("All", lambda: self._set(set(range(1, self._n + 1)))),
                            ("Clear", lambda: self._set(set()))):
            btn = QPushButton(label)
            btn.clicked.connect(slot)
            row.addWidget(btn)
        row.addStretch(1)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addLayout(grid)
        v.addLayout(row)
        v.addWidget(self.summary)
        self.set_text(text, clamp=True)
        self.setMinimumSize(self.sizeHint())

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
            self.summary.setText(self.summary.text() + "  (days beyond this month were dropped)")

    # ------------------------------------------------------------ internals
    def _set(self, sel: set[int], notify: bool = True) -> None:
        self._sel = sel
        for d, b in self._buttons.items():
            b.setChecked(d in sel)
        self.summary.setText(self.text() or "every day (nothing selected)")
        if notify:
            self.changed.emit()

    def _day_at(self, pos: QPoint) -> int | None:
        for d, b in self._buttons.items():
            if b.geometry().contains(pos):
                return d
        return None

    def mousePressEvent(self, ev):  # noqa: N802
        d = self._day_at(ev.position().toPoint())
        if d is None or ev.button() != Qt.MouseButton.LeftButton:
            return
        extend = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        before = set(self._sel)
        sel, _ = apply_click(before, self._anchor, d, extend)
        adding = d in sel
        self._drag = (before, adding) if not extend else None
        self._anchor = d
        self._set(sel)

    def mouseMoveEvent(self, ev):  # noqa: N802
        if self._drag is None or self._anchor is None:
            return
        d = self._day_at(ev.position().toPoint())
        if d is None:
            return
        before, adding = self._drag
        lo, hi = sorted((self._anchor, d))
        span = set(range(lo, hi + 1))
        self._set(before | span if adding else before - span)

    def mouseReleaseEvent(self, ev):  # noqa: N802
        self._drag = None
