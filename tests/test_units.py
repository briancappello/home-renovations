import pytest

from home_renovations.spec.units import LengthError, format_length, is_tbd, parse_length


@pytest.mark.parametrize(
    ("text", "mm"),
    [
        ("1524 mm", 1524.0),
        ("152.4 cm", 1524.0),
        ("1.5 m", 1500.0),
        ("60 in", 1524.0),
        ('60"', 1524.0),
        ("5 ft", 1524.0),
        ("5'", 1524.0),
        ("5' 2-1/2\"", 1587.5),
        ("5 ft 2 1/2 in", 1587.5),
        ("1/2 in", 12.7),
        ("14-1/2 in", 368.3),
        ("2.5 in", 63.5),
    ],
)
def test_parse_length(text, mm):
    assert parse_length(text, None) == pytest.approx(mm)


def test_bare_number_uses_default_unit():
    assert parse_length(60, "in") == pytest.approx(1524.0)
    assert parse_length("60", "mm") == pytest.approx(60.0)


def test_bare_number_without_default_unit_is_rejected():
    with pytest.raises(LengthError, match="no unit"):
        parse_length(60, None)


@pytest.mark.parametrize("text", ["sixty inches", "5 yards", "", "1/0 in", True])
def test_unreadable_lengths_are_rejected(text):
    with pytest.raises(LengthError):
        parse_length(text, "in")


def test_tbd():
    assert is_tbd("TBD")
    assert is_tbd(" tbd ")
    assert not is_tbd("60 in")


def test_format_length():
    assert format_length(368.3, "in") == "14.5 in"
    assert format_length(1500.0, "mm") == "1500 mm"


def test_rough_values_parse_like_normal_values():
    from home_renovations.spec.units import is_rough

    assert parse_length("~26 in", None) == pytest.approx(660.4)
    assert parse_length(" ~ 26", "in") == pytest.approx(660.4)
    assert is_rough("~26 in") and not is_rough("26 in")
