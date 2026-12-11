"""End-to-end check of the inside's store query and reported archive search, against a scratch database.

Run on the database host as the API's OS user:  python tests/integration_inside_reads.py DBNAME
The scratch database needs beings/roevweight/db/001, 002 and 003, and a twitterbot_import.manifest table.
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

    sid = call("POST", "/sessions", inside, {"cause": {"kind": "test"}}).json()["id"]
    call("POST", "/archive/items", outside.sign, {"local_id": "feed-0001-abcdef", "kind": "feed_read",
         "captured_at": "2026-11-09T02:00:00Z", "text": "a video about salmon roe on toast", "session_id": sid})
    call("POST", "/archive/items", outside.sign, {"local_id": "feed-0002-abcdef", "kind": "feed_read",
         "captured_at": "2026-11-09T02:01:00Z", "text": "a parrot rescue", "session_id": sid})

    r = call("POST", "/store/query", inside, {"sql": "SELECT count(*) AS n FROM twitterbot_import.manifest"})
    check("the inside reads its imported records", r.status_code == 200 and r.json()["rows"] == [{"n": 1}], r.text)
    r = call("POST", "/store/query", inside, {"sql": "SELECT speaker FROM being.dialogue"})
    check("the inside reads its dialogue", r.status_code == 200, r.text)
    r = call("POST", "/store/query", inside, {"sql": "SELECT * FROM being.archive"})
    check("the private archive is not readable through the store query", r.status_code == 400 and
          "permission denied" in r.text, r.text)
    r = call("POST", "/store/query", inside, {"sql": "DELETE FROM being.sessions"})
    check("the store query cannot write", r.status_code == 400 and "read-only" in r.text, r.text)
    r = call("POST", "/store/query", inside, {"sql": "SET ROLE roevweight; SELECT 1"})
    check("the store query cannot switch roles", r.status_code == 400, r.text)
    r = call("POST", "/store/query", inside, {"sql": "SELECT set_config('role', 'roevweight', true), "
                                                     "(SELECT count(*) FROM being.archive)"})
    check("switching roles inside the query cannot reach the archive", r.status_code == 400, r.text)
    r = call("POST", "/store/query", inside, {"sql": "WITH x AS (SELECT set_config('role', 'roevweight_outside', true)) "
                                                     "SELECT (SELECT count(*) FROM x), (SELECT count(*) FROM being.archive)"})
    check("nor through a preceding expression", r.status_code == 400, r.text)
    r = call("POST", "/store/query", outside.sign, {"sql": "SELECT 1"})
    check("the outside cannot use the inside's store query", r.status_code == 403, r.text)

    r = call("POST", "/archive/search", inside, {"query": "salmon", "session_id": sid})
    check("the inside's archive search finds by text", r.status_code == 201 and r.json()["found"] == 1, r.text)
    turn = r.json()["turn"]
    check("the search and its results are written into the dialogue as the inside's turn",
          turn["speaker"] == "inside" and "salmon roe on toast" in turn["body"] and
          turn["refs"]["found"] == ["feed-0001-abcdef"], turn)
    r = c.get("/turns?after=0&wait=0", headers=outside.sign("GET", "/turns?after=0&wait=0", b""))
    check("the outside receives the search as a turn", any("I searched my private archive" in t["body"]
                                                         for t in r.json()["turns"]), r.text)
    r = call("POST", "/archive/search", outside.sign, {"query": "salmon", "session_id": sid})
    check("only the inside uses the reported search", r.status_code == 403, r.text)

print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
