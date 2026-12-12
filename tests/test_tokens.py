"""ЗАУМ outside tokens (internal-dialogue 3.2/3.3): every factor on every call, and which failures revoke."""
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from identity import tokens as t

NOW = 1_800_000_000
VOUCHED = {"outside_id": 3, "being": "skywatch", "unit": "zaum-skywatch-outside.service", "unix_user": "zaum-skywatch",
           "grants": [{"grant_id": 1, "service": "being", "operations": ["dialogue.send", "dialogue.read"],
                       "data": {}, "expires_at": None},
                      {"grant_id": 2, "service": "model", "operations": ["chat"], "data": {},
                       "expires_at": "2027-01-16T00:00:00+00:00"}]}
URL = "http://being.local/dialogue"


@pytest.fixture
def world():
    broker, session = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    brokers = t.Brokers.load({"homehost-1": {"host": "homehost", "jwk": t.jwk(broker.public_key())}})
    token = t.issue(broker, kid="homehost-1", host="homehost", vouched=VOUCHED,
                    session_jwk=t.jwk(session.public_key()), now=NOW)
    used, deny = set(), {}

    def seen(jti, until):
        hit = jti in used
        used.add(jti)
        return hit

    def check(tok=None, prf=None, *, method="POST", url=URL, service="being", operation="dialogue.send",
              host="homehost", now=NOW + 5):
        tok = tok or token
        prf = prf or t.proof(session, method=method, url=url, token=tok, now=now)
        return t.check(tok, prf, method=method, url=url, service=service, operation=operation, service_host=host,
                       brokers=brokers, now=now, seen=seen, denied=lambda jti, oid: deny.get(jti) or deny.get(oid))
    return {"broker": broker, "session": session, "token": token, "check": check, "deny": deny, "brokers": brokers}


def refused(fn, match, revoke):
    with pytest.raises(t.Refused, match=match) as e:
        fn()
    assert e.value.revoke is revoke


def test_a_valid_call_passes_with_its_claims(world):
    claims = world["check"]()
    assert (claims["outside_id"], claims["ctx"]["host"], claims["exp"] - claims["iat"]) == (3, "homehost", 600)


def test_a_copied_token_without_the_session_key_is_refused_and_revoked(world):
    thief = Ed25519PrivateKey.generate()
    forged = t.proof(thief, method="POST", url=URL, token=world["token"], now=NOW + 5)
    refused(lambda: world["check"](prf=forged), "another key than the token's session key", True)


def test_a_token_from_another_host_or_an_untrusted_broker_is_refused(world):
    refused(lambda: world["check"](host="gpuhost"), "issued on homehost", True)
    other = Ed25519PrivateKey.generate()
    stray = t.issue(other, kid="homehost-1", host="homehost", vouched=VOUCHED,
                    session_jwk=t.jwk(world["session"].public_key()), now=NOW)
    refused(lambda: world["check"](tok=stray), "token signature does not verify", False)


def test_expiry_freshness_replay_and_request_binding(world):
    refused(lambda: world["check"](now=NOW + 600), "expired", False)
    old = t.proof(world["session"], method="POST", url=URL, token=world["token"], now=NOW - 120)
    refused(lambda: world["check"](prf=old), "not fresh", False)
    once = t.proof(world["session"], method="POST", url=URL, token=world["token"], now=NOW + 5)
    world["check"](prf=once)
    refused(lambda: world["check"](prf=once), "already used", False)
    elsewhere = t.proof(world["session"], method="GET", url=URL, token=world["token"], now=NOW + 5)
    refused(lambda: world["check"](prf=elsewhere), "another request", False)


def test_grants_bound_the_call_and_an_ended_grant_no_longer_counts(world):
    refused(lambda: world["check"](service="memory", operation="search"), "no grant for memory/search", False)
    world["check"](service="model", operation="chat")
    ends = 1_800_057_600  # the model grant's expires_at, 2027-01-16T00:00:00Z
    token = t.issue(world["broker"], kid="homehost-1", host="homehost", vouched=VOUCHED,
                    session_jwk=t.jwk(world["session"].public_key()), now=ends - 300)
    world["check"](tok=token, service="model", operation="chat", now=ends - 10)
    # The token is still valid; the grant inside it has ended.
    refused(lambda: world["check"](tok=token, service="model", operation="chat", now=ends + 100),
            "no grant for model/chat", False)


def test_the_deny_list_comes_first(world):
    world["deny"][3] = "repeated calls outside its grants"
    refused(lambda: world["check"](), "revoked: repeated calls outside its grants", False)


@pytest.mark.parametrize("bad", ["W10.W10.eA", "e30.W10.eA", "W10.e30.eA", "bnVsbA.e30.eA", "IjEi.e30.eA"])
def test_a_token_or_proof_that_is_not_two_json_objects_is_refused(world, bad):
    refused(lambda: world["check"](tok=bad, prf=t.proof(world["session"], method="POST", url=URL, token=bad,
                                                        now=NOW + 5)), "malformed JWS", False)
    refused(lambda: world["check"](prf=bad), "malformed JWS", False)


@pytest.mark.parametrize("change", [
    {"ctx": []}, {"cnf": "x"}, {"grants": {}}, {"grants": [[]]}, {"outside_id": "3"}, {"jti": 7},
    {"grants": [{"service": "being", "operations": "dialogue.send"}]},
    {"grants": [{"service": "being", "operations": ["dialogue.send"], "expires_at": "soon"}]},
])
def test_broker_signed_claims_of_the_wrong_shape_are_refused(world, change):
    now = NOW
    claims = {"iss": "broker:homehost", "sub": "outside:3", "being": "skywatch", "outside_id": 3,
              "grants": VOUCHED["grants"], "ctx": {"host": "homehost", "unit": VOUCHED["unit"],
                                                   "unix_user": VOUCHED["unix_user"]},
              "cnf": {"jkt": t.thumbprint(t.jwk(world["session"].public_key()))}, "iat": now, "exp": now + 600,
              "jti": "j-1", **change}
    tok = t.sign({"alg": "EdDSA", "typ": "at+jwt", "kid": "homehost-1"}, claims, world["broker"])
    refused(lambda: world["check"](tok=tok), "malformed token", False)


def test_a_proof_key_that_is_not_an_ed25519_key_is_refused(world):
    refused(lambda: t._public({"kty": "OKP", "crv": "Ed25519", "x": "AAAA"}), "not an Ed25519 public key", True)
    refused(lambda: t.thumbprint(["not", "a", "key"]), "not an Ed25519 JWK", True)


def test_the_lifetime_is_fixed_at_ten_minutes(world):
    import inspect
    assert "lifetime_s" not in inspect.signature(t.issue).parameters
    for lifetime in (3600, 601, 599):
        claims = {"iss": "broker:homehost", "sub": "outside:3", "being": "skywatch", "outside_id": 3,
                  "grants": VOUCHED["grants"], "ctx": {"host": "homehost", "unit": VOUCHED["unit"],
                                                       "unix_user": VOUCHED["unix_user"]},
                  "cnf": {"jkt": t.thumbprint(t.jwk(world["session"].public_key()))}, "iat": NOW,
                  "exp": NOW + lifetime, "jti": f"j-{lifetime}"}
        tok = t.sign({"alg": "EdDSA", "typ": "at+jwt", "kid": "homehost-1"}, claims, world["broker"])
        refused(lambda: world["check"](tok=tok), f"lasts {lifetime} s", False)
