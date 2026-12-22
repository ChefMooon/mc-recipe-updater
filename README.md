# mc-recipe-updater (`mcru`)

A terminal tool to compare and sync folders using saved profiles.  
Source is always treated as the **correct version**. Target is brought in line with it.

> **AI disclosure:** This software was built with AI assistance under human design and review. Found a problem? Please report it.

![mcru terminal UI](docs/images/tui-profiles.svg)

Available in two modes:
- **CLI** (`mcru`) — command-line interface for scripting and automation
- **TUI** (`mcru-tui`, `mcrui`) — interactive terminal interface

> **Docs:** [Architecture & full reference](docs/ARCHITECTURE.md) · [TUI Reference](docs/tui.md) · [Command Reference](docs/commands.md) · [Folder Mapping](docs/folder-mapping.md) · [Suites](docs/suites.md) · [Reports](docs/reports.md)

---

When stdout or stderr cannot encode a character (including pipes, files, and `NUL` on Windows), mcru writes Unicode escape sequences instead of crashing.

## Install

Requires Python 3.10 or later and pip.

```bash
cd mc-recipe-updater
pip install -e .
```

After this, both `mcru` and `mcru-tui`/`mcrui` are available as terminal commands from anywhere.

---

## Getting Started

### CLI Mode (Command Line)

```bash
mcru --help          # View all CLI commands
```

### TUI Mode (Interactive)

```bash
mcru-tui
```

See the [TUI reference](docs/tui.md) for available workflows and navigation.

> Full flag and option reference: [docs/commands.md](docs/commands.md)

Try a saved profile or a one-off preview:

```bash
mcru run myproject --dry-run
mcru quick ./src ./dist --dry-run
```

---

## Commands

![mcru sync preview](docs/images/cli-sync-preview.svg)

> Full flag and option reference: [docs/commands.md](docs/commands.md)

| Command | Description |
|---------|-------------|
| `mcru run <name>` | Run a profile or suite (`--dry-run` to preview) |
| `mcru quick <src> <tgt>` | One-off sync without saving a profile |
| `mcru profile ...` | Create and manage sync profiles |
| `mcru suite ...` | Create and manage suites |
| `mcru backup ...` | List, view, restore, pin, and prune backups |
| `mcru config ...` | View, open, or reset mcru configuration and user data |
| `mcru reports ...` | List, view, search, and prune saved run reports |

---

## Mapping Mode

When a mapping preset is set, source files are categorised and routed into mapped target folders instead of being mirrored by relative path.

**Resolution order:**
1. `--mapping` on `run` / `quick` (highest priority)
2. `mapping_preset` saved in the profile
3. No mapping — default path-mirroring behaviour

```bash
mcru profile add recipes ./my-mod ./target-pack --mapping mc-arch
mcru run recipes
```

See [docs/folder-mapping.md](docs/folder-mapping.md) for preset schema, `omit_globs`, and how to write custom presets.

---

## Parsers

Parsers transform file content **before hashing** so minor encoding differences don't register as real changes.

| Parser | What it does |
|--------|--------------|
| `strip_bom` | Removes UTF-8 BOM from file start |
| `normalize_line_endings` | Converts CRLF / CR to LF |
| `strip_trailing_whitespace` | Strips trailing whitespace from each line |

```bash
mcru profile add myproject ./src ./dist \
  --parser strip_bom \
  --parser normalize_line_endings
```

To add a custom parser, see the [architecture reference](docs/ARCHITECTURE.md#registrypy--parser-registry).

---

## Sync Safety Guard & Agent Usage

Before writing any file (and before creating a backup), `MCRU` builds the full plan and checks it against safety rules:

- **`empty_source`**: 0 source files while the target has removable files.
- **`empty_category`** (mapping mode): a mapped category has 0 source files while its target root has removable files.
- **`mass_removal`**: `>= 10` removals and `> 50%` of removable target files.
- **`mass_add`**: `>= 100` adds, target has `> 0` files, and adds exceed the target file count.
- **`approval_exceeded`**: `--allow-removals N` or `--allow-adds N` was passed and the planned count exceeds `N`.
- Non-approvable refusals: `unsafe_target_root` (a mapping root or destination escapes the target), `unreadable_source` (a source folder could not be read), `target_clash` (suite members have equal or nested targets), and `suite_override` (`--source` / `--target` on a suite with more than one profile).

Protected files (`CHANGELOG.md`, mapping `target_protect_globs`, and profile `protected_files` via `mcru profile set <name> --protect <path>`) are never removed or overwritten and do not count as removals or drift. `.git` (file or folder, any depth, case-insensitive on Windows) is never scanned, copied, deleted, backed up, or restored. Text comparisons ignore CRLF/LF differences (files with no NUL byte) before parsers; copied bytes are unchanged.

### Exit codes

| Code | Meaning |
|------|---------|
| `0` | In sync or applied; dry run without `--check` |
| `1` | Failed or partial (including skipped suite members, missing folders, failed backup) |
| `2` | Bad command or config (unknown option, missing profile/suite/preset/backup, corrupt config, `--check` without `--dry-run`, `--allow-*` on a suite, `backup delete` without `--yes`) |
| `3` | Drift found (`--dry-run --check`) |
| `4` | Blocked by guard (single run or `quick`, `suite_override`, or blocked dry run with `--check`) |
| `5` | Rollback incomplete |

Suite precedence: `5`, `1`, `4`, `3`, `0`. A blocked live suite member is skipped with its reason (exit `1`).

### Agent recipe

Never run `mcru quick` against a repository root. Always preview with `--dry-run --check --json`, inspect counts and block reasons, then apply (with `--allow-removals N` / `--allow-adds N` only after confirming the planned counts):

```bash
mcru run myproject --dry-run --check --json
# Exit 0 = in sync, 3 = drift, 4 = blocked (read error/members[].reason and counts)
mcru run myproject --json
# Or, when explicitly approving a blocked count:
mcru run myproject --allow-removals 12 --json
```

See [docs/commands.md](docs/commands.md) for the full `--json` schema and flag reference.

---

## Backups

Before each live sync run (including `mcru quick`, under the profile name `quick`), mcru snapshots the target folder as a `.zip` file in `~/.mcru/backups/` when backups are enabled (excluding `.git`). A failed backup stops the run (exit `1`, nothing written; remaining suite members are skipped) unless `--no-backup` is passed. After a run where at least one member succeeded, automatic rotation keeps up to `backup.max_backups` (default `10`) **unpinned** backups while protecting every backup created by that run; pinned backups are excluded from this limit.

- **Pin a backup** to prevent auto-deletion: `mcru backup pin <id>`
- **Restore a backup**: `mcru backup restore <id>` (overlays archived files; does not delete files added after the backup)
- **Delete a backup**: `mcru backup delete <id> --yes`
- **List all backups**: `mcru backup list`
- **Disable backups globally**: `mcru config set backup.enabled false`
- **Override per-run**:
  - `mcru run myprofile --no-backup` — skip backup on this run
  - `mcru run myprofile --backup` — force backup even if globally disabled

Backups are never created in `--dry-run` mode or when a run is blocked. See [docs/backups.md](docs/backups.md) for full reference, including rotation logic, restore workflow, and troubleshooting.

---

## Where Data is Stored

All user data lives under `~/.mcru/`, created automatically on first run.

| Path | Contents |
|------|----------|
| `~/.mcru/profiles.json` | All saved profiles |
| `~/.mcru/suites.json` | All saved suites |
| `~/.mcru/config.json` | Global settings (backup preferences, etc.) |
| `~/.mcru/mapping-presets.json` | Mapping presets (seeded from package, freely editable) |
| `~/.mcru/backups/` | Timestamped `.zip` snapshot files |
| `~/.mcru/backups.json` | Backup metadata registry |
| `~/.mcru/reports/` | Timestamped `.txt` report files |

> `mapping-presets.json` is copied from the package defaults only once — upgrades never overwrite your local copy.
>
> To reset only mapping presets to package defaults: `mcru config reset-presets`.
>
> To reset all mcru user data, including profiles, suites, reports, backups, and custom presets: `mcru config reset`. This is destructive; copy anything you want to keep first.

For module details and data flow, see the [architecture reference](docs/ARCHITECTURE.md).

---

## Development Setup

```bash
python -m venv venv

# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

pip install -e .
```

Changes to source take effect immediately without reinstalling.

`python scripts/capture_readme_screenshots.py` regenerates the README images (run after a visible change to the terminal UI or command output).

---

## Package as a Standalone Binary (optional)

On Windows, from an activated virtual environment with the project installed:

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --distpath "$env:TEMP\mcru-packaging-dist" --workpath "$env:TEMP\mcru-packaging-build" mcru.spec
```

The spec produces independent one-file `mcru.exe` (CLI) and `mcru-tui.exe` (TUI) executables in the chosen dist directory. It bundles the default mapping presets and TUI splash asset. This build was validated on Windows; other platforms are not covered by this command.
