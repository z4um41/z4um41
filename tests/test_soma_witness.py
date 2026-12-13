"""Real Postgres + 3-layer offline cryptographic verification tests for soma physical/world modeling."""
import copy
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Principal
from api.soma import RadioState, SomaObservationWindow, SomaStore
from pydantic import ValidationError
from rehearsal.cluster import Cluster
from witness.device import generate_device_keypair, sign_observation
from witness.disclosure import export_disclosure
from witness.store import WitnessStore, sha256_hex
from witness.verify import VerificationError, verify_bundle

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def soma_env():
    c = Cluster()
    try:
        c.models()
        for name in (
            "001_service_role",
            "005_outside_identity",
            "006_being_registry",
            "007_conversation_birth",
            "009_shared_inside_store",
            "010_child_processes",
            "016_outside_custody",
            "017_owner_sovereignty",
            "018_soma_observations",
        ):
            c.psql((ROOT / "api/db" / f"{name}.sql").read_text(), database="zaum_models")
        yield c
    finally:
        c.stop()


def test_soma_chain_uncertainty_and_3_layer_witness_verification(soma_env, tmp_path):
    c = soma_env
    witness = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    dev_priv, _ = generate_device_keypair()

    @asynccontextmanager
    async def startup(app):
        async def auth(request):
            tok = request.headers["authorization"]
            if tok == "Bearer soma-outside":
                return Principal("outside", "spiffe://zaum.local/outside/soma", "soma", "spiffe://zaum.local")
            if tok == "Bearer soma-inside":
                return Principal("inside", "@zaum-child-soma:zaum.local", "soma")
            if tok == "Bearer owner":
                return Principal("owner", "owner")
            raise AssertionError(tok)

        async with asyncpg.create_pool(c.dsn("zaum_api", "zaum_models"), min_size=1, max_size=4) as pool:
            app.state.pool = pool
            app.state.witness = witness
            app.state.soma = SomaStore(pool, witness=witness)
            app.state.origin = "http://testserver"
            app.state.auth = SimpleNamespace(authenticate=auth)
            yield

    app = create_app(startup=startup)
    so_hdr = {"Authorization": "Bearer soma-outside"}
    si_hdr = {"Authorization": "Bearer soma-inside"}

    w1_raw = {
        "device_id": "iphone-16-pro",
        "seq": 1,
        "prev_device_hash": None,
        "recorded_at": "2026-12-11T05:00:00Z",
        "phone_state": {
            "lat": 37.7749, "lon": -122.4194, "altitude_m": 18.2,
            "motion": "walking", "charging": False, "battery_pct": 88.0,
        },
        "coupling_state": {"mode": "in_hand", "p_attached": 0.96, "distance_m": 0.2, "signals": ["touch", "uwb"]},
        "person_state": {"status": "observed", "activity": "walking", "location_confidence": 0.95},
        "world_state": {"pressure_hpa": 1013.2, "lux": 420.0, "spl_db": 52.1},
    }
    obs1 = sign_observation(dev_priv, w1_raw)

    lidar_digest = sha256_hex(b"room-mesh-office-v1")
    w2_raw = {
        "device_id": "iphone-16-pro",
        "seq": 2,
        "prev_device_hash": obs1["observation_hash"],
        "recorded_at": "2026-12-11T05:15:00Z",
        "phone_state": {
            "lat": 37.7749, "lon": -122.4194, "altitude_m": 24.5,
            "motion": "stationary", "charging": True, "battery_pct": 94.0, "thermal_bias_c": 4.2,
        },
        "coupling_state": {"mode": "charging_desk", "p_attached": 0.08, "distance_m": 3.4, "signals": ["charger", "uwb"]},
        "person_state": {
            "status": "unobserved", "activity": None,
            "location_confidence": 0.25, "unobserved_since": "2026-12-11T05:12:00Z",
        },
        "world_state": {
            "pressure_hpa": 1012.9, "temp_c": 21.4, "humidity_pct": 44.0,
            "lux": 180.0, "spl_db": 36.0, "lidar_mesh_sha256": lidar_digest,
        },
    }
    obs2 = sign_observation(dev_priv, w2_raw)

    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        # Bad hardware signature rejected 422 before persistence
        tampered_sig = copy.deepcopy(obs1)
        tampered_sig["observation"]["phone_state"]["battery_pct"] = 10.0
        assert tc.post("/v1/soma/observations", headers=so_hdr, json={"observations": [tampered_sig]}).status_code == 422

        # Broken prev_device_hash chain rejected 409
        broken_chain = sign_observation(dev_priv, {**w2_raw, "prev_device_hash": "0" * 64})
        assert tc.post("/v1/soma/observations", headers=so_hdr, json={"observations": [broken_chain]}).status_code == 409

        # Ingest chained batch -> seals into Witness automatically
        res = tc.post("/v1/soma/observations", headers=so_hdr, json={"observations": [obs1, obs2]})
        assert res.status_code == 200, res.text
        rj = res.json()
        assert rj["accepted"] == 2 and rj["replayed"] == 0 and len(rj["witness_commits"]) == 1

        # Idempotent retry replays without duplicate writes
        replay = tc.post("/v1/soma/observations", headers=so_hdr, json={"observations": [obs1, obs2]})
        assert replay.status_code == 200 and replay.json()["accepted"] == 0 and replay.json()["replayed"] == 2

        # Inside reads latest state preserving explicit person_state.status == 'unobserved'
        st = tc.get("/v1/soma/state?device_id=iphone-16-pro", headers=si_hdr)
        assert st.status_code == 200
        sj = st.json()
        assert sj["total_observations"] == 2 and sj["anchored_observations"] == 2
        assert sj["latest"]["coupling_state"]["mode"] == "charging_desk"
        assert sj["latest"]["person_state"]["status"] == "unobserved"
        assert sj["latest"]["world_state"]["lidar_mesh_sha256"] == lidar_digest

    # Attach confirmed mock BTC proof and perform 3-layer offline verification
    commit_hash = rj["witness_commits"][0]
    p = {
        "calendar": "https://cal-a.example",
        "status": "confirmed",
        "ots_b64": "bW9jay1vdHM=",
        "btc_block_height": 900100,
        "btc_block_hash": "0" * 64,
    }
    witness.save_ots_proofs(commit_hash, [p])

    bundle = export_disclosure(witness, "soma_observation", obs2["observation_hash"])
    verified = verify_bundle(bundle, btc_headers={900100: {"hash": "0" * 64}}, require_confirmed=True)
    assert verified["verified"] is True
    assert verified["device_verified"] is True
    assert verified["ots_status"] == "confirmed"

    # Standalone CLI offline verification also checks hardware layer cleanly
    bundle_path = tmp_path / "soma_disclosure.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    cli_ok = subprocess.run(
        [sys.executable, "-m", "witness.verify", str(bundle_path)],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert cli_ok.returncode == 0
    assert json.loads(cli_ok.stdout)["device_verified"] is True

    # Tamper 1 byte in Layer 1 device observation inside an otherwise valid commit -> VerificationError
    bad_dev = copy.deepcopy(bundle)
    bad_dev["entry"]["body"]["observation"]["world_state"]["lux"] = 999.0
    with pytest.raises(VerificationError):
        verify_bundle(bad_dev)


def test_soma_radio_state_unavailable_vs_observed_and_backward_compat():
    # Backward-compatible: omitting radio_state still validates cleanly
    base_payload = {
        "device_id": "iphone-16-pro",
        "seq": 1,
        "prev_device_hash": None,
        "recorded_at": "2026-12-12T06:00:00Z",
        "phone_state": {"motion": "walking", "charging": False, "battery_pct": 85.0},
        "coupling_state": {"mode": "in_hand", "p_attached": 0.9, "signals": ["touch"]},
        "person_state": {"status": "observed", "activity": "walking", "location_confidence": 0.9},
        "world_state": {"pressure_hpa": 1013.2},
    }
    legacy = SomaObservationWindow.model_validate(base_payload)
    assert legacy.radio_state is None

    # RadioState records platform-withheld signals as "unavailable", distinct from empty observed list []
    with_radio = SomaObservationWindow.model_validate({
        **base_payload,
        "radio_state": {
            "cell": "unavailable",
            "wifi": [{"bssid_sha256": "a" * 64, "rssi_dbm": -61}],
            "bluetooth": [],
            "satellite": "unavailable",
        },
    })
    assert isinstance(with_radio.radio_state, RadioState)
    assert with_radio.radio_state.cell == "unavailable"
    assert with_radio.radio_state.bluetooth == []
    assert with_radio.radio_state.satellite == "unavailable"

    # Invalid radio signal marker (e.g. "absent" or None) is rejected
    with pytest.raises(ValidationError):
        SomaObservationWindow.model_validate({
            **base_payload,
            "radio_state": {
                "cell": "absent",
                "wifi": "unavailable",
                "bluetooth": "unavailable",
                "satellite": "unavailable",
            },
        })
