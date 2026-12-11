"""End-to-end check of scheduled messages, against a scratch database.

Run on the database host as the API's OS user:  python tests/integration_schedule.py DBNAME
The scratch database needs beings/roevweight/db/001 to 008.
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
    def call(method, target, signer, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b""
        return c.request(method, target, content=body, headers={**signer(method, target, body),
                                                               "content-type": "application/json"})

    r = call("POST", "/schedule", inside, {"text": "check TikTok", "room_id": "!r:zaum.ai",
                                           "at": "2026-01-01T09:00:00+00:00", "every_s": 3600, "why": "a habit"})
    check("the inside schedules a repeating message", r.status_code == 201, r.text)
    sid = r.json()["scheduled"]["id"]
    r = call("POST", "/schedule", inside, {"text": "once", "room_id": "!r:zaum.ai", "at": "2099-01-01T09:00:00+00:00"})
    once = r.json()["scheduled"]["id"]
    r = call("POST", "/schedule", inside, {"text": "x", "room_id": "!r:zaum.ai", "at": "2026-01-01T09:00:00"})
    check("a time without its offset is refused", r.status_code == 400, r.text)
    r = call("POST", "/schedule", outside.sign, {"text": "x", "room_id": "!r", "at": "2026-01-01T09:00:00+00:00"})
    check("the outside cannot schedule", r.status_code == 403, r.text)
    r = call("GET", "/schedule?due=1", inside)
    check("what is due is listed, and only that", [s["id"] for s in r.json()["schedule"]] == [sid], r.text)
    r = call("POST", f"/schedule/{sid}/sent", inside, {"event": "$e1"})
    s = r.json()["scheduled"]
    from datetime import datetime, timezone
    check("a repeating message moves on past now, on its own beat", s["sent_count"] == 1 and
          datetime.fromisoformat(s["next_at"]) > datetime.now(timezone.utc) and s["next_at"].endswith(":00:00+00:00"), s)
    r = call("GET", "/schedule?due=1", inside)
    check("then nothing is due", r.json()["schedule"] == [], r.text)
    r = call("POST", f"/schedule/{once}/cancel", inside)
    check("a message is cancelled", r.status_code == 200 and r.json()["scheduled"]["cancelled_at"], r.text)
    r = call("POST", f"/schedule/{once}/cancel", inside)
    check("and stays cancelled", r.status_code in (404, 409), r.text)

print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
