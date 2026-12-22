"""Tests for P4 exit codes, --check, backup delete --yes, and suite gap fixes."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

import cli as cli_module
from backup import BackupManager
from config import ConfigManager
from tui.screens import run_profile as run_profile_mod


def _make_pair(tmp_path: Path, name: str, source_files: dict[str, str], target_files: dict[str, str]):
    src = tmp_path / f"{name}_src"
    tgt = tmp_path / f"{name}_tgt"
    src.mkdir(parents=True, exist_ok=True)
    tgt.mkdir(parents=True, exist_ok=True)
    for rel, content in source_files.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for rel, content in target_files.items():
        path = tgt / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return src, tgt


def _add_profile(runner: CliRunner, name: str, src: Path, tgt: Path):
    res = runner.invoke(cli_module.cli, ["profile", "add", name, str(src), str(tgt)])
    assert res.exit_code == 0, res.output


def test_single_run_exit_codes_and_check(tmp_path):
    runner = CliRunner()

    # In sync -> 0 with and without --check
    src, tgt = _make_pair(tmp_path, "sync", {"a.txt": "1"}, {"a.txt": "1"})
    _add_profile(runner, "p_sync", src, tgt)
    assert runner.invoke(cli_module.cli, ["run", "p_sync", "--dry-run", "--check", "--no-report"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["run", "p_sync", "--dry-run", "--no-report"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["run", "p_sync", "--no-backup", "--no-report"]).exit_code == 0

    # --check without --dry-run -> 2
    res_bad_check = runner.invoke(cli_module.cli, ["run", "p_sync", "--check", "--no-report"])
    assert res_bad_check.exit_code == 2

    # Drift -> 0 without --check, 3 with --check
    src_d, tgt_d = _make_pair(tmp_path, "drift", {"a.txt": "2"}, {"a.txt": "1"})
    _add_profile(runner, "p_drift", src_d, tgt_d)
    assert runner.invoke(cli_module.cli, ["run", "p_drift", "--dry-run", "--no-report"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["run", "p_drift", "--dry-run", "--check", "--no-report"]).exit_code == 3

    # Protected-only change does not count as drift -> 0 with --check
    src_p, tgt_p = _make_pair(tmp_path, "prot", {"keep.txt": "new"}, {"keep.txt": "old"})
    _add_profile(runner, "p_prot", src_p, tgt_p)
    assert runner.invoke(cli_module.cli, ["profile", "set", "p_prot", "--protect", "keep.txt"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["run", "p_prot", "--dry-run", "--check", "--no-report"]).exit_code == 0

    # Blocked (empty source with removable target file)
    src_b, tgt_b = _make_pair(tmp_path, "blk", {}, {"a.txt": "1"})
    _add_profile(runner, "p_blk", src_b, tgt_b)
    assert runner.invoke(cli_module.cli, ["run", "p_blk", "--dry-run", "--no-report"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["run", "p_blk", "--dry-run", "--check", "--no-report"]).exit_code == 4
    assert runner.invoke(cli_module.cli, ["run", "p_blk", "--no-backup", "--no-report"]).exit_code == 4


def test_single_run_rollback_incomplete_exits_5(monkeypatch, tmp_path):
    runner = CliRunner()
    src, tgt = _make_pair(tmp_path, "rb5", {"a.txt": "1"}, {"a.txt": "0"})
    _add_profile(runner, "p_rb5", src, tgt)

    fake_results = {
        "added": [],
        "updated": ["a.txt"],
        "removed": [],
        "unchanged": [],
        "protected": [],
        "categories": [],
        "dirs_added": [],
        "dirs_removed": [],
        "errors": [("a.txt", "boom")],
        "rollback_complete": False,
        "rollback_errors": [("a.txt", "restore failed")],
        "recovery_path": str(tmp_path / "recovery"),
        "blocked": None,
    }
    monkeypatch.setattr(cli_module.MCRU, "run", lambda self, **kw: fake_results)

    res = runner.invoke(cli_module.cli, ["run", "p_rb5", "--no-backup", "--no-report"])
    assert res.exit_code == 5


def test_quick_exit_codes_check_and_missing_target(tmp_path):
    runner = CliRunner()
    src, tgt = _make_pair(tmp_path, "q", {"a.txt": "2"}, {"a.txt": "1"})

    # Missing target -> exit 1, creates nothing (D3)
    missing = tmp_path / "does_not_exist"
    res_missing = runner.invoke(cli_module.cli, ["quick", str(src), str(missing), "--no-backup"])
    assert res_missing.exit_code == 1
    assert not missing.exists()

    # --check without --dry-run -> 2
    assert runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--check"]).exit_code == 2

    # Drift -> 0 without --check, 3 with --check
    assert runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--dry-run"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--dry-run", "--check"]).exit_code == 3

    # Unknown mapping preset -> 2
    assert runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--mapping", "nope"]).exit_code == 2


@pytest.mark.parametrize(
    "args",
    [
        ["run", "no-such-profile"],
        ["profile", "show", "no-such-profile"],
        ["profile", "remove", "no-such-profile"],
        ["profile", "set", "no-such-profile", "--description", "x"],
        ["profile", "verify", "no-such-profile"],
        ["profile", "snapshot", "no-such-profile"],
        ["suite", "show", "no-such-suite"],
        ["suite", "remove", "no-such-suite"],
        ["suite", "update", "no-such-suite", "-d", "x"],
        ["suite", "add-profile", "no-such-suite", "no-such-profile"],
        ["suite", "remove-profile", "no-such-suite", "no-such-profile"],
        ["suite", "reorder", "no-such-suite", "no-such-profile", "1"],
        ["config", "get", "no.such.key"],
        ["reports", "view", "no-such-report"],
        ["reports", "prune"],
        ["backup", "view", "no-such-backup"],
        ["backup", "restore", "no-such-backup"],
        ["backup", "delete", "no-such-backup", "--yes"],
        ["backup", "pin", "no-such-backup"],
        ["backup", "unpin", "no-such-backup"],
        ["backup", "note", "no-such-backup", "hi"],
        ["backup", "prune"],
    ],
)
def test_not_found_and_bad_config_commands_exit_2(args):
    runner = CliRunner()
    res = runner.invoke(cli_module.cli, args)
    assert res.exit_code == 2, f"{args} exited {res.exit_code}: {res.output}"
    assert res.exception is None or isinstance(res.exception, SystemExit)


def test_profile_sort_and_backup_prune_catch_errors(monkeypatch, tmp_path):
    runner = CliRunner()
    src, tgt = _make_pair(tmp_path, "err", {"a.txt": "1"}, {"a.txt": "1"})
    _add_profile(runner, "p_err", src, tgt)

    monkeypatch.setattr(
        cli_module.ConfigManager,
        "sort_profiles",
        lambda self, **kw: (_ for _ in ()).throw(ValueError("bad sort")),
    )
    res_sort = runner.invoke(cli_module.cli, ["profile", "sort"])
    assert res_sort.exit_code == 2
    assert "bad sort" in res_sort.output

    monkeypatch.setattr(
        cli_module.BackupManager,
        "prune_backups",
        lambda self, **kw: (_ for _ in ()).throw(RuntimeError("candidates changed")),
    )
    res_prune = runner.invoke(cli_module.cli, ["backup", "prune", "--keep", "1"])
    assert res_prune.exit_code == 1
    assert "candidates changed" in res_prune.output


@pytest.mark.parametrize("corrupt_file", ["profiles.json", "suites.json"])
@pytest.mark.parametrize(
    "args",
    [
        ["run", "any"],
        ["quick", "src", "tgt"],
        ["profile", "list"],
        ["profile", "show", "any"],
        ["profile", "remove", "any"],
        ["profile", "add", "any", "src", "tgt"],
        ["profile", "update", "any", "src", "tgt"],
        ["profile", "set", "any", "--description", "x"],
        ["profile", "verify", "any"],
        ["profile", "snapshot", "any"],
        ["profile", "sort"],
        ["suite", "list"],
        ["suite", "show", "any"],
        ["suite", "add", "any"],
        ["suite", "remove", "any"],
        ["suite", "update", "any", "-d", "x"],
        ["suite", "add-profile", "any", "p"],
        ["suite", "remove-profile", "any", "p"],
        ["suite", "reorder", "any", "p", "1"],
    ],
)
def test_corrupt_config_exits_2_with_recovery_error(corrupt_file, args):
    import config as config_mod

    target_file = config_mod.CONFIG_FILE if corrupt_file == "profiles.json" else config_mod.SUITES_FILE
    target_file.parent.mkdir(parents=True, exist_ok=True)
    had_file = target_file.exists()
    old_content = target_file.read_text(encoding="utf-8") if had_file else None
    try:
        target_file.write_text("{not valid json", encoding="utf-8")
        runner = CliRunner()
        res = runner.invoke(cli_module.cli, args)
        assert res.exit_code == 2, f"{corrupt_file} {args} exited {res.exit_code}: {res.output}"
        assert "was preserved" in res.output
        assert "not found" not in res.output.lower()
        assert "no profiles" not in res.output.lower()
    finally:
        if had_file:
            target_file.write_text(old_content, encoding="utf-8")
        elif target_file.exists():
            target_file.unlink()


def test_backup_delete_requires_yes_without_prompt(tmp_path):
    runner = CliRunner()
    target = tmp_path / "bkp_tgt"
    target.mkdir()
    (target / "f.txt").write_text("hello", encoding="utf-8")
    bm = BackupManager()
    bid = bm.create_backup(str(target), "prof")
    assert bid is not None

    res_no_yes = runner.invoke(cli_module.cli, ["backup", "delete", bid], input="y\n")
    assert res_no_yes.exit_code == 2
    assert bm.get_backup(bid) is not None
    assert "Are you sure" not in res_no_yes.output

    res_yes = runner.invoke(cli_module.cli, ["backup", "delete", bid, "--yes"])
    assert res_yes.exit_code == 0
    with pytest.raises(ValueError):
        bm.get_backup(bid)


def test_suite_exit_code_precedence():
    def _res(**kw):
        base = {
            "added": [],
            "updated": [],
            "removed": [],
            "unchanged": [],
            "dirs_added": [],
            "dirs_removed": [],
            "errors": [],
            "blocked": None,
            "rollback_complete": None,
        }
        base.update(kw)
        return base

    # 5 beats 1, 4, 3, 0
    assert cli_module._suite_exit_code(
        [("a", {}, _res(rollback_complete=False)), ("b", {}, _res(blocked={"code": "x", "message": "m"}))],
        [("c", "skipped")],
        [("d", "failed")],
        dry_run=False,
        check=True,
    ) == 5
    # 1 beats 4, 3, 0
    assert cli_module._suite_exit_code(
        [("a", {}, _res(blocked={"code": "x", "message": "m"}))],
        [("b", "skipped")],
        [],
        dry_run=True,
        check=True,
    ) == 1
    assert cli_module._suite_exit_code(
        [("a", {}, _res(errors=[("f", "err")])), ("b", {}, _res(blocked={"code": "x", "message": "m"}))],
        [],
        [],
        dry_run=True,
        check=True,
    ) == 1
    # 4 beats 3, 0 (with --check)
    assert cli_module._suite_exit_code(
        [("a", {}, _res(added=["x"])), ("b", {}, _res(blocked={"code": "x", "message": "m"}))],
        [],
        [],
        dry_run=True,
        check=True,
    ) == 4
    # blocked in dry run without --check -> 0
    assert cli_module._suite_exit_code(
        [("a", {}, _res(blocked={"code": "x", "message": "m"}))],
        [],
        [],
        dry_run=True,
        check=False,
    ) == 0
    # 3 beats 0
    assert cli_module._suite_exit_code(
        [("a", {}, _res(unchanged=["x"])), ("b", {}, _res(added=["y"]))],
        [],
        [],
        dry_run=True,
        check=True,
    ) == 3
    # 0 when all clean
    assert cli_module._suite_exit_code(
        [("a", {}, _res(unchanged=["x"]))],
        [],
        [],
        dry_run=True,
        check=True,
    ) == 0


def test_suite_dry_run_with_blocked_member_outcome_is_blocked(tmp_path):
    """Gap 2: suite dry run with a blocked member reports outcome=blocked (CLI and TUI)."""
    runner = CliRunner()
    src_ok, tgt_ok = _make_pair(tmp_path, "sok", {"a.txt": "1"}, {"a.txt": "1"})
    src_blk, tgt_blk = _make_pair(tmp_path, "sblk", {}, {"b.txt": "1"})
    _add_profile(runner, "sok", src_ok, tgt_ok)
    _add_profile(runner, "sblk", src_blk, tgt_blk)
    assert runner.invoke(cli_module.cli, ["suite", "add", "s_blk"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["suite", "add-profile", "s_blk", "sok"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["suite", "add-profile", "s_blk", "sblk"]).exit_code == 0

    res_dry = runner.invoke(cli_module.cli, ["run", "s_blk", "--dry-run", "--no-report"])
    assert res_dry.exit_code == 0
    assert "Outcome  : blocked" in res_dry.output

    res_check = runner.invoke(cli_module.cli, ["run", "s_blk", "--dry-run", "--check", "--no-report"])
    assert res_check.exit_code == 4
    assert "Outcome  : blocked" in res_check.output

    # TUI aggregation and outcome classification
    agg = run_profile_mod._aggregate_results([
        {"added": [], "updated": [], "removed": [], "unchanged": ["a.txt"], "dirs_added": [], "dirs_removed": [], "errors": [], "blocked": None},
        {"added": [], "updated": [], "removed": ["b.txt"], "unchanged": [], "dirs_added": [], "dirs_removed": [], "errors": [], "blocked": {"code": "empty_source", "message": "Source is empty"}},
    ])
    assert agg["blocked"] == {"code": "empty_source", "message": "Source is empty"}
    assert run_profile_mod._classify_outcome(agg, [], [], False, None, True) == "blocked"


def test_suite_does_not_rotate_when_no_member_succeeded_cli(monkeypatch, tmp_path):
    """Gap 1 (CLI): do not rotate backups when no suite member succeeded."""
    runner = CliRunner()
    src1, tgt1 = _make_pair(tmp_path, "rot1", {"a.txt": "2"}, {"a.txt": "1"})
    _add_profile(runner, "rot1", src1, tgt1)
    assert runner.invoke(cli_module.cli, ["suite", "add", "s_rot"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["suite", "add-profile", "s_rot", "rot1"]).exit_code == 0

    rotate_calls = []
    monkeypatch.setattr(cli_module.BackupManager, "rotate_backups", lambda self, *a, **kw: rotate_calls.append((a, kw)))

    def _failing_run(self, before_write=None, **kw):
        if before_write:
            before_write()
        return {
            "added": [],
            "updated": ["a.txt"],
            "removed": [],
            "unchanged": [],
            "protected": [],
            "categories": [],
            "dirs_added": [],
            "dirs_removed": [],
            "errors": [("a.txt", "write failed")],
            "blocked": None,
        }

    monkeypatch.setattr(cli_module.MCRU, "run", _failing_run)
    res = runner.invoke(cli_module.cli, ["run", "s_rot", "--no-report"])
    assert res.exit_code == 1
    assert rotate_calls == []


def test_suite_does_not_rotate_when_no_member_succeeded_tui(monkeypatch, tmp_path):
    """Gap 1 (TUI): do not rotate backups when no suite member succeeded."""
    src1, tgt1 = _make_pair(tmp_path, "trot1", {"a.txt": "2"}, {"a.txt": "1"})
    cm = ConfigManager()
    cm.add_profile("trot1", str(src1), str(tgt1), [])
    bm = BackupManager()
    rotate_calls = []
    monkeypatch.setattr(bm, "rotate_backups", lambda *a, **kw: rotate_calls.append((a, kw)))

    screen = object.__new__(run_profile_mod.RunProfileScreen)
    screen.config_manager = cm
    screen.global_config = MagicMock()
    screen.global_config.get.return_value = 10
    screen.backup_manager = bm
    screen._dispatch_to_app = lambda *a, **kw: None

    def _failing_run(self, before_write=None, **kw):
        if before_write:
            before_write()
        return {
            "added": [],
            "updated": ["a.txt"],
            "removed": [],
            "unchanged": [],
            "protected": [],
            "categories": [],
            "dirs_added": [],
            "dirs_removed": [],
            "errors": [("a.txt", "write failed")],
            "blocked": None,
        }

    monkeypatch.setattr(run_profile_mod.MCRU, "run", _failing_run)

    import threading
    screen._run_suite_worker(
        run_id=1,
        suite_name="s_trot",
        suite={"profiles": ["trot1"]},
        options={"dry_run": False, "backup": True, "changelog": False},
        cancel_event=threading.Event(),
        prepared_configs={"trot1": {"source": str(src1), "target": str(tgt1), "parsers": []}},
    )
    assert rotate_calls == []
