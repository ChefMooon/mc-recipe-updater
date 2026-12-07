"""Regression coverage for CLI output on redirected and interactive streams."""

import io
import sys

import pytest

import cli


class ConsoleStream(io.TextIOWrapper):
    """A strict CP1252 stream that reports itself as interactive."""

    def isatty(self):
        return True


@pytest.mark.parametrize("interactive", [False, True])
def test_main_configures_only_redirected_streams(monkeypatch, interactive):
    stream_type = ConsoleStream if interactive else io.TextIOWrapper
    stdout_bytes, stderr_bytes = io.BytesIO(), io.BytesIO()
    stdout = stream_type(stdout_bytes, encoding="cp1252", errors="strict", newline="\n", write_through=True)
    stderr = stream_type(stderr_bytes, encoding="cp1252", errors="strict", newline="\n", write_through=True)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    def emit():
        if interactive:
            assert stdout.errors == stderr.errors == "strict"
        else:
            print("\u2705", file=stdout)
            print("\u274c", file=stderr)

    monkeypatch.setattr(cli, "cli", emit)
    cli.main()

    if not interactive:
        assert stdout_bytes.getvalue() == b"\\u2705\n"
        assert stderr_bytes.getvalue() == b"\\u274c\n"
