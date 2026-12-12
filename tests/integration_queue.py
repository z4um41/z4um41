"""End-to-end check of the queue and its work, against a scratch database.

Run on the database host as the API's OS user:  python tests/integration_queue.py DBNAME
The scratch database needs beings/roevweight/db/001 to 006.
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


with TestClient(app) as c:
    def call(method, target, signer, payload):
        body = json.dumps(payload).encode()
        return c.request(method, target, content=body, headers={**signer(method, target, body),
                                                               "content-type": "application/json"})

    def claim(owner, wait=0, signer=inside):
        return call("POST", "/work/claim", signer, {"owner": owner, "wait": wait})

    r = call("POST", "/queue", inside, {"source_key": "matrix:$a", "kind": "matrix", "payload": {"body": "hi"}})
    check("an event is queued", r.status_code == 201 and r.json()["queued"], r.text)
    r = call("POST", "/queue", inside, {"source_key": "matrix:$a", "kind": "matrix", "payload": {"body": "hi"}})
    check("the same event is queued once", r.status_code == 200 and not r.json()["queued"], r.text)

    w = claim("w1").json()["work"]
    check("a worker takes the waiting events as work", w and w["attempt"] == 1 and len(w["events"]) == 1, w)
    wid = w["id"]
    call("POST", "/queue", inside, {"source_key": "matrix:$b", "kind": "matrix", "payload": {"body": "more"}})
    r = claim("w2")
    check("while work runs under a lease, nothing else is taken", r.json()["work"] is None, r.text)
    r = call("POST", f"/work/{wid}/append", inside, {"owner": "w2", "messages": [{"x": 1}], "steps": []})
    check("only the holder saves progress", r.status_code == 409, r.text)
    r = call("POST", f"/work/{wid}/append", inside, {"owner": "w1", "messages": [{"role": "user"}, {"role": "assistant"}],
                                                   "steps": [{"model": {}}]})
    check("the holder saves progress", r.status_code == 200 and r.json() == {"messages": 2, "steps": 1}, r.text)
    r = call("POST", f"/work/{wid}/finish", inside, {"owner": "w1", "outcome": "retry", "retry_after_s": 1,
                                                   "error": "504"})
    check("work goes back to be retried", r.status_code == 200 and r.json()["state"] == "retrying", r.text)
    r = claim("w2")
    check("not before it is due", r.json()["work"] is None, r.text)
    r = claim("w2", wait=5)
    w = r.json()["work"]
    check("when due, another worker continues it, with its progress and the event that arrived meanwhile",
          w and w["id"] == wid and w["attempt"] == 2 and len(w["messages"]) == 2 and
          [e["taken_on_attempt"] for e in w["events"]] == [1, 2], r.text)
    r = claim("w2")
    w = r.json()["work"]
    check("the same worker, restarted, takes back what it holds", w and w["id"] == wid and w["attempt"] == 3, r.text)
    r = call("POST", f"/work/{wid}/finish", inside, {"owner": "w2", "outcome": "ended", "note": "done"})
    check("work ends", r.status_code == 200 and r.json()["state"] == "ended", r.text)
    r = call("POST", f"/work/{wid}/finish", inside, {"owner": "w2", "outcome": "ended"})
    check("ended work stays ended", r.status_code == 409, r.text)
    check("with nothing waiting there is no work", claim("w1").json()["work"] is None)

    sid = call("POST", "/sessions", inside, {"cause": {"kind": "test"}}).json()["id"]
    call("POST", f"/sessions/{sid}/turns", inside, {"body": "read the feed"})
    r = call("POST", f"/sessions/{sid}/turns", outside.sign, {"body": "Five videos"})
    w = claim("w1", wait=2).json()["work"]
    check("the outside's turn queues itself for the inside", w and [e["kind"] for e in w["events"]] == ["outside"]
          and w["events"][0]["body"] == "Five videos", w)
    check("the inside's own turn does not queue for the inside", w and len(w["events"]) == 1)
    o = claim("o0", signer=outside.sign).json()["work"]
    check("the inside's turn queues itself for the outside", o and [e["kind"] for e in o["events"]] == ["inside"]
          and o["events"][0]["body"] == "read the feed", o)
    call("POST", f"/work/{o['id']}/finish", outside.sign, {"owner": "o0", "outcome": "ended"})

    r = call("POST", "/queue", outside.sign, {"source_key": "x:1", "kind": "x", "payload": {}})
    check("the outside queues for itself", r.status_code == 201, r.text)
    w2 = claim("o1", signer=outside.sign).json()["work"]
    check("and takes only its own", w2 and [e["source_key"] for e in w2["events"]] == ["x:1"], w2)
    r = call("POST", f"/work/{w2['id']}/append", inside, {"owner": "o1", "messages": [], "steps": []})
    check("the inside cannot touch the outside's work", r.status_code == 404, r.text)

    r = call("POST", "/store/query", inside, {"sql": "SELECT side, state, attempt FROM being.work ORDER BY id"})
    check("the inside reads how its own turns went", r.status_code == 200 and
          [x["side"] for x in r.json()["rows"]] == ["inside", "inside"], r.text)
    r = call("POST", "/store/query", inside, {"sql": "SELECT messages FROM being.work"})
    check("but not their content", r.status_code == 400 and "permission denied" in r.text, r.text)

print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
