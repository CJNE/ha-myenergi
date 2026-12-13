---
name: review-pr
description: Review a pull request on ha-myenergi for correctness, stability and HA best practice, and summarise it for the maintainer. Use when asked to review, check or assess a PR.
---

# Review a pull request

The maintainer decides whether to merge based on this review, so be concrete
and plain-spoken.

## 1. Gather
- PR, diff and checks: `gh api repos/CJNE/ha-myenergi/pulls/<n>`,
  `.../pulls/<n>/files`, `.../commits/<head_sha>/check-runs`.
- The linked issue and its comments.
- Fetch the branch and run it locally:
  `git fetch origin pull/<n>/head:pr-<n> && git checkout pr-<n>`, then
  `pytest tests/` and `ruff check custom_components/myenergi tests`.

## 2. Check
- Run the `ha-review` skill on the PR branch with `main` as the base. It
  covers code quality, bugs, tests and Home Assistant patterns. If the PR
  claims a quality scale rule, check it with `ha-quality-scale-verify`.
- Then check the points below, which matter most for this repository:
- **Does it fix the issue?** Is the root cause addressed, not a symptom?
- **Tests:** is there a test that fails without the change and passes with it?
  Verify by reverting the non-test part locally.
- **Compatibility:** any changed `unique_id`, renamed/removed entities,
  services or fields, or changed units/state classes? Is there a migration?
- **HA rules from CLAUDE.md:** coordinator use, no blocking I/O, timeouts,
  correct exceptions, translations, Hassfest-valid `services.yaml`.
- **Simplicity:** unrelated changes, dead code, needless abstraction.
- **Conflicts:** overlap with other open PRs.

## 3. Report to the maintainer
Start with a verdict: **merge**, **merge after small fixes**, or **needs work**.
Then: what it changes for users, test evidence, risks, and the specific
changes needed (if any). Offer to make the fixes on a follow-up branch.
Draft any GitHub review comment, but post it only with the maintainer's approval.
The Home Assistant [AI policy](https://contributors.home-assistant.io/start/ai-policy/)
requires a person to review anything an AI tool posts.
