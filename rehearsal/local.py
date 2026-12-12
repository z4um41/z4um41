"""Run one scripted rehearsal of a being's pair locally, through the production code (scripted-mock-tools 1.4).

    python -m rehearsal.local --script examples/rehearsal/skywatch/script.json \\
        --inside-config examples/reference/skywatch-inside.json --outside-config examples/reference/skywatch-outside.json \\
        --inside-fixtures examples/rehearsal/skywatch/inside.json --outside-fixtures examples/rehearsal/skywatch/outside.json \\
        --fit-dir ~/personal/zaum-fit --out /tmp/rehearsal

What runs is what runs in production, except where the world would be:

- A disposable PostgreSQL cluster (rehearsal/cluster.py) holds zaum_models and the being's store, built from the
  repository's migrations with their real roles, grants and row security.
- The model API and the being's API are the real Starlette apps, served in this process; the sides' ModelClient and
  BeingClient talk to them with throwaway keys, so no socket is opened.
- tools/mock_rehearsal.py on --script puts the being on script/ routes, gives its sides $0 standing allowances with
  owned and tool limits, opens a $0 envelope and pins the script. The model API answers every chat call from the
  script, checks each step's expectations and ends the rehearsal on any call the script does not cover.
- The inside is inside.runtime.Inside with FixtureTools, FixtureMatrix and FixtureMemory (rehearsal/inside.py); the
  outside is the reference outside with FixtureOutside for its specialty tools (rehearsal/outside.py), a
  FixtureMatrix and the same fixture memory. Both sides' rooms are one in-memory object.
- The runner relays the dialogue: each message one side sends in the dialogue room is handed to the other side the
  way its Matrix sync would hand it over. Nothing is sent to Matrix or any other service.
- The only thing changed from the checked-in installation is where the fit profiles' tokenizer files are read from
  (--fit-dir): the runner writes a copy of the manifest with each directory moved there, and the files must still
  match the manifest's SHA-256 hashes.

It ends when the rehearsal is completed or failed, or when neither side has work left, and writes the records and a
report to --out. It exits non-zero unless the rehearsal completed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from client.signing import public_b64
    out = {}
    for side in ("inside", "outside"):
        key = Ed25519PrivateKey.generate()
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        out[side] = (pem, public_b64(key))
    return out


def _fit_manifest(fit_dir: Path, work: Path) -> Path:
    import runtime_config
    source = ROOT / runtime_config.installation()["model_api"]["fit_profiles"]
    manifest = json.loads(source.read_text(encoding="utf-8"))
    for profile in manifest.values():
        profile["directory"] = str(Path(fit_dir).expanduser().resolve() / Path(profile["directory"]).name)
    path = work / "fit_profiles.json"
    path.write_text(json.dumps(manifest))
    return path


def _outside(being: str):
    """The being's owned outside and its specialty tools' definitions, as its own runner builds them."""
    if being == "prime":
        from outsides.prime.outside import PrimeOutside
        from outsides.prime.tools import PROPOSE_PLAN, READ_LIFECYCLE
        return PrimeOutside, [READ_LIFECYCLE, PROPOSE_PLAN]
    if being == "skywatch":
        from outsides.planes.reference import ReferenceOutside
        from outsides.planes.tools import DEFINITIONS
        return ReferenceOutside, DEFINITIONS
    raise SystemExit(f"the local rehearsal has no owned outside for {being}")


def _bind(client, http):
    """A signed API client whose requests go to an in-process app."""
    client._http = http
    return client


class Run:
    def __init__(self, a) -> None:
        self.a = a
        self.script = json.loads(Path(a.script).read_text(encoding="utf-8"))
        self.being = self.script["being"]
        self.out = Path(a.out)
        # Each run's evidence stands alone: records append and rehearsal ids restart in every disposable database.
        if self.out.exists() and any(self.out.iterdir()):
            raise SystemExit(f"{self.out} is not empty; give each rehearsal run its own output directory")
        self.work = None

    def prepare_database(self, cluster) -> int:
        cluster.models()
        cluster.being(self.being)
        q = lambda s: "'" + s.replace("'", "''") + "'"
        rows = ",".join(f"({q(self.being)},{q(side)},{q(kind)},'huggingface/openai/gpt-oss-120b','{{}}','rehearsal',"
                        f"'the runner gives the being a pointer to move onto a script route')"
                        for side in ("inside", "outside") for kind in ("chat", "summary"))
        cluster.psql(f"INSERT INTO models.pointers (being, side, kind, route, fallbacks, set_by, reason) VALUES {rows}",
                     user="zaum_models", database="zaum_models")
        sql = subprocess.run([sys.executable, str(ROOT / "tools/mock_rehearsal.py"), "on", self.being, "--script",
                              str(self.a.script)], check=True, capture_output=True, text=True).stdout
        cluster.psql(sql, single=False, database="zaum_models")
        return int(cluster.psql(f"SELECT id FROM models.rehearsals WHERE being = {q(self.being)} AND state = 'open'",
                                database="zaum_models").strip())

    async def grant(self, cluster, side_obj, cfg) -> None:
        """The owner grants the inside the tools its configuration names, as the owner would at birth."""
        import asyncpg
        from inside.extensions import definition_sha256
        from lifecycle import tool_grants as tg
        import runtime_config
        installation = runtime_config.installation()["name"]
        inside = await asyncpg.connect(cluster.dsn(self.being, self.being))
        owner = await asyncpg.connect(cluster.dsn(f"{self.being}_owner", self.being))
        try:
            definitions = {t["function"]["name"]: t for t in side_obj.tools}
            for name in cfg["tool_grants"]:
                pid = await tg.propose(inside, installation=installation, tool=name,
                                       definition_sha256=definition_sha256(definitions[name]),
                                       purpose="rehearsal baseline", expires_in_s=None, proposed_by="rehearsal")
                await tg.grant(owner, installation=installation, proposal=pid, operation=f"rehearsal:{name}",
                               actor="rehearsal", surface="rehearsal", reason="rehearsal baseline")
        finally:
            await inside.close()
            await owner.close()

    def run(self) -> int:
        import runtime_config
        from rehearsal.cluster import Cluster
        environ, installation = dict(os.environ), runtime_config.installation
        cluster = None
        try:
            self.out.mkdir(parents=True, exist_ok=True)
            self.work = Path(tempfile.mkdtemp(prefix="zaum-rehearsal-work-"))
            cluster = Cluster()
            rid = self.prepare_database(cluster)
            return asyncio.run(self.pair(cluster, rid))
        finally:
            # Leave the process as it was: the environment and the installation reader are put back, the cluster
            # stopped and the work directory removed; a failure to clean up is raised.
            os.environ.clear()
            os.environ.update(environ)
            runtime_config.installation = installation
            try:
                if cluster is not None:
                    cluster.stop()
            finally:
                if self.work is not None and self.work.exists():
                    shutil.rmtree(self.work)

    async def pair(self, cluster, rid: int) -> int:
        from starlette.testclient import TestClient
        import runtime_config
        from agent_context import SelfDescription
        from client.client import BeingClient, ModelClient
        from rehearsal import inside as fx_inside, outside as fx_outside, script as scripts
        from rehearsal.record import Record

        keys = _keys()
        beings_dir = self.work / "beings" / self.being
        beings_dir.mkdir(parents=True)
        keys_doc = {"being": self.being, "sides": {s: {"public_key_b64": keys[s][1]} for s in keys}}
        (beings_dir / "keys.json").write_text(json.dumps(keys_doc))
        creds = self.work / "creds"
        creds.mkdir()
        fit = _fit_manifest(Path(self.a.fit_dir), self.work)
        installation = runtime_config.installation()
        installation["model_api"]["fit_profiles"] = str(fit)
        runtime_config.installation = lambda: json.loads(json.dumps(installation))  # only the fit directories
        os.environ.update(MODEL_API_BEINGS_DIR=str(self.work / "beings"),
                          MODEL_API_DSN=cluster.dsn("zaum_model_api", "zaum_models"),
                          CREDENTIALS_DIRECTORY=str(creds), BEING=self.being,
                          BEING_KEYS=str(beings_dir / "keys.json"), BEING_DSN=cluster.dsn(f"{self.being}_api", self.being))
        from apis.model.app import app as model_app
        from apis.being.app import app as being_app

        inside_fixtures, inside_sha = fx_inside.load(Path(self.a.inside_fixtures))
        outside_fixtures, outside_sha = fx_outside.load(Path(self.a.outside_fixtures), self.being)
        records = {s: Record(self.out / f"{s}.jsonl", rid, s) for s in ("inside", "outside")}
        for record in records.values():
            record.write("script", script_sha256=scripts.sha256(self.script))
        rooms = json.loads(json.dumps(inside_fixtures.get("rooms") or {}))

        cfgs = {s: json.loads(Path(getattr(self.a, f"{s}_config")).read_text()) for s in ("inside", "outside")}
        for side, cfg in cfgs.items():
            cfg["self_file"] = str(self.work / f"{side}-self.json")
            SelfDescription(cfg["self_file"], self.being, side).initialize(f"{self.being} {side}, in a rehearsal")
        (self.work / "origin.md").write_text(f"{self.being}: a scripted rehearsal.")
        import runtime_config
        cfgs["inside"].update(installation_file=str(runtime_config.installation_path()), origin_file=str(self.work / "origin.md"),
                              repo_dir=str(ROOT))

        with TestClient(model_app) as model_http, TestClient(being_app) as being_http:
            clients = {s: (_bind(BeingClient("http://testserver", private_key_pem=keys[s][0]), being_http),
                           _bind(ModelClient("http://testserver", private_key_pem=keys[s][0], timeout=60), model_http))
                       for s in keys}
            from inside.runtime import Inside
            Outside, DEFINITIONS = _outside(self.being)

            inside_matrix = fx_inside.FixtureMatrix(cfgs["inside"]["matrix_id"], inside_fixtures, records["inside"], rooms)
            inside = Inside(cfgs["inside"], inside_matrix, clients["inside"][0], clients["inside"][1],
                            self.work / "inside-state.json",
                            memory=fx_inside.FixtureMemory(cfgs["inside"]["matrix_id"], inside_fixtures, records["inside"]),
                            rehearsal=fx_inside.FixtureTools(inside_fixtures, inside_sha, records["inside"]))
            await self.grant(cluster, inside, cfgs["inside"])

            class Specialty:
                """The outside's specialty tools: definitions as in production, every run a fixture."""
                being_name = self.being

                def __init__(self):
                    self.fixture = fx_outside.FixtureOutside(outside_fixtures, outside_sha, records["outside"])

                def definitions(self):
                    # As in production, every specialty tool the outside has; each one has a fixture, and a read
                    # the fixture file does not cover fails rather than reach a real source.
                    from rehearsal.script import FIXTURE_TOOLS
                    missing = [d["function"]["name"] for d in DEFINITIONS
                               if d["function"]["name"] not in FIXTURE_TOOLS["outside"]]
                    if missing:
                        raise SystemExit(f"{self.being_name}'s outside tools {missing} have no rehearsal fixture")
                    return DEFINITIONS

                def run(self, name, args, session_id):
                    return self.fixture.run(name, args, session_id)

            outside_memory = None if cfgs["outside"].get("passive_memory") is None else fx_inside.FixtureMemory(
                cfgs["outside"]["matrix_id"], inside_fixtures, records["outside"])
            if self.store_dialogue(cfgs):
                # internal-dialogue: the outside has no Matrix at all; its dialogue is the being's store, and the
                # being API's queue wakes each side with the other's messages.
                import dialogue_store
                d = cfgs["outside"]["dialogue"]
                room = dialogue_store.StoreRoom(clients["outside"][0], self.being, inside_id=d["inside_id"],
                                                outside_id=d["outside_id"], side="outside")
                being = dialogue_store.DialogueQueue(clients["outside"][0], dialogue_store.BeingDialogue(room))
                outside = Outside(cfgs["outside"], room, being, clients["outside"][1], Specialty(),
                                           memory=outside_memory)
            else:
                outside_matrix = fx_inside.FixtureMatrix(cfgs["outside"]["matrix_id"], inside_fixtures,
                                                         records["outside"], rooms)
                outside = Outside(cfgs["outside"], outside_matrix, clients["outside"][0],
                                           clients["outside"][1], Specialty(), memory=outside_memory)
            return await self.converse(inside, outside, records, rooms, cfgs, rid)

    @staticmethod
    def store_dialogue(cfgs) -> bool:
        return cfgs["inside"]["dialogue"].get("transport") == "store"

    async def converse(self, inside, outside, records, rooms, cfgs, rid) -> int:
        dialogue_room = cfgs["inside"]["dialogue"]["room_id"]
        seen = {room: len(r.get("events", [])) for room, r in rooms.items()}
        seen.setdefault(dialogue_room, 0)
        # The inputs: every fixture event that is not in the dialogue room and not from the inside reaches the inside
        # as its Matrix sync would deliver it.
        for room_id, room in rooms.items():
            if room_id == dialogue_room:
                continue
            events = [e for e in room.get("events", []) if e.get("sender") != cfgs["inside"]["matrix_id"]]
            if events:
                await inside.queue_matrix({"rooms": {"join": {room_id: {"timeline": {"events": events}}}}}, "rehearsal")
        sides = {"inside": inside, "outside": outside}
        turns = 0
        while turns < self.a.max_turns:
            progressed = False
            for name, side in sides.items():
                work = side.being.claim(side.owner, 0)
                if work is None:
                    continue
                records[name].write("turn_start", work_id=work["id"], events=work["events"])
                outcome, record = await side.turn(work)
                side.being.finish_work(work["id"], side.owner, outcome, record.get("note"), record.get("error"), 0)
                records[name].write("turn_end", work_id=work["id"], outcome=outcome, note=record.get("note"),
                                    error=record.get("error"), cost_usd=record.get("cost_usd"))
                turns += 1
                progressed = True
                if not self.store_dialogue(cfgs):  # the store's queue carries a store dialogue; nothing to relay
                    await self.relay(rooms, seen, dialogue_room, inside, outside, cfgs)
                if outcome != "ended" or self.state(rid) != "open":
                    break
            if not progressed or self.state(rid) != "open":
                break
        return self.report(records, rid)

    async def relay(self, rooms, seen, dialogue_room, inside, outside, cfgs) -> None:
        events = rooms[dialogue_room].get("events", [])
        new, seen[dialogue_room] = events[seen[dialogue_room]:], len(events)
        for event in new:
            if event["sender"] == cfgs["inside"]["matrix_id"]:
                await outside.receive(dialogue_room, event)
            elif event["sender"] == cfgs["outside"]["matrix_id"]:
                await inside.queue_matrix({"rooms": {"join": {dialogue_room: {"timeline": {"events": [event]}}}}},
                                          "rehearsal")

    def state(self, rid) -> str:
        host = os.environ["MODEL_API_DSN"].split("host=")[1]
        return subprocess.run(["psql", "-X", "-At", "-h", host, "-U", "postgres", "-d", "zaum_models", "-c",
                               f"SELECT state FROM models.rehearsals WHERE id = {rid}"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def report(self, records, rid) -> int:
        host = os.environ["MODEL_API_DSN"].split("host=")[1]
        def q(sql):
            return subprocess.run(["psql", "-X", "-At", "-h", host, "-U", "postgres", "-d", "zaum_models", "-c", sql],
                                  capture_output=True, text=True, check=True).stdout.strip()
        rehearsal = json.loads(q(f"SELECT row_to_json(r) FROM (SELECT id, being, script_sha256, state, end_reason "
                                 f"FROM models.rehearsals WHERE id = {rid}) r"))
        steps = [json.loads(l) for l in q(f"SELECT row_to_json(s) FROM (SELECT side, step, kind, answer IS NOT NULL "
                                          f"AS answered, failure FROM models.rehearsal_steps WHERE rehearsal_id = {rid} "
                                          f"ORDER BY id) s").splitlines() if l]
        calls = [json.loads(l) for l in q("SELECT row_to_json(c) FROM (SELECT side, route, ok, cost_usd FROM "
                                          "models.calls ORDER BY id) c").splitlines() if l]
        report = {"rehearsal": rehearsal, "model_steps": steps, "calls": calls,
                  "paid_calls": [c for c in calls if c["cost_usd"] not in (0, None)],
                  "records": {s: str(r.path) for s, r in records.items()}}
        (self.out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if rehearsal["state"] == "completed" and not report["paid_calls"] else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("script", "inside-config", "outside-config", "inside-fixtures", "outside-fixtures", "fit-dir", "out"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    a = parser.parse_args(argv)
    return Run(a).run()


if __name__ == "__main__":
    sys.exit(main())
