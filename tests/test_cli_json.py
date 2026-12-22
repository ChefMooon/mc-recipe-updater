"""Tests for P5 --json output on `mcru run` and `mcru quick`."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

import cli as cli_module

TOP_LEVEL_KEYS = {
    "schema_version",
    "command",
    "name",
    "dry_run",
    "outcome",
    "exit_code",
    "error",
    "counts",
    "members",
}

COUNT_KEYS = {
    "added",
    "updated",
    "removed",
    "unchanged",
    "protected",
    "dirs_added",
    "dirs_removed",
    "errors",
}

MEMBER_KEYS = {
    "name",
    "source",
    "target",
    "mapping",
    "outcome",
    "reason",
    "categories",
    "counts",
    "added",
    "updated",
    "removed",
    "dirs_added",
    "dirs_removed",
    "protected",
    "errors",
    "backup_id",
    "rollback",
}


def _env(home_dir: Path, encoding: str = "utf-8") -> dict[str, str]:
    env = os.environ.copy()
    env["USERPROFILE"] = str(home_dir)
    env["HOME"] = str(home_dir)
    env["PYTHONIOENCODING"] = encoding
    return env


def _run_cli_subprocess(home_dir: Path, *args: str, encoding: str = "utf-8", runner_code: str | None = None):
    code = runner_code or "import cli; cli.main()"
    proc = subprocess.run(
        [sys.executable, "-c", code, *args],
        env=_env(home_dir, encoding=encoding),
        capture_output=True,
        check=False,
    )
    return proc


def _parse_single_json(stdout_bytes: bytes) -> dict:
    text = stdout_bytes.decode("utf-8", errors="strict").strip()
    assert text, "expected JSON on stdout, got empty output"
    data = json.loads(text)
    assert isinstance(data, dict)
    assert set(data.keys()) == TOP_LEVEL_KEYS
    assert data["schema_version"] == 1
    assert set(data["counts"].keys()) == COUNT_KEYS
    for member in data["members"]:
        assert set(member.keys()) == MEMBER_KEYS
        assert set(member["counts"].keys()) == COUNT_KEYS
        assert set(member["rollback"].keys()) == {"complete", "recovery_path"}
    return data


def _make_pair(base: Path, name: str, src_files: dict[str, str], tgt_files: dict[str, str]):
    src = base / f"{name}_src"
    tgt = base / f"{name}_tgt"
    src.mkdir(parents=True, exist_ok=True)
    tgt.mkdir(parents=True, exist_ok=True)
    for rel, content in src_files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    for rel, content in tgt_files.items():
        p = tgt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return src, tgt


def _add_profile(home_dir: Path, name: str, src: Path, tgt: Path):
    proc = _run_cli_subprocess(home_dir, "profile", "add", name, str(src), str(tgt))
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace") + proc.stdout.decode("utf-8", errors="replace")


def test_subprocess_json_success_drift_and_in_sync(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    src, tgt = _make_pair(tmp_path, "sync", {"a.txt": "1"}, {"a.txt": "1"})
    _add_profile(home, "p_sync", src, tgt)

    # Dry run in sync -> outcome in_sync, exit 0
    proc = _run_cli_subprocess(home, "run", "p_sync", "--dry-run", "--check", "--no-report", "--json")
    data = _parse_single_json(proc.stdout)
    assert proc.returncode == 0
    assert data["exit_code"] == 0
    assert data["command"] == "run"
    assert data["name"] == "p_sync"
    assert data["dry_run"] is True
    assert data["outcome"] == "in_sync"
    assert data["error"] is None
    assert data["counts"]["unchanged"] == 1

    # Live run with nothing to do -> outcome in_sync
    proc_live_noop = _run_cli_subprocess(home, "run", "p_sync", "--no-backup", "--no-report", "--json")
    data_noop = _parse_single_json(proc_live_noop.stdout)
    assert proc_live_noop.returncode == 0
    assert data_noop["exit_code"] == 0
    assert data_noop["outcome"] == "in_sync"

    # Drift dry run with --check -> outcome drift, exit 3
    (src / "a.txt").write_text("2", encoding="utf-8")
    proc_drift = _run_cli_subprocess(home, "run", "p_sync", "--dry-run", "--check", "--no-report", "--json")
    data_drift = _parse_single_json(proc_drift.stdout)
    assert proc_drift.returncode == 3
    assert data_drift["exit_code"] == 3
    assert data_drift["outcome"] == "drift"
    assert data_drift["counts"]["updated"] == 1

    # Live apply -> outcome applied, exit 0
    proc_apply = _run_cli_subprocess(home, "run", "p_sync", "--no-backup", "--no-report", "--json")
    data_apply = _parse_single_json(proc_apply.stdout)
    assert proc_apply.returncode == 0
    assert data_apply["exit_code"] == 0
    assert data_apply["outcome"] == "applied"
    assert data_apply["counts"]["updated"] == 1


def test_subprocess_json_blocked_live_and_dry_run(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    src, tgt = _make_pair(tmp_path, "blk", {}, {"a.txt": "1"})
    _add_profile(home, "p_blk", src, tgt)

    # Live blocked -> exit 4, outcome blocked
    proc = _run_cli_subprocess(home, "run", "p_blk", "--no-backup", "--no-report", "--json")
    data = _parse_single_json(proc.stdout)
    assert proc.returncode == 4
    assert data["exit_code"] == 4
    assert data["outcome"] == "blocked"
    assert data["error"]["code"] == "empty_source"
    assert data["members"][0]["outcome"] == "blocked"
    assert data["members"][0]["reason"]["code"] == "empty_source"

    # Dry run blocked without --check -> exit 0, outcome blocked
    proc_dry = _run_cli_subprocess(home, "run", "p_blk", "--dry-run", "--no-report", "--json")
    data_dry = _parse_single_json(proc_dry.stdout)
    assert proc_dry.returncode == 0
    assert data_dry["exit_code"] == 0
    assert data_dry["outcome"] == "blocked"

    # Dry run blocked with --check -> exit 4, outcome blocked
    proc_chk = _run_cli_subprocess(home, "run", "p_blk", "--dry-run", "--check", "--no-report", "--json")
    data_chk = _parse_single_json(proc_chk.stdout)
    assert proc_chk.returncode == 4
    assert data_chk["exit_code"] == 4
    assert data_chk["outcome"] == "blocked"


def test_subprocess_json_not_found_and_unknown_option(tmp_path):
    home = tmp_path / "home"
    home.mkdir()

    proc_nf = _run_cli_subprocess(home, "run", "no-such-profile", "--json")
    data_nf = _parse_single_json(proc_nf.stdout)
    assert proc_nf.returncode == 2
    assert data_nf["exit_code"] == 2
    assert data_nf["outcome"] == "failed"
    assert data_nf["error"]["code"] == "not_found"

    proc_unk = _run_cli_subprocess(home, "run", "no-such-profile", "--json", "--bogus-option")
    data_unk = _parse_single_json(proc_unk.stdout)
    assert proc_unk.returncode == 2
    assert data_unk["exit_code"] == 2
    assert data_unk["outcome"] == "failed"
    assert data_unk["error"]["code"] == "usage_error"


def test_subprocess_json_skipped_suite_member_and_suite_errors(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    src_ok, tgt_ok = _make_pair(tmp_path, "sok", {"a.txt": "1"}, {"a.txt": "1"})
    src_blk, tgt_blk = _make_pair(tmp_path, "sblk", {}, {"b.txt": "1"})
    _add_profile(home, "sok", src_ok, tgt_ok)
    _add_profile(home, "sblk", src_blk, tgt_blk)
    assert _run_cli_subprocess(home, "suite", "add", "s_mix").returncode == 0
    assert _run_cli_subprocess(home, "suite", "add-profile", "s_mix", "sok").returncode == 0
    assert _run_cli_subprocess(home, "suite", "add-profile", "s_mix", "sblk").returncode == 0

    proc_mix = _run_cli_subprocess(home, "run", "s_mix", "--no-backup", "--no-report", "--json")
    data_mix = _parse_single_json(proc_mix.stdout)
    assert proc_mix.returncode == 1
    assert data_mix["exit_code"] == 1
    assert data_mix["outcome"] == "partial"
    outcomes = {m["name"]: m["outcome"] for m in data_mix["members"]}
    assert outcomes == {"sok": "in_sync", "sblk": "skipped"}

    # --allow-removals on suite -> exit 2 JSON
    proc_allow = _run_cli_subprocess(home, "run", "s_mix", "--allow-removals", "1", "--json")
    data_allow = _parse_single_json(proc_allow.stdout)
    assert proc_allow.returncode == 2
    assert data_allow["exit_code"] == 2
    assert data_allow["error"]["code"] == "usage_error"

    # suite_override refusal -> exit 4 JSON
    proc_ovr = _run_cli_subprocess(home, "run", "s_mix", "--target", str(tgt_ok), "--json")
    data_ovr = _parse_single_json(proc_ovr.stdout)
    assert proc_ovr.returncode == 4
    assert data_ovr["exit_code"] == 4
    assert data_ovr["outcome"] == "blocked"
    assert data_ovr["error"]["code"] == "suite_override"


def test_subprocess_json_rollback_incomplete(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    src, tgt = _make_pair(tmp_path, "rb", {"a.txt": "2"}, {"a.txt": "1"})
    _add_profile(home, "p_rb", src, tgt)

    code = (
        "import cli; "
        "cli.MCRU.run = lambda self, **kw: {"
        "'added': [], 'updated': ['a.txt'], 'removed': [], 'unchanged': [], "
        "'protected': [], 'categories': [], 'dirs_added': [], 'dirs_removed': [], "
        "'errors': [('a.txt', 'boom')], 'rollback_complete': False, "
        "'recovery_path': 'C:/recovery', 'blocked': None}; "
        "cli.main()"
    )
    proc = _run_cli_subprocess(home, "run", "p_rb", "--no-backup", "--no-report", "--json", runner_code=code)
    data = _parse_single_json(proc.stdout)
    assert proc.returncode == 5
    assert data["exit_code"] == 5
    assert data["outcome"] == "partial"
    assert data["members"][0]["rollback"] == {"complete": False, "recovery_path": "C:/recovery"}


def test_subprocess_json_backup_failure_and_unexpected_exception(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    src, tgt = _make_pair(tmp_path, "bf", {"a.txt": "2"}, {"a.txt": "1"})
    _add_profile(home, "p_bf", src, tgt)

    bkp_code = (
        "import cli\n"
        "def boom(self, *a, **kw):\n"
        "    raise OSError('disk full')\n"
        "cli.BackupManager.create_backup = boom\n"
        "cli.main()\n"
    )
    proc_bf = _run_cli_subprocess(home, "run", "p_bf", "--no-report", "--json", runner_code=bkp_code)
    data_bf = _parse_single_json(proc_bf.stdout)
    assert proc_bf.returncode == 1
    assert data_bf["exit_code"] == 1
    assert data_bf["outcome"] == "failed"
    assert data_bf["error"]["code"] == "backup_failed"

    crash_code = (
        "import cli\n"
        "def boom(self, **kw):\n"
        "    raise ZeroDivisionError('oops')\n"
        "cli.MCRU.run = boom\n"
        "cli.main()\n"
    )
    proc_cr = _run_cli_subprocess(home, "run", "p_bf", "--no-backup", "--no-report", "--json", runner_code=crash_code)
    data_cr = _parse_single_json(proc_cr.stdout)
    assert proc_cr.returncode == 1
    assert data_cr["exit_code"] == 1
    assert data_cr["outcome"] == "failed"
    assert data_cr["error"]["code"] == "internal_error"


def test_subprocess_json_quick_missing_target_check_corrupt_and_non_ascii(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    src, tgt = _make_pair(tmp_path, "q_caf\u00e9", {"r\u00e9cipe.json": "{}"}, {"r\u00e9cipe.json": "{}"})

    # Missing quick target -> exit 1 JSON
    missing = tmp_path / "missing_dir"
    proc_miss = _run_cli_subprocess(home, "quick", str(src), str(missing), "--no-backup", "--json")
    data_miss = _parse_single_json(proc_miss.stdout)
    assert proc_miss.returncode == 1
    assert data_miss["exit_code"] == 1
    assert data_miss["command"] == "quick"
    assert data_miss["name"] is None
    assert data_miss["error"]["code"] == "missing_target"

    # --check without --dry-run -> exit 2 JSON
    proc_chk = _run_cli_subprocess(home, "quick", str(src), str(tgt), "--check", "--json")
    data_chk = _parse_single_json(proc_chk.stdout)
    assert proc_chk.returncode == 2
    assert data_chk["exit_code"] == 2
    assert data_chk["error"]["code"] == "usage_error"

    # Non-ASCII paths round-trip cleanly under CP1252 pipe
    proc_uni = _run_cli_subprocess(home, "quick", str(src), str(tgt), "--dry-run", "--json", encoding="cp1252")
    data_uni = _parse_single_json(proc_uni.stdout)
    assert proc_uni.returncode == 0
    assert data_uni["exit_code"] == 0
    assert data_uni["outcome"] == "in_sync"
    assert "caf\u00e9" in data_uni["members"][0]["source"]

    # Corrupt profiles.json -> exit 2 JSON
    cfg_dir = home / ".mcru"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "profiles.json").write_text("{corrupt", encoding="utf-8")
    proc_corrupt = _run_cli_subprocess(home, "run", "any", "--json")
    data_corrupt = _parse_single_json(proc_corrupt.stdout)
    assert proc_corrupt.returncode == 2
    assert data_corrupt["exit_code"] == 2
    assert data_corrupt["error"]["code"] == "invalid_config"

    proc_corrupt_q = _run_cli_subprocess(home, "quick", str(src), str(tgt), "--dry-run", "--json")
    data_corrupt_q = _parse_single_json(proc_corrupt_q.stdout)
    assert proc_corrupt_q.returncode == 2
    assert data_corrupt_q["exit_code"] == 2
    assert data_corrupt_q["error"]["code"] == "invalid_config"
