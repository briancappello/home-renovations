# Notes for coding agents

Read `docs/architecture.md` before changing code.

- Keep the package boundaries in the architecture table. In particular, code under
  `src/home_renovations/blender/` runs inside Blender's bundled Python and may import only
  `bpy`, Bonsai, and the standard library.
- No room types in code. If a change mentions "bathroom" or "kitchen" outside
  `library/` data or tests, it is in the wrong place.
- Every measurement needs a datum. Never add a default that silently guesses one.
- User-facing text (findings, `doctor` output) is plain language for non-experts.
- Every command must support `--json`.
- Keep `ifcopenshell` pinned to the version Bonsai bundles.
- After changing a renovation's spec, or the tool, run `homereno refresh` on the
  renovation before showing anything. Never present renders from before the change.

Run before committing:

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```
