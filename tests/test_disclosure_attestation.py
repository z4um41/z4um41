"""Offline verification tests for disclosure attestation tiers and unobserved intervals (Task 1.3)."""
from __future__ import annotations

import copy

import pytest

from witness import VerificationError, WitnessStore, export_disclosure, verify_bundle
from witness.device import generate_device_keypair, sign_observation


def test_self_reported_disclosure_and_tamper_detection(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    rec = {
        "kind": "location_note",
        "id": "loc-1",
        "body": {"lat": 37.7749, "lon": -122.4194, "note": "coffee shop"},
    }
    store.commit_tick([rec])

    bundle = export_disclosure(store, "location_note", "loc-1")
    assert bundle["attestation"] == {"tier": "self_reported", "attester": None}
    assert bundle["unobserved_intervals"] == []
    assert "disclosure_signature_b64" in bundle

    summary = verify_bundle(bundle)
    assert summary["verified"] is True
    assert summary["attestation"] == {"tier": "self_reported", "attester": None}
    assert summary["unobserved_intervals"] == []

    # Upgrading attestation tier after export without valid signature fails offline
    tampered_tier = copy.deepcopy(bundle)
    tampered_tier["attestation"] = {"tier": "third_party", "attester": "https://idp.example"}
    with pytest.raises(VerificationError, match="Disclosure attestation signature"):
        verify_bundle(tampered_tier)

    # Stripping disclosure_signature_b64 and forging device_signed on an unsigned entry fails
    forged_device = copy.deepcopy(bundle)
    forged_device.pop("disclosure_signature_b64")
    forged_device["attestation"] = {"tier": "device_signed", "attester": "iphone-fake"}
    with pytest.raises(VerificationError, match="device_signed"):
        verify_bundle(forged_device)


def test_third_party_attestation_and_unobserved_intervals(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    rec = {"kind": "badge_scan", "id": "scan-42", "body": {"door": "north"}}
    store.commit_tick([rec])

    intervals = [
        {
            "start": "2026-12-12T08:00:00Z",
            "end": "2026-12-12T08:45:00Z",
            "reason": "phone_left_on_desk",
        }
    ]
    bundle = export_disclosure(
        store,
        "badge_scan",
        "scan-42",
        attestation={"tier": "third_party", "attester": "building-access.example"},
        unobserved_intervals=intervals,
    )
    summary = verify_bundle(bundle)
    assert summary["verified"] is True
    assert summary["attestation"] == {"tier": "third_party", "attester": "building-access.example"}
    assert summary["unobserved_intervals"] == intervals

    # Deleting an unobserved interval after export fails offline verification
    tampered_intervals = copy.deepcopy(bundle)
    tampered_intervals["unobserved_intervals"] = []
    with pytest.raises(VerificationError, match="Disclosure attestation signature"):
        verify_bundle(tampered_intervals)

    # Invalid attestation or inverted interval rejected at export time
    with pytest.raises(ValueError, match="third_party"):
        export_disclosure(
            store,
            "badge_scan",
            "scan-42",
            attestation={"tier": "third_party", "attester": None},
        )
    with pytest.raises(ValueError, match="precede"):
        export_disclosure(
            store,
            "badge_scan",
            "scan-42",
            unobserved_intervals=[
                {
                    "start": "2026-12-12T09:00:00Z",
                    "end": "2026-12-12T08:00:00Z",
                    "reason": "inverted",
                }
            ],
        )


def test_device_signed_soma_disclosure_infers_tier_and_unobserved_period(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    dev_priv, _ = generate_device_keypair()
    signed = sign_observation(
        dev_priv,
        {
            "device_id": "iphone-16-pro",
            "seq": 1,
            "prev_device_hash": None,
            "recorded_at": "2026-12-12T10:30:00Z",
            "phone_state": {"motion": "stationary", "charging": True, "battery_pct": 91.0},
            "coupling_state": {"mode": "separated", "p_attached": 0.05, "signals": ["stationary"]},
            "person_state": {
                "status": "unobserved",
                "activity": None,
                "location_confidence": 0.2,
                "unobserved_since": "2026-12-12T10:00:00Z",
            },
            "world_state": {"pressure_hpa": 1013.2},
            "radio_state": {
                "cell": "unavailable",
                "wifi": "unavailable",
                "bluetooth": [],
                "satellite": "unavailable",
            },
        },
    )
    store.commit_tick([{"kind": "soma_observation", "id": signed["observation_hash"], "body": signed}])

    bundle = export_disclosure(store, "soma_observation", signed["observation_hash"])
    summary = verify_bundle(bundle)
    assert summary["verified"] is True
    assert summary["device_verified"] is True
    assert summary["attestation"] == {"tier": "device_signed", "attester": "iphone-16-pro"}
    assert summary["unobserved_intervals"] == [
        {
            "start": "2026-12-12T10:00:00Z",
            "end": "2026-12-12T10:30:00Z",
            "reason": "device_separated:separated",
        }
    ]


def test_legacy_bundle_without_attestation_fields_remains_backward_compatible(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    store.commit_tick([{"kind": "note", "id": "legacy-1", "body": {"text": "hello"}}])

    bundle = export_disclosure(store, "note", "legacy-1")
    legacy = copy.deepcopy(bundle)
    legacy.pop("attestation")
    legacy.pop("unobserved_intervals")
    legacy.pop("disclosure_signature_b64")

    summary = verify_bundle(legacy)
    assert summary["verified"] is True
    assert summary["attestation"] == {"tier": "self_reported", "attester": None}
    assert summary["unobserved_intervals"] == []
