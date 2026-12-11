"""End-to-end tests for isolated per-person host provisioning, phone-to-phone onboarding, and self-host export."""
import io
import json
import tarfile
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from host import DryRunRuntime, HostStore, PersonProvisioner, create_host_app
from host.onboarding import OnboardingCoordinator
from outsides.face import HostControlPlaneHandoff, create_face_app


def test_per_person_isolation_provision_and_self_host_export(tmp_path):
    store = HostStore(tmp_path / "host.db")
    runtime = DryRunRuntime()
    prov = PersonProvisioner(tmp_path, store, runtime=runtime, base_domain="example.test")

    alice = prov.provision_person("alice", display_name="Alice", invited_by="owner")
    bob = prov.provision_person("bob", display_name="Bob", invited_by="owner")

    assert alice["api_port"] != bob["api_port"]
    assert alice["face_port"] != bob["face_port"]
    assert alice["synapse_port"] != bob["synapse_port"]

    alice_dir = Path(alice["data_dir"])
    bob_dir = Path(bob["data_dir"])
    assert (alice_dir / "credentials/outside-jwt.key").read_bytes() != (bob_dir / "credentials/outside-jwt.key").read_bytes()
    assert (alice_dir / "credentials/custody-key").read_bytes() != (bob_dir / "credentials/custody-key").read_bytes()

    alice_cfg = json.loads((alice_dir / "zaum-api-config.json").read_text(encoding="utf-8"))
    bob_cfg = json.loads((bob_dir / "zaum-api-config.json").read_text(encoding="utf-8"))
    assert alice_cfg["models_dsn"].endswith("/zaum_alice")
    assert bob_cfg["models_dsn"].endswith("/zaum_bob")

    alice_hs = (alice_dir / "synapse/homeserver.yaml").read_text(encoding="utf-8")
    bob_hs = (bob_dir / "synapse/homeserver.yaml").read_text(encoding="utf-8")
    assert "database: synapse_alice" in alice_hs
    assert "database: synapse_bob" in bob_hs

    alice_compose = (alice_dir / "compose.yaml").read_text(encoding="utf-8")
    bob_compose = (bob_dir / "compose.yaml").read_text(encoding="utf-8")
    assert "zaum_net_alice" in alice_compose and "zaum_net_bob" not in alice_compose
    assert "zaum_net_bob" in bob_compose and "zaum_net_alice" not in bob_compose

    # Populate witness file in alice only and verify export excludes bob completely
    (alice_dir / "witness/HEAD").write_text("alice-head-hash", encoding="ascii")
    (bob_dir / "witness/HEAD").write_text("bob-head-hash", encoding="ascii")

    bundle = prov.export_self_host_bundle("alice")
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as tar:
        names = tar.getnames()
        assert "zaum-alice/compose.yaml" in names
        assert "zaum-alice/installation.json" in names
        assert "zaum-alice/zaum-api-config.json" in names
        assert "zaum-alice/postgres/init-dbs.sql" in names
        assert "zaum-alice/README-SELFHOST.md" in names
        assert "zaum-alice/witness/HEAD" in names
        assert not any("bob" in n for n in names)


def test_phone_to_phone_onboarding_e2e_through_face_and_host_api(tmp_path):
    admin_secret = "host-admin-secret-token"
    host_app = create_host_app(root_dir=tmp_path, admin_token=admin_secret, public_host_url="https://host.test")

    # Auth boundary on admin routes
    with TestClient(host_app) as hc:
        assert hc.get("/v1/host/people").status_code == 401
        assert hc.get("/v1/host/people", headers={"Authorization": "Bearer wrong"}).status_code == 401

    # Wire Owner A's Face to Host Control Plane via ASGITransport
    async_host_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=host_app), base_url="https://host.test")
    handoff = HostControlPlaneHandoff("https://host.test", admin_secret, http=async_host_client)
    face_app = create_face_app(handoff=handoff)

    with TestClient(face_app) as fc, TestClient(host_app) as hc:
        # Friend B asks to get their own ZAUM on Owner A's live call
        res = fc.post(
            "/v1/face/handoff",
            json={"caller_name": "Friend B", "caller_phone": "+15550199", "invited_by": "Owner A"},
        )
        assert res.status_code == 201, res.text
        data = res.json()
        person_id = data["person_id"]
        session_id = data["session_id"]
        tok = data["onboarding_token"]
        assert person_id.startswith("friend_b_")
        assert "completely separate and isolated from Owner A's ZAUM" in data["face_greeting"]
        assert "<Connect><Stream url=" in data["transfer_twiml"]

        # TwiML transfer webhook returns XML
        tw = hc.post(f"/v1/host/onboarding/sessions/{session_id}/twiml")
        assert tw.status_code == 200
        assert "application/xml" in tw.headers["content-type"]
        assert "<Connect><Stream url=" in tw.text

        # Wrong claim token refused 403
        bad = hc.post(f"/v1/host/onboarding/sessions/{session_id}/claim", json={"onboarding_token": "wrong"})
        assert bad.status_code == 403

        # Valid claim rotates owner-token with no-store
        old_owner_tok = (Path(tmp_path / "people" / person_id / "credentials/owner-token")).read_text().strip()
        ok = hc.post(f"/v1/host/onboarding/sessions/{session_id}/claim", json={"onboarding_token": tok})
        assert ok.status_code == 200, ok.text
        assert ok.headers["cache-control"] == "no-store"
        claimed = ok.json()
        assert claimed["claimed"] is True
        assert claimed["person_id"] == person_id
        assert claimed["owner_token"] != old_owner_tok
        assert (Path(tmp_path / "people" / person_id / "credentials/owner-token")).read_text().strip() == claimed["owner_token"]

        # Replay of claimed session refused 409
        replay = hc.post(f"/v1/host/onboarding/sessions/{session_id}/claim", json={"onboarding_token": tok})
        assert replay.status_code == 409

        # Admin 1-click export endpoint streams valid gzipped tarball
        exp = hc.post(
            f"/v1/host/people/{person_id}/export-bundle",
            headers={"Authorization": f"Bearer {admin_secret}"},
        )
        assert exp.status_code == 200
        assert exp.headers["cache-control"] == "no-store"
        with tarfile.open(fileobj=io.BytesIO(exp.content), mode="r:gz") as tar:
            assert f"zaum-{person_id}/README-SELFHOST.md" in tar.getnames()


def test_expired_onboarding_session_returns_410(tmp_path):
    store = HostStore(tmp_path / "host.db")
    prov = PersonProvisioner(tmp_path, store)
    coord = OnboardingCoordinator(store, prov, ttl_s=-5)
    started = coord.start_phone_onboarding(caller_name="Expired", caller_phone=None, invited_by="Owner")
    host_app = create_host_app(root_dir=tmp_path, admin_token="adm")
    # Use host_app wired over same host.db to assert 410 HTTP behavior
    with TestClient(host_app) as hc:
        res = hc.post(
            f"/v1/host/onboarding/sessions/{started['session_id']}/claim",
            json={"onboarding_token": started["onboarding_token"]},
        )
        assert res.status_code == 410
