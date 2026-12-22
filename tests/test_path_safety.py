"""Tests for P2 path safety: target root validation, strict walks, case handling, .git exclusion, and CRLF."""

import os
import sys
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner

import backup as backup_module
import cli as cli_module
import config as config_module
import reporter as reporter_module
import syncer as syncer_module
from backup import BackupManager
from syncer import MCRU, SyncBlocked


def _write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")


# ──────────────────────────────────────────────
# 1. target_roots and destination path validation
# ──────────────────────────────────────────────


@pytest.mark.parametrize("bad_root", ["../escape", "sub/../../escape", "/abs", "\\rooted", "C:\\win", "C:drive_rel"])
def test_unsafe_target_root_blocked_in_live_and_dry_run(tmp_path, monkeypatch, bad_root):
    cfg_dir = tmp_path / ".mcru"
    monkeypatch.setattr(config_module, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", cfg_dir / "profiles.json")
    monkeypatch.setattr(config_module, "SUITES_FILE", cfg_dir / "suites.json")
    monkeypatch.setattr(config_module, "DEFAULT_MAPPING_FILE", cfg_dir / "mapping-presets.json")
    monkeypatch.setattr(config_module, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(reporter_module, "REPORTS_DIR", cfg_dir / "reports")

    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"a/item.json": "1"})
    tgt.mkdir()

    cfg = {
        "source": str(src),
        "target": str(tgt),
        "mapping": {
            "source_roots": {"a": ["a"]},
            "target_roots": {"a": bad_root},
            "category_map": {"a": "a"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},
        },
    }

    # Blocked even with huge approval counts and in dry run
    for dry_run in (False, True):
        with pytest.raises(SyncBlocked) as caught:
            MCRU(cfg, dry_run=dry_run).run(approve_removals=999999, approve_adds=999999)
        assert caught.value.code == "unsafe_target_root"

    # CLI exits 4 in dry run too
    cfg_dir.mkdir(parents=True, exist_ok=True)
    import json
    (cfg_dir / "mapping-presets.json").write_text(json.dumps({"presets": {"bad": cfg["mapping"]}}), encoding="utf-8")
    runner = CliRunner()
    res = runner.invoke(cli_module.cli, ["quick", str(src), str(tgt), "--mapping", "bad", "--dry-run"])
    assert res.exit_code == 4
    assert "unsafe_target_root" in res.output


def test_unsafe_destination_path_blocked(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    with pytest.raises(SyncBlocked) as caught:
        syncer_module._validate_relative_target_path("../outside.json", target, "destination path")
    assert caught.value.code == "unsafe_target_root"


# ──────────────────────────────────────────────
# 2. Strict walk (unreadable source / target)
# ──────────────────────────────────────────────


def test_unreadable_source_raises_unreadable_source_default_and_mapping(tmp_path, monkeypatch):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"a/item.json": "1"})
    _write_files(tgt, {"a/keep.json": "keep"})

    def failing_walk(folder, onerror=None, **_kwargs):
        if Path(folder).resolve() == src.resolve() or str(src.resolve()) in str(Path(folder).resolve()):
            if onerror:
                onerror(PermissionError("access denied"))
        return iter([])

    monkeypatch.setattr(os, "walk", failing_walk)

    for dry_run in (False, True):
        with pytest.raises(SyncBlocked) as caught:
            MCRU({"source": str(src), "target": str(tgt)}, dry_run=dry_run).run(
                approve_removals=999999, approve_adds=999999
            )
        assert caught.value.code == "unreadable_source"

    mapping_cfg = {
        "source": str(src),
        "target": str(tgt),
        "mapping": {
            "source_roots": {"a": ["a"]},
            "target_roots": {"a": "a"},
            "category_map": {"a": "a"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},
        },
    }
    with pytest.raises(SyncBlocked) as caught_map:
        MCRU(mapping_cfg, dry_run=False).run(approve_removals=999999)
    assert caught_map.value.code == "unreadable_source"
    assert (tgt / "a/keep.json").exists()


def test_unreadable_target_fails_run(tmp_path, monkeypatch):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"item.json": "1"})
    tgt.mkdir()

    real_walk = os.walk

    def failing_walk(folder, onerror=None, **kwargs):
        if Path(folder).resolve() == tgt.resolve():
            if onerror:
                onerror(PermissionError("target unreadable"))
        return real_walk(folder, onerror=onerror, **kwargs)

    monkeypatch.setattr(os, "walk", failing_walk)
    with pytest.raises(OSError, match="target unreadable"):
        MCRU({"source": str(src), "target": str(tgt)}).run()


# ──────────────────────────────────────────────
# 3. Design-note destructive scenarios
# ──────────────────────────────────────────────


def test_mapping_matches_zero_files_is_blocked(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    src.mkdir()
    _write_files(tgt, {"a/keep.json": "1"})
    cfg = {
        "source": str(src),
        "target": str(tgt),
        "mapping": {
            "source_roots": {"a": ["nonexistent/*"]},
            "target_roots": {"a": "a"},
            "category_map": {"a": "a"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},
        },
    }
    with pytest.raises(SyncBlocked) as caught:
        MCRU(cfg).run()
    assert caught.value.code in ("empty_source", "empty_category")
    assert (tgt / "a/keep.json").exists()


def test_one_category_root_missing_and_partly_filled(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"cat_a/item.json": "1"})
    _write_files(tgt, {"cat_a/item.json": "1", "cat_b/old.json": "2"})
    cfg = {
        "source": str(src),
        "target": str(tgt),
        "mapping": {
            "source_roots": {"cat_a": ["cat_a"], "cat_b": ["cat_b"]},
            "target_roots": {"cat_a": "cat_a", "cat_b": "cat_b"},
            "category_map": {"cat_a": "cat_a", "cat_b": "cat_b"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},
        },
    }
    with pytest.raises(SyncBlocked) as caught:
        MCRU(cfg).run()
    assert caught.value.code == "empty_category"
    assert (tgt / "cat_b/old.json").exists()


def test_leftover_empty_forge_folder_without_conflict_rule_is_blocked(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    (src / "forge/src/main/resources/data/mod/recipe").mkdir(parents=True)
    _write_files(src, {"neoforge/src/main/resources/data/mod/recipe/cake.json": "new"})
    _write_files(tgt, {"forge_like/cake.json": "old"})
    cfg = {
        "source": str(src),
        "target": str(tgt),
        "mapping": {
            "source_roots": {
                "forge_like": {
                    "candidates": [
                        "forge/src/main/resources/data/*/recipe",
                        "neoforge/src/main/resources/data/*/recipe",
                    ]
                }
            },
            "target_roots": {"forge_like": "forge_like"},
            "category_map": {"forge_like": "forge_like"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},  # intentionally lacks error_if_multiple
        },
    }
    with pytest.raises(SyncBlocked) as caught:
        MCRU(cfg).run()
    assert caught.value.code == "empty_source"
    assert (tgt / "forge_like/cake.json").exists()


def test_empty_source_is_blocked(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    src.mkdir()
    _write_files(tgt, {"important.json": "keep"})
    with pytest.raises(SyncBlocked) as caught:
        MCRU({"source": str(src), "target": str(tgt)}).run()
    assert caught.value.code == "empty_source"
    assert (tgt / "important.json").exists()


def test_quick_on_mistyped_existing_target_is_blocked(tmp_path, monkeypatch):
    cfg_dir = tmp_path / ".mcru"
    monkeypatch.setattr(config_module, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", cfg_dir / "profiles.json")
    monkeypatch.setattr(config_module, "SUITES_FILE", cfg_dir / "suites.json")
    monkeypatch.setattr(config_module, "DEFAULT_MAPPING_FILE", cfg_dir / "mapping-presets.json")
    monkeypatch.setattr(config_module, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(reporter_module, "REPORTS_DIR", cfg_dir / "reports")

    src = tmp_path / "src"
    wrong_tgt = tmp_path / "wrong_tgt"
    _write_files(src, {"only.json": "1"})
    _write_files(wrong_tgt, {f"user_{i}.txt": "data" for i in range(12)})

    res = CliRunner().invoke(cli_module.cli, ["quick", str(src), str(wrong_tgt)])
    assert res.exit_code == 4
    assert "BLOCKED" in res.output
    assert (wrong_tgt / "user_0.txt").exists()


def test_backup_restore_leaves_added_files_while_guard_blocks_mass_add(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_module, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setattr(backup_module, "BACKUPS_REGISTRY", tmp_path / "backups.json")

    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {
        **{f"orig_{i}.json": "v1" for i in range(5)},
        **{f"mass_{i}.json": "new" for i in range(100)},
    })
    _write_files(tgt, {f"orig_{i}.json": "v1" for i in range(5)})

    bm = BackupManager()
    bid = bm.create_backup(str(tgt), "p")

    # Guard blocks the mass add
    with pytest.raises(SyncBlocked) as caught:
        MCRU({"source": str(src), "target": str(tgt)}).run()
    assert caught.value.code == "mass_add"

    # Even if a file was added later, restore leaves added files (documented behaviour)
    (tgt / "added_later.json").write_text("added", encoding="utf-8")
    (tgt / "orig_0.json").write_text("modified", encoding="utf-8")
    bm.restore_backup(bid)
    assert (tgt / "orig_0.json").read_text(encoding="utf-8") == "v1"
    assert (tgt / "added_later.json").read_text(encoding="utf-8") == "added"


# ──────────────────────────────────────────────
# 4. Case-insensitive comparisons on Windows
# ──────────────────────────────────────────────


@pytest.mark.skipif(os.name != "nt", reason="Case-insensitive filesystem semantics apply on Windows")
def test_windows_case_insensitive_sync_protection_and_empty_category(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {
        "Sub/File.json": "new-content",
        "Same/Data.json": "same",
    })
    _write_files(tgt, {
        "sub/file.json": "old-content",
        "same/data.json": "same",
        "changelog.md": "log",
        "Keep/Secret.json": "secret",
    })
    res = MCRU({
        "source": str(src),
        "target": str(tgt),
        "protected_files": ["keep/secret.json"],
    }).run()

    # Update keeps target's existing casing
    assert res["updated"] == ["sub/file.json"]
    assert res["unchanged"] == ["same/data.json"]
    assert set(res["protected"]) == {"changelog.md", "Keep/Secret.json"}
    assert (tgt / "sub/file.json").read_text(encoding="utf-8") == "new-content"
    assert (tgt / "changelog.md").exists()
    assert (tgt / "Keep/Secret.json").exists()
    assert (tgt / "Keep").is_dir()

    # empty_category matches target root case-insensitively
    msrc = tmp_path / "msrc"
    mtgt = tmp_path / "mtgt"
    _write_files(msrc, {"other/keep.json": "1"})
    _write_files(mtgt, {"other/keep.json": "1", "Data/item.json": "1"})
    mcfg = {
        "source": str(msrc),
        "target": str(mtgt),
        "mapping": {
            "source_roots": {"other": ["other"], "data": ["missing"]},
            "target_roots": {"other": "other", "data": "data"},
            "category_map": {"other": "other", "data": "data"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},
        },
    }
    with pytest.raises(SyncBlocked) as caught:
        MCRU(mcfg).run()
    assert caught.value.code == "empty_category"
    assert {"name": "data", "source_files": 0, "target_files": 1} in caught.value.results["categories"]


@pytest.mark.skipif(os.name != "nt", reason="Case-insensitive conflict check applies on Windows")
def test_windows_mapping_case_conflict_raises(tmp_path, monkeypatch):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"a/Foo.json": "1", "b/foo.json": "2"})
    tgt.mkdir()

    # Simulate two distinct source files colliding by case in target mapping
    cfg = {
        "source": str(src),
        "target": str(tgt),
        "mapping": {
            "source_roots": {"a": ["a"], "b": ["b"]},
            "target_roots": {"out": "out"},
            "category_map": {"a": "out", "b": "out"},
            "omit_globs": [],
            "target_protect_globs": [],
            "rules": {},
        },
    }
    with pytest.raises(ValueError, match="conflict"):
        MCRU(cfg).run()


# ──────────────────────────────────────────────
# 5. .git exclusion (syncer, quick, backup, restore)
# ──────────────────────────────────────────────


def test_git_excluded_from_sync_quick_backup_and_restore(tmp_path, monkeypatch):
    cfg_dir = tmp_path / ".mcru"
    monkeypatch.setattr(config_module, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", cfg_dir / "profiles.json")
    monkeypatch.setattr(config_module, "SUITES_FILE", cfg_dir / "suites.json")
    monkeypatch.setattr(config_module, "DEFAULT_MAPPING_FILE", cfg_dir / "mapping-presets.json")
    monkeypatch.setattr(config_module, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(reporter_module, "REPORTS_DIR", cfg_dir / "reports")
    monkeypatch.setattr(backup_module, "BACKUPS_DIR", cfg_dir / "backups")
    monkeypatch.setattr(backup_module, "BACKUPS_REGISTRY", cfg_dir / "backups.json")

    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {
        ".git/HEAD": "src-head",
        "sub/.git": "src-gitfile",
        "file.txt": "hello",
    })
    _write_files(tgt, {
        ".git/HEAD": "tgt-head",
        "sub/.git/config": "tgt-nested",
        "file.txt": "old",
    })

    res = CliRunner().invoke(cli_module.cli, ["quick", str(src), str(tgt)])
    assert res.exit_code == 0
    assert (tgt / "file.txt").read_text(encoding="utf-8") == "hello"
    assert (tgt / ".git/HEAD").read_text(encoding="utf-8") == "tgt-head"
    assert (tgt / "sub/.git/config").read_text(encoding="utf-8") == "tgt-nested"
    assert not (tgt / "sub/.git").is_file()

    # Backup never includes .git
    bm = BackupManager()
    bid = bm.create_backup(str(tgt), "repo")
    contents = [name for name, _ in bm.view_backup_contents(bid)]
    assert contents == ["file.txt"]

    # Restore never extracts .git even if a zip contains it
    zip_path = backup_module.BACKUPS_DIR / bm.get_backup(bid).filename
    with zipfile.ZipFile(zip_path, "a") as zf:
        zf.writestr(".git/HEAD", "malicious-head")
        zf.writestr("nested/.GIT/config", "malicious-config")
    restore_dir = tmp_path / "restore"
    restore_dir.mkdir()
    bm.restore_backup(bid, target_path=str(restore_dir))
    assert (restore_dir / "file.txt").exists()
    assert not (restore_dir / ".git").exists()
    assert not (restore_dir / "nested").exists()


def _make_junction(link_path: Path, target_path: Path) -> None:
    import subprocess
    link_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"mklink /J failed: {proc.stdout} {proc.stderr}"


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS directory junctions are Windows-only")
def test_target_junction_untouched_in_default_mapped_and_backup(tmp_path, monkeypatch):
    """F1: target junctions and their contents are never listed, deleted, or backed up."""
    outside = tmp_path / "outside"
    _write_files(outside, {"secret.txt": "keep-me", "nested/deep.txt": "keep-deep"})

    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {"keep.txt": "ok"})
    _write_files(tgt, {"keep.txt": "old"})

    junction = tgt / "wrapper" / "ext"
    _make_junction(junction, outside)
    try:
        # Default dry run lists nothing under junction and protects wrapper/ext
        dry_res = MCRU({"source": str(src), "target": str(tgt), "parsers": []}, dry_run=True).run()
        assert dry_res["removed"] == []
        assert dry_res["dirs_removed"] == []
        assert all("ext" not in p for p in dry_res["removed"] + dry_res["updated"] + dry_res["unchanged"])

        # Default live run does not delete or modify outside files
        live_res = MCRU({"source": str(src), "target": str(tgt), "parsers": []}, dry_run=False).run()
        assert live_res["removed"] == []
        assert live_res["dirs_removed"] == []
        assert (outside / "secret.txt").read_text(encoding="utf-8") == "keep-me"
        assert (outside / "nested/deep.txt").read_text(encoding="utf-8") == "keep-deep"
        assert (tgt / "wrapper").exists()

        # Mapped run also ignores the junction
        mapping = {
            "source_roots": {"docs": ["docs"]},
            "target_roots": {"docs": "mapped"},
            "category_map": {"docs": "docs"},
        }
        src_m = tmp_path / "src_m"
        tgt_m = tmp_path / "tgt_m"
        _write_files(src_m, {"docs/a.txt": "new"})
        _write_files(tgt_m, {"mapped/a.txt": "old"})
        junction_m = tgt_m / "mapped" / "sub" / "ext"
        _make_junction(junction_m, outside)
        try:
            m_dry = MCRU({"source": str(src_m), "target": str(tgt_m), "parsers": [], "mapping": mapping}, dry_run=True).run()
            assert m_dry["removed"] == []
            assert m_dry["dirs_removed"] == []
            m_live = MCRU({"source": str(src_m), "target": str(tgt_m), "parsers": [], "mapping": mapping}, dry_run=False).run()
            assert m_live["removed"] == []
            assert m_live["dirs_removed"] == []
            assert (outside / "secret.txt").read_text(encoding="utf-8") == "keep-me"
            assert (tgt_m / "mapped" / "sub").exists()
        finally:
            if junction_m.exists():
                os.rmdir(junction_m)

        # Backup zip does not contain files under the junction
        cfg_dir = tmp_path / ".mcru_junc"
        monkeypatch.setattr(backup_module, "BACKUPS_DIR", cfg_dir / "backups")
        monkeypatch.setattr(backup_module, "BACKUPS_REGISTRY", cfg_dir / "backups.json")
        bm = BackupManager()
        bid = bm.create_backup(str(tgt), "junc_prof")
        contents = [name for name, _ in bm.view_backup_contents(bid)]
        assert contents == ["keep.txt"]

        # Same-named source folder writing through the target junction is still blocked
        src_clash = tmp_path / "src_clash"
        _write_files(src_clash, {"wrapper/ext/secret.txt": "overwrite"})
        with pytest.raises(SyncBlocked) as exc_info:
            MCRU({"source": str(src_clash), "target": str(tgt), "parsers": []}, dry_run=True).run()
        assert exc_info.value.code == "unsafe_target_root"
        assert (outside / "secret.txt").read_text(encoding="utf-8") == "keep-me"
    finally:
        if junction.exists():
            os.rmdir(junction)


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS directory junctions are Windows-only")
def test_is_dir_link_or_junction_fallback_without_os_path_isjunction(tmp_path, monkeypatch):
    """F1: Python 3.10/3.11 fallback detects NTFS junctions via st_reparse_tag."""
    outside = tmp_path / "outside_fb"
    outside.mkdir()
    plain = tmp_path / "plain_fb"
    plain.mkdir()
    junction = tmp_path / "junction_fb"
    _make_junction(junction, outside)
    try:
        monkeypatch.setattr(os.path, "isjunction", None, raising=False)
        assert syncer_module._is_dir_link_or_junction(junction) is True
        assert syncer_module._is_dir_link_or_junction(plain) is False
    finally:
        if junction.exists():
            os.rmdir(junction)


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS directory junctions are Windows-only")
def test_empty_source_dir_through_target_junction_is_blocked_and_inside_junction_not_drift(tmp_path):
    """R2-F1: empty source dirs matching an escaping target junction raise unsafe_target_root;
    an in-target junction does not report endless dirs_added drift."""
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    src = tmp_path / "src_empty_j"
    tgt = tmp_path / "tgt_empty_j"
    (src / "sub" / "empty_child").mkdir(parents=True)
    tgt.mkdir()
    junction = tgt / "sub"
    _make_junction(junction, outside)
    try:
        for dry_run in (True, False):
            with pytest.raises(SyncBlocked) as exc_info:
                MCRU({"source": str(src), "target": str(tgt), "parsers": []}, dry_run=dry_run).run()
            assert exc_info.value.code == "unsafe_target_root"
        assert not (outside / "empty_child").exists()
    finally:
        if junction.exists():
            os.rmdir(junction)

    # Junction resolving inside target must not report endless dirs_added drift
    src_in = tmp_path / "src_in_j"
    tgt_in = tmp_path / "tgt_in_j"
    (src_in / "link_dir").mkdir(parents=True)
    (tgt_in / "real_dir").mkdir(parents=True)
    junction_in = tgt_in / "link_dir"
    _make_junction(junction_in, tgt_in / "real_dir")
    try:
        res = MCRU({"source": str(src_in), "target": str(tgt_in), "parsers": []}, dry_run=True).run()
        assert res["dirs_added"] == []
    finally:
        if junction_in.exists():
            os.rmdir(junction_in)



# ──────────────────────────────────────────────
# 6. Line endings (D2)
# ──────────────────────────────────────────────


def test_crlf_text_in_sync_and_binary_crlf_is_update(tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    _write_files(src, {
        "text.json": b"line1\r\nline2\r\n",
        "lone_cr.txt": b"line1\rline2\n",
        "binary.dat": b"a\x00b\r\nc",
    })
    _write_files(tgt, {
        "text.json": b"line1\nline2\n",
        "lone_cr.txt": b"line1\nline2\n",
        "binary.dat": b"a\x00b\nc",
    })

    res = MCRU({"source": str(src), "target": str(tgt)}).run()
    assert "text.json" in res["unchanged"]
    assert "text.json" not in res["updated"]
    # Lone \r is left alone, so it differs from \n
    assert "lone_cr.txt" in res["updated"]
    # Binary file (NUL byte) is NOT normalized, so CRLF vs LF is an update
    assert "binary.dat" in res["updated"]
    # Copied bytes are never modified
    assert (tgt / "text.json").read_bytes() == b"line1\nline2\n"
    assert (tgt / "binary.dat").read_bytes() == b"a\x00b\r\nc"
