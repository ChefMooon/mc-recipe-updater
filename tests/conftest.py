"""Pytest configuration that isolates user home directories before imports.

config.py, backup.py, and reporter.py bind Path.home() at module import time.
Setting USERPROFILE and HOME here ensures the test suite never reads or writes
the real ~/.mcru directory.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_TEST_HOME = Path(tempfile.mkdtemp(prefix="mcru-test-home-"))
os.environ["USERPROFILE"] = str(_TEST_HOME)
os.environ["HOME"] = str(_TEST_HOME)
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
