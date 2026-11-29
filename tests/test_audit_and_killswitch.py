import json
import threading
import time

import pytest

from ci_triage.audit import AuditLog, verify_chain
from ci_triage.killswitch import KillSwitch, KillSwitchTriggered


def test_audit_chain_verifies_and_redacts(tmp_path):
    log = AuditLog(tmp_path / "t.jsonl", "run-1")
    log.emit("trigger", repo="demo/x")
    log.emit("tool_call", tool="read_file", result_summary="key " + "sk-" + "ant-api03-abcdefghijklmnop" + " leaked")
    log.emit("final", outcome="diagnosis_only")
    ok, count, msg = verify_chain(tmp_path / "t.jsonl")
    assert ok and count == 3, msg
    text = (tmp_path / "t.jsonl").read_text()
    assert "api03-abcdef" not in text and "[REDACTED:anthropic-key]" in text


def test_audit_detects_edit_and_deletion(tmp_path):
    path = tmp_path / "t.jsonl"
    log = AuditLog(path, "run-1")
    for i in range(4):
        log.emit("tool_call", tool=f"t{i}")
    lines = path.read_text().splitlines()

    edited = json.loads(lines[1]); edited["tool"] = "evil"
    path.write_text("\n".join([lines[0], json.dumps(edited), *lines[2:]]) + "\n")
    assert not verify_chain(path)[0]

    path.write_text("\n".join([lines[0], *lines[2:]]) + "\n")  # one event removed
    assert not verify_chain(path)[0]


def test_kill_switch_stop_file_and_clear(tmp_path):
    kill = KillSwitch(tmp_path / "STOP")
    kill.check("x")
    (tmp_path / "STOP").write_text("stop")
    with pytest.raises(KillSwitchTriggered):
        kill.check("x")
    kill.clear()
    kill.check("x")


def test_run_cancellable_cancels_in_flight_work(tmp_path):
    kill = KillSwitch(tmp_path / "STOP")
    threading.Timer(0.2, kill.trigger).start()
    started = time.monotonic()
    with pytest.raises(KillSwitchTriggered):
        kill.run_cancellable(lambda: time.sleep(10))
    assert time.monotonic() - started < 2


def test_run_cancellable_propagates_errors_and_timeouts(tmp_path):
    kill = KillSwitch(tmp_path / "STOP")
    with pytest.raises(ValueError):
        kill.run_cancellable(lambda: (_ for _ in ()).throw(ValueError("boom")))
    with pytest.raises(TimeoutError):
        kill.run_cancellable(lambda: time.sleep(5), timeout=0.2)
