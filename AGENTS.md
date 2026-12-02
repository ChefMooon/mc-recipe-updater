# mc-recipe-updater Agent Instructions
<!-- baseline: omit README sections Contributing; owner choice 2026-12-01 -->

mc-recipe-updater (`mcru`) is a Python CLI and Textual TUI for comparing and synchronizing folders from an authoritative source to a target. Python 3.10 or later is required.

Before planning or implementing a change, read VISION.md (and STRATEGY.md if present) and check the change against its aligns and resist tests. If a change conflicts with them, stop and ask the owner. When this file changes, keep it consistent with VISION.md.

## Project boundaries

- `cli.py` defines Click commands; `syncer.py` handles comparison and sync; `config.py`, `backup.py`, `registry.py`, and `reporter.py` manage configuration, backups, parsers and reports. `tui/` contains the interactive interface; `mcru_resources/` contains packaged defaults; `tests/` holds automated tests.
- Preserve source authority, dry-run behavior, backup and rollback guarantees, and root validation. Never test against real user folders or the live `~/.mcru/` data; use temporary isolated fixtures. Sync can remove or replace target files.
- Preserve CLI, TUI and suite missing-target policies, and keep parser and mapping behavior consistent across entry points. Check architecture and feature guides before changing these contracts.
- Follow the [TUI screen standards](docs/tui-screen-standards.md) for screen behavior, focus bindings, cancellation and stale callback protection. Do not hide partial or finalization failures.
- Follow existing Python patterns. Add a module docstring describing purpose and key details; document public functions and methods, with examples for complex commands. Use box-drawing section dividers for logical groups where useful; comments should explain non-obvious reasons.
- When fixing a diagnosed bug, add a dated entry to [solved issues](docs/solved-issues.md) covering symptom, root cause, fix and affected files/functions; include before/after snippets when useful.
- Update docstrings for signature or behavior changes. For CLI changes update README and command reference, including flags and examples; add and link a focused guide for significant features. Update parser and module docstrings when registry behavior changes. Keep package name `mc-recipe-updater` and CLI name `mcru` consistent.
- Never create a worktree unless asked or granted permission.

## Commands and validation

The manifest `setup.py` defines console scripts `mcru`, `mcru-tui`, and `mcrui`; it does not define test or lint scripts. Use the [README](README.md) development setup to create and activate `venv` and install the package. Always test in the virtual environment. Check `mcru --help` and relevant `mcru <command> --help` for CLI changes, and run focused existing tests and appropriate regression checks using the available test environment. Exercise TUI changes against the screen standards and report checks not run.

`python scripts/capture_readme_screenshots.py` regenerates the README images; run after a visible change to the terminal UI or command output.

## Documentation index

- [Vision](VISION.md): project principles and tests for proposed changes.
- [Strategy](STRATEGY.md): current priorities and deferred work.
- [README](README.md): setup, usage, development and data locations.
- [Architecture](docs/ARCHITECTURE.md): modules, flows, sync and configuration contracts.
- [Command reference](docs/commands.md): CLI syntax and flags.
- [Profiles](docs/profiles.md), [suites](docs/suites.md): saved configurations and multi-profile runs.
- [Folder mapping](docs/folder-mapping.md), [mapping presets](docs/mapping-presets.md): routing and preset behavior.
- [Backups](docs/backups.md): backup and restore behavior.
- [Configuration](docs/config.md): settings and data management.
- [Reports](docs/reports.md), [target changelog](docs/target-changelog.md): run output and optional target history.
- [TUI reference](docs/tui.md), [TUI screen standards](docs/tui-screen-standards.md): interactive workflows and screen requirements.
- [Solved issues](docs/solved-issues.md): prior investigations and fixes.
