import pytest

from constraint_solver.model import format_days, parse_days


def test_parse_format_roundtrip():
    assert format_days(parse_days("1-15, 23", 31)) == "1-15, 23"


def test_parse_out_of_range_raises():
    with pytest.raises(ValueError):
        parse_days("32", 31)


def test_parse_empty_is_empty():
    assert parse_days("", 31) == []
