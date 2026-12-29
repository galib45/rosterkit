"""Qt (PySide6) GUI: edit roster constraints and solve with CP-SAT."""

from __future__ import annotations

import copy
import csv
import datetime as dt
import html
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QDesktopServices, QFont, QKeySequence, QPalette,
                           QShortcut, QTextDocument)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QStackedWidget, QStyledItemDelegate, QStyleOptionViewItem,
    QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSpinBox, QSplitter, QStyle,
    QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QToolBar, QVBoxLayout, QWidget,
)

from . import model as m
from . import importer, pdf_export, recents, report
from . import project
from .daypicker import DayPicker
from .defaults import blank_config, default_config
from .solver import Solver
from .welcome import WelcomePage

LOCK = "🔒"
HIGHLIGHT_COLORS = ["#C2410C", "#1D4ED8"]  # orange, blue (readable on white and pastel cells)
DIM_COLOR = "#A3A3A3"
SHIFT_COLORS = ["#FFE8A3", "#CBC4FF", "#BFE9C8", "#FFC8C8", "#BEE3F8", "#F5D0FE"]
WEEKEND_BG_LIGHT, WEEKEND_BG_DARK = QColor("#FFF6DD"), QColor("#4A4022")


def weekend_bg() -> QColor:
    """Weekend tint that keeps the normal text colour readable in both light and dark themes."""
    dark = QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128
    return WEEKEND_BG_DARK if dark else WEEKEND_BG_LIGHT
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


# ======================================================================
# helpers
# ======================================================================
def make_table(headers, stretch=None, select_rows=True, multi=True):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setAlternatingRowColors(True)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    if select_rows:
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection if multi
                       else QAbstractItemView.SelectionMode.SingleSelection)
    h = t.horizontalHeader()
    h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    h.setHighlightSections(False)
    if stretch is not None:
        h.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    t.verticalHeader().setDefaultSectionSize(26)
    return t


def item(text, data=None, align=None, checkable=None, bold=False):
    it = QTableWidgetItem("" if text is None else str(text))
    if data is not None:
        it.setData(Qt.ItemDataRole.UserRole, data)
    if align:
        it.setTextAlignment(align)
    if checkable is not None:
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if checkable else Qt.CheckState.Unchecked)
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    return it


def selected_rows(table):
    return sorted({i.row() for i in table.selectionModel().selectedRows()})


def hint(text):
    lb = QLabel(text)
    lb.setWordWrap(True)
    lb.setStyleSheet("color: #6b6b6b;")
    return lb


def button(text, slot, icon=None, parent_style=None, tip=None):
    b = QPushButton(text)
    if icon is not None and parent_style is not None:
        b.setIcon(parent_style.standardIcon(icon))
    b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    return b


def button_row(*buttons):
    row = QHBoxLayout()
    for b in buttons:
        if b is None:
            row.addSpacing(16)
        else:
            row.addWidget(b)
    row.addStretch(1)
    return row


def shift_color(cfg, code):
    codes = m.shift_codes(cfg)
    return QColor(SHIFT_COLORS[codes.index(code) % len(SHIFT_COLORS)]) if code in codes else QColor()


class RichTextDelegate(QStyledItemDelegate):
    """Paints items whose DisplayRole holds Qt rich text (e.g. coloured + dimmed employee names)."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        doc.setDocumentMargin(0)
        doc.setTextWidth(max(1, opt.rect.width() - 8))
        doc.setHtml(opt.text)
        painter.save()
        bg = index.data(Qt.ItemDataRole.BackgroundRole)
        if opt.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(opt.rect, opt.palette.highlight())
        elif bg is not None:
            painter.fillRect(opt.rect, bg)
        painter.translate(opt.rect.left() + 4, opt.rect.top() + max(1, (opt.rect.height() - doc.size().height()) / 2))
        doc.drawContents(painter)
        painter.restore()

    def sizeHint(self, option, index):
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setDocumentMargin(0)
        doc.setHtml(index.data(Qt.ItemDataRole.DisplayRole) or "")
        return QSize(int(doc.idealWidth()) + 14, int(doc.size().height()) + 4)


class FormDialog(QDialog):
    """Dialog with a form layout and OK/Cancel; subclasses implement collect() -> result."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.result_value = None
        self.vbox = QVBoxLayout(self)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.vbox.addLayout(self.form)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)

    def finish(self):
        self.vbox.addWidget(self.bb)

    def accept(self):
        try:
            self.result_value = self.collect()
        except ValueError as e:
            QMessageBox.warning(self, "Invalid input", str(e))
            return
        super().accept()

    def run(self):
        return self.result_value if self.exec() == QDialog.DialogCode.Accepted else None

    def collect(self):  # pragma: no cover
        return None


# ======================================================================
# dialogs
# ======================================================================
class CombosEditor(QWidget):
    """Edit a list of allowed same-day combinations: covered shift + covering shift (+ weekdays)."""

    def __init__(self, cfg, combos):
        super().__init__()
        self.cfg = cfg
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(0, 0, 0, 0)
        self.rows: list = []
        self.rows_box = QVBoxLayout()
        self.v.addLayout(self.rows_box)
        add = QPushButton("Add combination")
        add.clicked.connect(lambda: self.add_row({"a": cfg["shifts"][0]["code"],
                                                  "b": cfg["shifts"][0]["code"], "weekdays": []}))
        self.v.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        self.v.addWidget(hint("Rows = combinations allowed on the same day. Weekday ticks restrict a row; none ticked = every day."))
        for c in combos:
            self.add_row(c)

    def _shift_cb(self, code):
        cb = QComboBox()
        for s in self.cfg["shifts"]:
            cb.addItem(s["name"], s["code"])
        cb.setCurrentIndex(max(0, cb.findData(code)))
        return cb

    def add_row(self, c):
        w = QFrame()
        w.setFrameShape(QFrame.Shape.StyledPanel)
        grid = QGridLayout(w)
        grid.setContentsMargins(8, 4, 4, 4)
        ca, cb = self._shift_cb(c.get("a")), self._shift_cb(c.get("b"))
        top = QHBoxLayout()
        top.addWidget(QLabel("Covered works"))
        top.addWidget(ca)
        top.addSpacing(12)
        top.addWidget(QLabel("Covering works"))
        top.addWidget(cb)
        top.addStretch(1)
        days = {}
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("On days:"))
        for i, wd in enumerate(m.WEEKDAYS):
            chk = QCheckBox(wd)
            chk.setToolTip(m.WEEKDAY_NAMES[i])
            chk.setChecked(i in (c.get("weekdays") or []))
            bottom.addWidget(chk)
            days[i] = chk
        bottom.addStretch(1)
        rm = QPushButton()
        rm.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
        rm.setToolTip("Remove combination")
        grid.addLayout(top, 0, 0)
        grid.addLayout(bottom, 1, 0)
        grid.addWidget(rm, 0, 1, 2, Qt.AlignmentFlag.AlignVCenter)
        row = (w, ca, cb, days)
        rm.clicked.connect(lambda: self._remove(row))
        self.rows.append(row)
        self.rows_box.addWidget(w)

    def _remove(self, row):
        self.rows.remove(row)
        row[0].deleteLater()

    def value(self):
        return [{"a": ca.currentData(), "b": cb.currentData(),
                 "weekdays": sorted(i for i, chk in days.items() if chk.isChecked())}
                for _w, ca, cb, days in self.rows]


class RuleDialog(FormDialog):
    def __init__(self, parent, cfg, rule=None):
        super().__init__(parent, "Edit rule" if rule else "Add rule")
        self.setMinimumWidth(640)
        self.cfg = cfg
        self.rule = copy.deepcopy(rule) if rule else m.new_rule("unavailable")
        self.widgets: dict = {}

        self.type_cb = QComboBox()
        for key, spec in m.RULE_TYPES.items():
            self.type_cb.addItem(spec["label"], key)
        self.type_cb.setCurrentIndex(self.type_cb.findData(self.rule["type"]))
        self.type_cb.currentIndexChanged.connect(self._type_changed)
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(self.rule.get("enabled", True))
        top = QHBoxLayout()
        top.addWidget(self.type_cb, 1)
        top.addWidget(self.enabled)
        self.form.addRow("Type", top)
        self.help = hint("")
        self.help.setMaximumWidth(620)
        self.form.addRow("", self.help)

        self.fields_box = QWidget()
        self.fields_form = QFormLayout(self.fields_box)
        self.fields_form.setContentsMargins(0, 0, 0, 0)
        self.vbox.addWidget(self.fields_box)

        nform = QFormLayout()
        self.note = QLineEdit(self.rule.get("note", ""))
        self.note.setPlaceholderText("Optional description shown in the rules list and report")
        nform.addRow("Note", self.note)
        self.vbox.addLayout(nform)
        self.finish()
        self._build()

    def _type_changed(self):
        rtype = self.type_cb.currentData()
        if rtype != self.rule["type"]:
            new = m.new_rule(rtype)
            for k in new:  # keep compatible values
                if k in self.rule and k != "type":
                    new[k] = self.rule[k]
            self.rule = new
            self._build()

    def _build(self):
        while self.fields_form.rowCount():
            self.fields_form.removeRow(0)
        self.widgets.clear()
        spec = m.RULE_TYPES[self.rule["type"]]
        self.help.setText(spec["help"])
        for key, kind, label, default in spec["fields"]:
            val = self.rule.get(key, default)
            if kind == "doctors":
                lw = QListWidget()
                for d in m.doctor_names(self.cfg):
                    it = QListWidgetItem(d)
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if d in val else Qt.CheckState.Unchecked)
                    lw.addItem(it)
                lw.setMaximumHeight(26 * min(8, max(3, lw.count())) + 6)
                lw.itemClicked.connect(lambda it: None)
                box = QVBoxLayout()
                box.addWidget(lw)
                box.addWidget(hint("None checked = everyone"))
                w = QWidget()
                w.setLayout(box)
                box.setContentsMargins(0, 0, 0, 0)
                self.fields_form.addRow(label, w)
                self.widgets[key] = (kind, lw)
            elif kind in ("shifts", "weekdays"):
                opts = ([(s["code"], s["name"]) for s in self.cfg["shifts"]] if kind == "shifts"
                        else list(enumerate(m.WEEKDAYS)))
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                boxes = {}
                for code, name in opts:
                    cb = QCheckBox(name)
                    cb.setChecked(code in val)
                    row.addWidget(cb)
                    boxes[code] = cb
                row.addWidget(hint("  none = all"))
                row.addStretch(1)
                w = QWidget()
                w.setLayout(row)
                self.fields_form.addRow(label, w)
                self.widgets[key] = (kind, boxes)
            elif kind == "doctor":
                cb = QComboBox()
                cb.addItems(m.doctor_names(self.cfg))
                if val in m.doctor_names(self.cfg):
                    cb.setCurrentText(val)
                self.fields_form.addRow(label, cb)
                self.widgets[key] = (kind, cb)
            elif kind == "combos":
                ed = CombosEditor(self.cfg, val)
                self.fields_form.addRow(QLabel(label))  # full-width rows: the field column is too narrow
                self.fields_form.addRow(ed)
                self.widgets[key] = (kind, ed)
            elif kind == "days":
                dp = DayPicker(int(self.cfg["year"]), int(self.cfg["month"]), str(val))
                box = QWidget()
                bl = QVBoxLayout(box)
                bl.setContentsMargins(0, 0, 0, 0)
                bl.addWidget(dp)
                bl.addWidget(hint("Double-click an entry to remove it. Nothing selected = every day."))
                self.fields_form.addRow(label, box)
                self.widgets[key] = (kind, dp)
            elif kind == "int":
                sb = QSpinBox()
                sb.setRange(0, 9999)
                sb.setValue(int(val))
                self.fields_form.addRow(label, sb)
                self.widgets[key] = (kind, sb)
            elif kind == "weekday":
                cb = QComboBox()
                cb.addItems(m.WEEKDAY_NAMES)
                cb.setCurrentIndex(int(val))
                self.fields_form.addRow(label, cb)
                self.widgets[key] = (kind, cb)
            elif kind == "mode":
                cb = QComboBox()
                cb.addItem("Hard - must hold", "hard")
                cb.addItem("Soft - minimise violations", "soft")
                cb.setCurrentIndex(cb.findData(val))
                self.fields_form.addRow(label, cb)
                self.widgets[key] = (kind, cb)
            elif kind == "absence":
                cb = QComboBox()
                cb.addItem("Leave / day off (full-month workload)", "leave")
                cb.addItem("Not yet joined / onboarding (prorated workload)", "not_joined")
                cb.setCurrentIndex(max(0, cb.findData(val)))
                self.fields_form.addRow(label, cb)
                self.widgets[key] = (kind, cb)
        # weight only matters in soft mode
        if "mode" in self.widgets and "weight" in self.widgets:
            mode_cb, weight_sb = self.widgets["mode"][1], self.widgets["weight"][1]
            upd = lambda: weight_sb.setEnabled(mode_cb.currentData() == "soft")  # noqa: E731
            mode_cb.currentIndexChanged.connect(upd)
            upd()
        self.adjustSize()
        self.layout().activate()  # wrapped hint labels: make sure the dialog is tall enough
        need = self.layout().totalHeightForWidth(self.width())
        if need > self.height():
            self.resize(self.width(), need)

    def collect(self):
        r = {"type": self.rule["type"], "enabled": self.enabled.isChecked(), "note": self.note.text().strip()}
        for key, (kind, w) in self.widgets.items():
            if kind == "doctors":
                r[key] = [w.item(i).text() for i in range(w.count())
                          if w.item(i).checkState() == Qt.CheckState.Checked]
            elif kind == "shifts":
                r[key] = [c for c, cb in w.items() if cb.isChecked()]
            elif kind == "weekdays":
                r[key] = sorted(c for c, cb in w.items() if cb.isChecked())
            elif kind == "doctor":
                r[key] = w.currentText()
            elif kind == "combos":
                r[key] = w.value()
            elif kind == "days":
                r[key] = w.text()
            elif kind == "int":
                r[key] = w.value()
            elif kind == "weekday":
                r[key] = w.currentIndex()
            elif kind == "mode":
                r[key] = w.currentData()
            elif kind == "absence":
                r[key] = w.currentData()
        if "min" in r and "max" in r and r["min"] > r["max"]:
            raise ValueError("Min must be ≤ max")
        if r["type"] == "pair_same_day" and r.get("a") == r.get("b"):
            raise ValueError("Choose two different employees")
        return r


class FixedDialog(FormDialog):
    def __init__(self, parent, cfg):
        super().__init__(parent, "Add fixed assignment")
        self.cfg = cfg
        self.days = DayPicker(int(cfg["year"]), int(cfg["month"]), "1")
        self.shift = QComboBox()
        for s in cfg["shifts"]:
            self.shift.addItem(s["name"], s["code"])
        self.doc = QComboBox()
        self.doc.addItems(m.doctor_names(cfg))
        self.form.addRow("Days", self.days)
        self.form.addRow("Shift", self.shift)
        self.form.addRow("Employee", self.doc)
        self.finish()

    def collect(self):
        days = self.days.days()
        if not days:
            raise ValueError("Enter at least one day")
        return [{"day": d, "shift": self.shift.currentData(), "doctor": self.doc.currentText()} for d in days]


class DayDialog(FormDialog):
    """Choose employees for each slot of one day; result replaces that day's fixed assignments."""

    def __init__(self, parent, cfg, day):
        super().__init__(parent, f"Pin day {day}")
        self.cfg, self.day = cfg, day
        date = dt.date(int(cfg["year"]), int(cfg["month"]), day)
        self.vbox.insertWidget(0, hint(f"{date:%A %d %B %Y} - choose employees to pin. "
                                       "Leave a slot blank to let the solver choose."))
        cur = cfg.get("roster", {}).get(str(day), {})
        pinned = {}
        for f in cfg.get("fixed", []):
            if int(f["day"]) == day:
                pinned.setdefault(f["shift"], []).append(f["doctor"])
        self.slots = []
        wd = date.weekday()
        for s in cfg["shifts"]:
            need = int(cfg["coverage"].get(s["code"], [0] * 7)[wd])
            vals = pinned.get(s["code"]) or cur.get(s["code"], [])
            for k in range(need):
                cb = QComboBox()
                cb.addItems([""] + m.doctor_names(cfg))
                if k < len(vals):
                    cb.setCurrentText(vals[k])
                self.form.addRow(f"{s['name']} {k + 1}" if need > 1 else s["name"], cb)
                self.slots.append((s["code"], cb))
        self.finish()

    def collect(self):
        picks = [(c, cb.currentText()) for c, cb in self.slots if cb.currentText()]
        docs = [d for _c, d in picks]
        if len(docs) != len(set(docs)):
            raise ValueError("An employee can only take one slot per day")
        return [{"day": self.day, "shift": c, "doctor": d} for c, d in picks]


class ShiftDialog(FormDialog):
    def __init__(self, parent, shift=None):
        super().__init__(parent, "Edit shift" if shift else "Add shift")
        self.code = QLineEdit(shift["code"] if shift else "")
        self.code.setMaxLength(4)
        self.name = QLineEdit(shift["name"] if shift else "")
        self.hours = QSpinBox()
        self.hours.setRange(0, 48)
        self.hours.setSuffix(" h")
        self.hours.setValue(int(shift["hours"]) if shift else 8)
        self.form.addRow("Code", self.code)
        self.form.addRow("Name", self.name)
        self.form.addRow("Hours", self.hours)
        self.finish()

    def collect(self):
        if not self.code.text().strip() or not self.name.text().strip():
            raise ValueError("Code and name are required")
        return {"code": self.code.text().strip(), "name": self.name.text().strip(), "hours": self.hours.value()}


class MonthDialog(FormDialog):
    def __init__(self, parent, year, month):
        super().__init__(parent, "New month")
        nm = month % 12 + 1
        self.year = QSpinBox()
        self.year.setRange(2000, 2100)
        self.year.setValue(year + (1 if month == 12 else 0))
        self.month = QComboBox()
        self.month.addItems(MONTHS)
        self.month.setCurrentIndex(nm - 1)
        self.form.addRow("Month", self.month)
        self.form.addRow("Year", self.year)
        self.finish()

    def collect(self):
        return self.year.value(), self.month.currentIndex() + 1


# ======================================================================
# main window
# ======================================================================
class _Bridge(QObject):
    done = Signal(bool, object)  # diagnose, SolveResult


def migrate_settings(new: QSettings, old: QSettings) -> None:
    """Copy settings saved under the app's former name (constraint-solver); never overwrites new ones."""
    for key in ("recent_projects", "open_pdf_after_export"):
        if not new.contains(key) and old.contains(key):
            new.setValue(key, old.value(key))


class MainWindow(QMainWindow):
    def __init__(self, path: str | None = None, settings: QSettings | None = None):
        super().__init__()
        self.resize(1320, 840)
        if settings is None:
            settings = QSettings("rosterkit", "Rosterkit")
            migrate_settings(settings, QSettings("constraint-solver", "Roster Constraint Solver"))
        self.settings = settings
        self.cfg = blank_config()
        self.project: dict | None = None
        self.roster_id: str | None = None
        self._legacy_source: Path | None = None
        self.path: Path | None = None
        self.dirty = False
        self.busy = False
        self._loading = False
        self.solver = Solver()
        self.bridge = _Bridge()
        self.bridge.done.connect(self._solved)
        self.roster_prev: dict | None = None  # roster before the last solve/import
        self._undo_stack: list = []
        self._redo_stack: list = []
        self._last_state = None
        self._saved_state = None
        self._solve_start = 0.0
        self._busy_msg = ""
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(200)
        self._progress_timer.timeout.connect(self._tick_progress)
        st = self.style()
        self.st = st

        self._actions()
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.welcome = WelcomePage()
        self.welcome.open_path.connect(self.open_project)
        self.welcome.open_dialog.connect(lambda: self.open_project())
        self.welcome.new_project.connect(self.new_project)
        self.welcome.import_data_json.connect(lambda: self.open_project(title="Import roster app data.json"))
        self.welcome.new_template.connect(self.new_default_cfg)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.welcome)
        self.pages.addWidget(self.tabs)
        self.setCentralWidget(self.pages)
        self.tabs.addTab(self._tab_rules(), "Rules")
        self.tabs.addTab(self._tab_doctors(), "Employees")
        self.tabs.addTab(self._tab_settings(), "Shifts && Coverage")
        self.tabs.addTab(self._tab_fixed(), "Fixed assignments")
        self.tabs.addTab(self._tab_roster(), "Roster")
        self.tabs.addTab(self._tab_report(), "Report")
        self.statusBar().showMessage("Ready - press F5 to solve")

        self.refresh_all()
        self._reset_history()
        self._show_welcome()
        if path:
            self.open_project(path)

    # ------------------------------------------------------------ actions
    def _act(self, text, slot, icon=None, shortcut=None):
        a = QAction(text, self)
        if icon is not None:
            a.setIcon(self.st.standardIcon(icon))
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        return a

    def _actions(self):
        SP = QStyle.StandardPixmap
        self.a_new = self._act("&New project...", self.new_project, SP.SP_FileIcon, "Ctrl+N")
        self.a_new_def = self._act("New project from &demo template", self.new_default_cfg, None,
                                   "Ctrl+Shift+N")
        self.a_open = self._act("&Open project...", lambda: self.open_project(), SP.SP_DialogOpenButton,
                                "Ctrl+O")
        self.a_close = self._act("&Close project", self.close_project, None, "Ctrl+W")
        self.a_new_month = self._act("New &month...", self.new_month, None, "Ctrl+M")
        self.a_save = self._act("&Save", self.save_cfg, SP.SP_DialogSaveButton, "Ctrl+S")
        self.a_saveas = self._act("Save &as...", lambda: self.save_cfg(True), None, "Ctrl+Shift+S")
        self.a_import = self._act("&Import roster from data.json...", self.import_data_json,
                                  SP.SP_DialogOpenButton, "Ctrl+I")
        self.a_csv = self._act("Export roster &CSV...", self.export_csv, SP.SP_ArrowDown)
        self.a_pdf = self._act("Export roster &PDF...", self.export_pdf, SP.SP_FileDialogContentsView, "Ctrl+P")
        self.a_open_pdf = QAction("Open PDF after export", self, checkable=True)
        self.a_open_pdf.setChecked(self.settings.value("open_pdf_after_export", True, type=bool))
        self.a_open_pdf.toggled.connect(lambda on: self.settings.setValue("open_pdf_after_export", on))
        self.a_quit = self._act("&Quit", self.close, None, "Ctrl+Q")
        self.a_solve = self._act("Solve", lambda: self.solve(False), SP.SP_MediaPlay, "F5")
        self.a_diag = self._act("Diagnose conflicts", lambda: self.solve(True), SP.SP_MessageBoxWarning)
        self.a_stop = self._act("Stop", self.solver.stop, SP.SP_MediaStop, "Esc")
        self.a_stop.setEnabled(False)
        self.a_undo = self._act("&Undo", self.undo, None, "Ctrl+Z")
        self.a_redo = self._act("&Redo", self.redo, None, "Ctrl+Shift+Z")
        self.a_redo.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        self.a_undo.setEnabled(False)
        self.a_redo.setEnabled(False)

        mb = self.menuBar()
        fm = mb.addMenu("&File")
        for a in (self.a_new, self.a_new_def, self.a_open, "recent", self.a_close, None,
                  self.a_save, self.a_saveas, self.a_new_month, None,
                  self.a_import, None,
                  self.a_pdf, self.a_open_pdf,
                  self.a_csv, None, self.a_quit):
            if a is None:
                fm.addSeparator()
            elif a == "recent":
                self.recent_menu = fm.addMenu("Open &recent")
                self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
            else:
                fm.addAction(a)
        em = mb.addMenu("&Edit")
        em.addAction(self.a_undo)
        em.addAction(self.a_redo)
        sm = mb.addMenu("&Solve")
        for a in (self.a_solve, self.a_diag, self.a_stop):
            sm.addAction(a)

        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        for a in (self.a_open, self.a_save, self.a_pdf, None, self.a_solve, self.a_diag, self.a_stop):
            tb.addSeparator() if a is None else tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QLabel(" Month "))
        self.roster_cb = QComboBox()
        self.roster_cb.setMinimumWidth(130)
        self.roster_cb.activated.connect(lambda _i: self.switch_roster(self.roster_cb.currentData()))
        tb.addWidget(self.roster_cb)
        tb.addAction(self.a_new_month)
        tb.addSeparator()
        tb.addWidget(QLabel(" Time limit "))
        self.tl_sb = QSpinBox()
        self.tl_sb.setRange(1, 3600)
        self.tl_sb.setSuffix(" s")
        tb.addWidget(self.tl_sb)
        tb.addWidget(QLabel("  Workers "))
        self.wk_sb = QSpinBox()
        self.wk_sb.setRange(1, 64)
        tb.addWidget(self.wk_sb)
        self.tl_sb.valueChanged.connect(self._solver_params)
        self.wk_sb.valueChanged.connect(self._solver_params)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(140)
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)
        self._project_widgets = [self.a_save, self.a_saveas, self.a_import, self.a_csv, self.a_pdf,
                                 self.a_solve, self.a_diag, self.a_close, self.a_new_month,
                                 self.roster_cb, self.tl_sb, self.wk_sb]

    def _solver_params(self):
        if not self._loading:
            self.cfg["solver"] = {"time_limit": self.tl_sb.value(), "workers": self.wk_sb.value()}
            self.changed()

    # ------------------------------------------------------------ Rules tab
    def _tab_rules(self):
        SP = QStyle.StandardPixmap
        w = QWidget()
        v = QVBoxLayout(w)
        self.rule_filter = QLineEdit()
        self.rule_filter.setPlaceholderText("Filter rules (employee, type, note...)")
        self.rule_filter.setClearButtonEnabled(True)
        self.rule_filter.textChanged.connect(self._filter_rules)
        row = button_row(
            button("Add...", self.rule_add, SP.SP_FileDialogNewFolder, self.st),
            button("Edit...", self.rule_edit, SP.SP_FileDialogDetailedView, self.st),
            button("Duplicate", self.rule_dup),
            button("Delete", self.rule_del, SP.SP_TrashIcon, self.st),
            None,
            button("Enable/Disable", self.rule_toggle, tip="Space"),
            button("Up", lambda: self.rule_move(-1), SP.SP_ArrowUp, self.st),
            button("Down", lambda: self.rule_move(1), SP.SP_ArrowDown, self.st),
        )
        row.addWidget(self.rule_filter, 1)
        v.addLayout(row)
        self.rules_t = make_table(["#", "On", "Type", "Constraint", "Note"], stretch=3)
        self.rules_t.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.rules_t.setColumnWidth(4, 360)
        self.rules_t.doubleClicked.connect(lambda _i: self.rule_edit())
        self.rules_t.itemChanged.connect(self._rule_item_changed)
        QShortcut(QKeySequence.StandardKey.Delete, self.rules_t, self.rule_del)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self.rules_t, self.rule_toggle)
        v.addWidget(self.rules_t)
        return w

    def refresh_rules(self, select=None):
        self._loading = True
        t = self.rules_t
        t.setRowCount(len(self.cfg["rules"]))
        grey = QBrush(QColor("#999999"))
        for i, r in enumerate(self.cfg["rules"]):
            on = r.get("enabled", True)
            cells = [item(i + 1, i, Qt.AlignmentFlag.AlignCenter), item("", checkable=on),
                     item(m.RULE_TYPES.get(r["type"], {}).get("label", r["type"])),
                     item(m.describe(self.cfg, r)), item(r.get("note", ""))]
            for c, it in enumerate(cells):
                if not on and c != 1:
                    it.setForeground(grey)
                t.setItem(i, c, it)
        self._loading = False
        self._filter_rules()
        if select:
            t.clearSelection()
            sm = t.selectionModel()
            for i in select:
                if 0 <= i < t.rowCount():
                    sm.select(t.model().index(i, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
            t.scrollToItem(t.item(select[0], 0))

    def _filter_rules(self):
        q = self.rule_filter.text().lower().strip()
        for i in range(self.rules_t.rowCount()):
            txt = " ".join(self.rules_t.item(i, c).text().lower() for c in (2, 3, 4))
            self.rules_t.setRowHidden(i, bool(q) and q not in txt)

    def _rule_item_changed(self, it):
        if self._loading or it.column() != 1:
            return
        self.cfg["rules"][it.row()]["enabled"] = it.checkState() == Qt.CheckState.Checked
        self.changed()
        self.refresh_rules()

    def rule_add(self):
        r = RuleDialog(self, self.cfg).run()
        if r:
            sel = selected_rows(self.rules_t)
            pos = sel[-1] + 1 if sel else len(self.cfg["rules"])
            self.cfg["rules"].insert(pos, r)
            self.changed()
            self.refresh_rules([pos])

    def rule_edit(self):
        sel = selected_rows(self.rules_t)
        if not sel:
            return
        r = RuleDialog(self, self.cfg, self.cfg["rules"][sel[0]]).run()
        if r:
            self.cfg["rules"][sel[0]] = r
            self.changed()
            self.refresh_rules(sel[:1])

    def rule_dup(self):
        sel = selected_rows(self.rules_t)
        if not sel:
            return
        for k, i in enumerate(sel):
            self.cfg["rules"].insert(sel[-1] + 1 + k, copy.deepcopy(self.cfg["rules"][i]))
        self.changed()
        self.refresh_rules(list(range(sel[-1] + 1, sel[-1] + 1 + len(sel))))

    def rule_del(self):
        sel = selected_rows(self.rules_t)
        if sel and QMessageBox.question(self, "Delete rules", f"Delete {len(sel)} rule(s)?") \
                == QMessageBox.StandardButton.Yes:
            for i in reversed(sel):
                del self.cfg["rules"][i]
            self.changed()
            self.refresh_rules()

    def rule_toggle(self):
        sel = selected_rows(self.rules_t)
        for i in sel:
            r = self.cfg["rules"][i]
            r["enabled"] = not r.get("enabled", True)
        if sel:
            self.changed()
            self.refresh_rules(sel)

    def rule_move(self, step):
        sel = selected_rows(self.rules_t)
        rules = self.cfg["rules"]
        if not sel or (step < 0 and sel[0] == 0) or (step > 0 and sel[-1] == len(rules) - 1):
            return
        for i in (sel if step < 0 else list(reversed(sel))):
            rules[i], rules[i + step] = rules[i + step], rules[i]
        self.changed()
        self.refresh_rules([i + step for i in sel])

    # ------------------------------------------------------------ Employees tab
    def _tab_doctors(self):
        SP = QStyle.StandardPixmap
        w = QWidget()
        v = QVBoxLayout(w)
        v.addLayout(button_row(
            button("Add...", self.doc_add, SP.SP_FileDialogNewFolder, self.st),
            button("Rename...", self.doc_rename),
            button("Delete", self.doc_del, SP.SP_TrashIcon, self.st), None,
            button("Up", lambda: self.doc_move(-1), SP.SP_ArrowUp, self.st),
            button("Down", lambda: self.doc_move(1), SP.SP_ArrowDown, self.st)))
        v.addWidget(hint("Tick 'Balanced' for employees whose total hours are balanced against each other "
                         "(cap and weight in Shifts & Coverage). Part-month (not yet joined) employees get a "
                         "soft prorated target instead of the hard cap. Untick for fixed rosters."))
        self.doc_t = make_table(["Employee", "Balanced", "Rules", "Fixed", "Hours", "Off days"], stretch=0,
                                multi=False)
        self.doc_t.itemChanged.connect(self._doc_item_changed)
        self.doc_t.doubleClicked.connect(lambda _i: self.doc_rename())
        v.addWidget(self.doc_t)
        return w

    def refresh_doctors(self):
        self._loading = True
        t = self.doc_t
        st = report.stats(self.cfg, self.cfg["roster"]) if self.cfg.get("roster") else {}
        t.setRowCount(len(self.cfg["doctors"]))
        for i, d in enumerate(self.cfg["doctors"]):
            n = d["name"]
            nr = sum(1 for r in self.cfg["rules"] if n in (r.get("doctors") or []) or n in (r.get("a"), r.get("b")))
            nf = sum(1 for f in self.cfg["fixed"] if f["doctor"] == n)
            c = Qt.AlignmentFlag.AlignCenter
            for col, it in enumerate([item(n, n, bold=True), item("", checkable=bool(d.get("balanced"))),
                                      item(nr, align=c), item(nf, align=c),
                                      item(st.get(n, {}).get("hours", ""), align=c),
                                      item(st.get(n, {}).get("off", ""), align=c)]):
                t.setItem(i, col, it)
        self._loading = False

    def _sel_doc(self):
        rows = selected_rows(self.doc_t)
        return self.cfg["doctors"][rows[0]]["name"] if rows else None

    def _doc_item_changed(self, it):
        if self._loading or it.column() != 1:
            return
        self.cfg["doctors"][it.row()]["balanced"] = it.checkState() == Qt.CheckState.Checked
        self.changed()

    def doc_add(self):
        n, ok = QInputDialog.getText(self, "Add employee", "Name:")
        n = n.strip()
        if ok and n:
            if n in m.doctor_names(self.cfg):
                QMessageBox.warning(self, "Exists", f"{n} already exists")
                return
            self.cfg["doctors"].append({"name": n, "balanced": True})
            self.changed()
            self.refresh_all()

    def doc_rename(self):
        old = self._sel_doc()
        if not old:
            return
        new, ok = QInputDialog.getText(self, "Rename employee", f"New name for {old}:", text=old)
        new = new.strip()
        if not ok or not new or new == old:
            return
        if new in m.doctor_names(self.cfg):
            QMessageBox.warning(self, "Exists", f"{new} already exists")
            return
        if self.project:
            project.rename_doctor(self.project, old, new)
        for d in self.cfg["doctors"]:
            if d["name"] == old:
                d["name"] = new
        for r in self.cfg["rules"]:
            if "doctors" in r:
                r["doctors"] = [new if x == old else x for x in r["doctors"]]
            for k in ("a", "b"):
                if r.get(k) == old:
                    r[k] = new
        for f in self.cfg["fixed"]:
            if f["doctor"] == old:
                f["doctor"] = new
        for day in self.cfg.get("roster", {}).values():
            for s in day:
                day[s] = [new if x == old else x for x in day[s]]
        self.changed()
        self.refresh_all()

    def doc_del(self):
        n = self._sel_doc()
        if not n or QMessageBox.question(
                self, "Delete employee", f"Delete {n}?\n\nThey are removed from all rules and fixed "
                "assignments; rules that only applied to them are deleted.") != QMessageBox.StandardButton.Yes:
            return
        self.cfg["doctors"] = [d for d in self.cfg["doctors"] if d["name"] != n]
        keep = []
        for r in self.cfg["rules"]:
            if n in (r.get("a"), r.get("b")):
                continue  # covered-employee rule needs both employees
            if n in (r.get("doctors") or []):
                r["doctors"] = [x for x in r["doctors"] if x != n]
                if not r["doctors"]:
                    continue  # would otherwise silently become "everyone"
            keep.append(r)
        self.cfg["rules"] = keep
        self.cfg["fixed"] = [f for f in self.cfg["fixed"] if f["doctor"] != n]
        self.cfg["roster"] = {}
        self.changed()
        self.refresh_all()

    def doc_move(self, step):
        rows = selected_rows(self.doc_t)
        docs = self.cfg["doctors"]
        if not rows or not 0 <= rows[0] + step < len(docs):
            return
        i = rows[0]
        docs[i], docs[i + step] = docs[i + step], docs[i]
        self.changed()
        self.refresh_doctors()
        self.refresh_roster()
        self.doc_t.selectRow(i + step)

    # ------------------------------------------------------------ Settings tab
    def _tab_settings(self):
        SP = QStyle.StandardPixmap
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Month")
        h = QHBoxLayout(g)
        self.month_cb = QComboBox()
        self.month_cb.addItems(MONTHS)
        self.year_sb = QSpinBox()
        self.year_sb.setRange(2000, 2100)
        h.addWidget(self.month_cb)
        h.addWidget(self.year_sb)
        h.addWidget(button("Apply", self.apply_month))
        self.month_info = hint("")
        h.addWidget(self.month_info)
        h.addStretch(1)
        v.addWidget(g)

        g = QGroupBox("Shifts")
        gv = QVBoxLayout(g)
        gv.addLayout(button_row(button("Add...", self.shift_add, SP.SP_FileDialogNewFolder, self.st),
                                button("Edit...", self.shift_edit),
                                button("Delete", self.shift_del, SP.SP_TrashIcon, self.st)))
        self.shift_t = make_table(["Code", "Name", "Hours"], stretch=1, multi=False)
        self.shift_t.setMaximumHeight(150)
        self.shift_t.doubleClicked.connect(lambda _i: self.shift_edit())
        gv.addWidget(self.shift_t)
        v.addWidget(g)

        g = QGroupBox("Required employees per shift and weekday")
        gv = QVBoxLayout(g)
        self.cov_t = make_table(m.WEEKDAYS, select_rows=False)
        self.cov_t.verticalHeader().setVisible(True)
        self.cov_t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.cov_t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.cov_t.verticalHeader().setDefaultSectionSize(34)
        self.cov_t.setMaximumHeight(170)
        gv.addWidget(self.cov_t)
        v.addWidget(g)

        g = QGroupBox("Weekend")
        h = QHBoxLayout(g)
        self.wk1_cb, self.wk2_cb = QComboBox(), QComboBox()
        for d in range(7):
            self.wk1_cb.addItem(m.WEEKDAY_NAMES[d], d)
        self.wk2_cb.addItem("(none)", None)
        for d in range(7):
            self.wk2_cb.addItem(m.WEEKDAY_NAMES[d], d)
        h.addWidget(QLabel("Weekend day"))
        h.addWidget(self.wk1_cb)
        h.addWidget(QLabel("Second weekend day"))
        h.addWidget(self.wk2_cb)
        h.addWidget(hint("marked in the Roster tab and in the PDF export"))
        h.addStretch(1)
        for cb in (self.wk1_cb, self.wk2_cb):
            cb.currentIndexChanged.connect(self._weekend_changed)
        v.addWidget(g)

        g = QGroupBox("Hours balance (balanced employees)")
        f = QFormLayout(g)
        self.cap_cb = QCheckBox("Limit spread to")
        self.cap_sb = QSpinBox()
        self.cap_sb.setRange(0, 500)
        self.cap_sb.setSuffix(" h")
        row = QHBoxLayout()
        row.addWidget(self.cap_cb)
        row.addWidget(self.cap_sb)
        row.addWidget(hint("(max hours - min hours among full-month balanced employees; hard constraint)"))
        row.addStretch(1)
        f.addRow("Spread cap", row)
        self.bw_sb = QSpinBox()
        self.bw_sb.setRange(0, 100000)
        f.addRow("Minimise weight", self.bw_sb)
        for sig in (self.cap_cb.toggled, self.cap_sb.valueChanged, self.bw_sb.valueChanged):
            sig.connect(self._balance_changed)
        v.addWidget(g)
        v.addStretch(1)
        return w

    def refresh_settings(self):
        self._loading = True
        c = self.cfg
        self.month_cb.setCurrentIndex(int(c["month"]) - 1)
        self.year_sb.setValue(int(c["year"]))
        first = dt.date(int(c["year"]), int(c["month"]), 1)
        self.month_info.setText(f"   {m.num_days(c)} days, starts on {first:%A}")
        t = self.shift_t
        t.setRowCount(len(c["shifts"]))
        for i, s in enumerate(c["shifts"]):
            code = item(s["code"], s["code"], Qt.AlignmentFlag.AlignCenter, bold=True)
            code.setBackground(shift_color(c, s["code"]))
            t.setItem(i, 0, code)
            t.setItem(i, 1, item(s["name"]))
            t.setItem(i, 2, item(f"{s['hours']} h"))
        cv = self.cov_t
        cv.setRowCount(len(c["shifts"]))
        cv.setVerticalHeaderLabels([s["name"] + "  " for s in c["shifts"]])
        for i, s in enumerate(c["shifts"]):
            row = c["coverage"].setdefault(s["code"], [0] * 7)
            for j in range(7):
                sb = QSpinBox()
                sb.setRange(0, 50)
                sb.setValue(int(row[j]))
                sb.setAlignment(Qt.AlignmentFlag.AlignCenter)
                sb.valueChanged.connect(lambda val, code=s["code"], k=j: self._cov_set(code, k, val))
                cv.setCellWidget(i, j, sb)
        wk = m.weekend_days(c)
        self.wk1_cb.setCurrentIndex(self.wk1_cb.findData(wk[0]))
        self.wk2_cb.setCurrentIndex(self.wk2_cb.findData(wk[1] if len(wk) > 1 else None))
        bal = c.get("balance", {})
        cap = bal.get("max_spread")
        self.cap_cb.setChecked(cap is not None)
        self.cap_sb.setValue(int(cap or 0))
        self.cap_sb.setEnabled(cap is not None)
        self.bw_sb.setValue(int(bal.get("weight", 100)))
        self.tl_sb.setValue(int(c.get("solver", {}).get("time_limit", 30)))
        self.wk_sb.setValue(int(c.get("solver", {}).get("workers", 8)))
        self._loading = False

    def _cov_set(self, code, k, val):
        if not self._loading:
            self.cfg["coverage"][code][k] = val
            self.changed()

    def _weekend_changed(self):
        if self._loading:
            return
        days = [self.wk1_cb.currentData(), self.wk2_cb.currentData()]
        self.cfg["weekend"] = sorted({d for d in days if d is not None})
        self.changed()
        self.refresh_roster()

    def _balance_changed(self):
        self.cap_sb.setEnabled(self.cap_cb.isChecked())
        if self._loading:
            return
        self.cfg["balance"] = {"max_spread": self.cap_sb.value() if self.cap_cb.isChecked() else None,
                               "weight": self.bw_sb.value()}
        self.changed()

    def apply_month(self):
        y, mo = self.year_sb.value(), self.month_cb.currentIndex() + 1
        if (y, mo) == (int(self.cfg["year"]), int(self.cfg["month"])):
            return
        if self.project and project.month_taken(self.project, self.roster_id, y, mo):
            QMessageBox.warning(self, "Change month", f"{MONTHS[mo - 1]} {y} already exists in this project. "
                                "Use the Month box to switch to it.")
            self.refresh_settings()
            return
        if QMessageBox.question(self, "Change month", "Changing the month clears the current roster.\n"
                                "Rules with day numbers and fixed assignments are kept - review them.\n\n"
                                "Continue?") != QMessageBox.StandardButton.Yes:
            self.refresh_settings()
            return
        self.cfg["year"], self.cfg["month"] = y, mo
        n = m.num_days(self.cfg)
        self.cfg["fixed"] = [f for f in self.cfg["fixed"] if int(f["day"]) <= n]
        self.cfg["roster"] = {}
        self.changed()
        self.refresh_all()
        if self.project:
            self._store_active()
            self._fill_roster_combo()

    def _sel_shift(self):
        rows = selected_rows(self.shift_t)
        return self.cfg["shifts"][rows[0]] if rows else None

    def shift_add(self):
        s = ShiftDialog(self).run()
        if s:
            if s["code"] in m.shift_codes(self.cfg):
                QMessageBox.warning(self, "Exists", "Shift code already exists")
                return
            self.cfg["shifts"].append(s)
            self.cfg["coverage"][s["code"]] = [0] * 7
            self.changed()
            self.refresh_all()

    def shift_edit(self):
        old = self._sel_shift()
        if not old:
            return
        s = ShiftDialog(self, old).run()
        if not s:
            return
        oc, nc = old["code"], s["code"]
        if nc != oc:
            if nc in m.shift_codes(self.cfg):
                QMessageBox.warning(self, "Exists", "Shift code already exists")
                return
            if self.project:
                project.rename_shift(self.project, oc, nc)
            self.cfg["coverage"][nc] = self.cfg["coverage"].pop(oc, [0] * 7)
            for r in self.cfg["rules"]:
                for k in ("shifts", "first", "then"):
                    if k in r:
                        r[k] = [nc if x == oc else x for x in r[k]]
            for f in self.cfg["fixed"]:
                if f["shift"] == oc:
                    f["shift"] = nc
            for day in self.cfg.get("roster", {}).values():
                if oc in day:
                    day[nc] = day.pop(oc)
        old.update(s)
        self.changed()
        self.refresh_all()

    def shift_del(self):
        s = self._sel_shift()
        if not s or QMessageBox.question(self, "Delete shift", f"Delete shift {s['name']}?\n\nIt is removed "
                                         "from rules, fixed assignments and the roster.") \
                != QMessageBox.StandardButton.Yes:
            return
        code = s["code"]
        self.cfg["shifts"] = [x for x in self.cfg["shifts"] if x["code"] != code]
        self.cfg["coverage"].pop(code, None)
        for r in self.cfg["rules"]:
            for k in ("shifts", "first", "then"):
                if k in r:
                    r[k] = [x for x in r[k] if x != code]
        self.cfg["fixed"] = [f for f in self.cfg["fixed"] if f["shift"] != code]
        self.cfg["roster"] = {}
        self.changed()
        self.refresh_all()

    # ------------------------------------------------------------ Fixed tab
    def _tab_fixed(self):
        SP = QStyle.StandardPixmap
        w = QWidget()
        v = QVBoxLayout(w)
        v.addLayout(button_row(
            button("Add...", self.fixed_add, SP.SP_FileDialogNewFolder, self.st),
            button("Delete", self.fixed_del, SP.SP_TrashIcon, self.st),
            button("Clear all", self.fixed_clear), None,
            button("Lock employee from roster...", self.lock_doctor)))
        v.addWidget(hint("Fixed assignments are always kept by the solver. 'Lock employee from roster' freezes an "
                         "employee's whole current schedule (e.g. Avery/Blake); single days can be pinned in "
                         "the Roster tab."))
        self.fixed_t = make_table(["Day", "Date", "Shift", "Employee"], stretch=3)
        QShortcut(QKeySequence.StandardKey.Delete, self.fixed_t, self.fixed_del)
        v.addWidget(self.fixed_t)
        return w

    def refresh_fixed(self):
        codes = m.shift_codes(self.cfg)
        self.cfg["fixed"].sort(key=lambda f: (int(f["day"]), codes.index(f["shift"]) if f["shift"] in codes
                                              else 99, f["doctor"]))
        t = self.fixed_t
        t.setRowCount(len(self.cfg["fixed"]))
        for i, f in enumerate(self.cfg["fixed"]):
            date = dt.date(int(self.cfg["year"]), int(self.cfg["month"]), int(f["day"]))
            sh = item(m.shift_name(self.cfg, f["shift"]))
            sh.setBackground(shift_color(self.cfg, f["shift"]))
            for c, it in enumerate([item(f["day"], align=Qt.AlignmentFlag.AlignCenter),
                                    item(f"{date:%a %d %b}"), sh, item(f["doctor"])]):
                t.setItem(i, c, it)

    def _add_fixed(self, items):
        have = {(int(f["day"]), f["shift"], f["doctor"]) for f in self.cfg["fixed"]}
        for f in items:
            if (int(f["day"]), f["shift"], f["doctor"]) not in have:
                self.cfg["fixed"].append(f)
        self.changed()
        self.refresh_fixed()
        self.refresh_roster()
        self.refresh_doctors()

    def fixed_add(self):
        r = FixedDialog(self, self.cfg).run()
        if r:
            self._add_fixed(r)

    def fixed_del(self):
        sel = selected_rows(self.fixed_t)
        for i in reversed(sel):
            del self.cfg["fixed"][i]
        if sel:
            self.changed()
            self.refresh_fixed()
            self.refresh_roster()
            self.refresh_doctors()

    def fixed_clear(self):
        if self.cfg["fixed"] and QMessageBox.question(self, "Clear", "Remove all fixed assignments?") \
                == QMessageBox.StandardButton.Yes:
            self.cfg["fixed"] = []
            self.changed()
            self.refresh_fixed()
            self.refresh_roster()
            self.refresh_doctors()

    def lock_doctor(self):
        if not self.cfg.get("roster"):
            QMessageBox.information(self, "No roster", "Solve first, then lock an employee's schedule.")
            return
        n, ok = QInputDialog.getItem(self, "Lock employee", "Freeze the current schedule of:",
                                     m.doctor_names(self.cfg), 0, False)
        if not ok:
            return
        items = [{"day": int(t), "shift": s, "doctor": n}
                 for t, day in self.cfg["roster"].items() for s, docs in day.items() if n in docs]
        self._add_fixed(items)
        self.statusBar().showMessage(f"Locked {len(items)} assignment(s) of {n}", 5000)

    # ------------------------------------------------------------ Roster tab
    def _tab_roster(self):
        SP = QStyle.StandardPixmap
        w = QWidget()
        v = QVBoxLayout(w)
        v.addLayout(button_row(
            button("Pin day...", self.pin_day, tip="Double-click a day"),
            button("Lock selected days", self.lock_days),
            button("Unlock selected days", self.unlock_days), None,
            button("Export PDF...", self.export_pdf, SP.SP_FileDialogContentsView, self.st),
            self._open_pdf_chk(), None,
            button("Export CSV...", self.export_csv, SP.SP_ArrowDown, self.st)))
        v.addWidget(hint(f"{LOCK} = fixed assignment. Double-click a day to pin employees, then re-solve."))

        # employee highlighting controls
        hrow = QHBoxLayout()
        hrow.addWidget(QLabel("Highlight employees:"))
        self.hl_cbs, self.hl_swatches = [], []
        for k in range(2):
            sw = QLabel()
            sw.setFixedSize(16, 16)
            sw.setStyleSheet(f"background:{HIGHLIGHT_COLORS[k]}; border:1px solid #555; border-radius:3px;")
            cb = QComboBox()
            cb.setMinimumWidth(130)
            cb.addItem("(none)", None)
            cb.currentIndexChanged.connect(self.refresh_roster)
            self.hl_cbs.append(cb)
            self.hl_swatches.append(sw)
            hbox = QHBoxLayout()
            hbox.setSpacing(4)
            hbox.addWidget(sw)
            hbox.addWidget(cb)
            hrow.addLayout(hbox)
            hrow.addSpacing(12)
        self.show_changes_cb = QCheckBox("Show changes (old → new)")
        self.show_changes_cb.setToolTip("Compare the current roster with the one before the last solve/import")
        self.show_changes_cb.setEnabled(False)
        self.show_changes_cb.toggled.connect(lambda _on: self.refresh_roster())
        hrow.addWidget(self.show_changes_cb)
        hrow.addSpacing(12)
        hrow.addWidget(hint("highlighted names are coloured and bold, everyone else is dimmed"))
        hrow.addStretch(1)
        v.addLayout(hrow)

        split = QSplitter(Qt.Orientation.Vertical)
        self.day_t = make_table(["Day", "Date", "Weekday"])
        self.day_t.doubleClicked.connect(lambda _i: self.pin_day())
        self.day_t.setItemDelegate(RichTextDelegate(self.day_t))
        self.day_t.setWordWrap(False)
        self.cal_t = make_table(["Employee"], select_rows=True)
        self.cal_t.horizontalHeader().setMinimumSectionSize(28)
        split.addWidget(self.day_t)
        split.addWidget(self.cal_t)
        split.setSizes([480, 280])
        v.addWidget(split)
        return w

    def _open_pdf_chk(self):
        """Checkbox mirroring File > Open PDF after export (same QAction, so the two stay in sync)."""
        cb = QCheckBox("Open PDF after export")
        cb.setToolTip("Open the exported PDF in your default viewer (also in the File menu)")
        cb.setChecked(self.a_open_pdf.isChecked())
        cb.toggled.connect(self.a_open_pdf.setChecked)
        self.a_open_pdf.toggled.connect(cb.setChecked)
        return cb

    def _highlight(self):
        """-> {employee: colour} for the up to two highlighted employees."""
        out = {}
        for cb, col in zip(self.hl_cbs, HIGHLIGHT_COLORS):
            d = cb.currentData()
            if d:
                out[d] = col
        return out

    def _doc_cell_html(self, docs, fixed_here, hl):
        """Rich text for a by-day cell: highlighted employees coloured + bold, others dimmed."""
        parts = []
        for d in docs:
            txt = html.escape(d) + (f" {LOCK}" if d in fixed_here else "")
            if not hl:
                parts.append(txt)
            elif d in hl:
                parts.append(f"<span style='color:{hl[d]}; font-weight:bold'>{txt}</span>")
            else:
                parts.append(f"<span style='color:{DIM_COLOR}'>{txt}</span>")
        return "&nbsp;&nbsp;&nbsp;".join(parts)

    def refresh_roster(self):
        c = self.cfg
        n = m.num_days(c)
        codes = m.shift_codes(c)
        roster = c.get("roster", {})
        fixed = {(int(f["day"]), f["shift"], f["doctor"]) for f in c["fixed"]}
        center = Qt.AlignmentFlag.AlignCenter
        names = m.doctor_names(c)
        hl = self._highlight()
        bold = QFont()
        bold.setBold(True)

        # keep highlight selectors in sync with the employee list
        for cb in self.hl_cbs:
            cur = cb.currentData()
            if [cb.itemData(i) for i in range(cb.count())] != [None] + names:
                cb.blockSignals(True)
                cb.clear()
                cb.addItem("(none)", None)
                for d in names:
                    cb.addItem(d, d)
                cb.setCurrentIndex(max(0, cb.findData(cur)))
                cb.blockSignals(False)

        # by day
        t = self.day_t
        t.setColumnCount(3 + len(codes))
        t.setHorizontalHeaderLabels(["Day", "Date", "Weekday"] + [s["name"] for s in c["shifts"]])
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(0, 44)
        t.setRowCount(n)
        weekend, wbg = m.weekend_days(c), weekend_bg()
        prev = self.roster_prev
        self.show_changes_cb.setEnabled(prev is not None)
        show_diff = self.show_changes_cb.isChecked() and prev is not None
        for i, day in enumerate(range(1, n + 1)):
            date = dt.date(int(c["year"]), int(c["month"]), day)
            cur = roster.get(str(day), {})
            old_day = (prev or {}).get(str(day), {})
            wd = date.weekday()
            is_we = wd in weekend
            bg = wbg if is_we else None
            cells = [item(day, day, center, bold=True), item(f"{date:%d %b}"),
                     item(m.WEEKDAY_NAMES[wd], bold=(is_we or bool(hl)))]
            for s in codes:
                docs = list(cur.get(s, []))
                docs += [d for (fd, fs, d) in sorted(fixed) if fd == day and fs == s and d not in docs]
                here = {d for (fd, fs, d) in fixed if fd == day and fs == s}
                old_docs = list(old_day.get(s, []))
                changed = show_diff and set(old_docs) != set(docs)
                if changed:
                    if hl:
                        old_html = self._doc_cell_html(old_docs, set(), hl) if old_docs else "—"
                        new_html = self._doc_cell_html(docs, here, hl) if docs else "—"
                        text = f"{old_html} → {new_html}"
                    else:
                        old_txt = html.escape(", ".join(old_docs)) if old_docs else "—"
                        new_txt = html.escape(", ".join(docs)) if docs else "—"
                        text = f"{old_txt} → {new_txt}"
                    it = item(None)
                    it.setData(Qt.ItemDataRole.DisplayRole, text)
                elif hl:
                    it = item(None)
                    it.setData(Qt.ItemDataRole.DisplayRole, self._doc_cell_html(docs, here, hl))
                else:
                    it = item("   ".join(f"{d} {LOCK}" if d in here else d for d in docs))
                cells.append(it)
            for col, it in enumerate(cells):
                if bg is not None:
                    it.setBackground(bg)
                t.setItem(i, col, it)
        self._fit_day_columns()

        # by employee (calendar)
        ct = self.cal_t
        st = report.stats(c, roster) if roster else {}
        heads = ["Employee"] + [f"{m.WEEKDAYS[m.weekday(c, d)][:2]}\n{d}" for d in range(1, n + 1)] \
            + codes + ["Hours", "Off"]
        ct.setColumnCount(len(heads))
        ct.setHorizontalHeaderLabels(heads)
        ct.setRowCount(len(c["doctors"]))

        def hl_name(d):
            it = item(d, bold=True)
            if hl:
                if d in hl:
                    it.setForeground(QBrush(QColor(hl[d])))
                else:
                    it.setForeground(QBrush(QColor(DIM_COLOR)))
            return it

        for i, d in enumerate(names):
            ct.setItem(i, 0, hl_name(d))
            row_dim = bool(hl) and d not in hl
            for day in range(1, n + 1):
                cur = roster.get(str(day), {})
                s = next((s for s in codes if d in cur.get(s, [])), None)
                if s is None:
                    s = next((fs for (fd, fs, fdoc) in fixed if fd == day and fdoc == d), None)
                it = item(s or "", align=center)
                if not s and m.weekday(c, day) in weekend:
                    it.setBackground(wbg)
                if s:
                    col = shift_color(c, s)
                    if row_dim:  # dim the shift colours of the other employees
                        col = QColor(col.red() // 2 + 128, col.green() // 2 + 128, col.blue() // 2 + 128)
                    it.setBackground(col)
                    it.setForeground(QBrush(QColor(DIM_COLOR if row_dim else "#222222")))
                    if (day, s, d) in fixed:
                        it.setFont(bold)
                        it.setToolTip("Fixed")
                ct.setItem(i, day, it)
            stats = st.get(d)
            vals = ([stats["counts"][s] for s in codes] + [stats["hours"], stats["off"]]) if stats \
                else [""] * (len(codes) + 2)
            for k, val in enumerate(vals):
                it = item(val, align=center, bold=(k == len(codes)))
                if hl and d not in hl:
                    it.setForeground(QBrush(QColor(DIM_COLOR)))
                ct.setItem(i, n + 1 + k, it)
        for col in range(1, n + 1):
            ct.setColumnWidth(col, 34)
        ct.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        ct.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

    def _fit_day_columns(self):
        """Size shift columns to their content, then share any leftover table width between them."""
        t = self.day_t
        nfixed = 3
        t.resizeColumnsToContents()
        widths = [max(t.columnWidth(nfixed + k), 150) for k in range(t.columnCount() - nfixed)]
        avail = t.viewport().width() - sum(t.columnWidth(c) for c in range(nfixed)) - 2
        if widths:
            extra = max(0, avail - sum(widths)) // len(widths)
            widths = [w + extra for w in widths]
        for k, w in enumerate(widths):
            t.setColumnWidth(nfixed + k, w)

    def resizeEvent(self, ev):  # noqa: N802
        super().resizeEvent(ev)
        if hasattr(self, "day_t"):
            self._fit_day_columns()

    def _sel_days(self):
        return [r + 1 for r in selected_rows(self.day_t)]

    def pin_day(self):
        days = self._sel_days()
        if not days:
            return
        r = DayDialog(self, self.cfg, days[0]).run()
        if r is None:
            return
        self.cfg["fixed"] = [f for f in self.cfg["fixed"] if int(f["day"]) != days[0]]
        self._add_fixed(r)

    def lock_days(self):
        roster = self.cfg.get("roster", {})
        items = [{"day": t, "shift": s, "doctor": d}
                 for t in self._sel_days() for s, docs in roster.get(str(t), {}).items() for d in docs]
        if items:
            self._add_fixed(items)

    def unlock_days(self):
        days = set(self._sel_days())
        if days:
            self.cfg["fixed"] = [f for f in self.cfg["fixed"] if int(f["day"]) not in days]
            self.changed()
            self.refresh_fixed()
            self.refresh_roster()
            self.refresh_doctors()

    # ------------------------------------------------------------ Report tab
    def _tab_report(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addLayout(button_row(button("Re-check roster", lambda: self.refresh_report()),
                               button("Copy as text", self.copy_report)))
        self.report_v = QTextBrowser()
        v.addWidget(self.report_v)
        self._report_header = ""
        return w

    def refresh_report(self, header: str | None = None):
        if header is not None:
            self._report_header = header
        c, roster = self.cfg, self.cfg.get("roster", {})
        e = html.escape
        parts = ["<style>td,th{padding:3px 10px;} th{text-align:left;background:#eee;}"
                 ".pass{color:#1b7f2a;font-weight:bold}.fail{color:#b00020;font-weight:bold}"
                 ".off{color:#999}.det{color:#666}</style>"]
        if self._report_header:
            parts.append(f"<p>{self._report_header}</p>")
        if not roster:
            parts.append("<p><i>No roster yet - press <b>Solve</b> (F5).</i></p>")
            self.report_v.setHtml("".join(parts))
            return
        res = report.check(c, roster)
        nfail = sum(1 for r in res if r[0] == report.FAIL)
        parts.append(f"<h2>Roster {MONTHS[int(c['month']) - 1]} {c['year']}: "
                     + ("<span class='pass'>all constraints pass</span>" if not nfail
                        else f"<span class='fail'>{nfail} constraint(s) fail</span>") + "</h2>")
        parts.append("<h3>Constraints</h3><table cellspacing=0>")
        for status, label, det in res:
            cls = {"PASS": "pass", "FAIL": "fail"}.get(status, "off")
            parts.append(f"<tr><td class='{cls}'>{status}</td><td>{e(label)}"
                         + (f"<br><span class='det'>{e(det)}</span>" if det else "") + "</td></tr>")
        parts.append("</table>")
        codes = m.shift_codes(c)
        st = report.stats(c, roster)
        parts.append("<h3>Workload</h3><table cellspacing=0><tr><th>Employee</th>"
                     + "".join(f"<th>{e(m.shift_name(c, s))}</th>" for s in codes)
                     + "<th>Hours</th><th>Off days</th><th>Balanced</th></tr>")
        for d in c["doctors"]:
            s = st[d["name"]]
            parts.append(f"<tr><td><b>{e(d['name'])}</b></td>"
                         + "".join(f"<td align=center>{s['counts'][x]}</td>" for x in codes)
                         + f"<td align=center><b>{s['hours']}</b></td><td align=center>{s['off']}</td>"
                         f"<td align=center>{'yes' if d.get('balanced') else 'no'}</td></tr>")
        parts.append("</table>")
        night = max(c["shifts"], key=lambda s: s["hours"])["code"]
        rows = []
        for d in m.doctor_names(c):
            for t in range(1, m.num_days(c)):
                if d in roster.get(str(t), {}).get(night, []):
                    nxt = [s for s, docs in roster.get(str(t + 1), {}).items() if d in docs]
                    if nxt:
                        rows.append(f"<tr><td>{e(d)}</td><td>day {t}</td><td>day {t + 1}: "
                                    f"{e('/'.join(m.shift_name(c, s) for s in nxt))}</td></tr>")
        parts.append(f"<h3>Shifts following {e(m.shift_name(c, night))}: {len(rows)}</h3>")
        if rows:
            parts.append("<table cellspacing=0><tr><th>Employee</th><th>Night</th><th>Following shift</th></tr>"
                         + "".join(rows) + "</table>")
        self.report_v.setHtml("".join(parts))

    def copy_report(self):
        QApplication.clipboard().setText(report.text_report(self.cfg, self.cfg.get("roster", {})))
        self.statusBar().showMessage("Report copied to clipboard", 4000)

    # ------------------------------------------------------------ solving
    def solve(self, diagnose=False):
        if self.busy:
            return
        errs = m.validate(self.cfg)
        if errs:
            QMessageBox.critical(self, "Configuration errors", "\n".join(errs))
            return
        self._start(diagnose, "Diagnosing conflicts..." if diagnose else "Solving...")

    def _start(self, diagnose, msg):
        self._set_busy(True)
        self._busy_msg = msg
        self._solve_start = time.monotonic()
        self.statusBar().showMessage(msg)
        self._progress_timer.start()
        cfg = copy.deepcopy(self.cfg)
        threading.Thread(target=lambda: self.bridge.done.emit(diagnose, self.solver.solve(cfg, diagnose)),
                         daemon=True).start()

    def _tick_progress(self):
        if not self.busy:
            return
        elapsed = time.monotonic() - self._solve_start
        p = self.solver.live_progress()
        base = self._busy_msg.rstrip(". ")
        parts = [base, f"{elapsed:.1f} s"]
        if p.get("best") is not None:
            parts.append(f"best obj {p['best']:g}")
            if p.get("bound") is not None:
                parts.append(f"bound {p['bound']:g}")
            parts.append(f"{p['solutions']} new solution(s)")
        elif p.get("status") == "running":
            parts.append("searching (no solution yet)")
        self.statusBar().showMessage(" · ".join(parts))

    def _set_busy(self, busy):
        self.busy = busy
        has = self.project is not None
        for w in (self.a_solve, self.a_diag, self.roster_cb, self.a_new_month, self.a_close):
            w.setEnabled(has and not busy)  # no switching months/projects mid-solve
        for a in (self.a_open, self.a_new, self.a_new_def):
            a.setEnabled(not busy)
        self.a_stop.setEnabled(busy)
        self.progress.setVisible(busy)
        if not busy:
            self._progress_timer.stop()
        self._update_history_actions()

    def _solved(self, diagnose, res):
        self._set_busy(False)
        if self.project is None:  # project was closed while solving
            return
        if res.roster:
            old = self.cfg.get("roster") or {}
            self.roster_prev = copy.deepcopy(old) if old else None
            self.cfg["roster"] = res.roster
            self.changed()
            note = "" if res.status == "OPTIMAL" else " (not proven optimal - stopped or time limit)"
            self.refresh_roster()
            self.refresh_doctors()
            self.refresh_report(f"Solver: <b>{res.status}</b>{note} &nbsp; objective {res.objective:g} "
                                f"&nbsp; {res.wall_time:.1f} s")
            self.statusBar().showMessage(f"{res.status}{note} - objective {res.objective:g} in "
                                         f"{res.wall_time:.1f} s")
            self.tabs.setCurrentIndex(4)
        elif res.status == "INFEASIBLE":
            if not diagnose:
                self._start(True, "Infeasible - finding the conflicting rules...")
                return
            items = "".join(f"<li>{html.escape(x)}</li>" for x in res.conflicts)
            msg = ("No roster satisfies all hard constraints.<br><br>Minimal conflicting set - relax or "
                   f"disable at least one of these:<ul>{items}</ul>")
            self.statusBar().showMessage(f"INFEASIBLE - {len(res.conflicts)} conflicting rule group(s)")
            self.refresh_report(f"<span class='fail'>INFEASIBLE</span><br>{msg}")
            box = QMessageBox(QMessageBox.Icon.Warning, "Infeasible", msg, parent=self)
            box.setTextFormat(Qt.TextFormat.RichText)
            box.exec()
        elif res.status == "INVALID":
            QMessageBox.critical(self, "Invalid configuration", res.message)
        else:
            self.statusBar().showMessage(f"{res.status} - no solution within the time limit "
                                         "(increase it or relax constraints)")

    # ------------------------------------------------------------ history
    def _snapshot_state(self):
        return (copy.deepcopy(self.cfg), copy.deepcopy(self.roster_prev))

    def _reset_history(self):
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._last_state = self._snapshot_state()
        self._saved_state = self._snapshot_state()
        self.dirty = False
        if hasattr(self, "show_changes_cb"):
            self.show_changes_cb.setChecked(False)
            self.show_changes_cb.setEnabled(False)
        self._update_history_actions()
        self._title()

    def _update_history_actions(self):
        if not hasattr(self, "a_undo"):
            return
        self.a_undo.setEnabled(not self.busy and bool(self._undo_stack))
        self.a_redo.setEnabled(not self.busy and bool(self._redo_stack))

    def undo(self):
        if not self._undo_stack or self.busy:
            return
        self._redo_stack.append(self._snapshot_state())
        self._restore_state(self._undo_stack.pop())

    def redo(self):
        if not self._redo_stack or self.busy:
            return
        self._undo_stack.append(self._snapshot_state())
        self._restore_state(self._redo_stack.pop())

    def _restore_state(self, state):
        cfg, prev = state
        self.cfg = copy.deepcopy(cfg)
        self.roster_prev = copy.deepcopy(prev)
        self.refresh_all()
        self._last_state = self._snapshot_state()
        self.dirty = self._saved_state is None or self._last_state != self._saved_state
        self._update_history_actions()
        self._title()

    # ------------------------------------------------------------ file I/O
    def changed(self):
        state = self._snapshot_state()
        if self._last_state is not None and state != self._last_state:
            self._undo_stack.append(self._last_state)
            if len(self._undo_stack) > 200:
                del self._undo_stack[0]
            self._redo_stack.clear()
        self._last_state = state
        self.dirty = self._saved_state is None or state != self._saved_state
        self._update_history_actions()
        self._title()

    def _title(self):
        if self.project is None:
            self.setWindowTitle("Rosterkit")
            return
        org = self.project["organizations"][0]["name"]
        month = f"{MONTHS[int(self.cfg['month']) - 1]} {self.cfg['year']}"
        self.setWindowTitle(f"{org} - {month}{' *' if self.dirty else ''} - Rosterkit")

    def refresh_all(self):
        self.refresh_settings()
        self.refresh_rules()
        self.refresh_doctors()
        self.refresh_fixed()
        self.refresh_roster()
        self.refresh_report("")
        self._title()

    def _confirm_discard(self):
        return not self.dirty or QMessageBox.question(
            self, "Unsaved changes", "Discard unsaved changes?") == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------ projects
    def recent_items(self) -> list[str]:
        raw = self.settings.value("recent_projects", [])
        items = [raw] if isinstance(raw, str) else list(raw or [])
        kept = recents.prune(items)
        if kept != items:
            self.settings.setValue("recent_projects", kept)
        return kept

    def _remember(self, path) -> None:
        self.settings.setValue("recent_projects", recents.push(self.recent_items(), str(path)))

    def _fill_recent_menu(self):
        self.recent_menu.clear()
        items = self.recent_items()
        for p in items:
            self.recent_menu.addAction(p, lambda p=p: self.open_project(p))
        self.recent_menu.setEnabled(bool(items))

    def _show_welcome(self):
        self.project, self.roster_id, self.path = None, None, None
        self.welcome.set_recents(self.recent_items())
        self.pages.setCurrentWidget(self.welcome)
        for w in self._project_widgets:
            w.setEnabled(False)
        self._title()

    def _fill_roster_combo(self):
        self.roster_cb.blockSignals(True)
        self.roster_cb.clear()
        for rid, name in project.roster_ids(self.project):
            self.roster_cb.addItem(name, rid)
        self.roster_cb.setCurrentIndex(self.roster_cb.findData(self.roster_id))
        self.roster_cb.blockSignals(False)

    def _activate(self, proj: dict, path: Path | None, dirty: bool = False):
        """Make `proj` the open project (latest month active). path=None means it has no native file yet.

        Raises (leaving the current state untouched) if the project cannot be projected into a config."""
        rid = project.roster_ids(proj)[-1][0]
        cfg = project.to_cfg(proj, rid)
        self.project, self.path, self.roster_id, self.cfg = proj, path, rid, cfg
        self._legacy_source = None
        self.roster_prev = None
        self._fill_roster_combo()
        self.refresh_all()
        self._reset_history()
        if dirty:  # not saved to a native file yet: closing must ask
            self._saved_state, self.dirty = None, True
        self.pages.setCurrentWidget(self.tabs)
        for w in self._project_widgets:
            w.setEnabled(True)
        self._title()

    def _store_active(self):
        project.store_cfg(self.project, self.roster_id, self.cfg)

    def new_project(self):
        if not self._confirm_discard():
            return
        name, ok = QInputDialog.getText(self, "New project", "Organization / project name:")
        if ok and name.strip():
            self._activate(project.new_project(name.strip()), None, dirty=True)

    def new_default_cfg(self):
        if self._confirm_discard():
            self._activate(project.from_cfg(default_config(), "Demo template"), None, dirty=True)

    def open_project(self, path: str | None = None, title: str = "Open project"):
        if not self._confirm_discard():
            return False
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, title, "", "Roster project (*.json);;All (*)")
            if not path:
                return False
        try:
            proj = project.load(path)
            native = not project.is_legacy(path)
            self._activate(proj, Path(path) if native else None, dirty=not native)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Open failed", f"{path}:\n{e}")
            self.welcome.set_recents(self.recent_items())
            return False
        if native:
            self._remember(path)
        else:
            self._legacy_source = Path(path).resolve()
            self.statusBar().showMessage("Converted to a project - use Save to choose a new "
                                         f"{project.EXTENSION} file (the original is left untouched).", 10000)
        return True

    def close_project(self):
        if not self._confirm_discard():
            return
        self.cfg = blank_config()
        self.refresh_all()
        self._reset_history()
        self._show_welcome()

    def switch_roster(self, rid: str):
        if not rid or rid == self.roster_id or self.project is None:
            return
        was_dirty = self.dirty
        self._store_active()
        self.roster_id = rid
        self.cfg = project.to_cfg(self.project, rid)
        self.roster_prev = None
        self.refresh_all()
        self._reset_history()
        if was_dirty:
            self._saved_state, self.dirty = None, True
        self._fill_roster_combo()
        self._title()

    def new_month(self):
        if self.project is None:
            return
        dlg = MonthDialog(self, int(self.cfg["year"]), int(self.cfg["month"]))
        ym = dlg.run()
        if ym is None:
            return
        self._store_active()
        try:
            rid = project.add_roster(self.project, *ym)
        except ValueError as e:
            QMessageBox.warning(self, "New month", str(e))
            return
        self.dirty = True
        self.switch_roster(rid)

    def save_cfg(self, as_new=False):
        if self.project is None:
            return False
        if as_new or not self.path:
            org = self.project["organizations"][0]["name"]
            p, _ = QFileDialog.getSaveFileName(self, "Save project", f"{org}{project.EXTENSION}",
                                               "Roster project (*.rsproj.json)")
            if not p:
                return False
            chosen = Path(p if p.endswith(".json") else p + project.EXTENSION)
            if self._legacy_source and chosen.resolve() == self._legacy_source:
                QMessageBox.warning(self, "Save project", "That is the original file this project was "
                                    "converted from. Choose a new file name so the original stays untouched.")
                return False
            self.path = chosen
        self._store_active()
        project.save(self.project, self.path)
        self._remember(self.path)
        self.dirty = False
        self._saved_state = self._snapshot_state()
        self._fill_roster_combo()
        self._title()
        self.statusBar().showMessage(f"Saved {self.path}", 5000)
        return True

    def import_data_json(self, path: str | None = None, choice: int | None = None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Import roster from data.json", "",
                                                  "Roster app export (*.json);;All (*)")
            if not path:
                return False
        try:
            rosters = importer.list_rosters(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Import failed", f"{path}:\n{e}")
            return False
        if not rosters:
            QMessageBox.information(self, "Nothing to import", "No rosters found in this file.")
            return False
        if choice is None:
            cur = f"{self.cfg['year']}-{int(self.cfg['month']):02d}"
            labels = [r["label"] for r in rosters]
            default = next((i for i, r in enumerate(rosters) if r["roster"].get("start", "").startswith(cur)), 0)
            if len(rosters) > 1:
                label, ok = QInputDialog.getItem(self, "Import roster", "Roster:", labels, default, False)
                if not ok:
                    return False
                choice = labels.index(label)
            else:
                choice = 0
        y, mo, roster, warnings = importer.convert(self.cfg, rosters[choice])
        month_changed = (y, mo) != (int(self.cfg["year"]), int(self.cfg["month"]))
        if month_changed:
            if QMessageBox.question(self, "Different month", f"This roster is for {MONTHS[mo - 1]} {y}. "
                                    "Switch the configuration to that month? (Rules with day numbers are "
                                    "kept - review them.)") != QMessageBox.StandardButton.Yes:
                return False
            self.cfg["year"], self.cfg["month"] = y, mo
            self.cfg["fixed"] = [f for f in self.cfg["fixed"] if int(f["day"]) <= m.num_days(self.cfg)]
        old = self.cfg.get("roster") or {}
        self.roster_prev = copy.deepcopy(old) if old and not month_changed else None
        self.cfg["roster"] = roster
        self.changed()
        self.refresh_all()
        self.refresh_report(f"Imported <b>{html.escape(rosters[choice]['label'])}</b> from "
                            f"{html.escape(str(path))} - checked against the current rules below."
                            + "".join(f"<br><span class='fail'>{html.escape(w)}</span>" for w in warnings))
        self.tabs.setCurrentIndex(5)
        self.statusBar().showMessage("Imported roster. Use Roster > Lock selected days or Fixed > Lock "
                                     "employee to keep parts of it, then re-solve.", 10000)
        return True

    def export_pdf(self, path: str | None = None):
        roster = self.cfg.get("roster")
        if not roster:
            QMessageBox.information(self, "No roster", "Solve first.")
            return None
        if not path:
            default = f"roster-{self.cfg['year']}-{int(self.cfg['month']):02d}.pdf"
            if self.path:
                default = str(self.path.with_suffix(".pdf"))
            path, _ = QFileDialog.getSaveFileName(self, "Export roster as PDF", default, "PDF (*.pdf)")
            if not path:
                return None
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            out = pdf_export.write_pdf(self.cfg, roster, path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "PDF export failed", str(e))
            return None
        self.statusBar().showMessage(f"Exported {out}", 5000)
        if self.a_open_pdf.isChecked() and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(out))):
            self.statusBar().showMessage(f"Exported {out} (no PDF viewer found to open it)", 8000)
        return out

    def export_csv(self):
        roster = self.cfg.get("roster")
        if not roster:
            QMessageBox.information(self, "No roster", "Solve first.")
            return
        p, _ = QFileDialog.getSaveFileName(
            self, "Export roster", f"roster-{self.cfg['year']}-{int(self.cfg['month']):02d}.csv", "CSV (*.csv)")
        if not p:
            return
        with open(p, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["Day", "Date", "Weekday"] + [s["name"] for s in self.cfg["shifts"]])
            for t in range(1, m.num_days(self.cfg) + 1):
                date = dt.date(int(self.cfg["year"]), int(self.cfg["month"]), t)
                day = roster.get(str(t), {})
                w.writerow([t, date.isoformat(), f"{date:%A}"]
                           + [", ".join(day.get(s["code"], [])) for s in self.cfg["shifts"]])
        self.statusBar().showMessage(f"Exported {p}", 5000)

    def closeEvent(self, ev):  # noqa: N802
        if self.dirty:
            ans = QMessageBox.question(
                self, "Unsaved changes", "Save changes before quitting?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel)
            if ans == QMessageBox.StandardButton.Cancel or (
                    ans == QMessageBox.StandardButton.Save and not self.save_cfg()):
                ev.ignore()
                return
        self.solver.stop()
        ev.accept()


def run(path: str | None = None):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Rosterkit")
    app.setStyle("Fusion")
    # the roster uses light pastel shift colours; keep a light scheme for legibility
    if hasattr(app.styleHints(), "setColorScheme"):
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    win = MainWindow(path)
    win.show()
    return app.exec()
