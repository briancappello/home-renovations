"""Default catalog, tile patterns, and materials shipped with the tool."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from functools import cache
from importlib import resources

import yaml

from home_renovations.spec.model import SIZE_KEYS, Position
from home_renovations.spec.units import parse_length


@dataclass(frozen=True)
class IfcMapping:
    ifc_class: str
    predefined: str
    object_type: str | None


@dataclass(frozen=True)
class Part:
    """A piece of an item's shape, as fractions of its size. `y` runs from the back (0) to
    the front (1)."""

    kind: str  # see PART_KINDS
    x: tuple[float, float]
    y: tuple[float, float]
    z: tuple[float, float]
    surface: str = "body"  # the name an object's `materials` uses for this part
    look: str | None = None  # built-in look when no material is chosen; default: the type's
    round: float = 0.0  # mm: corner radius of a box, or of a rect loft or ring
    axis: str = "z"  # cylinder: the direction it runs
    profile: str = "ellipse"  # loft and ring: ellipse | rect
    rings: tuple[tuple[float, float], ...] = ((0.0, 1.0), (1.0, 1.0))  # loft: (height, scale)
    wall: float = 0.0  # mm: loft and ring are hollow with walls this thick
    out: tuple[float, float] | None = None  # mm in front of the item's front, instead of y

    @property
    def in_front(self) -> bool:
        """The part sits in front of the item, such as a cabinet door on the wall face."""
        return self.out is not None


PART_KINDS = ("box", "ellipse", "cylinder", "loft", "ring")
PART_KEYS = {
    "box": {"round"},
    "ellipse": set(),
    "cylinder": {"axis"},
    "loft": {"profile", "rings", "round", "wall"},
    "ring": {"profile", "round", "wall"},
}


@dataclass(frozen=True)
class CatalogType:
    id: str
    label: str
    ifc: IfcMapping
    mount: str
    oriented: bool
    size: dict[str, float]
    up: Position | None
    fills_opening: bool
    standard_size: bool
    in_wall: bool
    shape: tuple[Part, ...] = ()
    look: str = "neutral"

    @property
    def surfaces(self) -> tuple[str, ...]:
        """Names of the parts an object of this type can give materials to."""
        return tuple(dict.fromkeys(p.surface for p in self.shape)) or ("body",)


Catalog = dict[str, CatalogType]
Look = dict[str, object]


@cache
def load_looks() -> dict[str, Look]:
    text = resources.files(__package__).joinpath("looks.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["looks"]


def load_catalog() -> Catalog:
    text = resources.files(__package__).joinpath("catalog.yaml").read_text(encoding="utf-8")
    return parse_catalog(yaml.safe_load(text))


def _look(type_id: str, look: str | None) -> str | None:
    if look is not None and look not in load_looks():
        raise ValueError(f"catalog type '{type_id}': '{look}' is not in looks.yaml")
    return look


def _part(type_id: str, raw: dict) -> Part:
    kind = raw.get("kind")
    if kind not in PART_KINDS:
        raise ValueError(f"catalog type '{type_id}': shape kind must be one of {PART_KINDS}")
    unknown = raw.keys() - {"kind", "x", "y", "z", "out", "surface", "look"} - PART_KEYS[kind]
    if unknown:
        raise ValueError(f"catalog type '{type_id}': a {kind} part has no setting {unknown}")
    if ("y" in raw) == ("out" in raw):
        raise ValueError(f"catalog type '{type_id}': give each part either y or out")
    out = None
    if "out" in raw:
        out = tuple(parse_length(v, None) for v in raw["out"])
        if not 0 <= out[0] < out[1]:
            raise ValueError(f"catalog type '{type_id}': out must go from near to far")
    ranges = []
    for axis in ("x", "y", "z"):
        lo, hi = raw.get(axis, (0, 1))
        if not 0 <= lo < hi <= 1:
            raise ValueError(f"catalog type '{type_id}': shape {axis} must be within 0..1")
        ranges.append((float(lo), float(hi)))
    rings = tuple((float(at), float(scale)) for at, scale in raw.get("rings", Part.rings))
    if (
        rings[0][0] != 0
        or rings[-1][0] != 1
        or any(a[0] >= b[0] for a, b in itertools.pairwise(rings))
    ):
        raise ValueError(f"catalog type '{type_id}': loft rings must go up from 0 to 1")
    if raw.get("axis", "z") not in ("x", "y", "z"):
        raise ValueError(f"catalog type '{type_id}': cylinder axis must be x, y, or z")
    if raw.get("profile", "ellipse") not in ("ellipse", "rect"):
        raise ValueError(f"catalog type '{type_id}': profile must be ellipse or rect")
    return Part(
        kind,
        *ranges,
        surface=str(raw.get("surface", "body")),
        look=_look(type_id, raw.get("look")),
        round=parse_length(raw["round"], None) if "round" in raw else 0.0,
        axis=raw.get("axis", "z"),
        profile=raw.get("profile", "ellipse"),
        rings=rings,
        wall=parse_length(raw["wall"], None) if "wall" in raw else 0.0,
        out=out,
    )


def parse_catalog(data: dict) -> Catalog:
    catalog: Catalog = {}
    for type_id, raw in data["types"].items():
        size = {k: parse_length(v, None) for k, v in (raw.get("size") or {}).items()}
        unknown = size.keys() - set(SIZE_KEYS)
        if unknown:
            raise ValueError(f"catalog type '{type_id}' has unknown size keys: {unknown}")
        up = raw.get("up")
        catalog[type_id] = CatalogType(
            id=type_id,
            label=raw["label"],
            ifc=IfcMapping(
                raw["ifc"]["class"], raw["ifc"]["predefined"], raw["ifc"].get("object_type")
            ),
            mount=raw["mount"],
            oriented=bool(raw.get("oriented", False)),
            size=size,
            up=Position(parse_length(up["offset"], None), up["from"], up["to"]) if up else None,
            fills_opening=bool(raw.get("fills_opening", False)),
            standard_size=bool(raw.get("standard_size", False)),
            in_wall=bool(raw.get("in_wall", False)),
            shape=tuple(_part(type_id, p) for p in raw.get("shape") or []),
            look=_look(type_id, raw.get("look")) or "neutral",
        )
    return catalog
