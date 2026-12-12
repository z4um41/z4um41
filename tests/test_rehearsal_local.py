"""The whole local rehearsal (scripted-mock-tools 1.4): rehearsal.local runs the Skywatch script through the real
model API, being API, inside and reference outside, on a disposable PostgreSQL cluster, at $0, with the network
guard on. It needs PostgreSQL's tools and a copy of the fit profiles' tokenizer files, named by ZAUM_FIT_DIR
(for example, copied from homehost /var/lib/zaum/fit); without either it is skipped."""
import json
import os
import shutil
from pathlib import Path

import pytest

from rehearsal import local
from tests.harness.network import no_network

ROOT = Path(__file__).resolve().parents[1]
FIT = os.environ.get("ZAUM_FIT_DIR")
SCENARIO = ROOT / "examples/rehearsal/skywatch"


NEEDS = pytest.mark.skipif(not (shutil.which("initdb") and shutil.which("pg_ctl") and FIT and Path(FIT).is_dir()),
                           reason="needs PostgreSQL tools and ZAUM_FIT_DIR with the tokenizer files")


@NEEDS
def test_the_store_dialogue_script_completes_with_nothing_relayed(tmp_path):
    """internal-dialogue: the outside has no Matrix; each side's message reaches the other through the being's store
    and its queue, and the runner relays nothing."""
    store = ROOT / "examples/rehearsal/skywatch-store"
    args = ["--script", str(store / "script.json"), "--inside-config", str(store / "inside-config.json"),
            "--outside-config", str(store / "outside-config.json"), "--inside-fixtures", str(store / "inside.json"),
            "--outside-fixtures", str(store / "outside.json"), "--fit-dir", FIT, "--out", str(tmp_path)]
    with no_network():
        assert local.main(args) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["rehearsal"]["state"] == "completed" and len(report["model_steps"]) == 7
    lines = {s: [json.loads(l) for l in (tmp_path / f"{s}.jsonl").read_text().splitlines()] for s in ("inside", "outside")}
    assert not [l for s in lines.values() for l in s if l["kind"] == "fixture_missing"]
    # The outside sent nothing to any room: its reply went to the store, which woke the inside.
    assert not [l for l in lines["outside"] if l["kind"] == "simulated_send"]
    ask = [l for l in lines["inside"] if l["kind"] == "tool_result" and l["tool"] == "ask_outside"][0]
    assert json.loads(ask["result"])["event_id"] == "$dialogue-1"
    woke = [l for l in lines["inside"] if l["kind"] == "turn_start"][1]["events"][0]
    assert (woke["kind"], woke["event_id"], woke["relations"]) == (
        "dialogue", "$dialogue-2", {"m.in_reply_to": {"event_id": "$dialogue-1"}})


@NEEDS
def test_the_skywatch_script_completes_through_the_production_pair_at_no_cost(tmp_path):
    args = ["--script", str(SCENARIO / "script.json"),
            "--inside-config", str(ROOT / "examples/reference/skywatch-inside.json"),
            "--outside-config", str(ROOT / "examples/reference/skywatch-outside.json"),
            "--inside-fixtures", str(SCENARIO / "inside.json"), "--outside-fixtures", str(SCENARIO / "outside.json"),
            "--fit-dir", FIT, "--out", str(tmp_path)]
    with no_network():
        assert local.main(args) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    script = json.loads((SCENARIO / "script.json").read_text())
    assert report["rehearsal"]["state"] == "completed"
    assert [(s["side"], s["step"]) for s in report["model_steps"]] == [
        ("inside", 0), ("inside", 1), ("outside", 0), ("outside", 1), ("outside", 2), ("inside", 2), ("inside", 3)]
    assert all(s["answered"] for s in report["model_steps"])
    assert all(c["route"].startswith("script/") and c["cost_usd"] == 0 for c in report["calls"])
    lines = {s: [json.loads(l) for l in (tmp_path / f"{s}.jsonl").read_text().splitlines()] for s in ("inside", "outside")}
    for side, side_lines in lines.items():
        assert not [l for l in side_lines if l["kind"] == "fixture_missing"], side
        assert all(l["label"] == "rehearsal" for l in side_lines)
    sends = [l for l in lines["inside"] if l["kind"] == "simulated_send"]
    assert sends[-1]["text"] == script["sides"]["inside"][2]["calls"][0]["arguments"]["text"]
    assert sends[-1]["delivered"] is False
    reply = [l for l in lines["outside"] if l["kind"] == "simulated_send"][0]
    assert reply["reply_to"] == sends[0]["event_id"] == "$rehearsal-inside-0"


ARGS = ["--script", "s", "--inside-config", "a", "--outside-config", "b", "--inside-fixtures", "c",
        "--outside-fixtures", "d", "--fit-dir", "e"]


def test_a_run_refuses_an_output_directory_that_already_holds_evidence(tmp_path):
    (tmp_path / "inside.jsonl").write_text("{}\n")
    script = tmp_path / "script.json"
    script.write_text(json.dumps({"being": "skywatch", "sides": {"inside": [{"say": "x"}]}}))
    args = ARGS[:]
    args[1] = str(script)
    with pytest.raises(SystemExit, match="is not empty"):
        local.main(args + ["--out", str(tmp_path)])


def test_a_cluster_that_fails_to_start_leaves_nothing_behind(tmp_path, monkeypatch):
    from rehearsal import cluster as cl
    made = []
    real = cl.tempfile.mkdtemp
    monkeypatch.setattr(cl.tempfile, "mkdtemp", lambda **kw: made.append(real(dir=tmp_path, **kw)) or made[-1])
    monkeypatch.setattr(cl, "INITDB", shutil.which("false"))
    with pytest.raises(RuntimeError, match="initdb failed"):
        cl.Cluster()
    assert made and not Path(made[0]).exists()


def test_a_server_launched_by_a_failed_start_is_stopped(tmp_path, monkeypatch):
    from rehearsal import cluster as cl
    made, calls = [], []
    real = cl.tempfile.mkdtemp
    monkeypatch.setattr(cl.tempfile, "mkdtemp", lambda **kw: made.append(real(dir=tmp_path, **kw)) or made[-1])

    def run(args, what):
        calls.append(what)
        if what == "initdb":
            (Path(args[2])).mkdir()
        elif what == "pg_ctl start":
            (Path(args[2]) / "postmaster.pid").write_text("1\n")  # launched, then the wait failed
            raise RuntimeError("pg_ctl start failed (1): timed out")
    monkeypatch.setattr(cl, "_run", run)
    with pytest.raises(RuntimeError, match="timed out"):
        cl.Cluster()
    assert calls[:2] == ["initdb", "pg_ctl start"] and calls[2].startswith("pg_ctl stop") and len(calls) == 3
    assert not Path(made[0]).exists()


def test_a_failed_stop_keeps_the_cluster_for_recovery(tmp_path, monkeypatch):
    from rehearsal import cluster as cl
    c = cl.Cluster.__new__(cl.Cluster)
    c.dir, c.started = tmp_path / "cluster", True
    (c.dir / "data").mkdir(parents=True)
    (c.dir / "data" / "postmaster.pid").write_text("1\n")

    def run(args, what):
        raise RuntimeError(f"{what} failed (1): still running")
    monkeypatch.setattr(cl, "_run", run)
    with pytest.raises(RuntimeError, match="pg_ctl stop .*the cluster stays at"):
        c.stop()
    assert (c.dir / "data" / "postmaster.pid").exists()


@NEEDS
def test_prime_rehearses_first_and_applies_nothing(tmp_path):
    """#98: an owner request, a lifecycle read and proposal, the outside's reply over the store dialogue, and the
    inside asking the human to confirm the exact plan directly. The proposal is recorded, never stored or applied; no
    grant, birth, deployment or outside publication happens."""
    prime = ROOT / "examples/rehearsal/prime-store"
    args = ["--script", str(prime / "script.json"), "--inside-config", str(prime / "inside-config.json"),
            "--outside-config", str(prime / "outside-config.json"), "--inside-fixtures", str(prime / "inside.json"),
            "--outside-fixtures", str(prime / "outside.json"), "--fit-dir", FIT, "--out", str(tmp_path)]
    with no_network():
        assert local.main(args) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["rehearsal"]["state"] == "completed" and len(report["model_steps"]) == 8
    assert all(c["cost_usd"] == 0 for c in report["calls"])
    lines = {s: [json.loads(l) for l in (tmp_path / f"{s}.jsonl").read_text().splitlines()] for s in ("inside", "outside")}
    assert not [l for s in lines.values() for l in s if l["kind"] == "fixture_missing"]
    tools = [l["tool"] for s in lines.values() for l in s if l["kind"] == "tool_call"]
    assert sorted(tools) == ["ask_outside", "propose_plan", "read_lifecycle", "send_matrix"]
    from lifecycle import provisioning
    [proposal] = [l for l in lines["outside"] if l["kind"] == "simulated_propose_plan"]
    sha = provisioning.plan_sha256(proposal["arguments"]["plan"])
    assert (proposal["plan_sha256"], proposal["applied"]) == (sha, False)
    [result] = [l for l in lines["outside"] if l["kind"] == "tool_result" and l["tool"] == "propose_plan"]
    assert f"Proposed plan {sha}" in result["result"]
    assert not [l for l in lines["outside"] if l["kind"] == "simulated_send"]  # the outside publishes nothing
    [to_human] = [l for l in lines["inside"] if l["kind"] == "simulated_send"]
    # The human receives a confirmable proposal: its exact SHA-256, and that only their own confirmation applies it.
    assert to_human["delivered"] is False and f"confirm exactly {sha} from your own account" in to_human["text"]
    # Nothing confirmed or applied it: no confirmation or operation exists anywhere in either record.
    kinds = {l["kind"] for s in lines.values() for l in s}
    assert not kinds & {"confirmation", "operation", "simulated_confirm", "simulated_apply"}
