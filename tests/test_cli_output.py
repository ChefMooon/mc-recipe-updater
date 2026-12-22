"""Regression coverage for CLI output on redirected, NUL, and interactive streams."""

import io
import os
import subprocess
import sys

import pytest

import cli


class ConsoleStream(io.TextIOWrapper):
    """A strict CP1252 stream that reports itself as interactive."""

    def isatty(self):
        return True


@pytest.mark.parametrize("interactive", [False, True])
def test_main_configures_streams_for_unencodable_output(monkeypatch, interactive):
    stream_type = ConsoleStream if interactive else io.TextIOWrapper
    stdout_bytes, stderr_bytes = io.BytesIO(), io.BytesIO()
    stdout = stream_type(stdout_bytes, encoding="cp1252", errors="strict", newline="\n", write_through=True)
    stderr = stream_type(stderr_bytes, encoding="cp1252", errors="strict", newline="\n", write_through=True)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    def emit():
        print("\u2705", file=stdout)
        print("\u274c", file=stderr)

    monkeypatch.setattr(cli, "cli", emit)
    cli.main()

    assert stdout_bytes.getvalue() == b"\\u2705\n"
    assert stderr_bytes.getvalue() == b"\\u274c\n"


def test_main_subprocess_pipe_cp1252(tmp_path):
    """Piped output under CP1252 escapes Unicode instead of crashing."""
    env = os.environ.copy()
    env["USERPROFILE"] = str(tmp_path)
    env["HOME"] = str(tmp_path)
    env["PYTHONIOENCODING"] = "cp1252"

    proc = subprocess.run(
        [sys.executable, "-c", "import cli; cli.main()", "suite", "show", "missing-suite"],
        env=env,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 2
    assert b"UnicodeEncodeError" not in proc.stderr
    assert b"missing-suite" in proc.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NUL device test")
def test_main_subprocess_nul_cp1252(tmp_path):
    """Redirecting CLI output to NUL on Windows (where isatty() is True) does not crash."""
    env = os.environ.copy()
    env["USERPROFILE"] = str(tmp_path)
    env["HOME"] = str(tmp_path)
    env["PYTHONIOENCODING"] = "cp1252"

    with open("NUL", "wb") as nul:
        proc = subprocess.run(
            [sys.executable, "-c", "import cli; cli.main()", "suite", "show", "missing-suite"],
            env=env,
            stdout=nul,
            stderr=subprocess.PIPE,
            check=False,
        )
    assert proc.returncode == 2
    assert b"UnicodeEncodeError" not in proc.stderr
