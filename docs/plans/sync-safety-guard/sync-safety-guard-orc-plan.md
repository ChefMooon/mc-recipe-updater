---
name: sync-safety-guard
type: orc-plan
status: COMPLETED
source_brainstorm: none
planner: session/n/a
implementer: antigravity gemini-helium/medium
dispatch: ctx_8b85cac60c11
created: 2026-12-22
phases: 6/6
size: L
files: 18
plan_time: n/a
plan_usage: n/a
review: fixed
reviewer: antigravity/gemini-4-neon
review_rounds: 2
findings: 5
fixed: 5
dropped: 0
fix_cats: {bug: 2, docs: 3}
fix_roots: {impl: 5}
---
# Plan: sync-safety-guard

## Plan (approved)

### Overview

Make `mcru` safe for agents: a guard in the sync engine that blocks destructive plans before any write, protected files, path safety, safe suite and backup behaviour, exit codes and `--check`, and `--json`.

Design: vault note `43-mc-recipe-updater-sync-safety-and-agent-cli.md`, approved by the owner (2026-12-21 and 2026-12-22), including lifting the STRATEGY.md "removal confirmation changes" deferral for this guard.

| Phase | Name | Effort | Depends on |
|---|---|---|---|
| P1 | Plan step, guard, approvals, protected files | heavy | none |
| P2 | Path safety | standard | P1 |
| P3 | Suite and backup safety | standard | P2 |
| P4 | Exit codes, `--check`, NUL output crash | standard | P3 |
| P5 | `--json` | heavy | P4 |
| P6 | Docs and agent recipe | standard | P5 |

Size L, about 18 files, risk high (the tool deletes files).

Baseline: `281 passed` at bf8e747.

### Safety (applies to every phase, to implementer and reviewer)

- Every test and command run uses temporary folders and a temporary `USERPROFILE` and `HOME`. Set both before running Python, because `config.py` and `backup.py` bind `Path.home()` at import. PowerShell: `$env:USERPROFILE=<temp>; $env:HOME=<temp>`.
- Never read, write or change the real `~/.mcru`. Never live-sync any real profile. Never touch the website repo or any mod repo.
- One test command at a time, at most 2 test workers. Test with `venv\Scripts\python -m pytest`.
- No push, merge, tag, publish, release, and no `mcru` cleanup of real profiles.
- Delete no file that this plan does not name. This plan names none for deletion (temporary test files excepted).

### Decisions settled beyond the design note

- D1 (owner, 2026-12-22): `backup restore` is unchanged. It does not remove files added by a run; the guard blocks mass adds. Document the limit.
- D2 (owner, 2026-12-22): every comparison ignores CRLF/LF differences for text files (no NUL byte), with no parser needed. Copied bytes are never changed. Lone `\r` is left alone.
- D3 (owner, 2026-12-22): `quick` refuses a missing target (exit 1), like `run`.
- Guard refusals, including `--source`/`--target` on a multi-profile suite, exit 4. `--allow-*` on a suite is a usage error (exit 2).
- A failed backup stops the whole CLI run, including the remaining suite members (reported as skipped), unless `--no-backup` is given.
- `--json` is for `run` and `quick`. Exit codes apply to every command.

### P1: Plan step, guard, approvals, protected files (ui: yes)

Files: `syncer.py`, `cli.py`, `config.py`, `reporter.py`, `tui/utils.py`, `tui/screens/run_profile.py`, new `tests/conftest.py`, new `tests/test_guard.py`, existing tests only where an assertion is invalidated.

Steps:
1. `tests/conftest.py`: set `USERPROFILE` and `HOME` to a temporary directory before any application module is imported, so the suite can never touch the real home.
2. `syncer.py`: split the run into build plan, check plan, then `before_write()`, then write. `MCRU.run(approve_removals=None, approve_adds=None, before_write=None)`. `before_write` is called only for a live run that is not blocked, before the first write (callers create the backup in it); an exception from it propagates and nothing is written. The write step uses the checked plan, with no rescan of source or target. A blocked live run raises `SyncBlocked` (carrying the results with the full plan) with nothing written and `before_write` not called. A blocked dry run returns the full plan with `results["blocked"] = {"code", "message"}` (`None` otherwise).
3. Definitions. Removable target files: target files not protected (CHANGELOG.md, mapping `target_protect_globs`, profile protected files). Source files: the files that would be mirrored (mapped entries when a mapping is set). Target file count: all target files.
4. Block rules, each approvable:
   - `empty_source`: 0 source files and the target has removable files.
   - `empty_category` (mapping only): a source category with 0 mapped source files whose target root holds removable files.
   - `mass_removal`: removals >= 10 and removals > 50% of removable target files.
   - `mass_add`: adds >= 100, target file count > 0, and adds > target file count.
   Removal rules are cleared by `approve_removals >= planned removals`; `mass_add` by `approve_adds >= planned adds`. If an approval value is given and the planned count is higher than it, the run is blocked (`approval_exceeded`), even when no other rule fires.
5. Results also carry `protected` (protected target files that would otherwise have been removed or updated) and `categories` (`[{name, source_files, target_files}]`). Protected files are never removed or overwritten, never counted as removals or drift. A protected path missing from the target may still be added. Directories holding protected files are not removed.
6. Protected files config: profile field `protected_files` (list of paths relative to the target, forward slashes; reject absolute paths and `..`). `mcru profile set NAME --protect PATH` / `--unprotect PATH` (repeatable); `profile show` lists them; `profile add`/`profile update` over an existing name keeps the list. A helper in `config.py` returns the protected paths for a final target: the union, over all saved profiles, of entries whose resolved target equals, contains or is inside that target, rebased to it (case-insensitive on Windows). CLI `run`, suite, `quick` and TUI pass that union (plus the running profile's own list, also when `--target` overrides) to the engine as `config["protected_files"]`.
7. CLI: `run` and `quick` get `--allow-removals N` and `--allow-adds N`. Not allowed on a suite (usage error, exit 2). A blocked single run or `quick` prints the reason and the counts to approve, makes no backup, and exits 4. A blocked suite member is skipped (listed with the reason), the others run. A blocked dry run prints the full plan and marks it `BLOCKED`, exit 0.
8. Reports (`reporter.py`): show blocked reason and protected files in the printed summary and saved report for single and suite runs.
9. TUI: the backup moves into `before_write` inside the worker thread. A blocked dry run shows the full plan and `BLOCKED: <reason>`. A blocked live single-profile run opens a modal that shows the reason and asks for the count; a count at or above the planned value reruns with that approval, anything else (lower, empty, non-number, Escape, Cancel) leaves the run blocked with a status message. A blocked suite member is skipped with its reason.

UI spec (modal): follow `docs/tui-screen-standards.md` and the existing modal pattern in `tui/screens/backups.py`. Title "Run blocked"; body is the block message and the planned count; one `Input` for the count, focused on open; buttons "Approve" and "Cancel" (Cancel is the safe default on Enter outside the input); Escape cancels; focus returns to the target list; stale callbacks from a previous run are ignored. Two approvable reasons (removals and adds) are asked one after the other. No new colours.

docs: none in this phase (P6).

Acceptance: tests show each rule at its limit and just under it (removals 9 vs 10, exactly 50% vs above; adds 99 vs 100, equal vs more than target count; empty source; empty category), approved N and N+1, a refusal leaves target and backups untouched (CLI, suite, quick), a failing `before_write` writes nothing, protected files survive removal and overwrite in mapped and unmapped runs, `profile update` keeps them, `quick` honours them, and the TUI modal approves and cancels. Full suite passes.

### P2: Path safety

Files: `syncer.py`, `backup.py`, `tests/test_path_safety.py`.

Steps:
1. Every mapping `target_roots` value must be relative and resolve inside the target (reject `..` escapes, absolute, drive-relative and rooted paths); refusal code `unsafe_target_root`, never approvable, also in dry run (exit 4 in the CLI). Same for any resolved destination path.
2. Source scans (default and mapping) use a strict walk: an unreadable folder raises the never-approvable refusal `unreadable_source`. An unreadable target folder fails the run. Nothing is treated as empty because it could not be read.
3. On Windows compare relative paths without case (files, directories, protected files, CHANGELOG.md, protect globs). Updates keep the target's existing casing. Two source files mapping to paths that differ only by case are a conflict error.
4. `.git` (file or folder, any depth, any case on Windows) is never read into the plan, written, removed, backed up or restored.
5. Line endings (D2): normalise CRLF to LF when hashing text files (no NUL byte), before profile parsers.

docs: none in this phase.

Acceptance: one test per case from the design note, run on Windows: mapping matches 0 files; one category root missing and partly filled; leftover empty `forge/.../recipe` folder with a preset lacking `error_if_multiple`; empty source; unreadable source (monkeypatched scan error); case differences; `target_roots` with `../`; `quick` on a repo root keeps `.git`; `quick` with a mistyped existing target is blocked; `backup restore` leaves added files (documented behaviour) while the guard blocks the mass add. Also CRLF-only difference is in sync and a binary file with CRLF difference is an update. Suite cases are tested in P3. Full suite passes.

### P3: Suite and backup safety

Files: `cli.py`, `backup.py`, `tui/screens/run_profile.py`, `tests/test_suite_backup_safety.py`, existing tests where invalidated.

Steps:
1. Before running a suite, resolve every member's final target. Members whose targets are the same or nested (case-insensitive on Windows) are all blocked (`target_clash`) and skipped; the others run. CLI and TUI.
2. `--source` or `--target` (CLI options or TUI override inputs) on a suite with more than one profile is refused before anything runs (`suite_override`, exit 4; TUI shows the status message).
3. A failed backup stops the CLI run (exit 1, nothing written, remaining members listed as skipped) unless `--no-backup`; no "Continue without backup?" prompt. Catch every backup creation error, not only `OSError`, and remove a partial zip. Backup walk is strict (an unreadable folder fails the backup).
4. `quick` gets backups under the profile name `quick`, following `backup.enabled`, with `--backup`/`--no-backup`.
5. Rotation runs once after the run and never deletes a backup created in that run (CLI and TUI). Backup ids are unique even within the same second.

docs: none in this phase.

Acceptance: tests for same and nested targets, suite override refusal, backup failure stopping the run, `quick` backup and `--no-backup`, a 12-profile suite keeping 12 backups, older backups still rotated, unique ids. Full suite passes.

### P4: Exit codes, `--check`, NUL output crash

Files: `cli.py`, `tests/test_cli_exit_codes.py`, `tests/test_cli_output.py`.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | In sync or applied; a dry run without `--check` |
| 1 | Failed or partial, including skipped members, missing folders and failed backup |
| 2 | Bad command or config: unknown option, profile, suite, preset or backup |
| 3 | Drift found (`--dry-run --check`) |
| 4 | Blocked by the guard |
| 5 | Rollback incomplete |

Suite precedence: 5, 1, 4, 3, 0.

Steps:
1. Apply the table to every command: every "not found" path and invalid configuration now exits 2 instead of 0. `quick` refuses a missing target with exit 1 (D3) and creates nothing.
2. `--check` on `run` and `quick`: only with `--dry-run` (otherwise exit 2). Drift means any planned add, update, removal or directory change; protected files do not count. A blocked dry run exits 4 with `--check` and 0 without.
3. `backup delete` needs `--yes` (exit 2 without it, no prompt).
4. NUL output: bf8e747 covers pipes only. On Windows `NUL` reports `isatty()` true, so `mcru suite show X > NUL` and `mcru run X > NUL` still raise `UnicodeEncodeError` (reproduced). Make `main()` escape for any stream whose encoding cannot encode the output, and update the invalidated assertion in `tests/test_cli_output.py`. Add a real subprocess test that redirects to `NUL`.

docs: none in this phase.

Acceptance: one CLI test per code, suite precedence order, `--check` cases, `backup delete` with and without `--yes`, NUL and pipe subprocess tests. Full suite passes.

### P5: `--json`

Files: `cli.py`, optionally a new module `json_output.py` (then add it to `setup.py` `py_modules` and check `mcru.spec`), `tests/test_cli_json.py`.

Steps:
1. `--json` on `run` and `quick` prints exactly one JSON object on stdout, also on errors (including usage errors such as an unknown option, and unexpected exceptions). All other messages go to stderr. No prompts.
2. Top level: `schema_version` (1), `command` (`run`|`quick`), `name` (profile or suite name; null for `quick`), `dry_run`, `outcome`, `exit_code`, `error` (`{code, message}` or null), `counts`, `members[]`.
3. `outcome`: `in_sync | drift | applied | partial | failed | blocked`. A live run with nothing to do is `in_sync`; a dry run with changes is `drift`.
4. Member: `name, source, target, mapping, outcome, reason {code, message} | null, categories [{name, source_files, target_files}], counts, added, updated, removed, dirs_added, dirs_removed, protected, errors, backup_id, rollback {complete, recovery_path}`. A skipped member has outcome `skipped`.
5. `counts`: `added, updated, removed, unchanged, protected, dirs_added, dirs_removed, errors`; top-level counts are the member sums.
6. Non-ASCII paths must round-trip when piped.

docs: none in this phase.

Acceptance: subprocess tests (real piped stdout) that parse stdout for success, drift, blocked, not found, unknown option, skipped suite member and rollback failed. Full suite passes.

### P6: Docs and agent recipe

Files: `README.md`, `docs/commands.md`, `docs/backups.md`, `docs/ARCHITECTURE.md`, `docs/solved-issues.md`, `docs/profiles.md`, `docs/suites.md`, `docs/tui.md`, `docs/folder-mapping.md`, `STRATEGY.md`, README images if visibly changed.

docs: all of the above.

Steps:
1. README and command reference: the guard rules and approvals, protected files, exit codes, `--check`, `--json` with schema, new flags with examples, and an agent recipe (`--dry-run --check --json`, read counts and reasons, approve with `--allow-*`, live run; never `quick` on a repo root).
2. Backups: failed backup stops the run, `quick` backups, rotation, and that restore does not remove files a run added.
3. Architecture: plan/guard/write flow and the engine contract. Profiles/suites/folder-mapping/TUI: protected files, target clashes, override refusal, approval modal, case, `.git`, line endings.
4. Solved issues: a dated entry for the destructive cases and one for the NUL crash (symptom, root cause, fix, files and functions).
5. STRATEGY.md "Not now": say removal confirmation was delivered as the sync safety guard (owner lifted the deferral 2026-12-21); keep profile configuration shortcuts deferred.
6. Remove stale sentences describing old behaviour (the backup prompt, 10-backup total, `quick` without backups).
7. README images: run `python scripts/capture_readme_screenshots.py` with a temporary home only if a shown command or screen changed; otherwise report it as not needed.

Acceptance: documented flags match `mcru run --help` and `mcru quick --help`; no stale sentences; full suite passes.

## Run log
### 1. Implementer started (2026-12-22)
Phase-by-phase (commit per verified phase). antigravity gemini-helium medium, P1 dispatch ctx_8b85cac60c11, Run run_deb80d6bcaef. Coordinator decisions D1-D3 confirmed by the owner.
### 2. P1 report and verification (2026-12-22)
Done, direct, Gemini Helium medium (dispatch ctx_8b85cac60c11). Files: syncer, config, cli, reporter, tui, new tests/conftest.py and tests/test_guard.py, 3 test ripple updates. Coordinator rerun: 294 passed. Committed 366c98d. Open: manual TUI modal check; suite dry run with a blocked member still labels the suite success (carried into P4).
### 3. P2 report and verification (2026-12-22)
Done, direct, Gemini Helium (dispatch ctx_d449a0ecb323). Coordinator rerun: 313 passed. Committed e1fd69b. Found in review of the diff: a target folder holding only .git is planned as a directory removal that never happens (sent with P3).
### 4. P3 report and verification (2026-12-22)
Done, direct, Gemini Helium (dispatch ctx_675047e8d9c0). Coordinator rerun: 322 passed. Committed 56976bd. Found: suite rotation now runs even with no successful member; a suite dry run with a blocked member is labelled success (both sent with P4).
### 5. P4 report, fix and verification (2026-12-22)
Fresh worker (ctx_25d9a9d1d694), fix round ctx_989347e0af2d (not-found traceback and corrupt config exit codes). Coordinator rerun: 393 passed. Committed 692f86f.
### 6. P5 report, fix and verification (2026-12-22)
Dispatch ctx_63af3ba00829; fix ctx_07783a0003e4 folded json_output.py into reporter.py (a new top-level module broke existing editable installs). json_output.py, uncommitted and created in this run, was removed. Coordinator rerun: 400 passed; installed mcru prints JSON. Committed 9936b19.
### 7. P6 report and verification (2026-12-22)
Dispatch ctx_8451a9ddb189. Docs and README images. Committed 1b804a2. Tests not rerun by the worker (docs only); last full run 400 passed.
### 8. Review round 1 (2026-12-22)
Reviewer antigravity gemini-4-neon medium (ctx_a0c84df5d36f): fixes-needed. 400 passed.
- F1 blocker bug root=impl syncer.py:183 a junction inside the target is walked and outside files are deleted -> never enter junctions or symlinked dirs in target walks or backups.
- F2 minor docs root=impl cli.py:1243 --source/--target help still says they apply to every suite profile -> state the refusal.
- F3 minor docs root=impl docs/commands.md no profile set section; backup delete lacks --yes in docs/commands.md and docs/backups.md.
All three sent to the implementer (task says fix every real finding).
### 9. Fix round 1 (2026-12-22)
Dispatch ctx_b90282416a76: F1-F3 fixed. Coordinator rerun: 402 passed. Committed 209a6b6.
### 10. Re-review round 2 (2026-12-22)
antigravity gemini-4-neon (ctx_7d77687fdc02): fixes-needed. 402 passed.
- R2-F1 major bug root=impl syncer.py:748 empty source folders under a target junction are created outside the target -> validate every dirs_to_add entry.
- R2-F2 minor docs root=impl docs/commands.md quick-reference table lacks profile set.
Both sent to the implementer.
### 11. Fix round 2 and final summary (2026-12-22)
Dispatch ctx_03d9f5830de5: R2-F1 and R2-F2 fixed, verified by the coordinator only (no third review). 403 passed. Committed 584cced. ~/.mcru unchanged (105 files, hashes match). Open: manual TUI modal check; Python 3.10/3.11 and the packaged executables not tested. Implementer left open (ctx_03d9f5830de5).
cost: stage=implement,review,fixes harness=antigravity model=gemini-helium/medium, gemini-4-neon/medium time=n/a usage=n/a
<!-- run-log-end -->
