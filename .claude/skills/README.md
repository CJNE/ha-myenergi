# AI skills for this repository

Claude Code loads these automatically when a task matches; you can also ask for
one by name (for example `/ha-review`).

## Our own skill

`myenergi-change` holds the checklists for changing this integration: reuse before
new code, the same for every device, and the cases that caused bugs before. Its
folder name must not start with `ha-`: the monthly update replaces those folders.
Add a line when a review finds a kind of mistake that can happen again, and remove
lines that no longer help. Everything else comes from the two sets below.

## Community haci plugins (installed, not copied)

[ha-custom-integration-skills](https://github.com/jpawlowski/ha-custom-integration-skills)
(MIT) is a set of skills for Home Assistant custom integrations. It is a
community project, not affiliated with Home Assistant. `.claude/settings.json`
registers it and enables these plugins, pinned to a release tag:

| Plugin | Skills we use it for |
| --- | --- |
| `haci-review` | `haci-change-review`: review a branch before pushing |
| `haci-quality` | `haci-testing`, `haci-breaking-changes`, `haci-modern-apis`, `haci-quality-review` |
| `haci-build` | Entities, actions, config flow, translations, coordinator and diagnostics |
| `haci-triage` | `haci-issue-triage`: work through issues one at a time. Never `haci-issues` (autonomous) |

The monthly `Update AI skills` workflow proposes new releases in a PR.
Plugins load only in a local session that trusts this folder. Cloud sessions load
`CLAUDE.md` and the skills in this folder, so what every session needs goes there.
`.claude/settings.json` also reminds a local session to load
`ha-integration-knowledge` and `myenergi-change`.

## Home Assistant core skills (copied unchanged)

Copied from [home-assistant/core](https://github.com/home-assistant/core/tree/dev/.claude/skills)
on 2027-01-01, as recommended in
[Contribute with AI tools](https://contributors.home-assistant.io/start/ai-tools/).
They are licensed under the Apache License 2.0 (see the core repository's
`LICENSE.md`). Keep them unchanged so they are easy to refresh; this repo's
differences are listed in `CLAUDE.md`.

| Skill | Use it to |
| --- | --- |
| `ha-integration-knowledge` | Primary reference when writing, testing or reviewing integration code |
| `ha-quality-scale-verify` | Check one Integration Quality Scale rule, or a whole tier |
| `ha-review` | Review a diff against the base branch (used by `review-pr`) |

These skills are written for Home Assistant core. In this repository:

- `homeassistant/components/<domain>/` is `custom_components/myenergi/`.
- `tests/components/<domain>/` is `tests/`.
- The base branch is `main`, not `dev`.
- `script.hassfest`, `script.translations`, `prek` and `uv run` don't exist
  here. Hassfest and HACS validation run in CI; run `pytest` and `ruff` locally
  (see `CLAUDE.md`).
- There is no `strings.json`; edit `translations/en.json` directly.

The monthly `Update AI skills` workflow copies them again and updates the date
above.

Not copied: `ha-pr-reviewer`, `ha-pr-comment-audit`, `ha-merge-queue` and
`bump-dependency` depend on core-only scripts and workflows. `ha-review`,
`haci-change-review` and the pymyenergi section of `CLAUDE.md` cover those
tasks here.
