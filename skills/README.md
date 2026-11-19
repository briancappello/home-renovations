# Agent skills

These skills let an AI agent guide someone through a renovation design without the
person needing to understand construction or programming. Each skill is a folder with a
`SKILL.md` file (name and description in YAML front matter, instructions in the body),
in the open Agent Skills format used by OpenCode, Claude Code, and similar agents.

## Division of work

- **The tool** (`homereno`) owns construction knowledge: defaults, datums, checks.
  It reports through findings (see `docs/architecture.md`).
- **The skills** own the conversation: what to ask, in what order, how to explain it,
  and how to turn answers into the spec.

A skill must never contain construction rules that the tool should check. If a skill
needs a rule, add a check to `construction/` and let the skill relay the finding.

## Rules for every skill

- Ask one question at a time, and wait for the answer.
- Use everyday words. Explain any trade term the first time it appears.
- Tell the user how to measure: where to put the tape, and which point to measure from.
- Write the user's words to `brief.md` before translating them into the spec.
- Run `homereno` commands with `--json`, and read the findings from that output.
- Never ask the user to edit YAML, run commands, or read code.
- After every change to the design, run `homereno refresh` and show the new output. The
  user must never see renders from before a change.

## Planned skills

| Skill | Purpose |
|---|---|
| `renovation-setup` | Create a project folder, run `homereno doctor`, fix what is missing |
| `renovation-interview` | Guided interview, room by room and wall by wall, that writes `brief.md`, the spec, and the inventories of materials (`materials.yaml`) and things (`objects.yaml`) |
| `renovation-review` | Walk through findings (decisions and assumptions) one at a time |
| `renovation-build` | Build the model, drawings, and renders, check them, and present them |
| `renovation-handoff` | Assemble the per-phase sheet sets for the contractor |

## Installing skills

Link each skill folder into the agent's skill directory, for example:

```bash
ln -s ~/dev/home-renovations/skills/renovation-interview ~/.config/opencode/skills/
```
