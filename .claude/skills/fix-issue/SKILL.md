---
name: fix-issue
description: Investigate and fix a GitHub issue in ha-myenergi test-first. Use when asked to look at, fix or implement an issue number or bug report.
---

# Fix an issue, test first

Follow CLAUDE.md throughout, and use the `ha-integration-knowledge` skill as the
reference for Home Assistant patterns. Steps:

## 1. Understand
- Read the issue and all comments: `gh api repos/CJNE/ha-myenergi/issues/<n>` and
  `.../issues/<n>/comments`. Note HA version, device type, logs and payloads.
- Check for linked or duplicate issues and open PRs that already touch it
  (`gh api 'repos/CJNE/ha-myenergi/pulls?state=open'`).
- Find the code path. Decide whether the root cause is here or in `pymyenergi`
  (look at the installed library source, e.g. `.venv/lib/python3.14/site-packages/pymyenergi/`).

## 2. Propose (stop here if there is a real choice)
Write a short plain-language summary for the maintainer:
- What users experience and why it happens (root cause, with file:line).
- Options, each with: what changes for users, risk, size. Recommend one.
- Anything user-visible (new/renamed entities, changed states) called out.
If there is only one sensible fix and it is low risk, say so and continue.
Otherwise wait for the maintainer's choice.

## 3. Red
- Write a test that reproduces the problem (use or add a fixture in
  `tests/fixtures/` that mirrors the reported payload, with personal data removed).
- Run it: `pytest tests/<file>.py -k <name> --no-cov`. It must fail, for the
  reason described in the issue. Paste the failure in your notes.

## 4. Green
- Smallest change that makes the test pass. No unrelated refactors.
- Run the full suite: `pytest tests/` (coverage gate must pass).
- `ruff check --fix custom_components/myenergi tests && ruff format custom_components/myenergi tests`.
- Read your own diff. Remove extra defensive checks, comments that narrate the
  obvious, and anything the issue didn't ask for.

## 5. Ship
- Branch, commit, open a PR: title in plain English, body with
  Problem / Cause / Fix / Tests / User-visible changes and `Fixes #<n>`.
- Draft (don't post) a short reply for the issue reporter, explaining the fix
  and asking them to test if useful. The maintainer approves before posting.

## If the cause is in pymyenergi
Fork `CJNE/pymyenergi`, add a failing test there, fix, open an upstream PR.
Here, either wait for a release or add a small, commented workaround with a test
that links the upstream PR. Never pin `manifest.json` to a fork.
