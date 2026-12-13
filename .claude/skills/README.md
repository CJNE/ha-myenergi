# AI skills for this repository

Claude Code loads these automatically when a task matches; you can also ask for
one by name (for example `/ha-review`).

## Our own skills

| Skill | Use it to |
| --- | --- |
| `fix-issue` | Investigate and fix a GitHub issue, test first |
| `review-pr` | Review a pull request and summarise it for the maintainer |
| `github-workflow` | Fork and upstream, splitting work into PRs, GitHub safety rules |

`.claude/settings.json` reminds Claude Code at the start of every session to
load `ha-integration-knowledge` and `github-workflow`.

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
`bump-dependency` depend on core-only scripts and workflows. `review-pr` and the
pymyenergi section of `CLAUDE.md` cover those tasks here.
