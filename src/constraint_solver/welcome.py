"""Welcome page shown at startup: recent projects and ways to start or open one."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget


class WelcomePage(QWidget):
    open_path = Signal(str)
    open_dialog = Signal()
    new_project = Signal()
    import_data_json = Signal()
    new_template = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        title = QLabel("Roster Constraint Solver")
        f = title.font()
        f.setPointSize(f.pointSize() + 8)
        f.setBold(True)
        title.setFont(f)

        self.recents = QListWidget()
        self.recents.setMinimumWidth(420)
        self.recents.itemActivated.connect(lambda it: self.open_path.emit(it.data(Qt.ItemDataRole.UserRole)))
        self.empty = QLabel("No recent projects yet.")
        self.empty.setEnabled(False)

        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Recent projects</b>"))
        left.addWidget(self.recents, 1)
        left.addWidget(self.empty)

        right = QVBoxLayout()
        right.addWidget(QLabel("<b>Start</b>"))
        for text, sig in (("New project...", self.new_project), ("Open project...", self.open_dialog),
                          ("Import roster app data.json...", self.import_data_json),
                          ("New project from January 2027 template", self.new_template)):
            b = QPushButton(text)
            b.clicked.connect(sig)
            right.addWidget(b)
        right.addStretch(1)

        row = QHBoxLayout()
        row.addLayout(left, 2)
        row.addSpacing(24)
        row.addLayout(right, 1)
        v = QVBoxLayout(self)
        v.setContentsMargins(40, 30, 40, 30)
        v.addWidget(title)
        v.addSpacing(12)
        v.addLayout(row, 1)

    def set_recents(self, paths: list[str]) -> None:
        self.recents.clear()
        for p in paths:
            it = QListWidgetItem(f"{Path(p).name}\n{Path(p).parent}")
            it.setData(Qt.ItemDataRole.UserRole, p)
            it.setToolTip(p)
            self.recents.addItem(it)
        self.empty.setVisible(not paths)
