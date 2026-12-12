"""End-to-end check of a being's archive endpoints against a scratch database, with a stand-in bucket.

Run on the database host as the API's OS user:  python tests/integration_archive_api.py DBNAME
The scratch database needs beings/roevweight/db/001_dialogue.sql and 002_archive.sql.
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apis.being.archive import StorageError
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


class FakeBucket:
    """Create-only, like the real bucket under the archive account's permissions."""
    def __init__(self):
        self.objects = {}

    def create(self, name, data, content_type, sha256):
        if not name.startswith("roevweight/"):
            raise StorageError(f"{name} is outside roevweight/")
        if name in self.objects:
            raise StorageError(f"{name} already exists")
        self.objects[name] = data

    def read(self, name):
        return self.objects[name]


failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f": {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


outside = SessionCredential("roevweight", "outside", dev_spki, dev_sign, 3600)
inside = lambda m, t, b: sign(inside_key, m, t, b)

with TestClient(app) as c:
    bucket = FakeBucket()
    app.state.bucket = bucket

    def call(method, target, signer, body=b"", ctype="application/json"):
        return c.request(method, target, content=body, headers={**signer(method, target, body), "content-type": ctype})

    item = json.dumps({"local_id": "feed-0001-abcdef", "kind": "feed_read", "captured_at": "2026-11-09T02:00:00Z",
                       "text": "three videos", "source": {"tool": "read_feed"}}).encode()
    r = call("POST", "/archive/items", outside.sign, item)
    check("the outside stores a text item", r.status_code == 201 and r.json()["stored"], r.text)
    r = call("POST", "/archive/items", outside.sign, item)
    check("a retried upload is recognized, not duplicated", r.status_code == 200 and r.json()["already"], r.text)
    changed = json.dumps({**json.loads(item), "text": "four videos"}).encode()
    r = call("POST", "/archive/items", outside.sign, changed)
    check("the same id with different content is refused", r.status_code == 409, r.text)
    r = call("POST", "/archive/items", inside, item)
    check("the inside cannot write the archive", r.status_code == 403, r.text)

    data = b"\x89PNG fake frame bytes"
    sha = hashlib.sha256(data).hexdigest()
    q = f"kind=frame&content_type=image%2Fpng&captured_at=2026-11-09T02%3A00%3A05Z&sha256={sha}"
    r = call("PUT", f"/archive/blobs/frame-0001-abcdef?{q}", outside.sign, data, "application/octet-stream")
    check("the outside stores a media file in its folder", r.status_code == 201 and
          r.json()["item"]["object_name"] == "roevweight/2026/11/09/frame-0001-abcdef" and
          bucket.objects.get("roevweight/2026/11/09/frame-0001-abcdef") == data, r.text)
    r = call("PUT", f"/archive/blobs/frame-0001-abcdef?{q}", outside.sign, data, "application/octet-stream")
    check("a retried media upload is recognized", r.status_code == 200 and r.json()["already"], r.text)
    bad = q.replace(sha, "0" * 64)
    r = call("PUT", f"/archive/blobs/frame-0002-abcdef?{bad}", outside.sign, data, "application/octet-stream")
    check("a file whose checksum does not match is refused", r.status_code == 400, r.text)
    bucket.objects["roevweight/2026/11/09/frame-0003-abcdef"] = data
    q3 = q
    r = call("PUT", f"/archive/blobs/frame-0003-abcdef?{q3}", outside.sign, data, "application/octet-stream")
    check("a file stored but not indexed is indexed when it matches", r.status_code == 201, r.text)
    bucket.objects["roevweight/2026/11/09/frame-0004-abcdef"] = b"something else"
    r = call("PUT", f"/archive/blobs/frame-0004-abcdef?{q}", outside.sign, data, "application/octet-stream")
    check("a file stored with other content is refused", r.status_code == 409, r.text)
    r = call("GET", "/archive/items/feed-0001-abcdef", outside.sign)
    check("the outside reads an item back with its text", r.status_code == 200 and r.json()["item"]["text"] == "three videos", r.text)
    r = call("GET", "/archive/items/feed-0001-abcdef", inside)
    check("the inside cannot read the archive here", r.status_code == 403, r.text)
    r = call("POST", "/archive/find", outside.sign, json.dumps({"kind": "frame"}).encode(), "application/json")
    found = r.json().get("items", []) if r.status_code == 200 else []
    check("the outside finds its own items by kind, newest first, without their text",
          found and all(i["kind"] == "frame" for i in found) and found == sorted(found, key=lambda i: -i["id"])
          and "text" not in found[0], r.text)
    r = call("POST", "/archive/find", inside, b"{}", "application/json")
    check("the inside cannot list the archive", r.status_code == 403, r.text)
    r = c.get("/archive/blobs/frame-0001-abcdef", headers=outside.sign("GET", "/archive/blobs/frame-0001-abcdef", b""))
    check("the outside reads an archived file back from the bucket", r.status_code == 200 and r.content == data,
          r.status_code)
    r = c.get("/archive/blobs/frame-0001-abcdef", headers=inside("GET", "/archive/blobs/frame-0001-abcdef", b""))
    check("the inside cannot", r.status_code == 403, r.text)
    bucket.objects["roevweight/2026/11/09/frame-0001-abcdef"] = b"tampered"
    r = c.get("/archive/blobs/frame-0001-abcdef", headers=outside.sign("GET", "/archive/blobs/frame-0001-abcdef", b""))
    check("a file that no longer matches its SHA-256 is refused", r.status_code == 500 and "SHA-256" in r.text, r.text)

print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
