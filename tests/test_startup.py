import json

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QFileDialog, QMessageBox

from constraint_solver import project
from constraint_solver.gui import MainWindow


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    st = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    w = MainWindow(settings=st)
    yield w
    w.dirty = False
    w.close()


def test_starts_blank(win):
    assert win.project is None
    assert win.cfg["doctors"] == [] and win.cfg["rules"] == []
    assert win.pages.currentWidget() is win.welcome
    assert not win.a_save.isEnabled() and not win.a_solve.isEnabled()


def test_open_garbage_file_stays_on_welcome(win, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert win.open_project(str(bad)) is False
    assert win.pages.currentWidget() is win.welcome
    assert win.recent_items() == []


def test_missing_recent_is_pruned(win, tmp_path):
    win.settings.setValue("recent_projects", [str(tmp_path / "gone.json")])
    assert win.recent_items() == []


def test_open_legacy_then_save_prompts_new_path(win, tmp_path, monkeypatch, sample_cfg):
    legacy = tmp_path / "old.json"
    legacy.write_text(json.dumps(sample_cfg))
    before = legacy.read_bytes()
    assert win.open_project(str(legacy)) is True
    assert win.pages.currentWidget() is win.tabs and win.cfg["doctors"]
    target = tmp_path / "new.rsproj.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    assert win.save_cfg() is True
    assert legacy.read_bytes() == before
    assert project.load(target)["format"] == "rsproj"
    assert win.recent_items()[0] == str(target)


def test_switch_roster_keeps_unsaved_rule_edits(win, sample_cfg):
    win._activate(project.from_cfg(sample_cfg, "T"), None)
    n = len(win.cfg["rules"])
    win.cfg["rules"].pop()
    win.changed()
    rid = project.add_roster(win.project, 2027, 2)
    win.switch_roster(rid)
    assert len(win.cfg["rules"]) == n - 1 and win.cfg["month"] == 2
    assert win.dirty
