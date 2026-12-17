# Changelog

Notable changes to this project are documented here.

## Unreleased

- Add GitHub Actions checks for linting, formatting, types, and tests on
  Python 3.11 through 3.15.
- Add CLI subprocess and ntfy notification failure tests.
- Fix guided setup dependency compatibility on Python 3.8.

## 2026-11-22

- Support using an existing borgmatic service as the backup command.

## 2026-11-16

- Add optional ntfy notifications when a project service fails to start.

## 2026-11-01

- Add live discovery of existing project units and a review of generated
  changes, including diffs and per-file choices.

## 2026-10-30

- Add an interactive setup wizard, including Compose project discovery and
  multi-selection.
- Add interactive and unattended updates for generated services and backup
  configuration.

## 2026-10-25

- Add the Compose-to-systemd generator, optional borgmatic configuration, and
  automated tests and checks.
