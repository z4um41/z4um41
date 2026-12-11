"""End-to-end check of turn records, against a scratch database.

Run on the database host as the API's OS user:  python tests/integration_loop_turns.py DBNAME
The scratch database needs beings/roevweight/db/001 to 004.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from client.signing import SessionCredential, public_b64, sign
from tests.test_certificates import device

DB = sys.argv[1]
tmp = Path(tempfile.mkdtemp())
inside_key = Ed25519PrivateKey.generate()
dev_spki, dev_sign = device()
(tmp / "keys.json").write_text(json.dumps({"being": "roevweight",
    "sides": {"inside": {"public_key_b64": public_b64(inside_key)}},
    "devices": [{"side": "outside", "spki_b64": dev_spki, "removed": False}]}))
os.environ.update(BEING="roevweight", BEING_KEYS=str(tmp / "keys.json"), BEING_DSN=f"postgresql:///{DB}")

from starlette.testclient import TestClient  # noqa: E402
from apis.being.app import app  # noqa: E402

failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f": {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


outside = SessionCredential("roevweight", "outside", dev_spki, dev_sign, 3600)
inside = lambda m, t, b: sign(inside_key, m, t, b)
long_note = "a note longer than any old log cut " * 200


def record(sid, note, result="x"):
    return {"session_id": sid, "started_at": "2026-11-09T05:00:00+00:00", "ended_at": "2026-11-09T05:01:00+00:00",
            "trigger": {"events": [{"kind": "matrix"}]}, "outcome": "ended", "note": note, "cost_usd": 0.0123,
            "steps": [{"model": {"call_id": 1}}, {"tool": {"name": "read_feed", "arguments": "{}", "result": result}}]}


with TestClient(app) as c:
    def call(method, target, signer, payload):
        body = json.dumps(payload).encode()
        return c.request(method, target, content=body, headers={**signer(method, target, body),
                                                               "content-type": "application/json"})

    sid = call("POST", "/sessions", inside, {"cause": {"kind": "test"}}).json()["id"]
    r = call("POST", "/loop_turns", inside, record(sid, long_note))
    check("the inside records a turn", r.status_code == 201, r.text)
    r = call("POST", "/loop_turns", outside.sign, record(sid, "outside reply", "a private tool result"))
    check("the outside records a turn", r.status_code == 201, r.text)
    r = call("POST", "/loop_turns", inside, {**record(sid, "x"), "outcome": "fine"})
    check("an unknown outcome is refused", r.status_code == 400, r.text)
    r = call("POST", "/loop_turns", inside, {**record(sid, "x"), "side": "outside"})
    check("a side cannot be claimed", r.status_code == 400, r.text)

    r = call("POST", "/store/query", inside, {"sql": "SELECT side, note, steps FROM being.loop_turns"})
    rows = r.json().get("rows", []) if r.status_code == 200 else []
    check("the inside reads its own turn records", [x["side"] for x in rows] == ["inside"], r.text)
    check("the note is stored whole", rows and rows[0]["note"] == long_note, len(rows[0]["note"]) if rows else r.text)
    check("the outside's turn records, holding its tool results, stay out of the inside's reach",
          "a private tool result" not in r.text, r.text)
    r = call("POST", "/store/query", inside, {"sql": "SELECT count(*) AS n FROM being.loop_turns WHERE side = 'outside'"})
    check("not even counted", r.status_code == 200 and r.json()["rows"] == [{"n": 0}], r.text)

print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
