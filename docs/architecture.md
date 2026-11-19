# Architecture

## Goals

- A user who knows neither construction nor programming can describe a room and get
  drawings a contractor can build from, plus renders.
- The spec is the single source of truth. The same spec always produces the same output.
- The code knows about building parts, never about specific room types. A bathroom and a
  kitchen are both data.
- Construction work is split into named phases, and every output can be produced per phase.

## Pipeline and boundaries

```
brief.md (prose)
   │  agent + skills
   ▼
spec (YAML) ──► spec/          load, validate
                  │
                  ▼
                construction/  apply defaults, resolve datums, run checks → findings
                  │
                  ▼
                ifc/           build model.ifc (ifcopenshell)
                  │
                  ▼
                blender/       run inside Blender + Bonsai: drawings (SVG → PDF), renders (PNG)
```

| Package | Runs in | May import |
|---|---|---|
| `spec/` | tool venv | standard library, PyYAML |
| `construction/` | tool venv | `spec/` |
| `ifc/` | tool venv | `spec/`, `construction/`, ifcopenshell |
| `blender/` | Blender's bundled Python | `bpy`, Bonsai, standard library only |
| `library/` | data only | — |

The Blender boundary is strict. Blender has its own Python, so scripts in `blender/`
cannot use packages from the tool's virtual environment. They receive only two inputs:
the IFC file and a small JSON job file (which views, which phase, which cameras, how each
appearance looks, and which 3D model files stand in for which items). Everything that
needs reasoning happens before that boundary.

Appearances cross the boundary by name. Each part of an item carries an IFC surface style
named `look/<name>` (a built-in look from `library/looks.yaml`) or `material/<id>` (from
the renovation's `materials.yaml`). Bonsai turns those styles into material slots with the
same names, and the job file describes each name.

The tool venv pins the same ifcopenshell version that Bonsai bundles, so the IFC files
written outside Blender are read by the same library inside Blender.

## Spec model

The spec describes generic building parts. Room types exist only as data. The full
format is in [spec-format.md](spec-format.md).

| Concept | Meaning |
|---|---|
| **phase** | A named construction stage (slug). Order comes from the list position. |
| **space** | A room: floor outline polygon, ceiling height. |
| **wall** | A wall run with framing. It has two faces, so rooms can share it. |
| **layer** | Material applied to a face, floor, or ceiling (board, membrane, tile), tagged with a phase. |
| **opening** | A hole in a wall: door, window, recess. |
| **element** | Anything placed in or on the room: an object from the inventory, or a generic catalog type. |
| **object** | One specific thing from the renovation's inventory (`objects.yaml`), such as the owner's toilet: its catalog type, size, materials, and optionally a 3D model. |
| **material** | One building material from the renovation's inventory (`materials.yaml`): a tile, paint, countertop slab, grout, and so on. |
| **finish zone** | An area of a surface with a material or tile pattern. |
| **pattern** | A reusable tile layout. |
| **catalog** | Element types with their IFC class, typical size, and generic shape. |

### Positions and datums

Every position is written in the coordinates of the wall it belongs to, and names its
starting point (datum):

```yaml
at: { u: 1220, from: left-corner }        # along the wall, facing it
height: { v: 1070, from: finished-floor } # or: subfloor, countertop, tub-rim
```

No measurement without a datum is accepted. The layer stack thicknesses are in the spec,
so `construction/` can convert between datums (for example, subfloor to finished floor).

### Phases

Each element and layer has a `phase`. A drawing for phase *N* shows phase *N* in full
weight, earlier phases in grey, and hides later phases. The phase list belongs to one
renovation, not to the house.

## Findings: how the tool talks to people

The tool owns construction knowledge. Agent skills own the conversation. They meet at
**findings**: structured messages that `construction/` produces while it checks a spec.

```json
{
  "id": "recess-exceeds-stud-bay",
  "severity": "decision",
  "subject": "medicine-cabinet",
  "summary": "The medicine cabinet is 16 in wide, but the space between studs is 14.5 in.",
  "options": ["Cut one stud and add a header (normal for recessed cabinets)",
              "Choose a cabinet 14 in wide or narrower"]
}
```

Severities:

- `error`: the spec cannot be built (for example, a measurement without a datum).
- `needed`: a value is marked `TBD` or has no default. The interview asks for it.
- `decision`: the user must choose, and the finding lists the options.
- `assumption`: the tool chose a default. The user should confirm it.
- `note`: information for the contractor, copied onto the drawings.

Rules for findings:

- Plain language. No IFC, Python, or framing terms without a short explanation.
- One subject per finding, so a skill can ask about it as one question.
- Stable `id` values, so a decision recorded in the spec silences the finding.

Every command has a `--json` option, so skills never parse text written for humans.

## Project layout (user data)

Project data lives outside this repository, one folder per house:

```
<house>/
  house.yaml                  # shared: levels, walls shared between rooms
  catalog/  patterns/  materials/   # optional overrides of library/ defaults
  renovations/
    <slug>/
      brief.md                # the user's own words, kept as the source of intent
      renovation.yaml         # phases, spaces touched
      materials.yaml          # what each building material is (tile, paint, slab, ...)
      objects.yaml            # the specific things placed in the room (toilet, vanity, ...)
      spaces/<space>.yaml     # the room spec
      build/                  # generated output (not committed)
```

## Commands

| Command | Status | Purpose |
|---|---|---|
| `homereno doctor` | done | Check that required tools are installed |
| `homereno check <renovation>` | done | Validate a spec and list findings |
| `homereno refresh <renovation>` | done | Rebuild everything: model, renders, and every study comparison (`render` is the same) |
| `homereno build <renovation>` | done | Write the IFC model to `build/scratch/` |
| `homereno open <renovation>` | done | Open the model in Blender to explore it |
| `homereno compare <renovation> <study>...` | done | Try a comparison in `build/scratch/` |
| `homereno draw <renovation> [--phase]` | planned | Produce drawing sheets per phase |

## The build folder

`<renovation>/build/` is only ever replaced as a whole. `homereno refresh` builds the
model, the overview renders, and a comparison for every study (studies listed together
under `compare:` in `studies.yaml` share one grid) into a new folder, and swaps it in only
when everything succeeded. `build/STAMP.json` holds a fingerprint of the renovation's
files and the tool's code; `homereno check` reports when the renders are out of date.
One-off output (`build`, `open`, `compare`) goes to `build/scratch/`, which the next
refresh removes.

## Agent skills

`skills/` contains agent skills that guide a non-expert through the process. See
[skills/README.md](../skills/README.md).
