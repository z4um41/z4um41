"""Outbound computer-control daemon enforcing owner_verified auth and optional 3d witness submission."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from outsides.common import ZaumOutsideClient
from .executor import ComputerActionError, ComputerExecutor, ComputerResult, OSDriver


class ComputerDaemon:
    """Runs locally on the user's computer; communicates outbound only (no inbound ports)."""

    def __init__(
        self,
        *,
        data_dir: str | Path,
        client: ZaumOutsideClient | None = None,
        driver: OSDriver | None = None,
    ):
        self.client = client
        self.executor = ComputerExecutor(data_dir=data_dir, driver=driver)

    async def execute_request(
        self,
        *,
        action: str,
        args: Mapping[str, Any] | None = None,
        auth_level: str,
        approved: bool = False,
    ) -> ComputerResult:
        """Fail closed unless auth_level is strictly 'owner_verified'."""
        if auth_level != "owner_verified":
            self.executor.alibi.record(
                action=str(action or ""),
                tier="gated",
                approved=False,
                ok=False,
                args=dict(args or {}),
                result_summary=f"rejected auth_level={auth_level}",
                error_code="auth_required",
            )
            raise ComputerActionError(
                "auth_required",
                f"Computer control requires auth_level='owner_verified' (got {auth_level!r}).",
            )
        result = self.executor.execute(action, args, approved=approved)
        if self.client is not None and hasattr(self.client, "submit_witness_receipt"):
            try:
                await self.client.submit_witness_receipt(
                    {
                        "kind": "computer_action",
                        "action": result.action,
                        "tier": result.tier,
                        "ok": result.ok,
                        "leaf_hash": result.alibi_leaf_hash,
                    }
                )
            except Exception:  # invariant: best-effort local computer_alibi.jsonl remains durable if API is unreachable
                pass
        return result
