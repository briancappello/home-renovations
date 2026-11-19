"""Read spec values, collecting findings instead of stopping."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from home_renovations.findings import Finding, Severity
from home_renovations.spec.model import UNKNOWN, Position
from home_renovations.spec.units import LengthError, is_rough, is_tbd, parse_length

POSITION_KEYS = {"offset", "from", "to"}


class Reader:
    def __init__(self, default_unit: str | None) -> None:
        self.default_unit = default_unit
        self.findings: list[Finding] = []

    def error(self, id: str, where: str, summary: str, subject: str | None = None) -> None:
        self.findings.append(Finding(id, Severity.ERROR, summary, subject, where))

    def needed(self, where: str, summary: str, subject: str | None) -> None:
        self.findings.append(Finding("value-needed", Severity.NEEDED, summary, subject, where))

    def mapping(self, node: Any, where: str, allowed: set[str]) -> dict[str, Any]:
        if not isinstance(node, dict):
            self.error("not-a-mapping", where, "This section should be a list of named values.")
            return {}
        for key in node.keys() - allowed:
            self.error(
                "unknown-key",
                f"{where} › {key}",
                f"'{key}' is not a recognised setting here. Allowed: {', '.join(sorted(allowed))}.",
            )
        return node

    def items(self, node: Any, where: str) -> list[Any]:
        if node is None:
            return []
        if not isinstance(node, list):
            self.error("not-a-list", where, "This section should be a list.")
            return []
        return node

    def text(self, node: dict[str, Any], key: str, where: str, required: bool = True) -> str | None:
        value = node.get(key)
        if value is None:
            if required:
                self.error("missing-value", f"{where} › {key}", f"'{key}' is required here.")
            return None
        return str(value)

    def length(
        self,
        node: dict[str, Any],
        key: str,
        where: str,
        describe: str,
        subject: str | None,
        required: bool = True,
    ) -> float | None:
        here = f"{where} › {key}"
        if key not in node:
            if required:
                self.error(
                    "missing-value", here, f"'{key}' is required here ({describe}).", subject
                )
            return None
        value = node[key]
        if is_tbd(value):
            self.needed(here, f"Needed: {describe}.", subject)
            return None
        try:
            length = parse_length(value, self.default_unit)
        except LengthError as exc:
            self.error("bad-length", here, str(exc), subject)
            return None
        if is_rough(value):
            self.findings.append(
                Finding(
                    "rough-value",
                    Severity.ASSUMPTION,
                    f"Rough value for {describe}: {str(value).strip()[1:].strip()}. "
                    "Measure it to confirm.",
                    subject,
                    here,
                    ("Keep this value", "Give the measured value"),
                )
            )
        return length

    def position(
        self,
        node: dict[str, Any],
        key: str,
        where: str,
        describe: str,
        subject: str | None,
    ) -> Position | None:
        here = f"{where} › {key}"
        value = node.get(key)
        if value is None:
            return None
        if is_tbd(value):
            self.needed(here, f"Needed: {describe}.", subject)
            return UNKNOWN
        data = self.mapping(value, here, POSITION_KEYS)
        if not data:
            return None
        offset = self.length(data, "offset", here, describe, subject)
        origin = self.text(data, "from", here)
        to = self.text(data, "to", here)
        if origin is None or to is None:
            return None
        return Position(offset, origin, to)

    def file(self, root: Path, value: Any, where: str, subject: str) -> Path | None:
        """A file given relative to the renovation folder. It must exist."""
        if value is None:
            return None
        path = root / str(value)
        if not path.is_file():
            self.error("missing-file", where, f"The file {path} does not exist.", subject)
            return None
        return path

    def url(self, value: Any, where: str, subject: str) -> str | None:
        """A product's web address."""
        if value is None:
            return None
        if not str(value).startswith(("http://", "https://")):
            self.error(
                "bad-url",
                where,
                f"'product' is the web address of '{subject}', starting with https://.",
                subject,
            )
            return None
        return str(value)
