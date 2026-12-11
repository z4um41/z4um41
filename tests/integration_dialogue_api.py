"""End-to-end check of a being's API against a scratch database, with throwaway keys.

Run on the database host as the API's OS user:  python tests/integration_dialogue_api.py DBNAME
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from client.client import BeingClient
from client.signing import SessionCredential, public_b64, sign
from tests.test_certificates import device

DB, PORT = sys.argv[1], 8479
URL = f"http://127.0.0.1:{PORT}"
keys = {side: Ed25519PrivateKey.generate() for side in ("inside", "outside")}
pem = {s: k.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()) for s, k in keys.items()}
tmp = Path(tempfile.mkdtemp())
dev_spki, dev_sign = device()
(tmp / "keys.json").write_text(json.dumps({"being": "roevweight",
    "sides": {"inside": {"public_key_b64": public_b64(keys["inside"])}},
    "devices": [{"side": "outside", "spki_b64": dev_spki, "removed": False}]}))
env = dict(os.environ, BEING="roevweight", BEING_KEYS=str(tmp / "keys.json"), BEING_DSN=f"postgresql:///{DB}")
server = subprocess.Popen([sys.executable, "-m", "uvicorn", "apis.being.app:app", "--host", "127.0.0.1",
                           "--port", str(PORT), "--log-level", "warning"], env=env)
failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f": {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def status(method, target, key, body=b""):
    h = sign(key, method, target, body)
    return httpx.request(method, URL + target, content=body, headers=h).status_code


outside_cred = SessionCredential("roevweight", "outside", dev_spki, dev_sign, 3600)


def certified_status(method, target, body=b""):
    return httpx.request(method, URL + target, content=body, headers=outside_cred.sign(method, target, body)).status_code


try:
    for _ in range(50):
        try:
            httpx.get(URL + "/turns", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.2)
    inside = BeingClient(URL, pem["inside"])
    outside = BeingClient(URL, credential=SessionCredential("roevweight", "outside", dev_spki, dev_sign, 3600))
    s = inside.start_session({"kind": "test"})
    check("inside starts a session", s["id"] > 0)
    check("outside cannot start a session",
          certified_status("POST", "/sessions", b'{"cause":{"kind":"x"}}') == 403)
    t1 = inside.say(s["id"], "harvest please")
    check("inside turn is seq 1 and spoken as inside", t1["seq"] == 1 and t1["speaker"] == "inside")
    got = outside.wait(0, 1)
    check("outside receives the inside's turn", [t["body"] for t in got] == ["harvest please"])
    check("inside does not receive its own turn", inside.wait(0, 0) == [])

    result = {}
    def waiter():
        start = time.monotonic()
        result["turns"] = inside.wait(t1["id"], 20)
        result["s"] = time.monotonic() - start
    th = threading.Thread(target=waiter)
    th.start()
    time.sleep(1.5)
    outside.say(s["id"], "harvest report", {"archive": "test"})
    th.join()
    check("a waiting inside wakes when the outside speaks",
          [t["body"] for t in result["turns"]] == ["harvest report"] and result["s"] < 5, result)
    check("outside cannot end the session",
          certified_status("POST", f"/sessions/{s['id']}/end", b'{"ending":{"by":"outside"}}') == 403)
    inside.end_session(s["id"], {"by": "inside", "why": "test done"})
    r = httpx.post(URL + f"/sessions/{s['id']}/turns", content=b'{"body":"late"}',
                   headers=sign(keys["inside"], "POST", f"/sessions/{s['id']}/turns", b'{"body":"late"}'))
    check("a turn after the end is refused", r.status_code == 409, r.text)
    stranger = Ed25519PrivateKey.generate()
    check("an unknown key is refused", status("GET", "/turns", stranger) == 401)
    check("the retired direct outside key is refused", status("GET", "/turns", keys["outside"]) == 401)
    _, rogue_sign = device()
    rogue = SessionCredential("roevweight", "outside", dev_spki, rogue_sign, 3600)
    r = httpx.get(URL + "/turns", headers=rogue.sign("GET", "/turns", b""))
    check("a certificate not signed by the registered device is refused", r.status_code == 401, r.text)
    h = sign(keys["inside"], "GET", "/turns", b"")
    first = httpx.get(URL + "/turns", headers=h).status_code
    check("a replayed request is refused", first == 200 and httpx.get(URL + "/turns", headers=h).status_code == 401)
    full = outside.session(s["id"])
    check("both sides read the whole session",
          [t["speaker"] for t in full["turns"]] == ["inside", "outside"] and full["session"]["ended_at"])
finally:
    server.terminate()
    server.wait(10)
print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
