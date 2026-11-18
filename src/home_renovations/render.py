"""Plan render views for a scene and run Blender to produce them."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from importlib import resources
from pathlib import Path

from home_renovations.construction.geometry import Box, Scene, Vec

M = 0.001  # millimetres to metres (Bonsai loads the model in metres)
EYE_HEIGHT = 1600.0
CORNER_INSET = 300.0
RESOLUTION = (1600, 1000)

TYPE_MATERIALS = {
    "alcove-tub": "porcelain",
    "toilet": "porcelain",
    "vessel-sink": "porcelain",
    "vanity-cabinet": "wood",
    "countertop": "stone",
    "recessed-medicine-cabinet": "mirror",
    "sliding-tub-door": "glass",
    "window": "glass",
    "faucet": "chrome",
    "shower-valve-trim": "chrome",
    "shower-head": "chrome",
    "tub-spout": "chrome",
    "towel-bar": "chrome",
    "toilet-paper-holder": "chrome",
    "recessed-light": "light",
    "vanity-light": "light",
    "blocking": "framing",
    "door": "wood",
}


def object_name(ifc_class: str, item_id: str) -> str:
    return f"{ifc_class}/{item_id}"


def plan_job(scene: Scene, ifc: Path, out_dir: Path, samples: int = 128) -> dict:
    """The overview renders of one model: cutaway, plan, and interior."""
    return {
        "resolution": list(RESOLUTION),
        "samples": samples,
        "runs": [plan_run(scene, ifc, overview_views(scene, out_dir))],
    }


def plan_run(scene: Scene, ifc: Path, views: list[dict]) -> dict:
    """Materials and lights for one model, plus the views to render of it."""
    materials = {}
    for slab in scene.slabs:
        material = "ceiling" if slab.id == "ceiling" else "subfloor"
        materials[object_name(slab.ifc.ifc_class, slab.id)] = material
    for box in scene.boxes:
        if box.kind == "wall":
            material = "wall"
        else:
            material = TYPE_MATERIALS.get(box.type or "", "neutral")
        materials[object_name(box.ifc.ifc_class, box.id)] = material

    center, span = _center_and_span(scene)
    lights = [
        {
            "name": "room-light",
            "location": _m((center[0], center[1], scene.ceiling_z - 150.0)),
            "watts": 35.0,
            "size": span * 0.3 * M,
            "reflected": False,  # a stand-in for room lighting, not a real fixture
        }
    ]
    return {"ifc": str(ifc), "materials": materials, "lights": lights, "views": views}


def _center_and_span(scene: Scene) -> tuple[Vec, float]:
    xs = [p[0] for p in scene.outline]
    ys = [p[1] for p in scene.outline]
    center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    return center, max(max(xs) - min(xs), max(ys) - min(ys))


def overview_views(scene: Scene, out_dir: Path) -> list[dict]:
    xs = [p[0] for p in scene.outline]
    ys = [p[1] for p in scene.outline]
    center, span = _center_and_span(scene)
    height = scene.ceiling_z
    ceiling = object_name("IfcCovering", "ceiling")

    focus = _focus(scene, center)
    eye = _farthest_corner(scene, focus)
    # Look at the room from above the corner opposite the fixtures, so near walls do not
    # hide them.
    away = (eye[0] - center[0], eye[1] - center[1])
    norm = math.hypot(*away) or 1.0
    away = (away[0] / norm, away[1] / norm)
    width, depth = max(xs) - min(xs), max(ys) - min(ys)
    aspect = RESOLUTION[0] / RESOLUTION[1]
    views = [
        {
            "name": "cutaway",
            "location": _m(
                (
                    center[0] + away[0] * 1.1 * span,
                    center[1] + away[1] * 1.1 * span,
                    height + 1.8 * span,
                )
            ),
            "look_at": _m((center[0], center[1], 0.2 * height)),
            "lens": 24,
            "hide": [ceiling],
        },
        {
            "name": "plan",
            "location": _m((center[0], center[1], height + 3 * span)),
            "look_at": _m((center[0], center[1], 0.0)),
            "lens": 50,
            "ortho_scale": max(width * 1.2, depth * 1.2 * aspect) * M,
            "hide": [ceiling],
        },
        {
            "name": "interior",
            "location": _m((eye[0], eye[1], EYE_HEIGHT)),
            "look_at": _m((focus[0], focus[1], 0.45 * height)),
            "lens": 14,
            "hide": [],
        },
    ]
    for view in views:
        view["output"] = str(out_dir / f"{view['name']}.png")
    return views


def focus_view(scene: Scene, boxes: list[Box], output: Path, cell_height: int = 900) -> dict:
    """Look square-on at the wall the boxes are on, zoomed to fit all of them.

    The boxes may come from several versions of the model (one per option), so every
    version is seen through the same camera. Raises ValueError with a plain-language
    message when the boxes cannot be framed.
    """
    hosts = [b.host for b in boxes if b.host]
    if not hosts:
        raise ValueError("None of the items to show is placed on a wall yet.")
    wall_id = max(set(hosts), key=hosts.count)
    line = next(w for w in scene.walls if w.id == wall_id)

    us, zs = [], []
    for box in boxes:
        u = (box.center[0] - line.start[0]) * line.direction[0] + (
            box.center[1] - line.start[1]
        ) * line.direction[1]
        half = box.half_extent(line.direction)
        us += [u - half, u + half]
        zs += [box.z, box.z + box.height]
    u0, u1, z0, z1 = min(us), max(us), min(zs), max(zs)
    fit_w = (u1 - u0) * 1.3 + 150.0
    fit_h = (z1 - z0) * 1.2 + 150.0
    u_mid, z_mid = (u0 + u1) / 2, (z0 + z1) / 2

    target = line.point(u_mid)
    distance = _room_depth(scene, target, line.inward) - 100.0
    camera = line.point(u_mid, distance)

    width = int(min(max(cell_height * fit_w / fit_h, cell_height * 0.5), cell_height * 1.6))
    # Blender fits the 36 mm sensor to the longer side of the picture.
    if width >= cell_height:
        lens = 36.0 * distance / max(fit_w, fit_h * width / cell_height)
    else:
        lens = 36.0 * distance / max(fit_h, fit_w * cell_height / width)
    return {
        "name": output.stem,
        "location": _m((camera[0], camera[1], z_mid)),
        "look_at": _m((target[0], target[1], z_mid)),
        "lens": lens,
        "resolution": [width, cell_height],
        "hide": [],
        "output": str(output),
    }


def _room_depth(scene: Scene, origin: Vec, direction: Vec) -> float:
    """Distance from a point on one wall, straight across the room, to the next wall."""
    best = math.inf
    for wall in scene.walls:
        d = wall.direction
        denom = direction[0] * d[1] - direction[1] * d[0]
        if abs(denom) < 1e-9:
            continue
        wx, wy = wall.start[0] - origin[0], wall.start[1] - origin[1]
        t = (wx * d[1] - wy * d[0]) / denom
        s = (wx * direction[1] - wy * direction[0]) / denom
        if t > 1.0 and -1.0 <= s <= wall.length + 1.0:
            best = min(best, t)
    return best if best < math.inf else 2000.0


def _m(point) -> list[float]:
    return [v * M for v in point]


def _focus(scene: Scene, fallback: Vec) -> Vec:
    """Look at the placed fixtures, or the middle of the room when there are none."""
    items = [b for b in scene.boxes if b.kind == "element"]
    if not items:
        return fallback
    return (
        sum(b.center[0] for b in items) / len(items),
        sum(b.center[1] for b in items) / len(items),
    )


def _farthest_corner(scene: Scene, target: Vec) -> Vec:
    """A point just inside the convex room corner farthest from the target."""
    best: tuple[float, Vec] | None = None
    walls = scene.walls
    for i, wall in enumerate(walls):
        previous = walls[i - 1]
        cross = (
            previous.direction[0] * wall.direction[1] - previous.direction[1] * wall.direction[0]
        )
        if cross > 0:  # a left turn: an inside corner, not a good place to stand
            continue
        a, b = previous.inward, wall.inward
        point = (
            wall.start[0] + (a[0] + b[0]) * CORNER_INSET,
            wall.start[1] + (a[1] + b[1]) * CORNER_INSET,
        )
        distance = math.dist(point, target)
        if best is None or distance > best[0]:
            best = (distance, point)
    return best[1] if best else target


def open_in_blender(ifc: Path, popen=subprocess.Popen) -> int:
    """Open the model in Blender's interactive window. Returns the process id."""
    blender = shutil.which("blender")
    if blender is None:
        raise RuntimeError("Blender is not installed. Run `homereno doctor`.")
    script = resources.files("home_renovations.blender").joinpath("open.py")
    process = popen(
        [blender, "--python", str(script), "--", str(ifc)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return process.pid


def run_blender(job: dict, job_path: Path) -> subprocess.CompletedProcess[str]:
    blender = shutil.which("blender")
    if blender is None:
        raise RuntimeError("Blender is not installed. Run `homereno doctor`.")
    job_path.parent.mkdir(parents=True, exist_ok=True)
    job_path.write_text(json.dumps(job, indent=2))
    script = resources.files("home_renovations.blender").joinpath("render.py")
    return subprocess.run(
        [blender, "--background", "--python", str(script), "--", str(job_path)],
        capture_output=True,
        text=True,
        check=False,
    )
