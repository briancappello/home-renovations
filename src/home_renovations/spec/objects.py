"""Object inventory: the specific things that go into the room, such as the owner's own
toilet, vanity cabinet, or light, independent of where they are placed.

    <renovation>/objects.yaml

    objects:
      vanity-cabinet:
        type: vanity-cabinet                  # from the catalog
        label: Shaker vanity, 54 in
        product: https://example.com/vanity   # optional
        photo: sources/vanity.jpg             # optional
        size: { width: 54 in, depth: ~21 in, height: ~30 in }
        materials: { body: vanity-paint }     # part name -> materials.yaml
        model: sources/models/vanity.glb      # optional: a 3D model for renders

Elements in a space use one with `object: <id>`. The object is the only place its type,
size, and materials are written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from home_renovations.spec.materials import Material
from home_renovations.spec.model import SIZE_KEYS
from home_renovations.spec.reader import Reader
from home_renovations.spec.yamlfile import read_yaml

OBJECT_KEYS = {"type", "label", "product", "photo", "notes", "size", "materials", "model"}
MODEL_FORMATS = (".glb", ".gltf", ".obj")


@dataclass(frozen=True)
class InventoryObject:
    id: str
    type: str
    where: str
    label: str | None = None
    product: str | None = None
    photo: Path | None = None
    notes: str | None = None
    size: dict[str, float | None] = field(default_factory=dict)
    materials: dict[str, str] = field(default_factory=dict)  # part name -> material id
    model: Path | None = None


def load_objects(
    root: Path, default_unit: str | None, materials: dict[str, Material]
) -> tuple[dict[str, InventoryObject], list]:
    path = root / "objects.yaml"
    if not path.is_file():
        return {}, []
    raw, findings = read_yaml(path, "objects.yaml")
    r = Reader(default_unit)
    r.findings = findings
    data = r.mapping(raw or {}, "objects.yaml", {"objects"})
    entries = data.get("objects") or {}
    if not isinstance(entries, dict):
        r.error("not-a-mapping", "objects.yaml › objects", "List each object by name.")
        entries = {}
    objects = {}
    for oid, node in entries.items():
        obj = _object(r, root, str(oid), node, materials)
        if obj is not None:
            objects[obj.id] = obj
    return objects, r.findings


def _object(
    r: Reader, root: Path, oid: str, node: Any, materials: dict[str, Material]
) -> InventoryObject | None:
    where = f"objects.yaml › {oid}"
    if not isinstance(node, dict):
        r.error("bad-object", where, f"Object '{oid}' should be a list of named settings.", oid)
        return None
    data = r.mapping(node, where, OBJECT_KEYS)
    type_id = r.text(data, "type", where)
    if type_id is None:
        return None
    size_node = r.mapping(data.get("size") or {}, f"{where} › size", set(SIZE_KEYS))
    size = {
        key: r.length(size_node, key, f"{where} › size", f"the {key} of '{oid}'", oid)
        for key in SIZE_KEYS
        if key in size_node
    }
    chosen = {}
    raw_materials = data.get("materials") or {}
    if not isinstance(raw_materials, dict):
        r.error(
            "bad-object",
            f"{where} › materials",
            "List each part with its material, like { body: vanity-paint }.",
            oid,
        )
        raw_materials = {}
    for part, mid in raw_materials.items():
        if str(mid) not in materials:
            r.error(
                "unknown-material",
                f"{where} › materials › {part}",
                f"Object '{oid}' uses '{mid}' for its {part}, but '{mid}' is not in "
                "materials.yaml.",
                oid,
            )
            continue
        chosen[str(part)] = str(mid)
    model = r.file(root, data.get("model"), f"{where} › model", oid)
    if model is not None and model.suffix.lower() not in MODEL_FORMATS:
        r.error(
            "bad-model",
            f"{where} › model",
            f"The model of '{oid}' must be a glTF (.glb, .gltf) or OBJ (.obj) file.",
            oid,
        )
        model = None
    return InventoryObject(
        id=oid,
        type=type_id,
        where=where,
        label=r.text(data, "label", where, required=False),
        product=r.url(data.get("product"), f"{where} › product", oid),
        photo=r.file(root, data.get("photo"), f"{where} › photo", oid),
        notes=r.text(data, "notes", where, required=False),
        size=size,
        materials=chosen,
        model=model,
    )
