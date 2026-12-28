"""Unit tests for outsides/computer/ MVP: auth gating, risk tiers, exact-action approval, and salted alibi leaves."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from outsides.computer import ComputerActionError, ComputerDaemon, ComputerExecutor


class _FakeOSDriver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def system_info(self) -> dict[str, Any]:
        self.calls.append(("system_info", None))
        return {"os": "Darwin", "release": "24.0", "hostname": "test-mac"}

    def active_window(self) -> str:
        self.calls.append(("active_window", None))
        return "Terminal"

    def list_windows(self) -> list[str]:
        self.calls.append(("list_windows", None))
        return ["Terminal", "Safari"]

    def screenshot(self) -> tuple[str, str]:
        self.calls.append(("screenshot", None))
        return "/tmp/fake.png", "deadbeef" * 8

    def run_shell(self, command: str, *, timeout_s: int = 30) -> dict[str, Any]:
        self.calls.append(("run_shell", command))
        return {"returncode": 0, "stdout": "ok\n", "stderr": ""}

    def click(self, x: int, y: int) -> None:
        self.calls.append(("click", (x, y)))

    def type_text(self, text: str) -> None:
        self.calls.append(("type_text", text))

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", key))


@pytest.mark.parametrize("auth_level", ["unknown", "known_contact", "likely_owner"])
def test_daemon_blocks_non_owner_before_touching_os(tmp_path: Path, auth_level: str):
    drv = _FakeOSDriver()
    daemon = ComputerDaemon(data_dir=tmp_path, driver=drv)

    with pytest.raises(ComputerActionError) as exc:
        asyncio.run(daemon.execute_request(action="system_info", auth_level=auth_level))
    assert exc.value.code == "auth_required"
    assert drv.calls == []

    lines = (tmp_path / "computer_alibi.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["error_code"] == "auth_required"
    assert entry["ok"] is False


def test_read_actions_work_without_write_approval_and_log_salted_alibi(tmp_path: Path):
    drv = _FakeOSDriver()
    daemon = ComputerDaemon(data_dir=tmp_path, driver=drv)

    res = asyncio.run(daemon.execute_request(action="active_window", auth_level="owner_verified"))
    assert res.ok is True
    assert res.tier == "read"
    assert res.data["active_window"] == "Terminal"
    assert len(res.alibi_leaf_hash) == 64

    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("CANARY_RAW_SECRET_CONTENT", encoding="utf-8")
    read_res = asyncio.run(
        daemon.execute_request(action="read_file", args={"path": str(secret_file)}, auth_level="owner_verified")
    )
    assert read_res.data["content"] == "CANARY_RAW_SECRET_CONTENT"

    alibi_raw = (tmp_path / "computer_alibi.jsonl").read_text(encoding="utf-8")
    assert "CANARY_RAW_SECRET_CONTENT" not in alibi_raw


def test_write_actions_require_explicit_approval_and_never_log_raw_typed_text(tmp_path: Path):
    drv = _FakeOSDriver()
    ex = ComputerExecutor(data_dir=tmp_path, driver=drv)

    with pytest.raises(ComputerActionError) as exc:
        ex.execute("run_shell", {"command": "echo hi"}, approved=False)
    assert exc.value.code == "approval_required"
    assert drv.calls == []

    res = ex.execute("run_shell", {"command": "echo hi"}, approved=True)
    assert res.ok is True
    assert res.tier == "write"
    assert drv.calls == [("run_shell", "echo hi")]

    ex.execute("type_text", {"text": "CANARY_SUPER_SECRET_PASSWORD"}, approved=True)
    alibi_raw = (tmp_path / "computer_alibi.jsonl").read_text(encoding="utf-8")
    assert "CANARY_SUPER_SECRET_PASSWORD" not in alibi_raw


def test_unknown_action_fails_closed(tmp_path: Path):
    ex = ComputerExecutor(data_dir=tmp_path, driver=_FakeOSDriver())
    with pytest.raises(ComputerActionError) as exc:
        ex.execute("rm_rf_world", approved=True)
    assert exc.value.code == "unknown_action"
