"""End-to-end check of the model API against a scratch database, with throwaway keys and a fake provider.

Run on the database host as the API's OS user:  python tests/integration_model_api.py DBNAME
The scratch database needs apis/model/db/001 and 002, roe's birth pointers (tools/seed_birth_pointers.py), and a
model_catalog.model_pricing_compat stand-in.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from client.signing import SessionCredential, public_b64, sign
from tests.test_certificates import device

DB = sys.argv[1]
tmp = Path(tempfile.mkdtemp())
(tmp / "beings" / "roevweight").mkdir(parents=True)
(tmp / "beings" / "newborn").mkdir()
(tmp / "creds").mkdir()
(tmp / "creds" / "huggingface").write_text("test-key")
inside_key, stranger_inside = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
dev_spki, dev_sign = device()
(tmp / "beings" / "roevweight" / "keys.json").write_text(json.dumps({"being": "roevweight",
    "sides": {"inside": {"public_key_b64": public_b64(inside_key)}},
    "devices": [{"side": "outside", "spki_b64": dev_spki, "removed": False}]}))
(tmp / "beings" / "newborn" / "keys.json").write_text(json.dumps({"being": "newborn",
    "sides": {"inside": {"public_key_b64": public_b64(stranger_inside)}}}))
os.environ.update(MODEL_API_BEINGS_DIR=str(tmp / "beings"), MODEL_API_DSN=f"postgresql:///{DB}",
                  CREDENTIALS_DIRECTORY=str(tmp / "creds"))

from starlette.testclient import TestClient  # noqa: E402
from apis.model.app import app  # noqa: E402

seen = []
failing = set()


def provider(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/audio/transcriptions"):
        seen.append({"transcription": str(request.url), "auth": request.headers.get("authorization"),
                     "has_audio": b"RIFFfakewav" in request.content, "model": b"whisper-large-v3-turbo" in request.content})
        return httpx.Response(200, json={"text": "hello there", "language": "en", "duration": 2.5,
                                         "segments": [{"id": 0, "start": 0.0, "end": 2.5, "text": "hello there"}]})
    body = json.loads(request.content)
    seen.append({"model": body["model"], "auth": request.headers.get("authorization")})
    if body["model"] in failing:
        return httpx.Response(402, json={"error": "no remaining credits"})
    return httpx.Response(200, json={"id": "req-1", "choices": [{"message": {"role": "assistant",
        "content": f"hello from {body['model']}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 100}})


failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f": {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


outside = SessionCredential("roevweight", "outside", dev_spki, dev_sign, 3600)
chat = json.dumps({"messages": [{"role": "user", "content": "hi"}]}).encode()

with TestClient(app) as c:
    app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(provider))

    def post(target, body, signer):
        return c.post(target, content=body, headers={**signer("POST", target, body), "content-type": "application/json"})

    def get(target, signer):
        return c.get(target, headers=signer("GET", target, b""))

    inside = lambda m, t, b: sign(inside_key, m, t, b)
    r = post("/chat", chat, inside)
    check("the inside's call answers on its pointer's route", r.status_code == 200 and
          r.json()["route"] == "huggingface/MiniMaxAI/MiniMax-M3", r.text)
    check("the provider got the model name and the key", seen[-1] == {"model": "MiniMaxAI/MiniMax-M3",
          "auth": "Bearer test-key"}, seen[-1:])
    check("cost is estimated from the catalog", r.json().get("cost_usd") == round((1000 * 0.28 + 100 * 1.10) / 1e6, 8),
          r.json().get("cost_usd"))
    r = post("/chat", chat, outside.sign)
    check("the outside's call answers on its own route", r.status_code == 200 and
          r.json()["route"] == "huggingface/deepseek-ai/DeepSeek-V4-Flash" and not r.json()["fallback_used"], r.text)
    failing.add("deepseek-ai/DeepSeek-V4-Flash")
    r = post("/chat", chat, outside.sign)
    check("a failing route falls to the pointer's fallback, and says so", r.status_code == 200 and
          r.json()["route"] == "huggingface/zai-org/GLM-5.3-Flash" and r.json()["fallback_used"] and
          r.json()["attempts"][0]["status"] == 402, r.text)
    failing.add("zai-org/GLM-5.3-Flash")
    r = post("/chat", chat, outside.sign)
    check("when every route fails the call fails loud", r.status_code == 502 and len(r.json()["attempts"]) == 2, r.text)
    failing.clear()
    r = post("/chat", json.dumps({"messages": [{"role": "user", "content": "x"}], "model": "anything"}).encode(), inside)
    check("a caller cannot name its own model", r.status_code == 400, r.text)
    r = get("/pointers", outside.sign)
    check("the outside is not told its models", r.status_code == 403, r.text)
    r = get("/pointers", inside)
    p = r.json()
    check("the inside is told both sides' models", r.status_code == 200 and set(p["pointers"]) == {"inside", "outside"},
          r.text)
    r = c.put("/pointers/roevweight/outside", content=b"{}", headers=sign(inside_key, "PUT", "/pointers/roevweight/outside", b"{}"))
    check("a being cannot change its own models", r.status_code == 403, r.text)
    check("the inside is told its analysis pointers too, apart from chat",
          p.get("analyses", {}).get("outside", {}).get("transcript", {}).get("route")
          == "gpuhost/openai/whisper-large-v3-turbo" and p["pointers"]["outside"]["route"].startswith("huggingface/"), p)

    r = get("/analysis/kinds", outside.sign)
    check("the outside is told which analysis kinds it can run, not their models",
          r.status_code == 200 and list(r.json()["kinds"]) == ["transcript"] and "gpuhost" not in r.text, r.text)
    import base64
    media = {"content_type": "audio/wav", "data_b64": base64.b64encode(b"RIFFfakewav").decode()}
    r = post("/analyze", json.dumps({"kind": "transcript", "media": media}).encode(), outside.sign)
    check("the outside's transcript runs on its pointer's local route", r.status_code == 200 and
          r.json()["result"]["text"] == "hello there" and r.json()["cost_usd"] == 0.0, r.text)
    check("the local route got the audio and the model name, and no key",
          seen[-1] == {"transcription": "http://100.100.0.3:8770/v1/audio/transcriptions", "auth": None,
                       "has_audio": True, "model": True}, seen[-1:])
    r = post("/analyze", json.dumps({"kind": "transcript", "media": media}).encode(), inside)
    check("a side with no pointer for a kind is refused", r.status_code == 409, r.text)
    r = post("/analyze", json.dumps({"kind": "telepathy", "media": media}).encode(), outside.sign)
    check("an unknown kind is refused", r.status_code == 400, r.text)
    r = post("/chat", chat, lambda m, t, b: sign(stranger_inside, m, t, b))
    check("a being with no pointer is refused", r.status_code == 409, r.text)
    r = post("/chat", chat, lambda m, t, b: sign(Ed25519PrivateKey.generate(), m, t, b))
    check("an unknown key is refused", r.status_code == 401, r.text)

import asyncio  # noqa: E402
import asyncpg  # noqa: E402


async def calls():
    conn = await asyncpg.connect(f"postgresql:///{DB}")
    try:
        rows = await conn.fetch("SELECT ok, route, attempts, kind, input_seconds FROM models.calls ORDER BY id")
        cols = {r["column_name"] for r in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='models' AND table_name='calls'")}
        return rows, cols
    finally:
        await conn.close()

rows, cols = asyncio.run(calls())
check("every call is recorded, failures included", [r["ok"] for r in rows] == [True, True, True, False, True], rows)
check("an analysis call is recorded with its kind and audio seconds",
      (rows[-1]["kind"], float(rows[-1]["input_seconds"])) == ("transcript", 2.5), rows[-1:])
check("no prompt or response text is kept", not cols & {"messages", "content", "response", "prompt", "response_text"},
      cols)
print("FAILED: " + ", ".join(failures) if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
