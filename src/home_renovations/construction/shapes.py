"""The solids that make up an item's generic shape, in the item's own coordinates.

Item coordinates, in millimetres: x runs left to right (facing the item) with 0 in the
middle; y runs from the front to the back, with the back at +depth/2; z runs up from the
item's bottom. Catalog parts give their extent as fractions of the item's size, with y
from the back (0) to the front (1), or with `out` as distances in front of the front face.

A solid is either an `Extrusion` (a flat outline pushed straight up) or a `Mesh` (faces
between points). Faces of a mesh are listed counterclockwise seen from outside.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from home_renovations.library import Part

POINTS = 48  # around an ellipse
CORNER_POINTS = 8  # around each rounded corner
Point2 = tuple[float, float]
Point3 = tuple[float, float, float]


@dataclass(frozen=True)
class Extrusion:
    outline: list[Point2]
    z0: float
    z1: float


@dataclass(frozen=True)
class Mesh:
    points: list[Point3]
    faces: list[list[int]]


Solid = Extrusion | Mesh


def part_solid(part: Part, width: float, depth: float, height: float) -> Solid:
    x0 = -width / 2 + part.x[0] * width
    x1 = -width / 2 + part.x[1] * width
    y0 = depth / 2 - part.y[1] * depth
    y1 = depth / 2 - part.y[0] * depth
    if part.out is not None:  # measured out from the front face
        y0, y1 = -depth / 2 - part.out[1], -depth / 2 - part.out[0]
    z0, z1 = part.z[0] * height, part.z[1] * height
    if part.kind == "box":
        return Extrusion(outline("rect", x0, x1, y0, y1, part.round), z0, z1)
    if part.kind == "ellipse" or (part.kind == "cylinder" and part.axis == "z"):
        return Extrusion(outline("ellipse", x0, x1, y0, y1), z0, z1)
    if part.kind == "cylinder":
        # Built along z, then turned so that z points along the part's axis.
        if part.axis == "x":
            mesh = _loft("ellipse", [(x0, Ring(y0, y1, z0, z1)), (x1, Ring(y0, y1, z0, z1))])
            return Mesh([(w, a, b) for a, b, w in mesh.points], mesh.faces)
        mesh = _loft("ellipse", [(y0, Ring(z0, z1, x0, x1)), (y1, Ring(z0, z1, x0, x1))])
        return Mesh([(b, w, a) for a, b, w in mesh.points], mesh.faces)
    ring = Ring(x0, x1, y0, y1, part.round)
    if part.kind == "ring":
        return _loft(part.profile, [(z0, ring), (z1, ring)], part.wall, open_bottom=True)
    # loft: cross-sections at several heights, each scaled about the middle.
    rings = [(z0 + at * (z1 - z0), ring.scaled(scale)) for at, scale in part.rings]
    return _loft(part.profile, rings, part.wall)


@dataclass(frozen=True)
class Ring:
    """The extent of one cross-section, and its corner radius for a rect profile."""

    a0: float
    a1: float
    b0: float
    b1: float
    round: float = 0.0

    def scaled(self, scale: float) -> Ring:
        ca, cb = (self.a0 + self.a1) / 2, (self.a1 - self.a0) / 2 * scale
        cc, cd = (self.b0 + self.b1) / 2, (self.b1 - self.b0) / 2 * scale
        return Ring(ca - cb, ca + cb, cc - cd, cc + cd, self.round * scale)

    def inset(self, wall: float) -> Ring:
        """The inside of a hollow shape. Inside corners stay a little rounded."""
        return Ring(
            self.a0 + wall,
            self.a1 - wall,
            self.b0 + wall,
            self.b1 - wall,
            max(self.round - wall, self.round * 0.3),
        )

    def outline(self, profile: str) -> list[Point2]:
        return outline(profile, self.a0, self.a1, self.b0, self.b1, self.round, fixed=True)


def outline(
    profile: str, x0: float, x1: float, y0: float, y1: float, r: float = 0.0, fixed: bool = False
) -> list[Point2]:
    """A closed outline, counterclockwise seen from above. With `fixed`, outlines of one
    profile always have the same number of points, so they can be joined."""
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    if profile == "ellipse":
        return [
            (cx + rx * math.cos(a), cy + ry * math.sin(a))
            for a in (2 * math.pi * i / POINTS for i in range(POINTS))
        ]
    r = min(max(r, 0.5 if fixed else 0.0), rx, ry)  # fixed: keep every corner point apart
    if r < 0.01:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    points = []
    corners = [
        (x1 - r, y0 + r, -90),
        (x1 - r, y1 - r, 0),
        (x0 + r, y1 - r, 90),
        (x0 + r, y0 + r, 180),
    ]
    for ccx, ccy, start in corners:
        for i in range(CORNER_POINTS):
            a = math.radians(start + 90 * i / (CORNER_POINTS - 1))
            points.append((ccx + r * math.cos(a), ccy + r * math.sin(a)))
    return points


def _loft(
    profile: str, rings: list[tuple[float, Ring]], wall: float = 0.0, open_bottom: bool = False
) -> Mesh:
    """Join cross-sections at increasing heights. With a `wall`, the shape is hollow and
    open at the top (a bowl), or open at both ends when `open_bottom` (a ring)."""
    points: list[Point3] = []
    faces: list[list[int]] = []
    n = len(rings[0][1].outline(profile))

    def add(z: float, ring: Ring) -> int:
        start = len(points)
        points.extend((x, y, z) for x, y in ring.outline(profile))
        return start

    outer = [add(z, ring) for z, ring in rings]
    for a, b in itertools.pairwise(outer):
        faces += [[a + i, a + (i + 1) % n, b + (i + 1) % n, b + i] for i in range(n)]
    if not wall:
        faces.append([outer[0] + i for i in reversed(range(n))])
        faces.append([outer[-1] + i for i in range(n)])
        return Mesh(points, faces)

    bottom, top = rings[0][0], rings[-1][0]
    floor = bottom if open_bottom else min(bottom + wall, top - 0.01)
    inner = [
        add(floor + (z - bottom) * (top - floor) / (top - bottom), ring.inset(wall))
        for z, ring in rings
    ]
    for a, b in itertools.pairwise(inner):
        faces += [[a + i, b + i, b + (i + 1) % n, a + (i + 1) % n] for i in range(n)]
    o, i_ = outer[-1], inner[-1]
    faces += [[o + i, o + (i + 1) % n, i_ + (i + 1) % n, i_ + i] for i in range(n)]
    if open_bottom:
        o, i_ = outer[0], inner[0]
        faces += [[o + i, i_ + i, i_ + (i + 1) % n, o + (i + 1) % n] for i in range(n)]
    else:
        faces.append([outer[0] + i for i in reversed(range(n))])
        faces.append([inner[0] + i for i in range(n)])
    return Mesh(points, faces)


def volume(mesh: Mesh) -> float:
    """Enclosed volume; positive when every face points outward."""
    total = 0.0
    for face in mesh.faces:
        p0 = mesh.points[face[0]]
        for j in range(1, len(face) - 1):
            p1, p2 = mesh.points[face[j]], mesh.points[face[j + 1]]
            total += (
                p0[0] * (p1[1] * p2[2] - p1[2] * p2[1])
                - p0[1] * (p1[0] * p2[2] - p1[2] * p2[0])
                + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])
            ) / 6
    return total
