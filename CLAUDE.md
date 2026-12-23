# CLAUDE.md

Guidance for AI assistants (and humans) working on this repository.

## What this is

`myenergi` is a Home Assistant custom integration for myenergi devices: Zappi,
Eddi, Harvi and Libbi. It is installed through the Home Assistant Marketplace
(2026.11 or newer) or HACS (older). It polls the myenergi cloud through the
[`pymyenergi`](https://github.com/CJNE/pymyenergi) library and exposes sensors,
selects, numbers, switches, binary sensors and services.

The maintainer relies on AI to write and test changes and does not review code
line by line. That makes the rules below the safety net. Follow them every time.

## Priorities, in order

1. **Don't break existing installs.** Users' entities, automations and
   dashboards must keep working after an update.
2. **Simple, readable code.** Prefer the obvious solution. No clever
   abstractions, no speculative features, no unrelated refactors.
3. **Tests prove every change.** A change without a test is not done.

## Layout

```
custom_components/myenergi/   integration code
  __init__.py                 setup, unload, DataUpdateCoordinator
  config_flow.py              UI setup and options
  entity.py                   shared base entity classes
  sensor.py, select.py, ...   one file per platform
  services.yaml               service definitions (validated by Hassfest)
  translations/*.json         UI strings (en.json is the source)
tests/                        pytest suite (pytest-homeassistant)
  README.md                   map of every test file and where a new test goes
  __init__.py                 helpers: get_entity_id, set_up, next_poll, ...
  conftest.py                 fixtures that mock pymyenergi (`init_integration`, ...)
  fixtures/*.json             recorded history replies
  test_*.py                   Home Assistant tests, named after the module they test
  diagnostics/                diagnostics downloads replayed per scenario
  snapshots/                  entity snapshots (.ambr), one file per test module
  http/                       real pymyenergi against captured HTTP replies, one folder per scenario
  unit/                       tests that need no Home Assistant
```

`tests/README.md` is the source of truth for the test layout. Add a row there
for every new test file.

## Commands

The test pins in `requirements_test.txt` need **Python 3.14**.

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest tests/                                  # full suite + coverage gate (90%)
pytest tests/test_sensor.py -k power --no-cov  # one test while iterating
ruff check --fix custom_components/myenergi tests
ruff format custom_components/myenergi tests
```

Before every push: the full test suite passes, and `ruff check` and
`ruff format --check` are clean. CI runs the same, plus Hassfest and HACS
validation. In Claude Code, a hook (`.claude/hooks/ruff_format.py`) runs ruff
on each Python file after it is edited.

## Test-driven development (required)

For every bug fix or feature:

1. **Reproduce first.** Write a test that shows the bug or the missing
   behaviour. Run it and confirm it **fails for the right reason**.
2. **Fix.** Make the smallest change that makes the test pass.
3. **Run the whole suite** and the linters.
4. **Check coverage** didn't drop for the files you touched.

Test guidelines:

- Test behaviour through Home Assistant (set up the entry, read states, call
  services), not private helpers.
- Mock at the `pymyenergi` boundary (see `conftest.py`). Never call the real
  myenergi API in tests.
- Find entities with `get_entity_id(hass, domain, unique_id)`, not a
  hard-coded entity_id. Home Assistant changes how it builds new entity_ids.
- For API payload bugs, add the user's diagnostics download to
  `tests/diagnostics/` (see its README; serials become mock ones), or a captured
  reply to a scenario in `tests/http/`. Strip emails and other personal data.
- One test per behaviour, with a docstring that says what it proves.

## Home Assistant rules

- **Never change an entity's `unique_id`.** It links users' history,
  customisations and automations. If one must change, add a registry migration
  and a test for it.
- Don't rename or remove entities, services, or service fields without a
  migration or deprecation path, and say so in the PR.
- Use the `DataUpdateCoordinator`; entities read from coordinator data and
  don't do their own I/O.
- No blocking I/O in the event loop. Sync library calls go through
  `hass.async_add_executor_job`.
- Setup failures raise `ConfigEntryNotReady` (temporary) or
  `ConfigEntryAuthFailed` (bad credentials) so HA retries or asks to re-auth.
  Update failures raise `UpdateFailed`.
- Every network call needs a timeout.
- Set `device_class`, `state_class` and units that agree with each other;
  Home Assistant logs warnings and breaks statistics otherwise.
- UI strings live in `translations/en.json`. Strings may not contain URLs; pass
  them as `description_placeholders`. Update other languages only when you can
  translate reliably; otherwise leave the English key out of them.
- `services.yaml` must pass Hassfest: entity targets only, no device filters.
- Follow the [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/)
  and the [contributor docs](https://contributors.home-assistant.io/core/). Check the
  current docs when unsure: HA changes often. The site index for agents is at
  <https://contributors.home-assistant.io/llms.txt>.

## AI skills and policy

We reuse existing skills instead of writing our own. Two sets are used, in this
order of precedence: this file, then Home Assistant core's skills, then the
community haci skills.

1. **Home Assistant core skills** in `.claude/skills/` (copied unchanged; see
   its `README.md`). Always load `ha-integration-knowledge` before starting
   work. `ha-review` reviews a diff or PR; `ha-quality-scale-verify` checks a
   quality scale rule.
2. **[haci](https://github.com/jpawlowski/ha-custom-integration-skills) plugins**
   for custom integrations, enabled in `.claude/settings.json` and pinned to a
   release tag. Use `haci-change-review` before every push,
   `haci-issue-triage` to work through issues, `haci-testing` and
   `haci-breaking-changes` while changing code.

Which skill when:

- **Any work:** `ha-integration-knowledge`.
- **Writing tests:** its "Testing Requirements" section and `tests/README.md`;
  also `haci-testing` if it is loaded.
- **Before every push:** `ha-review` on your own diff against `main`; also
  `haci-change-review` if it is loaded.
- **Changes to login, `config_flow.py` or `diagnostics.py`:** also
  `/security-review`.
- **Quality scale work:** `ha-quality-scale-verify`.

The haci plugins, the permission rules and the hooks in `.claude/settings.json`
load only in a local Claude Code session that trusts this folder. Cloud
sessions load `CLAUDE.md` and `.claude/skills/` but not `settings.json`. There,
`ha-review` stands in for `haci-change-review`, and follow the GitHub workflow
rules below by hand.

Where these skills differ from this repository, this file wins:

- **Treat this integration as stable.** Its version is below 1.0.0, but it has
  many users. Apply haci's post-1.0 breaking-change rules: warn, migrate or
  deprecate, never break silently.
- **Never run `haci-issues`** (the fully autonomous mode). The HA AI policy does
  not allow autonomous agents. `haci-issue-triage` labels and comments on
  issues: ask the maintainer before any write to GitHub.
- Tests here look up entities with `get_entity_id`. Entities use
  `has_entity_name`, but installs from before that change keep their older
  entity_ids, so the `unique_id` is the only stable key. Core allows
  hard-coded entity_ids.
- This integration has a user-set scan interval and config-flow error keys
  (`auth`, `connection`) that predate core's rules (no polling option;
  `invalid_auth`, `cannot_connect`, `unknown`). Don't change them without a
  migration and the maintainer's decision, as users depend on them.

Facts the skills ask for:

- Class prefix: `Myenergi`. Virtualenv: `.venv`. Target quality tier: Silver.
- Critical files: `config_flow.py`, `diagnostics.py`, `manifest.json`,
  `services.yaml`, and anything that sets a `unique_id`.
- Language files: agents change `translations/en.json` only, unless they can
  translate reliably.

Follow the Home Assistant [AI policy](https://contributors.home-assistant.io/start/ai-policy/)
and [AI tools guide](https://contributors.home-assistant.io/start/ai-tools/):
a person reviews every change and every post before it goes out, and must be
able to explain it. Before committing, read your own diff and remove
unrequested changes, narrating comments and code you can't explain.
`AGENTS.md` links to this file so other AI tools read the same rules.

## GitHub workflow

- **CJNE/ha-myenergi** is the real project: users install from it through the
  Marketplace or HACS, and the maintainer merges there. AI tools work on it directly.
- Start every branch from the latest `main`
  (`git fetch origin main && git checkout -b <branch> origin/main`), push the
  branch to CJNE/ha-myenergi and open the PR there. Open it as a draft, and
  mark it ready for review once CI is green.
- When PRs depend on each other, say so in the PR body and merge them in order
  with a merge commit (not squash).
- Never push to `main`, force-push someone else's branch, or post, close or
  merge on GitHub without the maintainer's approval.
- `.claude/settings.json` enforces this: it blocks force-pushes and pushes to
  `main`, and asks before `gh` commands that write to GitHub. Update a branch
  by merging, not force-pushing.

## pymyenergi (the API library)

Many bugs live in `pymyenergi`, not here. When the root cause is in the
library:

1. Reproduce it with a test in this repo against a fixture, if possible.
2. Fix it in the project's fork of `pymyenergi` with its own test, and open
   the PR in that fork. Offering it upstream to `CJNE/pymyenergi` is the
   maintainer's decision.
3. Until a release is out, don't point `manifest.json` at a fork. Either work
   around it here (small, commented, with a test and a link to the pymyenergi
   PR) or wait for the release.
4. When bumping `pymyenergi`, update the pin in **both** `manifest.json` and
   `requirements_test.txt`, and read its changelog for behaviour changes.

## Pull requests

- One concern per PR; keep diffs small. Never combine an issue fix, CI or
  GitHub Actions changes, tooling, dependency bumps, and skill or AI-guidance
  changes in one PR.
- Title: imperative, plain English (`Fix Zappi lock flags being read one bit out`).
- Body: what users saw, the cause, the fix, how it's tested, and `Fixes #123`.
  Fill in every section of `.github/pull_request_template.md`.
- Flag anything user-visible (new/renamed entities, changed states, breaking
  changes) at the top of the PR description.
- Never skip, delete or loosen a test to get CI green.

## Working with the maintainer

- Explain choices in plain language; the maintainer decides direction.
- When an issue has more than one reasonable fix, present the options with
  trade-offs and a recommendation before implementing.
- Never post comments, close issues or merge on GitHub without explicit
  approval. Draft the text and ask.
- When reviewing a PR for the maintainer, start with a plain verdict (merge,
  merge after small fixes, or needs work), then what it changes for users.
