"""Every refusal carries a cause and is written as one content-free line (private-api-edge 2.1)."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apis import refusals
from client.signing import Refused, Verifier, public_b64, sign


@pytest.fixture
def keys():
    inside = Ed25519PrivateKey.generate()
    return inside, Verifier({public_b64(inside): "inside"})


def cause(verifier, headers, target="/turns", now=1000):
    with pytest.raises(Refused) as refused:
        verifier.verify(headers, "GET", target, b"", now=now)
    return refused.value.cause


def test_signing_causes(keys):
    inside, verifier = keys
    assert cause(verifier, sign(Ed25519PrivateKey.generate(), "GET", "/turns", b"", now=1000)) == "unknown_key"
    assert cause(verifier, sign(inside, "GET", "/turns", b"", now=1000), target="/other") == "bad_signature"
    assert cause(verifier, sign(inside, "GET", "/turns", b"", now=1000), now=1100) == "stale_timestamp"
    assert cause(verifier, {}) == "malformed"
    signed = sign(inside, "GET", "/turns", b"", now=1000)
    verifier.verify(signed, "GET", "/turns", b"", now=1000)
    assert cause(verifier, signed) == "replayed_nonce"


def test_every_cause_is_known():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for path in ("client/signing.py", "identity/tokens.py", "apis/model/app.py", "apis/being/app.py"):
        for found in re.findall(r'cause="([a-z_]+)"|record\([^,]+, "([a-z_]+)"', (root / path).read_text()):
            assert set(filter(None, found)) <= refusals.CAUSES, (path, found)


def test_line_holds_only_api_cause_source_and_second():
    at = datetime(2026, 11, 26, 5, 40, 0, 123456, tzinfo=timezone.utc)
    text = refusals.line("being/prime", "bad_signature", "fd7a:115c:a1e0::100:1", at)
    assert text.startswith(refusals.PREFIX)
    assert json.loads(text[len(refusals.PREFIX):]) == {
        "api": "being/prime", "cause": "bad_signature", "source": "fd7a:115c:a1e0::100:1",
        "at": "2026-11-26T05:40:00Z"}


def test_unknown_cause_and_bad_source_are_errors():
    at = datetime.now(timezone.utc)
    with pytest.raises(ValueError):
        refusals.line("model", "teapot", "100.100.0.2", at)
    with pytest.raises(ValueError):
        refusals.line("model", "malformed", "someone@example.com", at)


def test_record_writes_stderr_and_needs_a_peer(capsys):
    refusals.record("model", "unknown_key", SimpleNamespace(client=SimpleNamespace(host="100.100.0.2")))
    err = capsys.readouterr().err
    assert err.startswith("zaum.refusal ") and '"cause":"unknown_key"' in err
    with pytest.raises(RuntimeError):
        refusals.record("model", "unknown_key", SimpleNamespace(client=None))


def test_an_authorization_denial_is_one_no_grant_refusal(tmp_path, capsys):
    from tests.test_memory_scope import fixture
    client, _ = fixture(tmp_path)
    capsys.readouterr()
    response = client.post('/access', json={'room_id': '!private:example'})
    assert response.status_code == 403
    lines = [l for l in capsys.readouterr().err.splitlines() if l.startswith(refusals.PREFIX)]
    assert len(lines) == 1
    event = json.loads(lines[0][len(refusals.PREFIX):])
    assert set(event) == {"api", "cause", "source", "at"}
    assert (event["api"], event["cause"], event["source"]) == ("memory", "no_grant", "127.0.0.1")


def test_an_allowed_call_writes_no_refusal(tmp_path, capsys):
    from tests.test_memory_scope import fixture
    client, _ = fixture(tmp_path)
    capsys.readouterr()
    assert client.post('/access', json={'room_id': '!own:example'}).status_code != 403
    assert refusals.PREFIX not in capsys.readouterr().err
