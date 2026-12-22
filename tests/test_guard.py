"""Tests for sync safety guard, approvals, protected files, CLI, reporter, and TUI modal."""

import asyncio
import threading
from pathlib import Path

import pytest
from click.testing import CliRunner
from textual.app import App
from textual.widgets import Button, Input

import cli as cli_module
import config as config_module
from backup import BackupManager
from config import ConfigManager, collect_protected_files, normalize_protected_path
from reporter import Reporter, SuiteReporter
from syncer import MCRU, SyncBlocked
from tui.screens import run_profile as run_profile_module
from tui.screens.run_profile import RunBlockedModal, RunProfileScreen


def _write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _mapping_cfg(source_roots=None, target_roots=None, category_map=None, protect_globs=None):
    return {
        "source_roots": source_roots or {"a": ["a"], "b": ["b"]},
        "target_roots": target_roots or {"a": "a", "b": "b"},
        "category_map": category_map or {"a": "a", "b": "b"},
        "omit_globs": [],
        "target_protect_globs": protect_globs or [],
        "rules": {},
    }


# ──────────────────────────────────────────────
# Guard rules and boundaries
# ──────────────────────────────────────────────


def test_mass_removal_boundaries(tmp_path):
    # 9 removals out of 10 (90%): under the 10-file floor -> allowed
    src9 = tmp_path / "src9"
    tgt9 = tmp_path / "tgt9"
    _write_files(src9, {"keep.json": "k"})
    _write_files(tgt9, {"keep.json": "k", **{f"old{i}.json": "o" for i in range(9)}})
    res9 = MCRU({"source": str(src9), "target": str(tgt9)}).run()
    assert len(res9["removed"]) == 9
    assert res9["blocked"] is None

    # 10 removals out of 20 (exactly 50%): allowed
    src_half = tmp_path / "src_half"
    tgt_half = tmp_path / "tgt_half"
    _write_files(src_half, {f"keep{i}.json": "k" for i in range(10)})
    _write_files(tgt_half, {
        **{f"keep{i}.json": "k" for i in range(10)},
        **{f"old{i}.json": "o" for i in range(10)},
    })
    res_half = MCRU({"source": str(src_half), "target": str(tgt_half)}).run()
    assert len(res_half["removed"]) == 10
    assert res_half["blocked"] is None

    # 10 removals out of 19 (>50%): blocked
    src_over = tmp_path / "src_over"
    tgt_over = tmp_path / "tgt_over"
    _write_files(src_over, {f"keep{i}.json": "k" for i in range(9)})
    _write_files(tgt_over, {
        **{f"keep{i}.json": "k" for i in range(9)},
        **{f"old{i}.json": "o" for i in range(10)},
    })
    before_called = []
    with pytest.raises(SyncBlocked) as caught:
        MCRU({"source": str(src_over), "target": str(tgt_over)}).run(
            before_write=lambda: before_called.append(True)
        )
    assert caught.value.code == "mass_removal"
    assert caught.value.results["blocked"]["code"] == "mass_removal"
    assert len(caught.value.results["removed"]) == 10
    assert before_called == []
    assert (tgt_over / "old0.json").exists()

    # 11 removals out of 20 (>50%): blocked on dry run, returns full plan
    src11 = tmp_path / "src11"
    tgt11 = tmp_path / "tgt11"
    _write_files(src11, {f"keep{i}.json": "k" for i in range(9)})
    _write_files(tgt11, {
        **{f"keep{i}.json": "k" for i in range(9)},
        **{f"old{i}.json": "o" for i in range(11)},
    })
    res11 = MCRU({"source": str(src11), "target": str(tgt11)}, dry_run=True).run()
    assert res11["blocked"]["code"] == "mass_removal"
    assert len(res11["removed"]) == 11


def test_mass_add_boundaries(tmp_path):
    # 99 adds with 50 target files: under 100-file floor -> allowed
    src99 = tmp_path / "src99"
    tgt99 = tmp_path / "tgt99"
    _write_files(src99, {
        **{f"same{i}.json": "s" for i in range(50)},
        **{f"new{i}.json": "n" for i in range(99)},
    })
    _write_files(tgt99, {f"same{i}.json": "s" for i in range(50)})
    res99 = MCRU({"source": str(src99), "target": str(tgt99)}).run()
    assert len(res99["added"]) == 99
    assert res99["blocked"] is None

    # 100 adds with 100 target files (equal, not greater): allowed
    src_eq = tmp_path / "src_eq"
    tgt_eq = tmp_path / "tgt_eq"
    _write_files(src_eq, {
        **{f"same{i}.json": "s" for i in range(100)},
        **{f"new{i}.json": "n" for i in range(100)},
    })
    _write_files(tgt_eq, {f"same{i}.json": "s" for i in range(100)})
    res_eq = MCRU({"source": str(src_eq), "target": str(tgt_eq)}).run()
    assert len(res_eq["added"]) == 100
    assert res_eq["blocked"] is None

    # 100 adds with 99 target files (greater): blocked
    src_gt = tmp_path / "src_gt"
    tgt_gt = tmp_path / "tgt_gt"
    _write_files(src_gt, {
        **{f"same{i}.json": "s" for i in range(99)},
        **{f"new{i}.json": "n" for i in range(100)},
    })
    _write_files(tgt_gt, {f"same{i}.json": "s" for i in range(99)})
    with pytest.raises(SyncBlocked) as caught:
        MCRU({"source": str(src_gt), "target": str(tgt_gt)}).run()
    assert caught.value.code == "mass_add"
    assert len(caught.value.results["added"]) == 100
    assert not (tgt_gt / "new0.json").exists()

    # 100 adds with 0 target files (initial seed): allowed
    src_init = tmp_path / "src_init"
    tgt_init = tmp_path / "tgt_init"
    _write_files(src_init, {f"new{i}.json": "n" for i in range(100)})
    tgt_init.mkdir()
    res_init = MCRU({"source": str(src_init), "target": str(tgt_init)}).run()
    assert len(res_init["added"]) == 100


def test_empty_source_and_protected_only(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    src.mkdir()
    _write_files(tgt, {"a.json": "1"})

    with pytest.raises(SyncBlocked) as caught:
        MCRU({"source": str(src), "target": str(tgt)}).run()
    assert caught.value.code == "empty_source"
    assert (tgt / "a.json").exists()

    # If every target file is protected, removable count is 0 -> allowed
    res = MCRU({
        "source": str(src),
        "target": str(tgt),
        "protected_files": ["a.json"],
    }).run()
    assert res["blocked"] is None
    assert res["removed"] == []
    assert res["protected"] == ["a.json"]
    assert (tgt / "a.json").exists()


def test_empty_category_rule_and_categories_metadata(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"a/item.json": "1"})
    (src / "b").mkdir(parents=True)
    _write_files(tgt, {"a/item.json": "1", "b/old.json": "2"})

    cfg = {"source": str(src), "target": str(tgt), "mapping": _mapping_cfg()}
    with pytest.raises(SyncBlocked) as caught:
        MCRU(cfg).run()
    assert caught.value.code == "empty_category"
    assert caught.value.results["categories"] == [
        {"name": "a", "source_files": 1, "target_files": 1},
        {"name": "b", "source_files": 0, "target_files": 1},
    ]
    assert (tgt / "b/old.json").exists()

    # Protecting the only file in category b leaves 0 removable files -> allowed
    cfg_prot = dict(cfg, protected_files=["b/old.json"])
    res = MCRU(cfg_prot).run()
    assert res["blocked"] is None
    assert res["protected"] == ["b/old.json"]
    assert (tgt / "b/old.json").exists()


def test_approval_exact_over_and_exceeded(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    src.mkdir()
    _write_files(tgt, {f"f{i}.json": "x" for i in range(3)})

    # N-1 fails with approval_exceeded
    with pytest.raises(SyncBlocked) as caught:
        MCRU({"source": str(src), "target": str(tgt)}).run(approve_removals=2)
    assert caught.value.code == "approval_exceeded"
    assert (tgt / "f0.json").exists()

    # N succeeds (exact)
    res = MCRU({"source": str(src), "target": str(tgt)}).run(approve_removals=3)
    assert len(res["removed"]) == 3

    # N+1 succeeds (higher)
    _write_files(tgt, {f"f{i}.json": "x" for i in range(3)})
    res2 = MCRU({"source": str(src), "target": str(tgt)}).run(approve_removals=4)
    assert len(res2["removed"]) == 3

    # Approval exceeded even when no other rule fires (only 2 removals, limit 1)
    src2 = tmp_path / "src2"
    tgt2 = tmp_path / "tgt2"
    _write_files(src2, {"keep.json": "k"})
    _write_files(tgt2, {"keep.json": "k", "r1.json": "1", "r2.json": "2"})
    with pytest.raises(SyncBlocked) as caught2:
        MCRU({"source": str(src2), "target": str(tgt2)}).run(approve_removals=1)
    assert caught2.value.code == "approval_exceeded"
    assert (tgt2 / "r1.json").exists()

    # Same for approve_adds when no mass_add rule fires
    _write_files(src2, {"keep.json": "k", "n1.json": "1", "n2.json": "2"})
    _write_files(tgt2, {"keep.json": "k"})
    with pytest.raises(SyncBlocked) as caught3:
        MCRU({"source": str(src2), "target": str(tgt2)}).run(approve_adds=1)
    assert caught3.value.code == "approval_exceeded"
    assert not (tgt2 / "n1.json").exists()


def test_before_write_failure_writes_nothing_and_no_rescan(tmp_path, monkeypatch):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"new.json": "new"})
    _write_files(tgt, {"old.json": "old"})

    def boom():
        raise RuntimeError("backup boom")

    with pytest.raises(RuntimeError, match="backup boom"):
        MCRU({"source": str(src), "target": str(tgt)}).run(before_write=boom)
    assert not (tgt / "new.json").exists()
    assert (tgt / "old.json").exists()

    # Verify _apply_plan does not call _scan or _scan_all_dirs
    syncer = MCRU({"source": str(src), "target": str(tgt)})
    original_scan = syncer._scan
    original_scan_dirs = syncer._scan_all_dirs
    scan_calls = []

    def tracking_scan(folder, **kwargs):
        scan_calls.append(("scan", folder))
        return original_scan(folder, **kwargs)

    def tracking_scan_dirs(folder, **kwargs):
        scan_calls.append(("dirs", folder))
        return original_scan_dirs(folder, **kwargs)

    monkeypatch.setattr(syncer, "_scan", tracking_scan)
    monkeypatch.setattr(syncer, "_scan_all_dirs", tracking_scan_dirs)

    def assert_no_more_scans():
        scan_calls.clear()

    syncer.run(before_write=assert_no_more_scans)
    assert scan_calls == []


# ──────────────────────────────────────────────
# Protected files (engine + config)
# ──────────────────────────────────────────────


def test_protected_files_default_and_mapped(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {
        "keep_upd.json": "source-version",
        "new_prot.json": "added-prot",
        "same.json": "same",
        "normal.json": "normal",
    })
    _write_files(tgt, {
        "keep_upd.json": "target-version",
        "nested/keep_rm.json": "preserve-me",
        "same.json": "same",
    })
    res = MCRU({
        "source": str(src),
        "target": str(tgt),
        "protected_files": ["keep_upd.json", "nested/keep_rm.json", "new_prot.json", "same.json"],
    }).run()

    assert (tgt / "keep_upd.json").read_text(encoding="utf-8") == "target-version"
    assert (tgt / "nested/keep_rm.json").read_text(encoding="utf-8") == "preserve-me"
    assert (tgt / "new_prot.json").read_text(encoding="utf-8") == "added-prot"
    assert (tgt / "nested").is_dir()
    assert "nested" not in res["dirs_removed"]
    assert "new_prot.json" in res["added"]
    assert set(res["protected"]) == {"keep_upd.json", "nested/keep_rm.json"}

    # Mapped run preserves protected files from removal and overwrite
    msrc = tmp_path / "msrc"
    mtgt = tmp_path / "mtgt"
    _write_files(msrc, {"a/upd.json": "src-new", "a/add.json": "src-add"})
    _write_files(mtgt, {"a/upd.json": "tgt-old", "a/rm.json": "tgt-keep"})
    mres = MCRU({
        "source": str(msrc),
        "target": str(mtgt),
        "mapping": _mapping_cfg(source_roots={"a": ["a"]}, target_roots={"a": "a"}, category_map={"a": "a"}),
        "protected_files": ["a/upd.json", "a/rm.json"],
    }).run()
    assert (mtgt / "a/upd.json").read_text(encoding="utf-8") == "tgt-old"
    assert (mtgt / "a/rm.json").read_text(encoding="utf-8") == "tgt-keep"
    assert (mtgt / "a/add.json").read_text(encoding="utf-8") == "src-add"
    assert set(mres["protected"]) == {"a/upd.json", "a/rm.json"}


def test_config_protected_files_validation_persistence_and_union(tmp_path, monkeypatch):
    cfg_dir = tmp_path / ".mcru"
    monkeypatch.setattr(config_module, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", cfg_dir / "profiles.json")
    monkeypatch.setattr(config_module, "SUITES_FILE", cfg_dir / "suites.json")
    monkeypatch.setattr(config_module, "DEFAULT_MAPPING_FILE", cfg_dir / "mapping-presets.json")

    with pytest.raises(ValueError):
        normalize_protected_path("../escape.txt")
    with pytest.raises(ValueError):
        normalize_protected_path("/abs/path.txt")
    with pytest.raises(ValueError):
        normalize_protected_path("C:\\win\\abs.txt")
    assert normalize_protected_path(".\\sub\\file.json") == "sub/file.json"

    parent_tgt = tmp_path / "parent"
    child_tgt = parent_tgt / "child"
    src = tmp_path / "src"
    src.mkdir()
    child_tgt.mkdir(parents=True)

    cm = ConfigManager()
    cm.add_profile("parent-prof", str(src), str(parent_tgt), [])
    cm.update_profile_field("parent-prof", "add-protect", "child/secret.json")
    cm.update_profile_field("parent-prof", "add-protect", "other.json")

    cm.add_profile("child-prof", str(src), str(child_tgt), [])
    cm.update_profile_field("child-prof", "add-protect", "local.json")

    # add_profile / profile update over existing name keeps protected_files
    cm.add_profile("parent-prof", str(src), str(parent_tgt), [], description="updated")
    assert cm.get_profile("parent-prof")["protected_files"] == ["child/secret.json", "other.json"]

    # Union rebased to child_tgt contains child's local.json and parent's child/secret.json (rebased)
    child_union = cm.get_protected_files_for_target(child_tgt)
    assert set(child_union) == {"local.json", "secret.json"}

    # Union rebased to parent_tgt contains parent's entries plus child/local.json
    parent_union = cm.get_protected_files_for_target(parent_tgt)
    assert set(parent_union) == {"child/local.json", "child/secret.json", "other.json"}

    # Extra paths (running profile override) included
    override_tgt = tmp_path / "override"
    override_tgt.mkdir()
    override_union = collect_protected_files(override_tgt, cm.profiles, extra_paths=["custom.txt"])
    assert override_union == ["custom.txt"]


# ──────────────────────────────────────────────
# CLI + Reporter
# ──────────────────────────────────────────────


def test_cli_guard_protected_and_suite(tmp_path, monkeypatch):
    cfg_dir = tmp_path / ".mcru"
    monkeypatch.setattr(config_module, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", cfg_dir / "profiles.json")
    monkeypatch.setattr(config_module, "SUITES_FILE", cfg_dir / "suites.json")
    monkeypatch.setattr(config_module, "DEFAULT_MAPPING_FILE", cfg_dir / "mapping-presets.json")
    monkeypatch.setattr(config_module, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    import reporter as reporter_module
    monkeypatch.setattr(reporter_module, "REPORTS_DIR", cfg_dir / "reports")
    import backup as backup_module
    monkeypatch.setattr(backup_module, "BACKUPS_DIR", cfg_dir / "backups")
    monkeypatch.setattr(backup_module, "BACKUPS_REGISTRY", cfg_dir / "backups.json")

    runner = CliRunner()
    src_empty = tmp_path / "src_empty"
    tgt_blocked = tmp_path / "tgt_blocked"
    src_ok = tmp_path / "src_ok"
    tgt_ok = tmp_path / "tgt_ok"
    src_empty.mkdir()
    _write_files(tgt_blocked, {"keep.json": "k", "drop.json": "d"})
    _write_files(src_ok, {"a.json": "1"})
    tgt_ok.mkdir()

    assert runner.invoke(cli_module.cli, ["profile", "add", "blocked-p", str(src_empty), str(tgt_blocked)]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["profile", "add", "ok-p", str(src_ok), str(tgt_ok)]).exit_code == 0

    # profile set --protect / --unprotect & show
    res_set = runner.invoke(cli_module.cli, ["profile", "set", "blocked-p", "--protect", "keep.json"])
    assert res_set.exit_code == 0
    res_show = runner.invoke(cli_module.cli, ["profile", "show", "blocked-p"])
    assert "keep.json" in res_show.output

    # Blocked live run exits 4, creates no backup, leaves target untouched
    res_run = runner.invoke(cli_module.cli, ["run", "blocked-p"])
    assert res_run.exit_code == 4
    assert "BLOCKED" in res_run.output
    assert BackupManager().list_backups() == []
    assert (tgt_blocked / "keep.json").exists()
    assert (tgt_blocked / "drop.json").exists()

    # Blocked dry run exits 0 and marks BLOCKED
    res_dry = runner.invoke(cli_module.cli, ["run", "blocked-p", "--dry-run", "--no-report"])
    assert res_dry.exit_code == 0
    assert "BLOCKED" in res_dry.output

    # quick blocked exits 4 and honours protected files from saved profiles
    res_quick = runner.invoke(cli_module.cli, ["quick", str(src_empty), str(tgt_blocked)])
    assert res_quick.exit_code == 4
    assert "keep.json" in res_quick.output

    # quick approved deletes drop.json but preserves protected keep.json
    res_quick_ok = runner.invoke(cli_module.cli, ["quick", str(src_empty), str(tgt_blocked), "--allow-removals", "1"])
    assert res_quick_ok.exit_code == 0
    assert (tgt_blocked / "keep.json").exists()
    assert not (tgt_blocked / "drop.json").exists()

    # Suite: --allow-removals is usage error (exit 2)
    assert runner.invoke(cli_module.cli, ["suite", "add", "s1"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["suite", "add-profile", "s1", "blocked-p"]).exit_code == 0
    assert runner.invoke(cli_module.cli, ["suite", "add-profile", "s1", "ok-p"]).exit_code == 0
    res_suite_flag = runner.invoke(cli_module.cli, ["run", "s1", "--allow-removals", "1"])
    assert res_suite_flag.exit_code == 2

    # Suite skips blocked member and runs the other
    _write_files(tgt_blocked, {"drop2.json": "d2"})
    res_suite = runner.invoke(cli_module.cli, ["run", "s1", "--no-backup"])
    assert "blocked-p" in res_suite.output
    assert "BLOCKED" in res_suite.output
    assert (tgt_ok / "a.json").exists()
    assert (tgt_blocked / "drop2.json").exists()

    # profile set --unprotect removes entry
    assert runner.invoke(cli_module.cli, ["profile", "set", "blocked-p", "--unprotect", "keep.json"]).exit_code == 0
    assert ConfigManager().get_profile("blocked-p")["protected_files"] == []


def test_reporter_outputs_blocked_and_protected(tmp_path, monkeypatch):
    import reporter as reporter_module
    monkeypatch.setattr(reporter_module, "REPORTS_DIR", tmp_path / "reports")

    results = {
        "added": [], "updated": [], "removed": ["old.json"], "unchanged": [],
        "dirs_added": [], "dirs_removed": [], "errors": [],
        "protected": ["keep.json"],
        "categories": [],
        "blocked": {"code": "empty_source", "message": "Source has 0 files."},
    }
    cfg = {"source": "s", "target": "t", "parsers": []}
    rep = Reporter("p", cfg, results, dry_run=True, outcome="blocked")
    report_path = Path(rep.save_report())
    text = report_path.read_text(encoding="utf-8")
    assert "Blocked  : empty_source: Source has 0 files." in text
    assert "Protected (1):" in text
    assert "keep.json" in text

    srep = SuiteReporter("suite", [("p", cfg, results)], dry_run=True, outcome="blocked")
    sreport_path = Path(srep.save_report())
    stext = sreport_path.read_text(encoding="utf-8")
    assert "Blocked  : empty_source: Source has 0 files." in stext
    assert "Protected (1):" in stext
    assert "keep.json" in stext


# ──────────────────────────────────────────────
# TUI modal and screen integration
# ──────────────────────────────────────────────


def test_tui_run_blocked_modal_approve_and_cancel():
    async def run_case(action: str):
        outcome = []

        class _TestApp(App):
            def on_mount(self):
                self.push_screen(
                    RunBlockedModal("removals", 10, "Planned removals (10)."),
                    lambda val: outcome.append(val),
                )

        async with _TestApp().run_test() as pilot:
            await pilot.pause()
            inp = pilot.app.screen.query_one("#approval-count", Input)
            if action == "approve":
                inp.value = "10"
                await pilot.click("#approve-btn")
            elif action == "cancel_btn":
                await pilot.click("#cancel-btn")
            elif action == "escape":
                await pilot.press("escape")
            elif action == "non_number":
                inp.value = "abc"
                await pilot.click("#approve-btn")
            elif action == "empty":
                inp.value = ""
                await pilot.click("#approve-btn")
            elif action == "enter_outside":
                inp.value = "10"
                pilot.app.screen.query_one("#cancel-btn", Button).focus()
                await pilot.press("enter")
            await pilot.pause()
        return outcome

    assert asyncio.run(run_case("approve")) == [10]
    assert asyncio.run(run_case("cancel_btn")) == [None]
    assert asyncio.run(run_case("escape")) == [None]
    assert asyncio.run(run_case("non_number")) == [None]
    assert asyncio.run(run_case("empty")) == [None]
    assert asyncio.run(run_case("enter_outside")) == [None]


def test_tui_blocked_modal_reruns_cancels_and_ignores_stale(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    src.mkdir()
    _write_files(tgt, {"f.json": "1"})

    class _Cfg:
        def list_profiles(self):
            return [{"name": "p1", "source": str(src), "target": str(tgt), "parsers": []}]

        def list_suites(self):
            return []

        def get_profile(self, name):
            return {"name": name, "source": str(src), "target": str(tgt), "parsers": [], "protected_files": []}

        def get_protected_files_for_target(self, target, extra_paths=None):
            return list(extra_paths or [])

    async def exercise(mode: str):
        screen = RunProfileScreen(_Cfg())
        started = []
        screen._start_profile_run = lambda name, approve_removals=None, approve_adds=None: started.append(
            (name, approve_removals, approve_adds)
        )

        class _TestApp(App):
            def on_mount(self):
                self.push_screen(screen)

        async with _TestApp().run_test() as pilot:
            await pilot.pause()
            run_id = screen._next_run_id()
            blocked = SyncBlocked(
                "empty_source",
                "Source has 0 files. To approve, re-run with --allow-removals 1.",
                {"removed": ["f.json"], "added": [], "blocked": {"code": "empty_source", "message": "Source has 0 files."}},
            )
            screen._on_profile_complete(
                run_id, "p1", {"source": str(src), "target": str(tgt)},
                {"dry_run": False, "backup": False, "changelog": False},
                None, blocked.results, blocked,
            )
            await pilot.pause()
            assert isinstance(pilot.app.screen, RunBlockedModal)

            if mode == "approve":
                pilot.app.screen.query_one("#approval-count", Input).value = "1"
                await pilot.click("#approve-btn")
                await pilot.pause()
                assert started == [("p1", 1, None)]
            elif mode == "lower":
                pilot.app.screen.query_one("#approval-count", Input).value = "0"
                await pilot.click("#approve-btn")
                await pilot.pause()
                assert started == []
                assert "blocked" in str(screen._status_bar.render()).lower()
            elif mode == "stale":
                # Advance run_id before dismissing the modal so the callback is stale
                screen._next_run_id()
                pilot.app.screen.query_one("#approval-count", Input).value = "1"
                await pilot.click("#approve-btn")
                await pilot.pause()
                assert started == []

    asyncio.run(exercise("approve"))
    asyncio.run(exercise("lower"))
    asyncio.run(exercise("stale"))


def test_tui_suite_skips_blocked_member(tmp_path, monkeypatch):
    src_empty = tmp_path / "src_empty"
    tgt_blocked = tmp_path / "tgt_blocked"
    src_ok = tmp_path / "src_ok"
    tgt_ok = tmp_path / "tgt_ok"
    src_empty.mkdir()
    _write_files(tgt_blocked, {"drop.json": "1"})
    _write_files(src_ok, {"add.json": "2"})
    tgt_ok.mkdir()

    class _Cfg:
        def list_profiles(self):
            return []

        def list_suites(self):
            return []

        def get_protected_files_for_target(self, target, extra_paths=None):
            return list(extra_paths or [])

    screen = RunProfileScreen(_Cfg())
    screen._run_id = 1
    captured = []
    screen._dispatch_to_app = lambda cb, *args: captured.append((cb, args))

    configs = {
        "blocked": {"source": str(src_empty), "target": str(tgt_blocked), "parsers": [], "protected_files": []},
        "ok": {"source": str(src_ok), "target": str(tgt_ok), "parsers": [], "protected_files": []},
    }
    monkeypatch.setattr(
        run_profile_module,
        "SuiteReporter",
        type("_SR", (), {"__init__": lambda self, *a, **kw: None, "save_report": lambda self: None}),
    )
    screen._run_suite_worker(
        1,
        "s",
        {"profiles": ["blocked", "ok"]},
        {"dry_run": False, "backup": False, "changelog": False},
        threading.Event(),
        prepared_configs=configs,
    )
    complete_calls = [(cb, args) for cb, args in captured if cb == screen._on_suite_complete]
    assert len(complete_calls) == 1
    _cb, args = complete_calls[0]
    _run_id, _suite_name, _opts, runs, skipped, *_rest = args
    assert [name for name, _, _ in runs] == ["ok"]
    assert skipped and skipped[0][0] == "blocked"
    assert "BLOCKED" in skipped[0][1]
    assert (tgt_ok / "add.json").exists()
    assert (tgt_blocked / "drop.json").exists()
