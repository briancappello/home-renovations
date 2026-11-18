"""Tile inventory: what each tile is, independent of where it is used.

    <renovation>/materials.yaml

    grout: { width: 1/8 in, color: "#bdbab3" }      # default for every tile
    tiles:
      calacatta-polished:
        size: { length: 23.62 in, width: 11.81 in }   # as manufactured
        thickness: 9.5 mm
        finish: polished                               # polished | matte | glass
        images: [sources/tiles/textures/calacatta-1.jpg]   # one tile each
      night-sky-subway:
        mosaic: true                                   # sheets; images show a whole sheet
        size: { length: 11.81 in, width: 11.81 in }
        thickness: 8 mm
        finish: glass
        images: [sources/tiles/textures/night-sky-subway-sheet.jpg]

Image paths are relative to the renovation folder. For a tile, each image is a photo of
one tile, and every tile in the model picks one of them. For a mosaic, the image is one
whole sheet, repeated at its real size.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from home_renovations.findings import Finding, Severity
from home_renovations.spec.units import LengthError, parse_length

FINISHES = ("polished", "matte", "glass")
TILE_KEYS = {"size", "thickness", "finish", "images", "mosaic", "grout"}
DEFAULT_GROUT = (3.175, "#bdbab3")


@dataclass(frozen=True)
class Tile:
    id: str
    length: float
    width: float
    thickness: float
    finish: str
    images: tuple[Path, ...]
    mosaic: bool
    grout_width: float
    grout_color: str


def load_materials(root: Path, default_unit: str | None) -> tuple[dict[str, Tile], list[Finding]]:
    path = root / "materials.yaml"
    if not path.is_file():
        return {}, []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    findings: list[Finding] = []

    def error(where: str, summary: str, subject: str | None = None) -> None:
        findings.append(Finding("bad-material", Severity.ERROR, summary, subject, where))

    def length(value: Any, where: str, subject: str) -> float | None:
        try:
            return parse_length(value, default_unit)
        except LengthError as exc:
            error(where, str(exc), subject)
            return None

    grout_width, grout_color = DEFAULT_GROUT
    grout = raw.get("grout") or {}
    if "width" in grout:
        grout_width = length(grout["width"], "materials.yaml › grout › width", "grout") or 0.0
    grout_color = str(grout.get("color", grout_color))

    tiles: dict[str, Tile] = {}
    for tile_id, data in (raw.get("tiles") or {}).items():
        where = f"materials.yaml › tiles › {tile_id}"
        if not isinstance(data, dict):
            error(where, f"Tile '{tile_id}' should be a list of named settings.", tile_id)
            continue
        for key in data.keys() - TILE_KEYS:
            error(
                f"{where} › {key}",
                f"'{key}' is not a tile setting. Allowed: {', '.join(sorted(TILE_KEYS))}.",
                tile_id,
            )
        size = data.get("size") or {}
        tile_length = length(size.get("length"), f"{where} › size › length", tile_id)
        tile_width = length(size.get("width"), f"{where} › size › width", tile_id)
        thickness = length(data.get("thickness"), f"{where} › thickness", tile_id)
        finish = str(data.get("finish", "matte"))
        if finish not in FINISHES:
            error(f"{where} › finish", f"Finish must be one of: {', '.join(FINISHES)}.", tile_id)
        images = tuple(root / str(p) for p in data.get("images") or [])
        for image in images:
            if not image.is_file():
                error(f"{where} › images", f"The image {image} does not exist.", tile_id)
        if not images:
            error(f"{where} › images", f"Tile '{tile_id}' needs at least one image.", tile_id)
        tile_grout = data.get("grout") or {}
        width = grout_width
        if "width" in tile_grout:
            width = length(tile_grout["width"], f"{where} › grout › width", tile_id) or width
        if None in (tile_length, tile_width, thickness):
            continue
        tiles[str(tile_id)] = Tile(
            str(tile_id),
            max(tile_length, tile_width),
            min(tile_length, tile_width),
            thickness,
            finish,
            images,
            bool(data.get("mosaic", False)),
            width,
            str(tile_grout.get("color", grout_color)),
        )
    return tiles, findings
