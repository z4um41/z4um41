"""Local computer-control executor with explicit risk tiers, exact-action gates, and salted SHA-256 alibi leaves."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol

ACTION_RISK_TIERS: dict[str, str] = {
    # Read-only observation: safe after owner_verified auth.
    "system_info": "read",
    "active_window": "read",
    "list_windows": "read",
    "screenshot": "read",
    "read_file": "read",
    # Impactful actions: require explicit exact-action approval (approved=True).
    "run_shell": "write",
    "click": "write",
    "type_text": "write",
    "press_key": "write",
    "write_file": "write",
}


class ComputerActionError(RuntimeError):
    """Raised when a computer action is blocked, unapproved, unsupported, or fails."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ComputerResult:
    action: str
    tier: str
    ok: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    alibi_leaf_hash: str = ""


def _salted_digest(payload: Any, salt: str) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{salt}:{canonical}".encode("utf-8")).hexdigest()


class ComputerAlibiLog:
    """Append-only salted SHA-256 alibi log for every computer action attempt."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.log_path = self.data_dir / "computer_alibi.jsonl"

    def record(
        self,
        *,
        action: str,
        tier: str,
        approved: bool,
        ok: bool,
        args: Mapping[str, Any],
        result_summary: str,
        result_digest: str | None = None,
        error_code: str | None = None,
    ) -> dict[str, Any]:
        salt = secrets.token_hex(16)
        args_digest = _salted_digest(dict(args), salt)
        out_digest = result_digest or _salted_digest(result_summary, salt)
        ts = datetime.now(timezone.utc).isoformat()
        body = {
            "kind": "computer_action",
            "action": action,
            "tier": tier,
            "approved": bool(approved),
            "ok": bool(ok),
            "args_digest": args_digest,
            "result_digest": out_digest,
            "error_code": error_code,
            "timestamp_utc": ts,
        }
        leaf_hash = _salted_digest(body, salt)
        entry = {**body, "salt": salt, "leaf_hash": leaf_hash}
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry


class OSDriver(Protocol):
    """Injectable host OS adapter (fails loud when platform tools are missing)."""

    def system_info(self) -> dict[str, Any]: ...
    def active_window(self) -> str: ...
    def list_windows(self) -> list[str]: ...
    def screenshot(self) -> tuple[str, str]: ...  # (path, sha256_hex)
    def run_shell(self, command: str, *, timeout_s: int = 30) -> dict[str, Any]: ...
    def click(self, x: int, y: int) -> None: ...
    def type_text(self, text: str) -> None: ...
    def press_key(self, key: str) -> None: ...


class SubprocessOSDriver:
    """Default cross-platform OS driver using native macOS / Linux utilities."""

    def __init__(self) -> None:
        self._system = platform.system()

    def system_info(self) -> dict[str, Any]:
        return {
            "os": self._system,
            "release": platform.release(),
            "machine": platform.machine(),
            "hostname": platform.node(),
            "python": platform.python_version(),
        }

    def active_window(self) -> str:
        if self._system == "Darwin":
            if not shutil.which("osascript"):
                raise ComputerActionError("missing_tool", "osascript not available")
            script = (
                'tell application "System Events" to get name of first application process '
                "whose frontmost is true"
            )
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "osascript failed")
            return res.stdout.strip()
        if self._system == "Linux" and shutil.which("xdotool"):
            res = subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "xdotool failed")
            return res.stdout.strip()
        raise ComputerActionError("unsupported_platform", f"active_window unsupported on {self._system}")

    def list_windows(self) -> list[str]:
        if self._system == "Darwin":
            if not shutil.which("osascript"):
                raise ComputerActionError("missing_tool", "osascript not available")
            script = 'tell application "System Events" to get name of (processes where background only is false)'
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "osascript failed")
            return [item.strip() for item in res.stdout.split(",") if item.strip()]
        raise ComputerActionError("unsupported_platform", f"list_windows unsupported on {self._system}")

    def screenshot(self) -> tuple[str, str]:
        fd, raw_path = tempfile.mkstemp(prefix="zaum-screen-", suffix=".png")
        os.close(fd)
        target = Path(raw_path)
        if self._system == "Darwin" and shutil.which("screencapture"):
            res = subprocess.run(["screencapture", "-x", str(target)], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "screencapture failed")
        elif self._system == "Linux" and shutil.which("scrot"):
            res = subprocess.run(["scrot", str(target)], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "scrot failed")
        else:
            target.unlink(missing_ok=True)
            raise ComputerActionError("unsupported_platform", f"screenshot tool missing on {self._system}")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        return str(target), digest

    def run_shell(self, command: str, *, timeout_s: int = 30) -> dict[str, Any]:
        res = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return {
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
        }

    def click(self, x: int, y: int) -> None:
        if self._system == "Linux" and shutil.which("xdotool"):
            res = subprocess.run(["xdotool", "mousemove", str(int(x)), str(int(y)), "click", "1"], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "xdotool click failed")
            return
        if self._system == "Darwin" and shutil.which("cliclick"):
            res = subprocess.run(["cliclick", f"c:{int(x)},{int(y)}"], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "cliclick failed")
            return
        raise ComputerActionError("missing_tool", f"click requires cliclick (macOS) or xdotool (Linux); not found on {self._system}")

    def type_text(self, text: str) -> None:
        if self._system == "Linux" and shutil.which("xdotool"):
            res = subprocess.run(["xdotool", "type", "--clearmodifiers", text], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "xdotool type failed")
            return
        if self._system == "Darwin" and shutil.which("osascript"):
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            res = subprocess.run(
                ["osascript", "-e", f'tell application "System Events" to keystroke "{escaped}"'],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "osascript keystroke failed")
            return
        raise ComputerActionError("missing_tool", f"type_text unsupported on {self._system}")

    def press_key(self, key: str) -> None:
        if self._system == "Linux" and shutil.which("xdotool"):
            res = subprocess.run(["xdotool", "key", key], capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise ComputerActionError("os_error", res.stderr.strip() or "xdotool key failed")
            return
        raise ComputerActionError("missing_tool", f"press_key requires xdotool on {self._system}")


class ComputerExecutor:
    """Executes risk-tiered local computer actions and records a 3d alibi leaf for every attempt."""

    def __init__(
        self,
        *,
        data_dir: str | Path,
        driver: OSDriver | None = None,
    ):
        self.driver: OSDriver = driver if driver is not None else SubprocessOSDriver()
        self.alibi = ComputerAlibiLog(data_dir)

    def execute(
        self,
        action: str,
        args: Mapping[str, Any] | None = None,
        *,
        approved: bool = False,
    ) -> ComputerResult:
        act = str(action or "").strip()
        params = dict(args or {})
        tier = ACTION_RISK_TIERS.get(act)
        if tier is None:
            self.alibi.record(
                action=act,
                tier="unknown",
                approved=approved,
                ok=False,
                args=params,
                result_summary="unknown action",
                error_code="unknown_action",
            )
            raise ComputerActionError("unknown_action", f"Unsupported computer action: {act!r}")

        if tier == "write" and not approved:
            self.alibi.record(
                action=act,
                tier=tier,
                approved=False,
                ok=False,
                args=params,
                result_summary="exact-action approval required",
                error_code="approval_required",
            )
            raise ComputerActionError(
                "approval_required",
                f"Action {act!r} modifies the host computer and requires explicit approval (approved=True).",
            )

        try:
            data: dict[str, Any] = {}
            result_digest: str | None = None
            if act == "system_info":
                data = self.driver.system_info()
                summary = f"{data.get('os')} {data.get('release')} ({data.get('hostname')})"
            elif act == "active_window":
                win = self.driver.active_window()
                data = {"active_window": win}
                summary = f"Active window: {win}"
            elif act == "list_windows":
                wins = self.driver.list_windows()
                data = {"windows": wins}
                summary = f"{len(wins)} open windows: " + ", ".join(wins[:8])
            elif act == "screenshot":
                path, digest = self.driver.screenshot()
                data = {"path": path, "sha256": digest}
                result_digest = digest
                summary = f"Captured screenshot (sha256={digest[:12]}...)"
            elif act == "read_file":
                target = Path(str(params.get("path") or "")).expanduser()
                if not target.is_file():
                    raise ComputerActionError("not_found", f"File not found: {target}")
                content = target.read_text(encoding="utf-8", errors="replace")
                result_digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                data = {"path": str(target), "sha256": result_digest, "content": content}
                summary = f"Read {target.name} ({len(content)} chars)"
            elif act == "write_file":
                target = Path(str(params.get("path") or "")).expanduser()
                content = str(params.get("content") or "")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                result_digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                data = {"path": str(target), "sha256": result_digest, "bytes": len(content.encode("utf-8"))}
                summary = f"Wrote {target.name} ({len(content)} chars)"
            elif act == "run_shell":
                command = str(params.get("command") or "").strip()
                if not command:
                    raise ComputerActionError("invalid_args", "run_shell requires 'command'")
                timeout_s = int(params.get("timeout_s") or 30)
                data = self.driver.run_shell(command, timeout_s=timeout_s)
                summary = f"Command exited with code {data.get('returncode')}"
            elif act == "click":
                self.driver.click(int(params["x"]), int(params["y"]))
                summary = f"Clicked ({int(params['x'])}, {int(params['y'])})"
            elif act == "type_text":
                text = str(params.get("text") or "")
                self.driver.type_text(text)
                summary = f"Typed {len(text)} characters"
            elif act == "press_key":
                key = str(params.get("key") or "").strip()
                if not key:
                    raise ComputerActionError("invalid_args", "press_key requires 'key'")
                self.driver.press_key(key)
                summary = f"Pressed key {key}"
            else:
                raise ComputerActionError("unknown_action", f"Unhandled action: {act!r}")
        except ComputerActionError as exc:
            self.alibi.record(
                action=act,
                tier=tier,
                approved=approved,
                ok=False,
                args=params,
                result_summary=exc.message,
                error_code=exc.code,
            )
            raise
        except Exception as exc:
            self.alibi.record(
                action=act,
                tier=tier,
                approved=approved,
                ok=False,
                args=params,
                result_summary=str(exc),
                error_code="execution_error",
            )
            raise ComputerActionError("execution_error", str(exc)) from exc

        leaf = self.alibi.record(
            action=act,
            tier=tier,
            approved=approved,
            ok=True,
            args=params,
            result_summary=summary,
            result_digest=result_digest,
        )
        return ComputerResult(
            action=act,
            tier=tier,
            ok=True,
            summary=summary,
            data=data,
            alibi_leaf_hash=leaf["leaf_hash"],
        )
