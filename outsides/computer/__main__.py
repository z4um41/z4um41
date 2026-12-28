"""Minimal CLI for running local computer-control actions with alibi logging."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .executor import ComputerExecutor


def main() -> int:
    parser = argparse.ArgumentParser(description="ZAUM local computer-control outside (MVP)")
    parser.add_argument("--data-dir", default=".zaum-computer", help="Directory for computer_alibi.jsonl")
    parser.add_argument("--action", required=True, help="Action name (e.g. system_info, active_window, list_windows, screenshot)")
    parser.add_argument("--args-json", default="{}", help="JSON object of action arguments")
    parser.add_argument("--approved", action="store_true", help="Explicit approval for write-tier actions")
    args = parser.parse_args()

    executor = ComputerExecutor(data_dir=Path(args.data_dir))
    res = executor.execute(args.action, json.loads(args.args_json), approved=args.approved)
    print(json.dumps({"action": res.action, "tier": res.tier, "ok": res.ok, "summary": res.summary, "alibi_leaf_hash": res.alibi_leaf_hash, "data": res.data}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
