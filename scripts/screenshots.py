"""Regenerate docs/screenshots from the demo template (needs pdftoppm).

Usage: uv run python scripts/screenshots.py [outdir]
"""
import copy, os, subprocess, sys, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from rosterkit import pdf_export
from rosterkit.gui import MainWindow, RuleDialog, DayDialog
from rosterkit.solver import Solver

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/screenshots"); OUT.mkdir(parents=True, exist_ok=True)
app = QApplication([])
st = QSettings(os.path.join(tempfile.mkdtemp(), "s.ini"), QSettings.Format.IniFormat); st.clear()
w = MainWindow(settings=st)
w.resize(1280, 1000); w.show()

def pump():
    for _ in range(5): app.processEvents()
def shot(widget, name):
    pump(); widget.grab().save(str(OUT / name)); print("saved", name)

shot(w, "01-welcome.png")
w.new_default_cfg(); pump()
res = Solver().solve(copy.deepcopy(w.cfg) | {"solver": {"time_limit": 60, "workers": 8}})
print(res.status)
w._solved(False, res); pump()
names = [("02-rules.png", 0), ("03-employees.png", 1), ("04-shifts-coverage.png", 2), ("05-fixed-assignments.png", 3)]
for fn, i in names:
    w.tabs.setCurrentIndex(i); shot(w, fn)
# roster with two highlighted employees
w.tabs.setCurrentIndex(4)
for cb, n in zip(w.hl_cbs, ("Emery", "Casey")):
    cb.setCurrentIndex(cb.findData(n))
shot(w, "06-roster.png")
for cb in w.hl_cbs: cb.setCurrentIndex(0)
w.tabs.setCurrentIndex(5); shot(w, "07-report.png")
# dialogs
rules = w.cfg["rules"]
def rule_idx(t, sub): return next(r for r in rules if r["type"] == t and sub in r["note"])
for fn, r in (("08-rule-dialog.png", rule_idx("unavailable", "Emery off Jan 2")),
              ("09-rule-dialog-covered-employee.png", rule_idx("pair_same_day", "Blake"))):
    d = RuleDialog(w, w.cfg, copy.deepcopy(r)); d.show(); shot(d, fn); d.close()
d = DayDialog(w, w.cfg, 5); d.show(); shot(d, "10-pin-day-dialog.png"); d.close()
# PDF pages
pdf = OUT / "_roster.pdf"
pdf_export.write_pdf(w.cfg, w.cfg["roster"], pdf)
subprocess.run(["pdftoppm", "-png", "-r", "90", str(pdf), str(OUT / "_pdf")], check=True)
for p in sorted(OUT.glob("_pdf*.png")):
    n = p.stem.split("-")[-1]
    p.rename(OUT / f"1{int(n)}-pdf-page-{int(n)}.png")
pdf.unlink()
w.dirty = False; w.close()
