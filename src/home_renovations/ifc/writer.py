"""Write a scene to an IFC4 file. Lengths are millimetres."""

from __future__ import annotations

import math
from pathlib import Path

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.unit
import numpy as np
from ifcopenshell.util.shape_builder import ShapeBuilder

from home_renovations.construction.appearance import resolve
from home_renovations.construction.geometry import Box, Scene, Slab

PSET = "EPset_Renovation"
ELLIPSE_POINTS = 32


def write_ifc(scenes: list[Scene], title: str, path: Path) -> Path:
    model = ifcopenshell.api.project.create_file(version="IFC4")
    project = ifcopenshell.api.root.create_entity(model, "IfcProject", name=title)
    lengths = ifcopenshell.api.unit.add_si_unit(model, "LENGTHUNIT", prefix="MILLI")
    area = ifcopenshell.api.unit.add_si_unit(model, "AREAUNIT")
    volume = ifcopenshell.api.unit.add_si_unit(model, "VOLUMEUNIT")
    ifcopenshell.api.unit.assign_unit(model, units=[lengths, area, volume])
    parent = ifcopenshell.api.context.add_context(model, context_type="Model")
    body = ifcopenshell.api.context.add_context(model, "Model", "Body", "MODEL_VIEW", parent=parent)

    site = ifcopenshell.api.root.create_entity(model, "IfcSite", name="Site")
    building = ifcopenshell.api.root.create_entity(model, "IfcBuilding", name="House")
    storey = ifcopenshell.api.root.create_entity(model, "IfcBuildingStorey", name="Level")
    ifcopenshell.api.aggregate.assign_object(model, [site], project)
    ifcopenshell.api.aggregate.assign_object(model, [building], site)
    ifcopenshell.api.aggregate.assign_object(model, [storey], building)

    writer = _Writer(model, body, storey)
    for scene in scenes:
        writer.scene(scene)

    path.parent.mkdir(parents=True, exist_ok=True)
    model.write(str(path))
    return path


class _Writer:
    def __init__(self, model: ifcopenshell.file, body, storey) -> None:
        self.model = model
        self.body = body
        self.storey = storey
        self.builder = ShapeBuilder(model)
        self.products: dict[str, ifcopenshell.entity_instance] = {}
        self.styles: dict[str, ifcopenshell.entity_instance] = {}
        self.materials: dict = {}

    def scene(self, scene: Scene) -> None:
        self.materials = scene.materials
        contained = []
        for slab in scene.slabs:
            contained.append(self.slab(slab))
        for box in sorted(scene.boxes, key=lambda b: (b.kind != "wall", b.kind != "opening")):
            product = self.box(box)
            if box.kind == "opening":
                ifcopenshell.api.feature.add_feature(
                    self.model, feature=product, element=self.products[box.host]
                )
            else:
                contained.append(product)
            if box.fills:
                ifcopenshell.api.feature.add_filling(
                    self.model, opening=self.products[box.fills], element=product
                )
        ifcopenshell.api.spatial.assign_container(
            self.model, products=contained, relating_structure=self.storey
        )

    def _entity(self, ifc, name: str):
        product = ifcopenshell.api.root.create_entity(
            self.model, ifc.ifc_class, predefined_type=ifc.predefined, name=name
        )
        if ifc.object_type:
            product.ObjectType = ifc.object_type
        self.products[name] = product
        return product

    def _phase(self, product, phase: str | None, spec_id: str) -> None:
        pset = ifcopenshell.api.pset.add_pset(self.model, product, PSET)
        properties = {"SpecId": spec_id}
        if phase:
            properties["Phase"] = phase
        ifcopenshell.api.pset.edit_pset(self.model, pset, properties=properties)

    def _place(self, product, x_axis, origin) -> None:
        x = np.array([x_axis[0], x_axis[1], 0.0])
        z = np.array([0.0, 0.0, 1.0])
        y = np.cross(z, x)
        matrix = np.eye(4)
        matrix[:3, 0], matrix[:3, 1], matrix[:3, 2] = x, y, z
        matrix[:3, 3] = origin
        ifcopenshell.api.geometry.edit_object_placement(
            self.model, product=product, matrix=matrix, is_si=False
        )

    def box(self, box: Box):
        product = self._entity(box.ifc, box.id)
        if box.shape:
            solids = [self._part(box, part) for part in box.shape]
            styles = [box.style(part.surface, part.look) for part in box.shape]
        else:
            w, d = box.width / 2, box.depth / 2
            profile = self.builder.polyline([(-w, -d), (w, -d), (w, d), (-w, d)], closed=True)
            solids = [self.builder.extrude(profile, box.height)]
            styles = [box.style()]
        if box.kind == "element":
            for solid, key in zip(solids, styles, strict=True):
                ifcopenshell.api.style.assign_item_style(
                    self.model, item=solid, style=self._style(key)
                )
        representation = self.builder.get_representation(self.body, solids)
        ifcopenshell.api.geometry.assign_representation(self.model, product, representation)
        self._place(product, box.x_axis, (box.center[0], box.center[1], box.z))
        self._phase(product, box.phase, box.id)
        return product

    def _style(self, key: str):
        """One surface style per appearance. Renders find a part's appearance by its name."""
        if key not in self.styles:
            style = ifcopenshell.api.style.add_style(self.model, name=key)
            r, g, b = (c ** (1 / 2.2) for c in resolve(key, self.materials)["color"])
            ifcopenshell.api.style.add_surface_style(
                self.model,
                style=style,
                ifc_class="IfcSurfaceStyleShading",
                attributes={"SurfaceColour": {"Name": None, "Red": r, "Green": g, "Blue": b}},
            )
            self.styles[key] = style
        return self.styles[key]

    def _part(self, box: Box, part):
        """One part of an item's shape. In local coordinates the back is at +depth/2."""
        x0 = -box.width / 2 + part.x[0] * box.width
        x1 = -box.width / 2 + part.x[1] * box.width
        y0 = box.depth / 2 - part.y[1] * box.depth
        y1 = box.depth / 2 - part.y[0] * box.depth
        z0, z1 = part.z[0] * box.height, part.z[1] * box.height
        if part.kind == "ellipse":
            cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
            points = [
                (cx + rx * math.cos(a), cy + ry * math.sin(a))
                for a in (2 * math.pi * i / ELLIPSE_POINTS for i in range(ELLIPSE_POINTS))
            ]
        else:
            points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        profile = self.builder.polyline(points, closed=True)
        return self.builder.extrude(profile, z1 - z0, position=(0.0, 0.0, z0))

    def slab(self, slab: Slab):
        product = self._entity(slab.ifc, slab.id)
        profile = self.builder.polyline(slab.outline, closed=True)
        solid = self.builder.extrude(profile, slab.thickness)
        representation = self.builder.get_representation(self.body, solid)
        ifcopenshell.api.geometry.assign_representation(self.model, product, representation)
        self._place(product, (1.0, 0.0), (0.0, 0.0, slab.z))
        self._phase(product, None, slab.id)
        return product
