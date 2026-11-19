"""Building-materials inventory: what each material is, independent of where it is used.

    <renovation>/materials.yaml

    materials:
      calacatta-polished:
        kind: tile
        size: { length: 23.62 in, width: 11.81 in }   # as manufactured
        thickness: 9.5 mm
        finish: polished
        images: [sources/tiles/textures/calacatta-1.jpg]   # one tile each
      white-grout:
        kind: grout
        width: 1/8 in
        color: "#bdbab3"
      vanity-paint:
        kind: paint
        color: ~#3f5a6b          # rough: not chosen yet
        sheen: satin

Every material has a `kind`. The settings each kind accepts are listed in KINDS, so a new
kind is one more entry there. Image and photo paths are relative to the renovation
folder. For a tile, each image is a photo of one tile, and every tile in the model picks
one of them. For a mosaic, the image is one whole sheet, repeated at its real size.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from home_renovations.findings import Finding, Severity
from home_renovations.spec.reader import Reader
from home_renovations.spec.units import is_rough, is_tbd
from home_renovations.spec.yamlfile import read_yaml

COMMON_KEYS = {"kind", "label", "product", "photo", "notes"}
# kind: (its own settings, the allowed finishes)
KINDS: dict[str, tuple[set[str], tuple[str, ...]]] = {
    "tile": (
        {"size", "thickness", "finish", "images", "mosaic", "grout"},
        ("polished", "matte", "glass"),
    ),
    "paint": ({"color", "sheen"}, ("flat", "matte", "eggshell", "satin", "semi-gloss", "gloss")),
    "slab": (
        {"color", "images", "image_size", "thickness", "finish"},
        ("polished", "honed", "matte"),
    ),
    "grout": ({"width", "color"}, ()),
    "glass": ({"color", "finish"}, ("clear", "frosted")),
    "wood": ({"species", "color", "images", "image_size", "finish"}, ("matte", "satin", "gloss")),
    "metal": ({"color", "highlight", "finish"}, ("polished", "satin", "brushed", "matte")),
    "generic": ({"color", "images", "image_size", "finish"}, ("matte", "satin", "polished")),
}
DEFAULT_GROUT = (3.175, "#bdbab3")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
OLD_KEYS = ("tiles", "grout")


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


@dataclass(frozen=True)
class Material:
    id: str
    kind: str
    label: str | None = None
    product: str | None = None
    photo: Path | None = None
    notes: str | None = None
    color: str | None = None  # "#rrggbb"; None when not chosen yet
    finish: str | None = None  # the finish, or a paint's sheen
    images: tuple[Path, ...] = ()
    thickness: float | None = None
    width: float | None = None  # grout joint width
    image_size: tuple[float, float] | None = None  # what one image covers: across, up
    species: str | None = None  # wood
    highlight: str | None = None  # metal: the color of its highlights, "#rrggbb"
    tile: Tile | None = None  # set for kind 'tile'


def load_materials(
    root: Path, default_unit: str | None
) -> tuple[dict[str, Material], list[Finding]]:
    path = root / "materials.yaml"
    if not path.is_file():
        return {}, []
    raw, findings = read_yaml(path, "materials.yaml")
    r = Reader(default_unit)
    r.findings = findings
    old = [k for k in OLD_KEYS if isinstance(raw, dict) and k in raw]
    data = r.mapping(raw or {}, "materials.yaml", {"materials", *old})
    if old:
        r.error(
            "old-materials-format",
            "materials.yaml",
            "materials.yaml uses the old layout ('tiles:' and 'grout:'). Put every material "
            "under 'materials:' with a kind: each tile becomes an entry with 'kind: tile', "
            "and the grout becomes an entry with 'kind: grout' (with its width and color).",
        )

    entries = data.get("materials") or {}
    if not isinstance(entries, dict):
        r.error("not-a-mapping", "materials.yaml › materials", "List each material by name.")
        entries = {}
    materials = {}
    for mid, node in entries.items():
        material = _material(r, root, str(mid), node)
        if material is not None:
            materials[material.id] = material

    grouts = [m for m in materials.values() if m.kind == "grout"]
    for mid, node in entries.items():
        if materials.get(str(mid)) and materials[str(mid)].kind == "tile":
            materials[str(mid)] = _with_tile(r, root, materials[str(mid)], node, materials, grouts)
    return materials, r.findings


def _material(r: Reader, root: Path, mid: str, node: Any) -> Material | None:
    where = f"materials.yaml › {mid}"
    if not isinstance(node, dict):
        r.error("bad-material", where, f"Material '{mid}' should be a list of named settings.", mid)
        return None
    kind = node.get("kind")
    if kind not in KINDS:
        r.error(
            "bad-material",
            f"{where} › kind",
            f"Say what kind of material '{mid}' is ('kind'): {', '.join(KINDS)}.",
            mid,
        )
        return None
    own, finishes = KINDS[kind]
    data = r.mapping(node, where, COMMON_KEYS | own)
    finish_key = "sheen" if kind == "paint" else "finish"
    finish = data.get(finish_key)
    if finish is not None and is_tbd(finish):
        r.needed(f"{where} › {finish_key}", f"Needed: the {finish_key} of '{mid}'.", mid)
        finish = None
    elif finish is not None and str(finish) not in finishes:
        r.error(
            "bad-material",
            f"{where} › {finish_key}",
            f"The {finish_key} of '{mid}' must be one of: {', '.join(finishes)}.",
            mid,
        )
        finish = None
    photo = r.file(root, data.get("photo"), f"{where} › photo", mid)
    images = tuple(
        p
        for i in data.get("images") or []
        if (p := r.file(root, i, f"{where} › images", mid)) is not None
    )
    thickness = width = image_size = None
    if "image_size" in data:
        here = f"{where} › image_size"
        covered = r.mapping(data["image_size"] or {}, here, {"width", "height"})
        sides = [
            r.length(covered, k, here, f"how much of '{mid}' one image shows ({k})", mid)
            for k in ("width", "height")
        ]
        image_size = None if None in sides else (sides[0], sides[1])
    if "thickness" in data:
        thickness = r.length(data, "thickness", where, f"the thickness of '{mid}'", mid)
    if "width" in data:
        width = r.length(data, "width", where, f"the joint width of '{mid}'", mid)
    return Material(
        id=mid,
        kind=kind,
        label=_optional(data, "label"),
        product=r.url(data.get("product"), f"{where} › product", mid),
        photo=photo,
        notes=_optional(data, "notes"),
        color=color(r, data, f"{where} › color", f"the color of '{mid}'", mid),
        finish=None if finish is None else str(finish),
        images=images,
        thickness=thickness,
        width=width,
        image_size=image_size,
        species=_choice(r, data, "species", f"{where} › species", f"the species of '{mid}'", mid),
        highlight=color(
            r, data, f"{where} › highlight", f"the highlight color of '{mid}'", mid, "highlight"
        ),
    )


def _with_tile(
    r: Reader,
    root: Path,
    material: Material,
    node: dict,
    materials: dict[str, Material],
    grouts: list[Material],
) -> Material:
    mid, where = material.id, f"materials.yaml › {material.id}"
    size = r.mapping(node.get("size") or {}, f"{where} › size", {"length", "width"})
    length = r.length(size, "length", f"{where} › size", f"the length of tile '{mid}'", mid)
    width = r.length(size, "width", f"{where} › size", f"the width of tile '{mid}'", mid)
    if "thickness" not in node:
        r.error(
            "missing-value", f"{where} › thickness", f"Give the thickness of tile '{mid}'.", mid
        )
    if not material.images:
        r.error("bad-material", f"{where} › images", f"Tile '{mid}' needs at least one image.", mid)
    grout_width, grout_color = DEFAULT_GROUT
    grout = node.get("grout")
    if grout is None and len(grouts) > 1:
        r.error(
            "bad-material",
            f"{where} › grout",
            f"There is more than one grout. Say which one tile '{mid}' uses ('grout').",
            mid,
        )
    elif grout is None and grouts:
        grout = grouts[0].id
    if grout is not None:
        chosen = materials.get(str(grout))
        if chosen is None or chosen.kind != "grout":
            r.error(
                "bad-material",
                f"{where} › grout",
                f"'{grout}' is not a grout in materials.yaml. Add it with 'kind: grout'.",
                mid,
            )
        else:
            grout_width = chosen.width if chosen.width is not None else grout_width
            grout_color = chosen.color or grout_color
    if None in (length, width, material.thickness):
        return material
    tile = Tile(
        mid,
        max(length, width),
        min(length, width),
        material.thickness,
        material.finish or "matte",
        material.images,
        bool(node.get("mosaic", False)),
        grout_width,
        grout_color,
    )
    return Material(**{**material.__dict__, "tile": tile})


def color(
    r: Reader, data: dict, where: str, describe: str, subject: str, key: str = "color"
) -> str | None:
    """A color written as "#rrggbb". `~` marks a rough choice and `TBD` one not made yet."""
    value = data.get(key)
    if value is None:
        return None
    if is_tbd(value):
        r.needed(where, f"Needed: {describe}.", subject)
        return None
    text = str(value).strip().removeprefix("~").strip().lower()
    if not COLOR.match(text):
        r.error(
            "bad-color",
            where,
            f'Write {describe} as a color code like "#3f5a6b" (in quotes).',
            subject,
        )
        return None
    if is_rough(value):
        r.findings.append(
            Finding(
                "rough-value",
                Severity.ASSUMPTION,
                f"Rough choice for {describe}: {text}. Pick the real color to confirm.",
                subject,
                where,
                ("Keep this color", "Give the real color"),
            )
        )
    return text


def _choice(r: Reader, data: dict, key: str, where: str, describe: str, subject: str) -> str | None:
    """A choice written in words. `~` marks a rough choice and `TBD` one not made yet."""
    value = data.get(key)
    if value is None:
        return None
    if is_tbd(value):
        r.needed(where, f"Needed: {describe}.", subject)
        return None
    text = str(value).strip().removeprefix("~").strip()
    if is_rough(value):
        r.findings.append(
            Finding(
                "rough-value",
                Severity.ASSUMPTION,
                f"Rough choice for {describe}: {text}. Confirm it when it is chosen.",
                subject,
                where,
                ("Keep this choice", "Give the real choice"),
            )
        )
    return text


def _optional(data: dict, key: str) -> str | None:
    value = data.get(key)
    return None if value is None else str(value)
