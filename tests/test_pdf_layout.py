import re

import pytest

from rosterkit import pdf_export


def _first_table_rows(html_text):
    first = html_text.split("</table>")[0]
    return re.findall(r"<tr[^>]*>(.*?)</tr>", first, flags=re.S)[1:]  # skip header row


def _cfg(sample_cfg, month):
    sample_cfg["month"] = month
    return sample_cfg


@pytest.mark.parametrize("month,days", [(1, 31), (2, 28), (4, 30)])
def test_roster_page_is_two_halves_side_by_side(sample_cfg, month, days):
    cfg = _cfg(sample_cfg, month)
    rows = _first_table_rows(pdf_export.build_html(cfg, {}))
    assert len(rows) == max(15, days - 15)
    for i, row in enumerate(rows, start=1):
        left_day, right_day = i, i + 15
        days_in_row = [int(x) for x in re.findall(r"<b>(\d+)</b>", row)]
        expected = ([left_day] if left_day <= 15 else []) + ([right_day] if right_day <= days else [])
        assert days_in_row == expected, (i, days_in_row)
    all_days = [int(x) for r in rows for x in re.findall(r"<b>(\d+)</b>", r)]
    assert sorted(all_days) == list(range(1, days + 1))  # every day exactly once


def test_halves_touch_without_gap(sample_cfg):
    html_text = pdf_export.build_html(sample_cfg, {})
    assert "cellspacing='0'" in html_text.split("</table>")[0]
    header = re.findall(r"<tr[^>]*>(.*?)</tr>", html_text.split("</table>")[0], flags=re.S)[0]
    assert header.count("<th") == 2 * (2 + len(sample_cfg["shifts"]))


def test_page_two_unchanged(sample_cfg):
    html_text = pdf_export.build_html(sample_cfg, {})
    assert "by employee" in html_text and html_text.count("page-break-before:always") == 1


def _tinted_days(cfg):
    from rosterkit import model as m

    html_text = pdf_export.build_html(cfg, {})
    by_day = {}
    for row in _first_table_rows(html_text):
        for bg, day in re.findall(r"style='background:(#\w+)'><b>(\d+)</b>", row):
            by_day[int(day)] = bg
    return {d for d, bg in by_day.items() if bg == pdf_export.WEEKEND_BG}, by_day, html_text, m


def test_template_weekend_is_saturday_and_sunday(sample_cfg):
    assert sample_cfg["weekend"] == [5, 6]
    tinted, by_day, html_text, m = _tinted_days(sample_cfg)
    assert tinted == {d for d in by_day if m.weekday(sample_cfg, d) in (5, 6)}
    assert all(bg in (pdf_export.WEEKEND_BG, "#FFFFFF") for bg in by_day.values())
    assert "#EEF3FF" not in html_text


@pytest.mark.parametrize("weekend", [[4], [5], [4, 5]])
def test_pdf_marks_configured_weekend_days(sample_cfg, weekend):
    sample_cfg["weekend"] = weekend
    tinted, by_day, html_text, m = _tinted_days(sample_cfg)
    assert tinted == {d for d in by_day if m.weekday(sample_cfg, d) in weekend}
    # by-employee page: the header of each weekend day is tinted too
    page2 = html_text.split("by employee")[1]
    n_header = len(re.findall(rf"<th style='background:{pdf_export.WEEKEND_BG}'>", page2))
    assert n_header == len(tinted) > 0


def test_date_is_number_only_with_separate_weekday_column(sample_cfg):
    rows = _first_table_rows(pdf_export.build_html(sample_cfg, {}))
    first = re.findall(r"<td[^>]*>(.*?)</td>", rows[0])
    assert first[0] == "<b>1</b>"            # Date: number only
    assert first[1] == "Fri"                 # Weekday, short form (1 Jan 2027 is a Friday)
    assert re.findall(r"<td[^>]*>(.*?)</td>", rows[1])[1] == "Sat"
    header = re.findall(r"<th[^>]*>(.*?)</th>", pdf_export.build_html(sample_cfg, {}).split("</table>")[0])
    assert header[:2] == ["Date", "Day"]
    assert "Jan" not in "".join(rows)        # the month is in the title
