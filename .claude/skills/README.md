# AI skills for this repository

Claude Code loads these automatically when a task matches; you can also ask for
one by name (for example `/ha-review`).

This project writes no skills of its own; it reuses two sets.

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

To update, check the release notes, then change the `ref` in
`.claude/settings.json` in a PR of its own. `.claude/settings.json` also
reminds Claude Code to load `ha-integration-knowledge` at the start of every
session.

## Home Assistant core skills (copied unchanged)

Copied from [home-assistant/core](https://github.com/home-assistant/core/tree/dev/.claude/skills)
on 2026-12-13, as recommended in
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

To refresh them, download the files again from the `dev` branch of core and
update the date above.

Not copied: `ha-pr-reviewer`, `ha-pr-comment-audit`, `ha-merge-queue` and
`bump-dependency` depend on core-only scripts and workflows. `ha-review`,
`haci-change-review` and the pymyenergi section of `CLAUDE.md` cover those
tasks here.
