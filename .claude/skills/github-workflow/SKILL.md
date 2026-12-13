---
name: github-workflow
description: How changes move from the AJediIAm/ha-myenergi fork to CJNE/ha-myenergi, how to split work into pull requests, and how to use GitHub safely. Use for any branch, commit, push, pull request, issue or GitHub comment in this repository.
---

# GitHub workflow for ha-myenergi

## The two repositories

- **CJNE/ha-myenergi** (upstream) is the real project. Users install releases
  from here through HACS. Issues and pull requests are discussed here. The
  maintainer merges here.
- **AJediIAm/ha-myenergi** (fork) is the workspace. AI tools push branches
  here; they cannot push to upstream.

A change flows like this:

1. Start a branch from the latest **upstream** `main`
   (`git fetch upstream main && git checkout -b <branch> upstream/main`).
   The fork's own `main` can be behind; don't branch from it.
2. Commit, run the checks in `CLAUDE.md`, push the branch to the fork.
3. Give the maintainer the compare link to open the PR into upstream:
   `https://github.com/CJNE/ha-myenergi/compare/main...AJediIAm:ha-myenergi:<branch>?expand=1`
4. The maintainer reviews, opens and merges the PR on upstream. Merge with a
   merge commit, so stacked branches stay clean.

## One concern per pull request

Never mix these in one PR. Each gets its own branch and PR:

- **A fix or feature** for one issue (code + its tests).
- **CI and GitHub Actions** changes (`.github/`).
- **AI skills and guidance** (`.claude/`, `CLAUDE.md`, `AGENTS.md`).
- **Tooling** (linters, formatters, dev requirements).
- **Dependency bumps** (only the bump and what it needs to keep working).

If a change needs another one first, say so in the PR body ("Depends on ...")
and open them in order.

## Pull request content

- Title: imperative, plain English.
- Body: what users saw, the cause, the fix, how it's tested, `Fixes #123`.
  User-visible changes go at the top.
- Say that AI helped and that the maintainer reviewed it, as the
  [HA AI policy](https://contributors.home-assistant.io/start/ai-policy/) asks.

## Safety rules

- Never post issue comments, reviews or PR comments, close issues or merge
  without the maintainer's explicit approval. Draft the text and ask.
- Never force-push a branch someone else is working on, and never push to
  `main` of either repository.
- Never disable, skip or loosen a check to get CI green.
