"""Fixed outside-tool fixtures for a scripted rehearsal.

The fixture adapter has no receiver, archive, Matrix or being API client. Read tools return only an entry explicitly
listed by exact arguments in the fixture file. Writes are recorded as simulated outcomes and are never applied.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from rehearsal.record import Record
from rehearsal.script import FIXTURE_TOOLS

READS = {"read_dialogue", "numbers", "sky_now", "query", "describe_data", "receiver_status", "list_watches",
         "find_in_archive", "read_archive_item", "read_lifecycle"}
# Prime's propose_plan writes a proposal to the lifecycle record: in a rehearsal it is recorded, never stored.
WRITES = {"message_inside", "update_self", "set_watch", "remove_watch", "propose_plan"}
KEYS = {"being", "reads"}


class FixtureMissing(LookupError):
    """A fixed read is not in the fixture; a rehearsal never falls back to a live source."""


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def validate(fixtures: Any, expected_being: Optional[str] = None) -> dict:
    if not isinstance(fixtures, dict) or set(fixtures) != KEYS:
        raise ValueError(f"outside fixtures need exactly {sorted(KEYS)}")
    if not isinstance(fixtures["being"], str) or not fixtures["being"]:
        raise ValueError("outside fixtures must name a being")
    if expected_being is not None and fixtures["being"] != expected_being:
        raise ValueError(f"outside fixtures are for {fixtures['being']}, not {expected_being}")
    if not isinstance(fixtures["reads"], list):
        raise ValueError("outside fixture reads must be a list")
    seen = set()
    for index, item in enumerate(fixtures["reads"]):
        if not isinstance(item, dict) or set(item) != {"tool", "arguments", "result"}:
            raise ValueError(f"outside read fixture {index} needs tool, arguments and result")
        if not isinstance(item["tool"], str) or item["tool"] not in READS \
                or item["tool"] not in FIXTURE_TOOLS["outside"]:
            raise ValueError(f"outside read fixture {index} names a non-read or unapproved tool {item['tool']!r}")
        if not isinstance(item["arguments"], dict) or not isinstance(item["result"], str):
            raise ValueError(f"outside read fixture {index} needs object arguments and a text result")
        key = (item["tool"], _canonical(item["arguments"]))
        if key in seen:
            raise ValueError(f"outside read fixture {index} duplicates {item['tool']} with the same arguments")
        seen.add(key)
    return fixtures


def load(path: Path, expected_being: Optional[str] = None) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    fixtures = validate(json.loads(raw), expected_being)
    return fixtures, hashlib.sha256(raw).hexdigest()


class FixtureOutside:
    """Replaces every outside tool handler with fixed reads or recorded simulated writes."""

    def __init__(self, fixtures: dict, sha256: str, record: Record) -> None:
        validate(fixtures)
        if not isinstance(sha256, str) or len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise ValueError("outside fixture SHA-256 must be 64 lowercase hexadecimal characters")
        self.fixtures, self.record = fixtures, record
        record.write("fixtures", being=fixtures["being"], fixtures_sha256=sha256)

    def run(self, name: str, args: dict, session_id: Optional[int] = None) -> tuple[str, list[str]]:
        """Matches the outside tools' synchronous `run` interface. Archive IDs are always empty in a rehearsal."""
        self.record.write("tool_call", tool=name, arguments=args, session_id=session_id)
        try:
            result = self._run(name, args)
        except Exception as e:
            self.record.write("tool_result", tool=name, ok=False, error=f"{type(e).__name__}: {e}")
            raise
        self.record.write("tool_result", tool=name, ok=True, result=result)
        return result, []

    def _run(self, name: str, args: dict) -> str:
        if name not in FIXTURE_TOOLS["outside"]:
            raise PermissionError(f"{name} has no outside fixture; a rehearsal runs only fixture tools")
        if not isinstance(args, dict):
            raise ValueError("outside tool arguments must be an object")
        if name in READS:
            key = _canonical(args)
            for entry in self.fixtures["reads"]:
                if entry["tool"] == name and _canonical(entry["arguments"]) == key:
                    return entry["result"]
            raise FixtureMissing(f"the rehearsal fixtures have no {name} result for {key}")
        if name not in WRITES:
            raise PermissionError(f"{name} has no outside fixture handler")
        if name == "propose_plan":
            # As outsides/prime/tools.py: the plan is validated and named by its canonical SHA-256, the one the owner
            # must confirm; in a rehearsal it is recorded, never stored, and nothing is applied.
            from lifecycle import provisioning
            plan = args.get("plan")
            provisioning.validate(plan)
            sha = provisioning.plan_sha256(plan)
            self.record.write("simulated_propose_plan", arguments=args, plan_sha256=sha, applied=False)
            return (f"Proposed plan {sha}. Nothing is applied until the owner confirms exactly this SHA-256. "
                    "(Rehearsal: recorded, not stored.)")
        if name == "message_inside":
            self.record.write("simulated_dialogue", to="inside", arguments=args, delivered=False)
            return "Rehearsal: your message to your inside is recorded, not delivered."
        self.record.write(f"simulated_{name}", arguments=args, applied=False)
        return f"Rehearsal: {name} is recorded, not applied."
