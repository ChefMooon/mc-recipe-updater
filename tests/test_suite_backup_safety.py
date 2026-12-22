"""Tests for P3 suite and backup safety, plus .git directory removal exclusion."""

import asyncio
import os
import threading
from datetime import datetime
from pathlib import Path

import pytest
from click.testing import CliRunner
from textual.app import App

import backup as backup_module
import cli as cli_module
import config as config_module
import reporter as reporter_module
from backup import BackupManager
from config import ConfigManager, GlobalConfig
from syncer import MCRU
from tui.screens import run_profile as run_profile_module
from tui.screens.run_profile import RunProfileScreen


def _isolate_home(monkeypatch, tmp_path: Path) -> Path:
    cfg_dir = tmp_path / ".mcru"
    monkeypatch.setattr(config_module, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", cfg_dir / "profiles.json")
    monkeypatch.setattr(config_module, "SUITES_FILE", cfg_dir / "suites.json")
    monkeypatch.setattr(config_module, "DEFAULT_MAPPING_FILE", cfg_dir / "mapping-presets.json")
    monkeypatch.setattr(config_module, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(reporter_module, "REPORTS_DIR", cfg_dir / "reports")
    monkeypatch.setattr(backup_module, "BACKUPS_DIR", cfg_dir / "backups")
    monkeypatch.setattr(backup_module, "BACKUPS_REGISTRY", cfg_dir / "backups.json")
    return cfg_dir


def _write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


# ──────────────────────────────────────────────
# 1. Target clashes (same and nested) in CLI & TUI
# ──────────────────────────────────────────────


def test_cli_suite_skips_same_and_nested_targets(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    src = tmp_path / "src"
    _write_files(src, {"a.txt": "hello"})

    same_tgt = tmp_path / "same"
    parent_tgt = tmp_path / "parent"
    child_tgt = parent_tgt / "child"
    ok_tgt = tmp_path / "ok"
    for d in (same_tgt, parent_tgt, child_tgt, ok_tgt):
        d.mkdir(parents=True, exist_ok=True)

    cm = ConfigManager()
    cm.add_profile("same-a", str(src), str(same_tgt), [])
    cm.add_profile("same-b", str(src), str(same_tgt), [])
    cm.add_profile("parent-p", str(src), str(parent_tgt), [])
    cm.add_profile("child-p", str(src), str(child_tgt), [])
    cm.add_profile("ok-p", str(src), str(ok_tgt), [])
    cm.save_suite("clashes", profiles=["same-a", "same-b", "parent-p", "child-p", "ok-p"])

    res = CliRunner().invoke(cli_module.cli, ["run", "clashes", "--no-backup", "--no-report"])
    assert res.exit_code == 1
    assert "target_clash" in res.output
    for clashing in (same_tgt, parent_tgt, child_tgt):
        assert not (clashing / "a.txt").exists()
    assert (ok_tgt / "a.txt").exists()


def test_tui_suite_skips_target_clashes_and_refuses_override(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    src = tmp_path / "src"
    _write_files(src, {"a.txt": "1"})
    t1 = tmp_path / "t1"
    t1_sub = t1 / "sub"
    t2 = tmp_path / "t2"
    t1_sub.mkdir(parents=True)
    t2.mkdir()

    cm = ConfigManager()
    cm.add_profile("p1", str(src), str(t1), [])
    cm.add_profile("p2", str(src), str(t1_sub), [])
    cm.add_profile("p3", str(src), str(t2), [])
    cm.save_suite("s", profiles=["p1", "p2", "p3"])

    async def exercise():
        screen = RunProfileScreen(cm)
        screen._mode = "suite"
        started_args = []

        class _TestApp(App):
            def on_mount(self):
                self.push_screen(screen)

        async with _TestApp().run_test() as pilot:
            await pilot.pause()
            # Override on >1 profile suite refused before anything runs
            screen._option_values = lambda: {
                "dry_run": False, "backup": False, "changelog": False,
                "source": str(src), "target": None, "mapping": None,
            }
            screen._start_suite_run("s")
            assert "suite_override" in str(screen._status_bar.render())

            # Without override, p1 and p2 clash and are skipped; only p3 starts
            screen._option_values = lambda: {
                "dry_run": False, "backup": False, "changelog": False,
                "source": None, "target": None, "mapping": None,
            }
            monkeypatch.setattr(
                screen,
                "_run_suite_worker",
                lambda *args: started_args.append(args),
            )
            screen._start_suite_run("s")
            await pilot.pause()
            assert len(started_args) == 1
            suite_arg = started_args[0][2]
            skipped_arg = started_args[0][6]
            assert suite_arg["profiles"] == ["p3"]
            assert {name for name, _ in skipped_arg} == {"p1", "p2"}
            assert all("target_clash" in reason for _, reason in skipped_arg)

    asyncio.run(exercise())


# ──────────────────────────────────────────────
# 2. Suite override refusal (CLI)
# ──────────────────────────────────────────────


def test_cli_suite_override_refused_exit_4(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    src = tmp_path / "src"
    t1 = tmp_path / "t1"
    t2 = tmp_path / "t2"
    _write_files(src, {"a.txt": "1"})
    t1.mkdir()
    t2.mkdir()

    cm = ConfigManager()
    cm.add_profile("p1", str(src), str(t1), [])
    cm.add_profile("p2", str(src), str(t2), [])
    cm.save_suite("s", profiles=["p1", "p2"])

    for flag in ("--source", "--target"):
        res = CliRunner().invoke(cli_module.cli, ["run", "s", flag, str(src)])
        assert res.exit_code == 4
        assert "suite_override" in res.output
        assert not (t1 / "a.txt").exists()
        assert not (t2 / "a.txt").exists()


# ──────────────────────────────────────────────
# 3. Backup failures stop run, strict walk, partial zip removed
# ──────────────────────────────────────────────


def test_cli_backup_failure_stops_run_and_skips_remaining(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    src = tmp_path / "src"
    t1 = tmp_path / "t1"
    t2 = tmp_path / "t2"
    _write_files(src, {"new.txt": "1"})
    t1.mkdir()
    t2.mkdir()

    cm = ConfigManager()
    cm.add_profile("p1", str(src), str(t1), [])
    cm.add_profile("p2", str(src), str(t2), [])
    cm.save_suite("s", profiles=["p1", "p2"])

    class _FailingBM(BackupManager):
        def create_backup(self, _target, _profile):
            raise RuntimeError("disk full simulated")

    monkeypatch.setattr(cli_module, "BackupManager", _FailingBM)

    res = CliRunner().invoke(cli_module.cli, ["run", "s", "--no-report"])
    assert res.exit_code == 1
    assert "Backup failed" in res.output
    assert "Skipped after backup failure for p1" in res.output
    assert not (t1 / "new.txt").exists()
    assert not (t2 / "new.txt").exists()

    # Single profile also stops with exit 1 and writes nothing (no prompt)
    res_single = CliRunner().invoke(cli_module.cli, ["run", "p1", "--no-report"])
    assert res_single.exit_code == 1
    assert not (t1 / "new.txt").exists()


def test_backup_strict_walk_and_partial_zip_cleanup(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    tgt = tmp_path / "tgt"
    _write_files(tgt, {"a.txt": "1"})
    bm = BackupManager()

    def failing_walk(_folder, onerror=None, **_kwargs):
        if onerror:
            onerror(PermissionError("cannot read dir"))
        return iter([])

    monkeypatch.setattr(os, "walk", failing_walk)
    with pytest.raises(PermissionError, match="cannot read dir"):
        bm.create_backup(str(tgt), "strict")

    assert list(backup_module.BACKUPS_DIR.glob("*.zip")) == []
    assert bm.list_backups() == []


# ──────────────────────────────────────────────
# 4. quick backups
# ──────────────────────────────────────────────


def test_quick_backups_follow_setting_and_flags(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"a.txt": "v2"})
    _write_files(tgt, {"a.txt": "v1"})

    runner = CliRunner()
    # Default backup.enabled=True -> creates backup under profile 'quick'
    res = runner.invoke(cli_module.cli, ["quick", str(src), str(tgt)])
    assert res.exit_code == 0
    bm = BackupManager()
    quick_backups = bm.list_backups(profile="quick")
    assert len(quick_backups) == 1
    assert quick_backups[0].run_result == "success"

    # --no-backup skips backup creation
    _write_files(src, {"a.txt": "v3"})
    res2 = runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--no-backup"])
    assert res2.exit_code == 0
    assert len(bm.list_backups(profile="quick")) == 1

    # Global backup.enabled=False overridden by --backup
    GlobalConfig().set("backup.enabled", False)
    _write_files(src, {"a.txt": "v4"})
    res3 = runner.invoke(cli_module.cli, ["quick", str(src), str(tgt)])
    assert res3.exit_code == 0
    assert len(bm.list_backups(profile="quick")) == 1

    _write_files(src, {"a.txt": "v5"})
    res4 = runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--backup"])
    assert res4.exit_code == 0
    assert len(bm.list_backups(profile="quick")) == 2


# ──────────────────────────────────────────────
# 5. Rotation preserves current-run backups & unique IDs
# ──────────────────────────────────────────────


def test_unique_backup_ids_within_same_second(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    tgt = tmp_path / "tgt"
    _write_files(tgt, {"a.txt": "1"})

    fixed = datetime(2026, 12, 22, 12, 0, 0)

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(backup_module, "datetime", _FixedDatetime)
    bm = BackupManager()
    id1 = bm.create_backup(str(tgt), "p")
    id2 = bm.create_backup(str(tgt), "p")
    id3 = bm.create_backup(str(tgt), "p")
    assert len({id1, id2, id3}) == 3


def test_twelve_profile_suite_keeps_all_twelve_and_rotates_older(tmp_path, monkeypatch):
    _isolate_home(monkeypatch, tmp_path)
    src = tmp_path / "src"
    _write_files(src, {"a.txt": "1"})

    bm = BackupManager()
    # Seed 3 older backups
    older_tgt = tmp_path / "older"
    _write_files(older_tgt, {"old.txt": "1"})
    older_ids = [bm.create_backup(str(older_tgt), f"old-{i}") for i in range(3)]
    entries = bm._load_registry()
    for i, entry in enumerate(entries):
        entry.created_at = f"2020-01-01T00:00:0{i}"
    bm._save_registry(entries)

    cm = ConfigManager()
    names = []
    for i in range(12):
        name = f"prof-{i:02d}"
        tgt = tmp_path / name
        tgt.mkdir()
        cm.add_profile(name, str(src), str(tgt), [])
        names.append(name)
    cm.save_suite("big", profiles=names)

    res = CliRunner().invoke(cli_module.cli, ["run", "big", "--no-report"])
    assert res.exit_code == 0
    remaining_ids = {e.id for e in bm.list_backups()}
    # Older 3 rotated out, all 12 backups from this run preserved (despite max_backups=10)
    assert len(remaining_ids) == 12
    assert not (remaining_ids & set(older_ids))


# ──────────────────────────────────────────────
# 6. Extra gap: directories containing .git are not in dirs_removed
# ──────────────────────────────────────────────


def test_dirs_containing_git_excluded_from_dirs_removed(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"keep.txt": "k"})
    _write_files(tgt, {
        "keep.txt": "k",
        "parent/child/.git/HEAD": "ref: refs/heads/main",
        "empty_dir/only_gitfile/.git": "gitdir: ../foo",
    })

    for dry_run in (True, False):
        res = MCRU({"source": str(src), "target": str(tgt)}, dry_run=dry_run).run()
        assert "parent" not in res["dirs_removed"]
        assert "parent/child" not in res["dirs_removed"]
        assert "empty_dir" not in res["dirs_removed"]
        assert "empty_dir/only_gitfile" not in res["dirs_removed"]
        assert (tgt / "parent/child/.git/HEAD").exists()
        assert (tgt / "empty_dir/only_gitfile/.git").exists()
