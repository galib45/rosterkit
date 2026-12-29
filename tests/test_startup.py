import json

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from rosterkit import project
from rosterkit.gui import MainWindow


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


def test_open_incomplete_file_stays_on_welcome(win, tmp_path):
    f = tmp_path / "inc.json"
    f.write_text(json.dumps({"organizations": [{"shifts": [{"id": "s", "name": "X"}],
                                                "rosters": [{"id": "r", "start": "2026-12-01"}]}]}))
    assert win.open_project(str(f)) is False
    assert win.project is None and win.pages.currentWidget() is win.welcome


def test_busy_blocks_navigation_and_close_does_not_enable_solve(win, sample_cfg):
    win._activate(project.from_cfg(sample_cfg, "T"), None)
    win._set_busy(True)
    assert not win.roster_cb.isEnabled() and not win.a_close.isEnabled() and not win.a_new_month.isEnabled()
    win._set_busy(False)
    assert win.roster_cb.isEnabled() and win.a_solve.isEnabled()
    win.dirty = False
    win.close_project()
    win._set_busy(True)
    win._set_busy(False)
    assert not win.a_solve.isEnabled() and not win.a_diag.isEnabled()


def test_converted_and_new_projects_are_dirty(win, tmp_path, sample_cfg):
    legacy = tmp_path / "old.json"
    legacy.write_text(json.dumps(sample_cfg))
    win.open_project(str(legacy))
    assert win.dirty
    assert str(legacy) not in win.recent_items()


def test_save_refuses_to_overwrite_legacy_file(win, tmp_path, monkeypatch, sample_cfg):
    legacy = tmp_path / "old.json"
    legacy.write_text(json.dumps(sample_cfg))
    before = legacy.read_bytes()
    win.open_project(str(legacy))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(legacy), ""))
    assert win.save_cfg() is False
    assert legacy.read_bytes() == before


def test_apply_month_rejects_existing_month(win, sample_cfg, monkeypatch):
    win._activate(project.from_cfg(sample_cfg, "T"), None)
    project.add_roster(win.project, 2027, 2)
    win.year_sb.setValue(2027)
    win.month_cb.setCurrentIndex(1)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    win.apply_month()
    assert win.cfg["month"] == 1


def test_settings_migrate_from_old_app_name(tmp_path):
    from rosterkit.gui import migrate_settings

    old = QSettings(str(tmp_path / "old.ini"), QSettings.Format.IniFormat)
    old.setValue("recent_projects", ["/a/x.rsproj.json"])
    old.setValue("open_pdf_after_export", False)
    new = QSettings(str(tmp_path / "new.ini"), QSettings.Format.IniFormat)
    migrate_settings(new, old)
    assert new.value("recent_projects") == ["/a/x.rsproj.json"]
    assert new.value("open_pdf_after_export", True, type=bool) is False
    # existing values are never overwritten
    old.setValue("recent_projects", ["/b/y.rsproj.json"])
    migrate_settings(new, old)
    assert new.value("recent_projects") == ["/a/x.rsproj.json"]


def test_weekend_setting_edits_cfg_and_undoes(win, sample_cfg):
    win._activate(project.from_cfg(sample_cfg, "T"), None)
    assert win.wk1_cb.currentData() == 5 and win.wk2_cb.currentData() == 6
    win.wk2_cb.setCurrentIndex(win.wk2_cb.findData(None))
    assert win.cfg["weekend"] == [5] and win.dirty
    win.wk1_cb.setCurrentIndex(win.wk1_cb.findData(4))
    win.wk2_cb.setCurrentIndex(win.wk2_cb.findData(4))  # same day twice collapses to one
    assert win.cfg["weekend"] == [4]
    win.undo()
    assert win.cfg["weekend"] == [5] and win.wk1_cb.currentData() == 5 and win.wk2_cb.currentData() is None


def test_roster_tab_tints_only_weekend_days(win, sample_cfg):
    from rosterkit import model as m

    win._activate(project.from_cfg(sample_cfg, "T"), None)
    t = win.day_t
    for row in range(t.rowCount()):
        wd = m.weekday(win.cfg, row + 1)
        tinted = t.item(row, 1).background().style() != Qt.BrushStyle.NoBrush
        assert tinted == (wd in (5, 6)), (row + 1, wd)
