"""Compare design studies: render every combination of options through one camera."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from home_renovations import render
from home_renovations.construction.geometry import Box, Scene, build_scenes
from home_renovations.findings import Finding, Severity
from home_renovations.ifc.writer import write_ifc
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation
from home_renovations.spec.studies import Study


@dataclass
class Cell:
    selection: dict[str, str]
    image: Path
    problems: list[str] = field(default_factory=list)
    scene: Scene | None = None
    ifc: Path | None = None

    @property
    def perspective(self) -> Path:
        return self.image.with_name(f"{self.image.stem}-perspective.png")


@dataclass
class Plan:
    studies: list[Study]
    cells: list[Cell]
    job: dict | None
    out: Path
    findings: list[Finding] = field(default_factory=list)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def plan_compare(
    path: Path, study_ids: list[str], samples: int = 96, out_root: Path | None = None
) -> Plan:
    """Plan renders of every combination of the studies' options. Output goes under
    `out_root`, by default the scratch folder that `homereno refresh` clears."""
    renovation, findings = load_renovation(path)
    name = "+".join(study_ids)
    out_root = out_root or path / "build" / "scratch"
    out_dir = out_root / slug(name)
    plan = Plan([], [], None, out_root / f"{slug(name)}.png")
    if renovation is None:
        plan.findings = findings
        return plan

    by_id = {s.id: s for s in renovation.studies}
    missing = [s for s in study_ids if s not in by_id]
    if missing:
        plan.findings = [
            Finding(
                "unknown-study",
                Severity.ERROR,
                f"There is no study named '{s}'. Studies: {', '.join(by_id) or 'none'}.",
                s,
                "studies.yaml",
            )
            for s in missing
        ]
        return plan
    plan.studies = [by_id[s] for s in study_ids]

    frame = _frame_ids(plan.studies)
    catalog = load_catalog()
    for combo in itertools.product(*(list(s.options) for s in plan.studies)):
        selection = dict(zip(study_ids, combo, strict=True))
        label = "__".join(slug(o) for o in combo)
        cell = Cell(selection, out_dir / f"{label}.png")
        plan.cells.append(cell)
        variant, variant_findings = load_renovation(path, selection)
        errors = [f for f in variant_findings if f.severity == Severity.ERROR]
        if variant is None or errors:
            cell.problems = [f.summary for f in errors] or ["The spec could not be read."]
            continue
        scenes = build_scenes(variant, catalog)
        scene = next((s for s in scenes if any(b.id in frame for b in s.boxes)), None)
        if scene is None or not scene.walls:
            cell.problems = ["None of the items in this study could be placed."]
            continue
        cell.scene = scene
        cell.problems = [
            f.summary for f in scene.findings if f.id == "not-shown" and f.subject in frame
        ]
        cell.ifc = write_ifc([scene], f"{variant.title} ({label})", out_dir / f"{label}.ifc")

    drawable = [c for c in plan.cells if c.scene is not None]
    if not drawable:
        return plan
    boxes: list[Box] = [b for c in drawable for b in c.scene.boxes if b.id in frame]
    surfaces = [s for c in drawable for s in c.scene.surfaces if s.name.split("/")[1] in frame]
    runs = []
    try:
        wall = next((s.wall for s in plan.studies if s.wall), None)
        base = render.elevation_view(
            drawable[0].scene, boxes, drawable[0].image, surfaces=surfaces, wall=wall
        )
        for cell in drawable:
            view = dict(
                base,
                name=cell.image.stem,
                output=str(cell.image),
                show_only=render.wall_objects(cell.scene, base["wall"]),
            )
            perspective = render.perspective_view(cell.scene, base, cell.perspective)
            runs.append(render.plan_run(cell.scene, cell.ifc, [view, perspective]))
    except ValueError as exc:
        for cell in drawable:
            cell.problems.append(str(exc))
            cell.scene = None
        return plan
    plan.job = {"resolution": list(render.RESOLUTION), "samples": samples, "runs": runs}
    return plan


def _frame_ids(studies: list[Study]) -> set[str]:
    ids: set[str] = set()
    for study in studies:
        ids.update(study.frame or study.items)
    return ids


def compose_grid(plan: Plan) -> Path:
    """Lay the renders out in a labelled grid: the last study across, the others down."""
    *row_studies, col_study = plan.studies
    cols = list(col_study.options)
    rows = list(itertools.product(*(list(s.options) for s in row_studies))) or [()]
    cell_w, cell_h = _cell_size(plan)
    font = ImageFont.load_default(size=26)
    small = ImageFont.load_default(size=20)
    label_w = 260 if row_studies else 0
    header_h = 110
    grid = Image.new("RGB", (label_w + cell_w * len(cols), header_h + cell_h * len(rows)), "white")
    draw = ImageDraw.Draw(grid)
    draw.text((label_w + 10, 8), f"{col_study.id}: {col_study.question}", fill="black", font=small)
    if row_studies:
        draw.text(
            (10, 8), "Rows: " + ", ".join(s.id for s in row_studies), fill="black", font=small
        )
    for c, option in enumerate(cols):
        draw.text((label_w + c * cell_w + 10, 60), option, fill="black", font=font)
    for r, row in enumerate(rows):
        top = header_h + r * cell_h
        for i, option in enumerate(row):
            draw.text((10, top + 10 + i * 34), f"{row_studies[i].id}:", fill="gray", font=small)
            draw.text((10, top + 30 + i * 34), option, fill="black", font=font)
        for c, option in enumerate(cols):
            selection = {s.id: o for s, o in zip(row_studies, row, strict=True)}
            selection[col_study.id] = option
            cell = next(x for x in plan.cells if x.selection == selection)
            left = label_w + c * cell_w
            elevation_w = _elevation_width(plan)
            for path, x, w in (
                (cell.image, left, elevation_w),
                (cell.perspective, left + elevation_w, cell_w - elevation_w),
            ):
                if path.is_file():
                    image = Image.open(path).convert("RGB").resize((w, cell_h))
                    grid.paste(image, (x, top))
                else:
                    draw.rectangle((x, top, x + w - 1, top + cell_h - 1), fill="#eeeeee")
            for i, problem in enumerate(cell.problems[:3]):
                draw.text(
                    (left + 10, top + cell_h - 30 - 26 * i),
                    problem[:90],
                    fill="#b00020",
                    font=small,
                )
            draw.rectangle((left, top, left + cell_w - 1, top + cell_h - 1), outline="#999999")
    plan.out.parent.mkdir(parents=True, exist_ok=True)
    grid.save(plan.out)
    return plan.out


CELL_HEIGHT = 600


def _elevation_width(plan: Plan) -> int:
    if plan.job:
        width, height = plan.job["runs"][0]["views"][0]["resolution"]
        return int(width * CELL_HEIGHT / height)
    return 480


def _cell_size(plan: Plan) -> tuple[int, int]:
    """Each cell is the flat elevation, then the perspective beside it."""
    width, height = render.PERSPECTIVE_RESOLUTION
    return _elevation_width(plan) + int(width * CELL_HEIGHT / height), CELL_HEIGHT
