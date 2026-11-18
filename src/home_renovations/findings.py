"""Findings: how the tool tells people what is wrong, missing, or assumed.

Agent skills relay findings to the user one at a time, so every finding covers one
subject and is written in plain language.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Severity(StrEnum):
    ERROR = "error"
    NEEDED = "needed"
    DECISION = "decision"
    ASSUMPTION = "assumption"
    NOTE = "note"


SEVERITY_ORDER = list(Severity)


@dataclass(frozen=True)
class Finding:
    id: str
    severity: Severity
    summary: str
    subject: str | None = None
    where: str | None = None
    options: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "severity": str(self.severity),
            "subject": self.subject,
            "where": self.where,
            "summary": self.summary,
            "options": list(self.options),
        }


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: SEVERITY_ORDER.index(f.severity))
