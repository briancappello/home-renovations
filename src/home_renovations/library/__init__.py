"""Default catalog, tile patterns, and materials shipped with the tool."""

from __future__ import annotations

from dataclasses import dataclass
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


Catalog = dict[str, CatalogType]


def load_catalog() -> Catalog:
    text = resources.files(__package__).joinpath("catalog.yaml").read_text(encoding="utf-8")
    return parse_catalog(yaml.safe_load(text))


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
        )
    return catalog
