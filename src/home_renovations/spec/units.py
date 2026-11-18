"""Parse lengths written the way people write them. Everything is stored in millimetres.

Accepted forms: `1524 mm`, `152.4 cm`, `1.5 m`, `60 in`, `60"`, `5 ft`, `5'`,
`5' 2-1/2"`, `5 ft 2 1/2 in`, `1/2 in`, and bare numbers (which use the default unit).
A leading `~` marks a rough value, for example `~26 in`.
"""

from __future__ import annotations

import re

MM_PER = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}

TBD = "TBD"

_NUMBER = r"\d+(?:\.\d+)?(?:[\s-]+\d+/\d+)?|\d+/\d+"
_METRIC = re.compile(rf"^\s*(?P<n>{_NUMBER})\s*(?P<u>mm|cm|m)\s*$")
_IMPERIAL = re.compile(
    rf"^\s*(?:(?P<ft>{_NUMBER})\s*(?:'|ft|feet|foot))?"
    rf"\s*(?:(?P<inch>{_NUMBER})\s*(?:\"|in|inch|inches))?\s*$"
)
_BARE = re.compile(rf"^\s*(?P<n>{_NUMBER})\s*$")


class LengthError(ValueError):
    pass


def _number(text: str) -> float:
    text = text.strip()
    parts = re.split(r"[\s-]+", text)
    total = 0.0
    for part in parts:
        if "/" in part:
            num, den = part.split("/")
            if float(den) == 0:
                raise LengthError(f"'{text}' divides by zero.")
            total += float(num) / float(den)
        else:
            total += float(part)
    return total


def is_rough(value: object) -> bool:
    """A rough value, written with a leading '~': used for drawing, but not yet measured."""
    return isinstance(value, str) and value.strip().startswith("~")


def is_tbd(value: object) -> bool:
    return isinstance(value, str) and value.strip().upper() == TBD


def parse_length(value: object, default_unit: str | None) -> float:
    """Return the length in millimetres. Raises LengthError with a plain-language message."""
    if isinstance(value, bool):
        raise LengthError(f"'{value}' is not a length.")
    if isinstance(value, int | float):
        return _bare(float(value), str(value), default_unit)
    if not isinstance(value, str):
        raise LengthError(f"'{value}' is not a length.")
    value = value.strip().removeprefix("~")

    if m := _BARE.match(value):
        return _bare(_number(m["n"]), value, default_unit)
    if m := _METRIC.match(value):
        return _number(m["n"]) * MM_PER[m["u"]]
    m = _IMPERIAL.match(value)
    if m and (m["ft"] or m["inch"]):
        feet = _number(m["ft"]) if m["ft"] else 0.0
        inches = _number(m["inch"]) if m["inch"] else 0.0
        return feet * MM_PER["ft"] + inches * MM_PER["in"]
    raise LengthError(
        f"'{value}' is not a length I can read. Write it like '60 in', "
        f"'5 ft 2-1/2 in', or '1524 mm'."
    )


def _bare(number: float, text: str, default_unit: str | None) -> float:
    if default_unit is None:
        raise LengthError(f"'{text}' has no unit. Add one, like '{text} in' or '{text} mm'.")
    return number * MM_PER[default_unit]


def format_length(mm: float, unit: str) -> str:
    if unit == "in":
        inches = mm / MM_PER["in"]
        return f"{inches:.2f}".rstrip("0").rstrip(".") + " in"
    return f"{mm / MM_PER[unit]:.1f}".rstrip("0").rstrip(".") + f" {unit}"
