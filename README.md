# home-renovations

Turn a plain-language description of a room into:

- a BIM model (IFC),
- contractor drawings for each construction phase (plans, wall elevations, ceiling plans),
- photoreal renders,
- schedules (fixtures, finishes, tile counts).

This repository holds the **tooling** only. Each renovation project (the specs and the
generated output) lives in its own folder or repository, for example `~/tweed-projects`.

## How it works

```
prose + measurements  ──(agent)──►  spec (YAML)  ──►  IFC model  ──►  drawings, renders, schedules
```

1. The user describes the room in plain language. An agent, guided by the skills in
   `skills/`, asks follow-up questions and writes the spec.
2. `homereno` validates the spec, applies construction defaults, and reports every
   assumption and problem in plain language.
3. `homereno` builds the IFC model, then runs Blender + Bonsai in background mode to
   produce drawings and renders.

See [docs/architecture.md](docs/architecture.md) for the design.

## Install

Requirements: Linux, [uv](https://docs.astral.sh/uv/), Inkscape, and the **official**
Blender build (5.1 or newer) with the Bonsai add-on.

Do not use a distribution's Blender package. Those builds use the system Python, and
Bonsai's compiled parts may fail to load with it.

```bash
# Arch / CachyOS: always do a full upgrade, never a partial one
sudo pacman -Syu --needed inkscape

mkdir -p ~/installed-manually
curl -L https://download.blender.org/release/Blender5.3/blender-5.3.0-linux-x64.tar.xz \
  | tar -xJ -C ~/installed-manually
ln -sf ~/installed-manually/blender-5.3.0-linux-x64/blender ~/.local/bin/blender
blender --online-mode --command extension install --sync --enable bonsai

uv sync
uv run homereno doctor
```

`homereno doctor` checks every requirement and explains how to fix anything missing.

## Development

```bash
uv run pytest
uv run ruff check
```
