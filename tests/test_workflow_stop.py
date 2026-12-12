"""Offline supervisor regressions using only temporary Python workers."""

import os
from pathlib import Path
import signal
import sys
import threading
import time

import pytest

from embodied_ops.operator_panel.contracts import WorkflowLaunch
from embodied_ops.operator_panel.process import WorkflowProcess

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_slow_runtime_keeps_ownership_after_stop_timeout(tmp_path: Path):
    panel = WorkflowProcess(tmp_path)
    # Remain in shutdown until explicitly released, even past the former 8s/10s deadlines.
    worker = """
import os, signal, time
from pathlib import Path
def record(sig, _):
    with open("signals", "a") as f:
        print(sig, file=f)
signal.signal(signal.SIGINT, record)
signal.signal(signal.SIGTERM, record)
Path("ready").touch()
deadline = time.monotonic() + 25
while not Path("exit").exists() and time.monotonic() < deadline:
    time.sleep(0.02)
"""
    launch = WorkflowLaunch("example", "offline", (sys.executable, "-c", worker))
    thread = threading.Thread(target=panel.start, args=(launch,))
    thread.start()
    thread.join()
    try:
        wait_for((tmp_path / "ready").exists)
        assert panel.snapshot()["state"] == "running"
        for _ in range(2):
            assert panel.stop(timeout_s=0.05)["state"] == "stopping"
        wait_for((tmp_path / "signals").exists)
        time.sleep(10.2)
        assert panel.snapshot()["state"] == "stopping"
        assert (tmp_path / "signals").read_text().splitlines() == [str(int(signal.SIGINT))]
        with pytest.raises(RuntimeError, match="already active"):
            panel.start(launch)
    finally:
        (tmp_path / "exit").touch()
        wait_for(lambda: not panel.snapshot()["active"])
    assert panel.snapshot()["exit_code"] == 0


def test_escalation_requires_explicit_opt_in():
    from embodied_ops.operator_panel.owned_process import owned_command

    _, default = owned_command(("worker",), owner_pid=os.getpid())
    _, disposable = owned_command(("worker",), owner_pid=os.getpid(), interrupt_only=False)
    assert default["EMBODIED_OPS_INTERRUPT_ONLY"] == "1"
    assert disposable["EMBODIED_OPS_INTERRUPT_ONLY"] == "0"
