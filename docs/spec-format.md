# Spec format

A renovation is a folder:

```
<renovation>/
  renovation.yaml
  spaces/<space>.yaml
  materials.yaml        # optional: what each material is
  objects.yaml          # optional: the specific things placed in the room
  studies.yaml          # optional: design questions with options
```

Run `homereno check <renovation>` to validate it. Every problem, missing value, and
assumption is reported as a finding (see `docs/architecture.md`).

## Lengths

Write lengths the way you would say them:

| Form | Example |
|---|---|
| Inches | `60 in`, `60"`, `14-1/2 in`, `2 1/2 in`, `1/2 in` |
| Feet and inches | `5 ft`, `5'`, `5' 2-1/2"`, `5 ft 2 in` |
| Metric | `1524 mm`, `152.4 cm`, `1.5 m` |
| Bare number | `60`, which uses `default_unit` from `renovation.yaml` |

Write `TBD` for any value that is not known yet. `TBD` is never an error. It is reported
as a value that is still needed, so the interview can ask for it later. A value that is
simply left out is an error, because then nobody can tell whether it was forgotten.

Put `~` in front of a value that is a rough guess, for example `~26 in`. The model uses
it, but `homereno check` reports it as an assumption until it is replaced by a measured
value.

## Positions

Every position says how far, measured **from** what, **to** which point of the item:

```yaml
along: { offset: 30 in, from: left-corner, to: center }  # along a wall
up:    { offset: 42 in, from: subfloor,    to: bottom }  # height
```

| Axis | `from` | `to` |
|---|---|---|
| `along` | `left-corner`, `right-corner` (facing the wall from inside the room), or another item's edge | `left-edge`, `center`, `right-edge` |
| `up` | `subfloor`, `finished-floor`, `ceiling`, or another item's edge | `bottom`, `center`, `top` |
| `plan` | a wall id (distance straight out from that wall's studs) | `near-edge`, `center`, `far-edge` |

Distances from `right-corner` are measured to the left, and distances from `ceiling` are
measured down. All other distances go right or up.

Another item's edge is written `<id>.<edge>`, for example `tub.top` or
`countertop.top`. Edges are `left-edge`, `center`, `right-edge`, `bottom`, `top`.

`finished-floor` depends on the floor layers, so a spec that uses it must list them.

### Between two points

An `along` or `up` position can instead place the item in the space between two
starting points:

```yaml
up: { between: [faucet.top, vanity-light.bottom], at: 0.5 }
```

`at` is the share of the free space that goes before the item (below it, or to its
left): `0` touches the first point, `0.5` leaves equal gaps, `1` touches the second. The
item keeps its place when the things around it move. If it does not fit, the model
leaves it out and says why.

## renovation.yaml

```yaml
renovation: bathroom
title: Bathroom renovation
default_unit: in          # mm, cm, m, in, or ft
phases: [existing, rough-in, board, trim-out]   # in construction order
spaces: [bathroom]        # files under spaces/
```

Phase names are slugs. Their order in the list is the construction order.

## spaces/&lt;space&gt;.yaml

```yaml
space: bathroom
ceiling: { offset: 96 in, from: subfloor, to: joists }   # to: joists | finished-ceiling

walls:                      # clockwise, seen from above
  - id: north
    length: 96 in           # corner to corner, along the face of the studs
    turn: right             # direction of the next wall (default right)
    framing:
      stud: 2x4             # 2x4, 2x6, or TBD
      spacing: 16 in        # center to center, or list measured positions:
      # studs:
      #   - { offset: 15.25 in, from: left-corner, to: center }

openings:
  - id: med-cab-recess
    wall: north
    kind: recess            # window | door | recess | pass-through
    phase: rough-in
    width: 14 in
    height: 24 in
    depth: 3.5 in           # required for a recess
    along: { offset: 30 in, from: left-corner, to: center }
    up: { offset: 48 in, from: finished-floor, to: bottom }

floor:
  layers:                   # bottom to top, on top of the subfloor
    - { material: cement-board, thickness: 1/2 in, phase: board }

elements:
  - id: vanity-light-box
    type: electrical-box    # from the catalog
    phase: rough-in
    wall: north
    along: { offset: 30 in, from: left-corner, to: center }
    up: { offset: 80 in, from: finished-floor, to: center }

  - id: toilet
    object: toilet          # from objects.yaml: gives its type, size, and materials
    phase: trim-out
    back_to: north          # for items with a back and a front
    plan:                   # distances from two walls that meet at a corner
      - { offset: 0 in, from: north, to: near-edge }
      - { offset: 18 in, from: west, to: center }
```

### Walls

List the walls going clockwise around the room, seen from above. Standing inside and
facing a wall, its left corner is where the previous wall ends. In an L-shaped room, the
inside corner turns `left`. The check confirms that the lengths close into a room.

### Elements

Each element is either an `object` from `objects.yaml` (the owner's own toilet, vanity,
light, and so on) or a generic catalog `type` (see
`src/home_renovations/library/catalog.yaml`), such as an electrical box. Each element also
has a `phase`. The catalog type decides how it is placed:

- `mount: wall` items need `wall`, `along`, and `up`. Windows and doors use
  `fills: <opening-id>` instead and take their size from the opening.
- `mount: plan` items need `plan` (two distances, from two walls that meet), and `up`
  unless the catalog gives a default (for example, a toilet sits on the finished floor).
  Items with a front and back also need `back_to`.

An item that is built into the wall (a recessed medicine cabinet) sits in a `recess`
opening. Measure the recess from the item, so it follows when the item moves (for
example in a study):

```yaml
  - id: med-cab-recess
    kind: recess
    width: ~14 1/4 in
    height: ~24 1/4 in
    depth: ~3 1/2 in
    along: { offset: 0 in, from: medicine-cabinet.center, to: center }
    up: { offset: 0 in, from: medicine-cabinet.center, to: center }
```

Tile stops at the recess and at the part of the item inside the wall; the item's door
sits on the finished tile and covers the cut edge.

`size` has `width` (left to right, facing the item), `depth` (out from its back), and
`height`. Sizes left out use the catalog's typical size and are reported as assumptions.
An element that is an `object` takes its type and size from `objects.yaml`, and may not
set `type` or `size` itself: the size is written in one place, so two places cannot
disagree. `mount` can be overridden per element, for example a wall-mounted faucet.

Something installed in two stages, such as an electrical box (rough-in) and the light
that attaches to it (trim-out), is two elements. Place the second one relative to the
first: `along: { offset: 0 in, from: vanity-light-box.center, to: center }`.

When `along` is measured from another item, `wall` can be left out: the item is on the
same wall as the one it is measured from (for `plan` items, the wall in their `back_to`).
This works for openings too. An element that `fills` an opening is on the opening's wall.

## studies.yaml (optional)

A study is one design question with named options. An option sets any number of values;
each key is `<item-id>.<setting>`, with deeper settings after more dots, and each value
is written as it would be in the space file.

```yaml
studies:
  vanity-light-height:
    question: How far below the ceiling should the vanity light be?
    options:
      high: { vanity-light.up: { offset: 10 in, from: ceiling, to: top } }
      low:  { vanity-light.up: { offset: 18 in, from: ceiling, to: top } }
    chosen: high                 # optional: used in normal builds
    frame: [vanity-light, sink]  # optional: what `homereno compare` shows
    wall: vanity-wall            # optional: the wall it looks at (default: most items)
```

`frame` can name items and finishes.

- A study without `chosen` is reported as an open decision by `homereno check`.
- `homereno compare <renovation> <study> [<study> ...]` renders every combination of the
  studies' options through one camera and lays them out in a labelled grid. Use it for
  choices that depend on each other, such as a light and the cabinet below it.
- Two studies may not set the same value.

## materials.yaml (optional): the building-materials inventory

What each material is, independent of where it goes: tile, paint, countertop stone, and
so on. Finishes and objects refer to a material by its name.

```yaml
materials:
  grout:
    kind: grout
    width: 1/8 in
    color: "#bdbab3"
  calacatta-polished:
    kind: tile
    label: Calacatta polished porcelain        # optional, for people
    product: https://example.com/calacatta     # optional: where to buy it
    photo: sources/tiles/calacatta-box.jpg     # optional: a photo of the product
    size: { length: 23.62 in, width: 11.81 in } # actual, not nominal
    thickness: 9.5 mm
    finish: polished
    images: [sources/tiles/textures/calacatta-1.jpg, ...]   # photos of single tiles
  night-sky-subway:
    kind: tile
    mosaic: true                               # images show one whole sheet
    size: { length: 11.81 in, width: 11.81 in }
    thickness: 8 mm
    finish: glass
    images: [sources/tiles/textures/night-sky-subway-sheet.jpg]
  vanity-paint:
    kind: paint
    color: ~#3f5a6b                            # rough: not chosen yet
    sheen: satin
  quartz-top:
    kind: slab
    color: "#f2f0eb"
    thickness: 1 1/4 in
    finish: honed
```

Every material has a `kind`, and each kind has its own settings:

| Kind | Settings | Finishes |
|---|---|---|
| `tile` | `size`, `thickness`, `finish`, `images`, `mosaic`, `grout` | polished, matte, glass |
| `paint` | `color`, `sheen` | flat, matte, eggshell, satin, semi-gloss, gloss |
| `slab` (stone or solid-surface countertop) | `color` or `images`, `image_size`, `thickness`, `finish` | polished, honed, matte |
| `grout` | `width`, `color` | — |
| `glass` | `color`, `finish` | clear, frosted |
| `wood` | `species`, `color` or `images`, `image_size`, `finish` | matte, satin, gloss |
| `metal` | `color`, `highlight`, `finish` | polished, satin, brushed, matte |
| `generic` | `color` and/or `images`, `image_size`, `finish` | matte, satin, polished |

Every kind also takes `label`, `product` (a web address), `photo`, and `notes`.

- Colors are written in quotes as a color code, like `"#3f5a6b"`. Put `~` in front of a
  color that is a rough choice, or write `TBD`; both are reported until the color is chosen.
- Each tile in the model picks one of its images, so a few photos give natural variation.
  A mosaic's sheet photo repeats at its real size.
- On objects, a material's first image repeats at `image_size` (how much one photo shows,
  like `{ width: 80 cm, height: 80 cm }`; 600 mm when left out). The photo's width runs
  along the object's width on its top and front, so wood grain that runs across the photo
  runs along a countertop.
- `species` (wood) is written in words; like a color, `~` marks a rough choice and `TBD`
  one not made yet.
- `highlight` (metal) is the color of the metal's highlights, for example the copper
  sheen of oil-rubbed bronze over a dark brown `color`.
- A tile uses the grout named in its `grout:`. A tile without one uses the inventory's only
  grout, or a 1/8 in gray joint when there is none. With more than one grout, every tile
  must name its own.
- Older files listed tiles under `tiles:` and the grout under `grout:`. `homereno check`
  reports that layout as an error: move each tile under `materials:` with `kind: tile`,
  and the grout into an entry with `kind: grout`.

## objects.yaml (optional): the object inventory

The specific things that go into the room, independent of where they are placed: the
owner's own toilet, vanity cabinet, sink, faucet, lights, and so on. Elements in a space
use one with `object: <id>`.

```yaml
objects:
  vanity-cabinet:
    type: vanity-cabinet                      # from the catalog: how it is placed, its IFC class
    label: Shaker vanity, 54 in               # optional, for people
    product: https://example.com/vanity       # optional: where to buy it
    photo: sources/products/vanity.jpg        # optional: a photo of the product
    size: { width: 54 in, depth: ~21 in, height: ~30 in }
    materials: { body: vanity-paint, handles: brass }   # part -> materials.yaml
  toilet:
    type: toilet
    size: { width: ~15 in, depth: ~28 in, height: ~30 in }
    model: sources/models/toilet.glb          # optional: a 3D model for renders
```

- `size` follows the same rules as everywhere else: `~` for a rough value, `TBD` for one
  not known yet. Sizes left out use the catalog's typical size, reported as assumptions.
- `materials` gives a material to each named part of the object. The parts of each type
  are listed in the catalog (`surface:` on its shape); `homereno check` lists them when a
  name is wrong. Parts without a material keep the type's default look.
- Without a `model`, renders draw the catalog's shape for the type. A `model` is a glTF
  (`.glb`, `.gltf`) or OBJ (`.obj`) file whose front faces +Z (the glTF convention). Renders
  scale it evenly to fit inside `size`, stand it on its bottom, and put its back against
  the item's back. The model file only changes renders; the IFC model keeps the catalog
  shape, and `materials` apply to that shape.

## Finishes: where tile goes

`finishes:` in a space file. Each finish has a region, a field, and optional features.

```yaml
finishes:
  - id: shower-walls
    phase: shower-tile
    region:
      walls:                   # in order around the room; tile runs on around corners
        - { wall: window-wall, start: { offset: 32 in, from: right-corner } }
        - { wall: tub-back-wall }
      bottom: tub.top
      top: ceiling
    field: { tile: calacatta-polished, pattern: offset, offset: 1/3 }
    features:
      - band: { tile: night-sky-subway, width: 2 in, at: { offset: 48 in, from: subfloor } }
      - border: { tile: rio-tiger-blue, sides: [top, left, right] }

  - id: floor
    region: { floor: true, except: [vanity-cabinet, tub] }
    field: { tile: calacatta-matte, pattern: grid }

  - id: niche-back
    region: { opening: shampoo-niche }
    field: { tile: night-sky-subway }
```

- `tile:` in a field, border, or band names a material from `materials.yaml`. It must be
  of kind `tile`, because it is laid out piece by piece.
- Regions: `walls` (each with optional `start` and `end`, default the corners) between
  `bottom` and `top`; `floor: true`, minus the footprints in `except`; or the back of a
  recess `opening`. Openings and built-in items on the wall are cut out; on walls,
  `except` also cuts out items standing against them, such as a vanity.
- `field`: `pattern` is `grid` or `offset` (each row shifts by `offset` of a tile);
  `orientation` is `horizontal` (default) or `vertical`. On a floor, use
  `along: <wall>` to run the tile's length parallel to that wall.
- Features are laid first, in order; the field fills the rest. `border` runs along the
  chosen `sides` (default all); `band` is a strip across, starting at `at`, or a strip up
  one wall, with `wall` and `center` (for example `{ offset: 16 in, from: left-corner }`,
  or `middle`). `width: fill` makes a strip up a wall exactly as wide as the space left
  between whole field tiles on both sides; tile is ripped to that width.
- Each wall is laid out on its own. At inside corners, the longer wall runs through and
  the shorter one butts against its tile; an untiled wall still has its board. `width` defaults to
  the tile's width, or 2 in for a mosaic.
- Tile faces in one finish sit flush: thinner tile is built up to the thickest.
- A wall span can have its own `bottom` and `top`, for example a strip that runs to the
  floor beside a cabinet while the rest of the backsplash starts at the countertop.
  The same wall can appear in several spans.
- Finishes are built in the order listed. On a wall, an earlier finish takes
  precedence: later ones go around it, with a grout joint between.

## Not covered yet

- Wall layers (board, membrane) as separate items, and tile in the IFC model: tile is
  rendered, but not yet written to the IFC file.
- Mosaic strips cut along the sheet's grout lines, and tile on the sides of recesses.
- Rooms that share walls with other rooms.
