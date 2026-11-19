"""How a part looks in renders: a built-in look, or a material from the inventory.

Parts are named by style keys (see `Box.style`): `look/<name>` for a built-in look from
library/looks.yaml, or `material/<id>` for a material from materials.yaml. `resolve`
turns a key into plain settings that the Blender script can use directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from home_renovations.library import Look, load_looks

if TYPE_CHECKING:
    from home_renovations.spec.materials import Material

# How rough each finish (or paint sheen) is: 0 is a mirror, 1 is chalk.
ROUGHNESS = {
    "polished": 0.08,
    "glass": 0.03,
    "honed": 0.35,
    "matte": 0.5,
    "flat": 0.85,
    "eggshell": 0.45,
    "satin": 0.3,
    "semi-gloss": 0.18,
    "gloss": 0.1,
    "brushed": 0.3,
    "clear": 0.02,
    "frosted": 0.35,
}
# The look a material of each kind has when it gives no color.
KIND_LOOKS = {
    "tile": "porcelain",
    "paint": "neutral",
    "slab": "stone",
    "grout": "neutral",
    "glass": "glass",
    "wood": "wood",
    "metal": "chrome",
    "generic": "neutral",
}
IMAGE_SIZE = 600.0  # mm: a material photo without a known size repeats this often


def resolve(key: str, materials: dict[str, Material]) -> dict:
    """Settings for one style key: color (linear RGB), roughness, metallic, transmission,
    emission, coat, specular tint (a metal's highlight color), and optionally an image
    with the real size it covers in millimetres (across, up)."""
    looks = load_looks()
    source, _, name = key.partition("/")
    if source == "material" and name in materials:
        return _material(materials[name], looks)
    return _look(looks.get(name) or looks["neutral"])


def _look(look: Look) -> dict:
    return {
        "color": list(look["color"]),
        "roughness": float(look.get("roughness", 0.5)),
        "metallic": float(look.get("metallic", 0.0)),
        "transmission": float(look.get("transmission", 0.0)),
        "emission": float(look.get("emission", 0.0)),
        "coat": 0.0,
        "specular_tint": [1.0, 1.0, 1.0],
        "image": None,
        "image_size": None,
    }


def _material(material: Material, looks: dict[str, Look]) -> dict:
    result = _look(looks[KIND_LOOKS[material.kind]])
    if material.color:
        result["color"] = hex_to_linear(material.color)
    if material.highlight:
        result["specular_tint"] = hex_to_linear(material.highlight)
    if material.finish in ROUGHNESS:
        result["roughness"] = ROUGHNESS[material.finish]
    if material.finish in ("polished", "gloss", "glass"):
        result["coat"] = 0.6
    if material.images:
        result["image"] = str(material.images[0])
        tile = material.tile
        size = (tile.length, tile.width) if tile else material.image_size
        result["image_size"] = list(size or (IMAGE_SIZE, IMAGE_SIZE))
    return result


def hex_to_linear(color: str) -> list[float]:
    """A "#rrggbb" color code as linear RGB, the way renders mix light."""
    channels = [int(color.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
