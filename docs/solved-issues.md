# Solved Issues

A running log of bugs that were diagnosed and fixed. Kept for future reference and to guide similar investigations.

---

## [2026-12-22] Destructive sync, path escape, suite clash, and backup failure gaps

### Symptom

Several workflows could silently remove or overwrite unintended files or hide failures:

- An empty or unreadable source, empty mapped category, mass removal, or mass add wrote straight to the target with no guardrail.
- Mapping `target_roots` containing `..` or absolute/rooted paths were not rejected before planning writes.
- `.git` entries could be scanned, modified, or backed up; Windows case differences caused spurious changes; CRLF-only text differences appeared as drift.
- Suite members sharing equal or nested targets could overwrite each other; `--source`/`--target` overrides on a multi-profile suite could point all members at the same folder.
- Failed backups could prompt to continue without a backup; suite rotation could delete backups created earlier in the same run; `quick` accepted a missing target; invalid configs and missing items exited `0`.

### Root Cause

`MCRU.run()` previously combined scanning and writing without a plan/guard gate, used permissive walks and case-sensitive comparisons, and did not protect user-configured paths or `.git`. `cli.py` lacked unified exit codes, backup abort handling, suite target-clash detection, and structured `--json` output.

### Fix

- Added a plan/check/write pipeline with `before_write` callback and `SyncBlocked` in `syncer.py`, blocking `empty_source`, `empty_category`, `mass_removal`, `mass_add`, `approval_exceeded`, `unsafe_target_root`, and `unreadable_source`.
- Added profile `protected_files` (`config.py`, `cli.py`) rebased across matching saved profiles, case-insensitive Windows comparisons, `.git` exclusion, and CRLF-to-LF comparison normalization for text files without NUL bytes.
- Skipped symlinks and NTFS directory junctions in target walks (`_strict_walk`, `_scan_git_dir_keys`) and backup walks (`BackupManager.create_backup`), with an `os.lstat` `st_reparse_tag` fallback for Python 3.10–3.11 on Windows, keeping junction contents and ancestor directories untouched while keeping source walks unchanged and blocking writes through escaping junctions as `unsafe_target_root`.
- Added suite target-clash blocking (`target_clash`), multi-profile override refusal (`suite_override`), stop-on-backup-failure without prompting, strict backup walks, unique backup IDs, and rotation protecting all backup IDs created in a run (only when at least one member succeeded).
- Added exit codes `0`–`5`, `--check` on `run`/`quick`, `quick` missing-target refusal (exit `1`), `backup delete --yes`, `_load_config_manager()` recovery-error exit `2`, and `--json` schema v1 output in `reporter.py` and `cli.py`.
- Added the TUI `RunBlockedModal` approval flow and suite blocked/rotation fixes in `tui/screens/run_profile.py`.

### Files Changed

- `syncer.py`, `config.py`, `backup.py`, `reporter.py`, `cli.py`, `tui/utils.py`, `tui/screens/run_profile.py`

---

## [2026-12-22] Windows `NUL` redirection crashed with `UnicodeEncodeError`

### Symptom

Redirecting CLI output to `NUL` on Windows (for example `mcru suite show X > NUL` or `mcru run X > NUL`) raised `UnicodeEncodeError` on legacy code pages such as CP1252.

### Root Cause

The earlier fix in `cli.main()` only reconfigured `sys.stdout` and `sys.stderr` with `errors="backslashreplace"` when `not stream.isatty()`. On Windows, `NUL` reports `isatty() == True`, so it remained strict CP1252.

### Fix

Removed the `not stream.isatty()` guard in `cli.main()` so every stream supporting `reconfigure` uses `errors="backslashreplace"`.

**Before:**

```python
if hasattr(stream, "reconfigure") and not stream.isatty():
    stream.reconfigure(errors="backslashreplace")
```

**After:**

```python
if hasattr(stream, "reconfigure"):
    stream.reconfigure(errors="backslashreplace")
```

### Files Changed

- `cli.py` — `main()`
- `tests/test_cli_output.py` — updated interactive expectation and added CP1252 pipe and Windows `NUL` subprocess tests

---

## [2026-12-02] Redirected Windows CLI output failed on Unicode

Redirected output on a legacy Windows code page raised UnicodeEncodeError for decorative symbols. The CLI entry point now uses backslash escapes for characters that redirected stdout or stderr cannot encode, without changing the stream encoding or interactive console behavior. Affected: `cli.main` and the `mcru` entry point in `setup.py`.

---

## [2026-02-27] Forge/NeoForge Conflict Error Triggered by Multi-Namespace Mods

### Symptom

Running `mcru run <profile>` with the `mc-arch` mapping against a multi-namespace mod source threw:

```
Both forge and neoforge source folders were found; expected only one.
Found: ...forge\src\main\resources\data\farmersdelight\recipes,
       ...forge\src\main\resources\data\frightsdelight\recipes
```

The source folder did not contain a `neoforge/` directory at all.

### Root Cause

`_resolve_source_dirs()` in `syncer.py` resolved **all** `forge_like` candidates in a single `_resolve_glob_dirs()` call, which returned every directory matching any of the two glob patterns (`forge/...` and `neoforge/...`) as one flat list.

The conflict check `len(matches) > 1` fired whenever that flat list had more than one entry — meaning **multiple data namespaces under a single platform** (e.g. `farmersdelight/recipes` and `frightsdelight/recipes` both inside `forge/`) incorrectly triggered the error, even though no NeoForge folder existed at all.

The underlying project also had a `forge/` subfolder inside `data/forge/`, which was another valid match under the same glob pattern, contributing an additional hit.

### Fix

Changed `_resolve_source_dirs()` to resolve **each candidate pattern independently**, then check whether more than one *candidate* produced matches — not whether there were more than one match in total.

**Before:**

```python
matches = self._resolve_glob_dirs(candidates)
if len(matches) > 1 and rules.get("forge_like_conflict") == "error_if_multiple":
    raise ValueError(...)
```

**After:**

```python
per_candidate = [self._resolve_glob_dirs([c]) for c in candidates]
active = [matches for matches in per_candidate if matches]
if len(active) > 1 and rules.get("forge_like_conflict") == "error_if_multiple":
    raise ValueError(...)
```

Now the error only fires when both `forge/` **and** `neoforge/` patterns resolve to at least one directory — a genuine cross-platform ambiguity. Multiple namespaces under a single platform are handled correctly.

### Files Changed

- `syncer.py` — `_resolve_source_dirs()`, lines ~294–308
