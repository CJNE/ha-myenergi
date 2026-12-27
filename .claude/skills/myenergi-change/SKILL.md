---
name: myenergi-change
description: Checklists for changing or reviewing the myenergi integration - reuse before new code, the same behaviour for every device, new entities, options, settings and actions, and the cases that caused bugs before. Use before writing, refactoring or reviewing any code in custom_components/myenergi or its tests.
---

# Change the myenergi integration

`CLAUDE.md` has the rules. This skill has the steps and checklists. For Home
Assistant itself, use `ha-integration-knowledge`.

## 1. Before you write code

1. Say in one sentence what the user gets.
2. Search for what is already there: the property in pymyenergi, a description
   table, a base class, a helper, a translated error.
3. Go through the device table below. Decide for each kind: same, different with a
   reason, or not possible.
4. Pick the smallest change in the right place:

| You need | It goes in |
| --- | --- |
| A value myenergi sends, decoded | pymyenergi, a typed property |
| A correction, or a sum with another sensor | `coordinator.py`, or a module of its own when it is more than a few functions |
| An entity that reads a value | A line in the description table of the platform |
| The same line for several kinds | A shared table, such as `COMMON_SENSORS` or `ZAPPI_EDDI_SENSORS` |
| A mode, level or priority to set | A small subclass of `MyenergiSettingEntity` |
| Another command | `send_command` in `entity.py`: it has the errors and the poll after it |
| Something every device entity does | `MyenergiEntity` |
| A constant that two modules use | `const.py`, or pymyenergi when it is an API value |

5. Look at how another integration solves it when Home Assistant's docs leave a
   choice. Prefer Gold and Platinum ones that also poll a cloud.

## 2. The same for every device

| | Zappi | Eddi | Libbi | Harvi | Hub |
| --- | --- | --- | --- | --- | --- |
| Own power and energy today | yes | yes | yes | no, only clamps | totals |
| Takes commands, has a command status | yes | yes | yes | no | no |
| Settings on the app server (needs the app login) | no | no | charge target, charging from the grid | no | tariff |

- The same value has the same name, unit, category and default on every kind.
- Use what the kinds share (`MeteredDevice`, `ct_groups`, `is_gone`) and not a list
  of kinds, where that says the same.
- A difference that remains gets a comment with the reason.

## 3. Cases that caused bugs before

Answer each one for your change. Test the ones that apply.

- **A field is missing**, or has a code we don't know: unknown, not 0 or "off" for
  a normal state. Binary sensors that are derived from a status stay off.
- **A device drops out** of the replies. It keeps its last values, and is unavailable
  after 5 minutes (`is_gone`). Don't use its old power as live. A calculation must
  not switch to another method because of it.
- **A device comes back**, or is new.
- **An extra source fails** (energy totals, tariff, recorder, another sensor): the live
  values stay, one warning in the log, and it recovers.
- **No app login**, or a refused one.
- **Midnight**, and days of 23 and 25 hours. Totals of yesterday are not today's.
- **Home Assistant restarts** or the entry reloads: what is lost, what is restored?
- **The command is accepted but not done yet:** the next polls still hold the old value.
- **Limit values:** exactly at, just below and just above every limit you add.

## 4. Checklists

**New entity**
- [ ] `unique_id` as the other entities of that platform make it
- [ ] Name, `device_class`, `state_class`, unit and category (see `CLAUDE.md`)
- [ ] Only created when the device can have the value (`exists_fn`)
- [ ] Off by default when few people need it or it changes all the time
- [ ] Snapshot, and a test for each kind of device that gets it
- [ ] README, when users would look for it

**New option**
- [ ] First ask: can the integration decide this itself? Fewer options is better
- [ ] Key in `const.py`; the default stated once
- [ ] Form keeps what the user typed after an error, also for the other fields
- [ ] Label and help text in `en.json` (`data` and `data_description`)
- [ ] In the diagnostics download, without private data
- [ ] Old entries without the option work as before, with a test
- [ ] README

**New action or field**
- [ ] `services.py`, `services.yaml` and `en.json` agree, limits too
- [ ] Hassfest rules: a target has only `entity`, no device filter
- [ ] Wrong kind of device gives `not_supported`; a failure raises, never only logs

**Rename or removal**
- [ ] `unique_id` stays; existing entities are kept (`keep_existing`)
- [ ] Every mention changed: README, `docs/`, translations, comments, tests
- [ ] At the top of the PR, for the release notes

**Moving or merging code**
- [ ] No snapshot changes. If one does, it is not a refactor
- [ ] The old code is gone: no unused helper, constant or string is left
- [ ] Fewer places to change next time, not only fewer lines

## 5. Before the push

1. Run everything under Commands in `CLAUDE.md`.
2. Break your change on purpose: turn a comparison around, move a limit by one,
   leave out a device kind. If all tests still pass, a test is missing.
3. Read the diff as a stranger. Take out what was not asked for. Ask of each new
   function, option and `if`: what goes wrong without it?
4. Review it with `ha-review`. Report only problems you can show with a failing
   test or a line of code, and say if a fix is needed now or can wait.
5. In the PR, say what you did not test, such as a real Libbi.

## Older code: don't copy

These are planned to change. Don't extend the pattern, and don't change it on the
side of another PR. Remove the line here when it is done.

- `binary_sensor.py` and `switch.py` describe entities with a `meta` dict. The model
  is `MyenergiSensorDescription` in `sensor.py`.
- Entity names are English text in the code. Home Assistant wants a
  `translation_key` with the name in `en.json`, and icons in `icons.json`.
- `coordinator.py` also holds the Home and House calculations, and writes clamp
  types as text next to the `CT_*` constants.
- Some modules are on the list with looser type checks in `setup.cfg`.
- Several places catch `except Exception`.
