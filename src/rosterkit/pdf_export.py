"""Export a solved roster to PDF using Qt's QPdfWriter (no extra dependencies).

Page 1: roster by day in two side-by-side halves (days 1-15 | 16-n). Next page: doctor calendar with per-shift counts, hours and off days.
Requires a QGuiApplication instance (the GUI already has one).
"""

from __future__ import annotations

import datetime as dt
import html
from pathlib import Path

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QFont, QPageLayout, QPageSize, QPdfWriter, QTextDocument

from . import model as m
from . import report

SHIFT_COLORS = ["#FFE8A3", "#CBC4FF", "#BFE9C8", "#FFC8C8", "#BEE3F8", "#F5D0FE"]
WEEKEND_BG, HEAD_BG = "#FFF6DD", "#E4E4E4"  # only the configured weekend days are tinted


def _color(cfg, code):
    codes = m.shift_codes(cfg)
    return SHIFT_COLORS[codes.index(code) % len(SHIFT_COLORS)]


def build_html(cfg: dict, roster: dict) -> str:
    e = html.escape
    n = m.num_days(cfg)
    codes = m.shift_codes(cfg)
    weekend = m.weekend_days(cfg)
    year, month = int(cfg["year"]), int(cfg["month"])
    title = f"Duty Roster - {dt.date(year, month, 1):%B %Y}"
    st = report.stats(cfg, roster)
    out = [
        "<html><head><style>"
        "body{font-family:sans-serif;}"
        "h1{font-size:18pt;margin:0;} .sub{color:#666;font-size:10pt;}"
        "table{border-collapse:collapse;} th{background:%s;font-weight:bold;}"
        "td,th{border:1px solid #9a9a9a;}"
        "table.roster{font-size:13pt;border-style:solid;border-color:#7a7a7a;border-collapse:collapse;}"
        "</style></head><body>" % HEAD_BG,
        f"<h1>{e(title)}</h1>",
        "<p class='sub'>Shifts: "
        + ", &nbsp;".join(f"<span style='background:{_color(cfg, s['code'])}'>&nbsp;{e(s['code'])}&nbsp;</span> "
                          f"{e(s['name'])} ({s['hours']} h)" for s in cfg["shifts"])
        + f" &nbsp;&nbsp;|&nbsp;&nbsp; Generated {dt.datetime.now():%d %b %Y %H:%M}</p>",
    ]

    # --- roster by day: days 1-15 and 16-n side by side in ONE table (no gap between the halves),
    # which leaves vertical room for a larger font than a single 31-row table would.
    half = 15
    head = "<th>Date</th><th>Day</th>" + "".join(
        f"<th style='background:{_color(cfg, s['code'])}'>{e(s['name'])}</th>" for s in cfg["shifts"])
    out.append(f"<table class='roster' width='100%' border='1' cellpadding='4' cellspacing='0'><tr>{head}{head}</tr>")

    def cells(t, last):
        if t > last:  # left half stops at 15; right half has 13-16 days depending on the month
            return "<td style='border:none;background:#FFFFFF'></td>" * (2 + len(codes))
        date = dt.date(year, month, t)
        bg = WEEKEND_BG if date.weekday() in weekend else "#FFFFFF"
        day = roster.get(str(t), {})
        return (f"<td align='center' style='background:{bg}'><b>{t}</b></td>"
                f"<td align='center' style='background:{bg}'>{date:%a}</td>"
                + "".join(f"<td style='background:{bg}'>{e(', '.join(day.get(s, [])))}</td>" for s in codes))

    for r in range(1, max(half, n - half) + 1):
        out.append(f"<tr>{cells(r, min(half, n))}{cells(r + half, n)}</tr>")
    out.append("</table>")

    # --- doctor calendar on its own page
    out.append(f"<h1 style='page-break-before:always'>{e(title)} - by doctor</h1><br>")
    out.append("<table width='100%' cellpadding='2' cellspacing='0'><tr><th>Doctor</th>")
    for t in range(1, n + 1):
        wd = m.weekday(cfg, t)
        bg = WEEKEND_BG if wd in weekend else HEAD_BG
        out.append(f"<th style='background:{bg}'>{m.WEEKDAYS[wd][:2]}<br>{t}</th>")
    out += [f"<th style='background:{_color(cfg, s)}'>{e(s)}</th>" for s in codes]
    out.append("<th>Hours</th><th>Off</th></tr>")
    for d in m.doctor_names(cfg):
        out.append(f"<tr><td><b>{e(d)}</b></td>")
        for t in range(1, n + 1):
            day = roster.get(str(t), {})
            s = next((s for s in codes if d in day.get(s, [])), "")
            style = f" style='background:{_color(cfg, s)}'" if s else ""
            out.append(f"<td align='center'{style}>{e(s)}</td>")
        out += [f"<td align='center'>{st[d]['counts'][s]}</td>" for s in codes]
        out.append(f"<td align='center'><b>{st[d]['hours']}</b></td><td align='center'>{st[d]['off']}</td></tr>")
    out.append("</table></body></html>")
    return "".join(out)


def write_pdf(cfg: dict, roster: dict, path: str | Path) -> Path:
    path = Path(path)
    writer = QPdfWriter(str(path))
    writer.setTitle(f"Duty Roster {cfg['year']}-{int(cfg['month']):02d}")
    writer.setCreator("Rosterkit")
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Landscape,
                                     QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter))
    writer.setResolution(300)
    doc = QTextDocument()
    font = QFont()
    font.setPointSizeF(8.5)
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    doc.setHtml(build_html(cfg, roster))
    # Lay out on the printable area. QTextDocument works at 96 dpi; print_() scales to the device.
    # Giving it a page size also stops print_() from adding its own 2 cm margins.
    area = writer.pageLayout().paintRect(QPageLayout.Unit.Point)
    doc.setPageSize(QSizeF(area.width() * 96 / 72, area.height() * 96 / 72))
    doc.print_(writer)
    return path
