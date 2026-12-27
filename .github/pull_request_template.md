<!--
Thanks for contributing! Fill in each section briefly. Delete a section only if
it truly doesn't apply. See CLAUDE.md for the project rules.
-->

## Changes users will notice

<!-- New, renamed or removed entities, changed states, services or options,
breaking changes and how they are migrated. Write "None" if nothing changes. -->

## What was wrong

<!-- What users saw, or what was missing. Link the issue. -->

Fixes #

## Cause and fix

<!-- Why it happened, and why this change fixes it. -->

## How it's tested

<!-- The test that failed before this change and passes now, and any other
checks you ran (with the command). Say what you did not check. -->

## Still uncertain

<!-- Anything you are not sure about, or that could break nearby behaviour.
Write "Nothing" if so. -->

## Checklist

- [ ] One concern in this PR
- [ ] `pytest tests/` and `mypy` pass, and `ruff check` and `ruff format --check` are clean
- [ ] Checked for each device: Zappi, Eddi, Libbi, Harvi and the hub
- [ ] No entity `unique_id` changed, or a registry migration with a test is included
- [ ] If AI tools helped, I have read the diff and can explain every change
