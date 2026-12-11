"""Skywatch outside calls use fixed fixture reads and record writes without applying them."""
import json

import pytest

from rehearsal.outside import FixtureMissing, FixtureOutside, load, validate
from rehearsal.record import Record
from tests.harness.network import no_network


FIXTURES = {
    "being": "skywatch",
    "reads": [{"tool": "receiver_status", "arguments": {}, "result": "Fixture receiver is healthy."}],
}


def adapter(tmp_path, fixtures=FIXTURES):
    path = tmp_path / "outside.json"
    path.write_text(json.dumps(fixtures))
    loaded, digest = load(path, "skywatch")
    record = Record(tmp_path / "record.jsonl", 9, "outside")
    return FixtureOutside(loaded, digest, record), record, digest


def test_exact_read_uses_fixture_and_records_hash_and_result(tmp_path):
    outside, record, digest = adapter(tmp_path)
    with no_network():
        assert outside.run("receiver_status", {}) == ("Fixture receiver is healthy.", [])
    lines = record.lines()
    assert lines[0]["kind"] == "fixtures" and lines[0]["fixtures_sha256"] == digest
    assert [(line["kind"], line.get("tool")) for line in lines[1:]] == [
        ("tool_call", "receiver_status"), ("tool_result", "receiver_status")]
    assert lines[-1]["result"] == "Fixture receiver is healthy."


def test_unlisted_read_fails_and_is_recorded_without_fallback(tmp_path):
    outside, record, _ = adapter(tmp_path)
    with no_network(), pytest.raises(FixtureMissing, match="no receiver_status result"):
        outside.run("receiver_status", {"detail": True})
    assert record.lines()[-1]["ok"] is False
    assert "FixtureMissing" in record.lines()[-1]["error"]


@pytest.mark.parametrize("tool,args,result", [
    ("find_in_archive", {"query": "aircraft"}, "Fixture archive search result."),
    ("read_archive_item", {"archive_id": "fixture-1", "from_char": 0}, "Fixture archived observation."),
])
def test_archive_reads_are_fixed_to_exact_fixture_arguments(tmp_path, tool, args, result):
    outside, record, _ = adapter(tmp_path, {"being": "skywatch", "reads": [
        {"tool": tool, "arguments": args, "result": result}]})
    with no_network():
        assert outside.run(tool, args) == (result, [])
    with no_network(), pytest.raises(FixtureMissing):
        outside.run(tool, {**args, "extra": True})
    assert [line["ok"] for line in record.lines() if line["kind"] == "tool_result"] == [True, False]


@pytest.mark.parametrize("tool", ["message_inside", "update_self", "set_watch", "remove_watch"])
def test_write_tools_only_record_simulated_outcomes(tmp_path, tool):
    outside, record, _ = adapter(tmp_path)
    args = {"name": "quiet aircraft", "condition": "p.closest_nm < 1", "why": "fixture"}
    with no_network():
        result, refs = outside.run(tool, args)
    assert "recorded" in result and refs == []
    lines = record.lines()
    simulated = next(line for line in lines if line["kind"].startswith("simulated_"))
    assert simulated["applied"] is False if tool != "message_inside" else simulated["delivered"] is False


def test_tool_outside_fixture_allowlist_is_refused_and_recorded(tmp_path):
    outside, record, _ = adapter(tmp_path)
    with no_network(), pytest.raises(PermissionError, match="only fixture tools"):
        outside.run("search_web", {"query": "aircraft"})
    assert record.lines()[-1]["ok"] is False


@pytest.mark.parametrize("fixtures", [
    {"being": "skywatch", "reads": [{"tool": "set_watch", "arguments": {}, "result": "no"}]},
    {"being": "skywatch", "reads": [{"tool": "receiver_status", "arguments": {}, "result": "a"},
                                      {"tool": "receiver_status", "arguments": {}, "result": "b"}]},
    {"being": "skywatch", "reads": [{"tool": [], "arguments": {}, "result": "no"}]},
])
def test_invalid_read_fixtures_are_rejected(tmp_path, fixtures):
    with pytest.raises(ValueError):
        validate(fixtures)


def test_fixture_for_another_being_is_rejected(tmp_path):
    path = tmp_path / "outside.json"
    path.write_text(json.dumps({"being": "roe", "reads": []}))
    with pytest.raises(ValueError, match="not skywatch"):
        load(path, "skywatch")
