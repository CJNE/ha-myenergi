# CLAUDE.md

Guidance for AI assistants (and humans) working on this repository.

## What this is

`myenergi` is a Home Assistant custom integration for myenergi devices: Zappi,
Eddi, Harvi and Libbi. Users install it through the Home Assistant Marketplace
(2026.11 or newer) or HACS (older). It polls the myenergi cloud through the
[`pymyenergi`](https://github.com/CJNE/pymyenergi) library.

The maintainer relies on AI to write and test changes and does not review code
line by line. The rules below are the safety net. Follow them every time.

## Priorities, in order

1. **Don't break existing installs.** Entities, automations and dashboards must
   keep working after an update.
2. **Simple, readable code** that follows Home Assistant's own way of working.
3. **Tests prove every change.** A change without a test is not done.

## Layout

```
custom_components/myenergi/
  __init__.py       setup, unload, migration, removing a device
  coordinator.py    polling: devices and energy totals; the tariff separately
  house.py          Home and House power and energy, solar sensors
  entity.py         base classes: device, hub, tariff; sending a command
  setting.py        a setting in a table: shows the choice until it arrived
  sensor.py, binary_sensor.py, select.py, number.py, switch.py, button.py
  services.py/.yaml actions
  config_flow.py    setup, options, new login
  diagnostics.py, history.py    the download, and the recent changes in it
  tariff.py         tariff helpers without Home Assistant
  const.py          constants that more than one module uses
  translations/     UI strings (en.json is the source)
tests/              read tests/README.md first: it says where each test goes
```

## Commands

The test pins need **Python 3.14**. Users can still run Home Assistant 2025.10
(`hacs.json`), and CI tests that version too.

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest tests/                                  # full suite + coverage gate (90%)
pytest tests/test_sensor.py -k power --no-cov  # one test while iterating
ruff check --fix custom_components/myenergi tests
ruff format custom_components/myenergi tests
mypy
```

Before every push: the full suite, `ruff check`, `ruff format --check` and
`mypy` pass. CI runs the same, plus Hassfest, HACS, codespell and zizmor.

## Code design

Load the `myenergi-change` skill before you write or review code here. It has
the checklists for these rules.

- **One rule, one place.** Search for existing code before you write new code.
  Extend the shared class, description table or helper. When the same logic is
  needed a second time, move it to one place in the same PR.
- **The same for every device.** Consider the Zappi, Eddi, Libbi, Harvi and hub
  in every change. A difference between them needs a reason in the hardware or
  the API, in a short comment.
- **Tables over classes.** An entity that only reads a value is one line in a
  description table. Write a class only for behaviour.
- **The obvious solution.** Plain `if` over clever one-liners, early returns over
  nesting, small functions with one job. No options, layers or fallbacks that
  nobody asked for. Removing code is a good change.
- **Extra data is optional.** A failing extra source (tariff, energy totals, another
  integration's sensor, the recorder) must not take the live values down.
- **Don't invent behaviour.** For retries, limits, wording and calculations, look
  at how a Gold or Platinum integration does it, or at recorded data, and say in
  the PR what you found. Without evidence, say it is a guess.
- **Comments say why, never what.** One short line. No history of the code, no
  section dividers. Every module, class and function has a one-line docstring.
- **Constants** used by more than one module go in `const.py`. No repeated magic
  strings or numbers.

## Home Assistant rules

The [contributor docs](https://contributors.home-assistant.io/core/) and the
[Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/)
decide; the [index for agents](https://contributors.home-assistant.io/llms.txt)
finds a page. Home Assistant changes often: check an API in the installed version,
not from memory.

- **Never change an entity's `unique_id`.** It links users' history and
  automations. If one must change, add a registry migration and a test.
- Don't rename or remove entities, actions or action fields without a migration
  or deprecation, and say so in the PR.
- Entities read from the coordinator and do no I/O. No blocking calls in the event
  loop: use `hass.async_add_executor_job`. Every network call has a timeout.
- `None` (unknown) when a value is missing or has no known meaning. Unavailable
  when the device or cloud can't be reached; combine with `super().available`.
  Never show 0 or a normal state for something we don't know.
- `device_class`, `state_class` and unit must agree. Main functions have no entity
  category; settings are `CONFIG`; details for finding a problem `DIAGNOSTIC`.
- Names: what + direction + quantity + period, in sentence case: `Grid import
  energy today`. Power ends in "power". No unit or device name. Energy flows use
  Home Assistant's words, settings and states those of the myenergi app.
- Errors: `ConfigEntryNotReady` or `UpdateFailed` when temporary,
  `ConfigEntryAuthFailed` for a refused API key, `HomeAssistantError` for a failed
  action, `ServiceValidationError` for wrong input. Use translated, generic
  messages, and reuse an existing one. Don't also log what you raise.
- Catch the exceptions you expect, around only the call that raises them. No
  `# pragma: no cover` in new code. `except Exception` is allowed in two places: as
  the last one in a config flow step, and around extra data that may not take the
  devices down, with a comment that says so.
- Never log serials, emails, passwords or tokens, or put them in the diagnostics.
- UI strings go in `translations/en.json`, without URLs (use
  `description_placeholders`). Change other languages only when you can translate
  reliably; otherwise leave the English key out of them.

Chosen differences from the docs, don't "fix" them: the user-set update interval,
the config-flow error keys `auth` and `connection`, device actions that target
select entities, and status sensors with English state texts.

## Tests

1. **Reproduce first.** Write a test that shows the bug or missing behaviour, and
   see it **fail for the right reason**.
2. **Make the smallest change** that makes it pass.
3. **Run everything** under Commands. Coverage of the files you touched stays the
   same or goes up.

- Test through Home Assistant: set up the entry, read states, call actions. Not
  private helpers.
- `mock_myenergi` runs the real pymyenergi against a fake hub (`tests/hub_api.py`).
  Change the hub's reply instead of patching pymyenergi. Never call the real cloud.
- Behaviour of more than one kind of device: one test with `parametrize`, a row
  per kind. Include the limit values, a missing field and a device that is gone.
- Find entities with `get_entity_id(hass, domain, unique_id)`, not a fixed
  entity_id: installs have different ones.
- One behaviour per test, with type hints, a docstring that says what it proves and
  no `if`. No test that repeats what a snapshot already covers. Look at each changed
  snapshot line.
- For a payload bug, add the user's diagnostics download (`tests/diagnostics/`) or
  a captured reply (`tests/http/`), without serials, emails or other personal data.
- Never skip, delete or loosen a test to get CI green.

## Skills

- **Any work:** `ha-integration-knowledge` (Home Assistant core's own) and
  `myenergi-change` (this repository's).
- **Before every push:** `ha-review` on your own diff. The base branch is `main`.
- **Login, `config_flow.py`, `diagnostics.py`:** also `/security-review`.
- **Quality scale (target: Silver):** `ha-quality-scale-verify`.
- **haci plugins**, if loaded: `haci-change-review` before a push, `haci-testing`,
  `haci-breaking-changes` and `haci-modern-apis` while changing code. Never
  `haci-issues`: the HA AI policy does not allow autonomous agents. Treat this
  integration as version 1.0 or later: warn, migrate or deprecate, never break.
  Facts they ask for: class prefix `Myenergi`, virtualenv `.venv`, critical files
  `config_flow.py`, `diagnostics.py`, `manifest.json`, `services.yaml` and anything
  that sets a `unique_id`.

Cloud sessions load this file and `.claude/skills/`, but not the plugins, hooks and
permission rules in `.claude/settings.json`: run ruff and follow the rules below by
hand. Where a skill differs from this file, this file wins. Sources and updates:
`.claude/skills/README.md`.

## Pull requests

- One concern per PR, small diffs. Never combine a fix, CI changes, dependency
  bumps and AI guidance.
- Branch from the latest `main` (`git fetch origin main && git checkout -b <branch>
  origin/main`), push to CJNE/ha-myenergi and open a draft PR. Mark it ready when
  CI is green. Merge `main` into it and test again when another PR touched the
  same behaviour: two green PRs can fail together.
- PRs that depend on each other: say so in the body, merge in order with a merge
  commit, not squash.
- Title: imperative, plain English. Body: every section of
  `.github/pull_request_template.md`, with what users notice at the top.
- Read your own diff first. Remove unrequested changes and code you can't explain
  ([AI policy](https://contributors.home-assistant.io/start/ai-policy/)).
- Never push to `main`, force-push someone else's branch, or post, close or merge
  on GitHub without the maintainer's approval. Draft the text and ask.

## pymyenergi (the API library)

- The library decodes and passes on what myenergi sends. Corrections, combinations
  with other sensors and everything about Home Assistant belong here.
- A bug in the library is fixed in CJNE/pymyenergi with its own test, not worked
  around here. The fix reaches users after a release and a new pin.
- Change the pin in `manifest.json`, `requirements_test.txt` and `tests.yaml` in a
  PR of its own. Never point `manifest.json` at a fork or branch.

## Working with the maintainer

- Explain choices in plain language; the maintainer decides direction.
- More than one reasonable fix, or a change over about ten files: present the
  options or a short plan with a recommendation first.
- Reviewing a PR: start with a verdict (merge, merge after small fixes, needs
  work), then what changes for users.
