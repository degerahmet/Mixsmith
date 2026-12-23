"""Finding out whether the process that owns a job is still there."""

import os
import subprocess
import sys

from app.core.process import is_running


def test_a_process_is_running_until_it_ends() -> None:
    assert is_running(os.getpid())
    other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    assert is_running(other.pid)
    other.communicate(b"\n")
    assert not is_running(other.pid)
