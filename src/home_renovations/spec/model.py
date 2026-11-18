"""The parsed spec. Lengths are millimetres; `None` means the value is not known yet (TBD)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from home_renovations.spec.studies import Study

ALONG_FROM = ("left-corner", "right-corner")
UP_FROM = ("subfloor", "finished-floor", "ceiling")
ALONG_TO = ("left-edge", "center", "right-edge")
UP_TO = ("bottom", "center", "top")
PLAN_TO = ("near-edge", "center", "far-edge")
CEILING_FROM = ("subfloor", "finished-floor")
CEILING_TO = ("joists", "finished-ceiling")
ELEMENT_EDGES = ALONG_TO + UP_TO
SIZE_KEYS = ("width", "depth", "height")
MOUNTS = ("wall", "plan")
OPENING_KINDS = ("window", "door", "recess", "pass-through")
TURNS = ("right", "left")
# Actual (thickness, depth) in mm. Every 2x stud is 1-1/2 in thick; only the depth differs.
STUD_SIZES = {"2x4": (38.1, 88.9), "2x6": (38.1, 139.7)}
STUD_THICKNESS = 38.1


@dataclass(frozen=True)
class Position:
    """A distance from a named starting point (datum) to a named point on the item."""

    offset: float | None
    from_: str
    to: str

    @property
    def known(self) -> bool:
        return self.from_ != UNKNOWN_REF


UNKNOWN_REF = "TBD"
UNKNOWN = Position(None, UNKNOWN_REF, UNKNOWN_REF)


@dataclass(frozen=True)
class Between:
    """Placed in the space between two starting points.

    `at` is the share of the free space that goes before the item (below it, or to its
    left): 0 touches `start`, 0.5 leaves equal gaps, 1 touches `end`.
    """

    start: str
    end: str
    at: float | None

    known = True

    @property
    def refs(self) -> tuple[str, str]:
        return (self.start, self.end)


Placement = Position | Between


@dataclass
class Opening:
    id: str
    wall: str | None
    kind: str
    phase: str | None
    width: float | None
    height: float | None
    depth: float | None
    along: Placement | None
    up: Placement | None
    where: str


@dataclass
class Framing:
    stud: str
    stud_width: float
    stud_depth: float | None
    spacing: float | None
    studs: list[Position] | None
    where: str


@dataclass
class Wall:
    id: str
    length: float | None
    turn: str
    framing: Framing | None
    where: str


@dataclass
class Layer:
    material: str
    thickness: float | None
    phase: str | None
    where: str


@dataclass
class Element:
    id: str
    type: str
    phase: str | None
    mount: str | None
    wall: str | None
    along: Placement | None
    up: Placement | None
    plan: list[Position] | None
    back_to: str | None
    fills: str | None
    size: dict[str, float | None]
    notes: str | None
    where: str


@dataclass
class Space:
    id: str
    file: str
    ceiling: Position | None
    walls: list[Wall]
    openings: list[Opening]
    floor_layers: list[Layer]
    elements: list[Element]


@dataclass
class Renovation:
    id: str
    title: str
    root: Path
    default_unit: str | None
    phases: list[str]
    spaces: list[Space] = field(default_factory=list)
    studies: list[Study] = field(default_factory=list)
