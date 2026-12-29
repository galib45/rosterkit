import re

import pytest

from constraint_solver import pdf_export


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
    assert "by doctor" in html_text and html_text.count("page-break-before:always") == 1


def test_only_friday_is_coloured(sample_cfg):
    from constraint_solver import model as m

    rows = _first_table_rows(pdf_export.build_html(sample_cfg, {}))
    html_text = pdf_export.build_html(sample_cfg, {})
    by_day = {}
    for row in rows:
        for day, bg in re.findall(r"<b>(\d+)</b></td><td style='background:(#\w+)'>", row):
            by_day[int(day)] = bg
    for day, bg in by_day.items():
        wd = m.weekday(sample_cfg, day)
        assert bg == (pdf_export.FRI_BG if wd == 4 else "#FFFFFF"), (day, wd, bg)
    assert "#EEF3FF" not in html_text  # also not in the by-doctor page headers


def test_date_is_number_only_with_separate_weekday_column(sample_cfg):
    rows = _first_table_rows(pdf_export.build_html(sample_cfg, {}))
    first = re.findall(r"<td[^>]*>(.*?)</td>", rows[0])
    assert first[0] == "<b>1</b>"            # Date: number only
    assert first[1] == "Fri"                 # Weekday, short form (1 Jan 2027 is a Friday)
    assert re.findall(r"<td[^>]*>(.*?)</td>", rows[1])[1] == "Sat"
    header = re.findall(r"<th[^>]*>(.*?)</th>", pdf_export.build_html(sample_cfg, {}).split("</table>")[0])
    assert header[:2] == ["Date", "Day"]
    assert "Jan" not in "".join(rows)        # the month is in the title
