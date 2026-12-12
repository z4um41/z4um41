"""Tests for Sponsor != Owner co-hosted envelopes, aggregate-only meters, caps, and BYOK upgrade."""
from fastapi.testclient import TestClient

from host import create_host_app


def test_sponsorship_cap_privacy_boundary_local_only_and_byok(tmp_path):
    admin_tok = "host-adm-secret"
    app = create_host_app(root_dir=tmp_path, admin_token=admin_tok)
    headers = {"Authorization": f"Bearer {admin_tok}"}

    with TestClient(app) as tc:
        # Provision two guests under sponsor_alice
        for gid, name in (("friend_one", "Friend One"), ("friend_local", "Friend Local")):
            r = tc.post("/v1/host/people", headers=headers, json={"person_id": gid, "display_name": name, "invited_by": "sponsor_alice"})
            assert r.status_code == 201

        # Put $5 cap for friend_one, $0 local-models-only for friend_local
        s1 = tc.put("/v1/host/sponsorships/friend_one", headers=headers, json={
            "sponsor_id": "sponsor_alice", "monthly_limit_usd": 5.0, "local_models_only": False,
        })
        assert s1.status_code == 200 and s1.json()["remaining_usd"] == 5.0

        s2 = tc.put("/v1/host/sponsorships/friend_local", headers=headers, json={
            "sponsor_id": "sponsor_alice", "monthly_limit_usd": 0.0, "local_models_only": True,
        })
        assert s2.status_code == 200 and s2.json()["local_models_only"] is True

        # Local model usage allowed at $0 cost; cloud model usage refused with honest 402 + upgrade options
        assert tc.post("/v1/host/sponsorships/friend_local/charge", headers=headers,
                       json={"usd_delta": 0.0, "is_cloud_model": False}).status_code == 200
        blocked_cloud = tc.post("/v1/host/sponsorships/friend_local/charge", headers=headers,
                                json={"usd_delta": 0.05, "is_cloud_model": True})
        assert blocked_cloud.status_code == 402
        assert blocked_cloud.json()["reason"] == "local_models_only_policy"
        assert blocked_cloud.json()["upgrade_options"] == ["byok", "reimburse_sponsor", "export_self_host"]

        # friend_one charges $3 -> ok, then $2.50 -> 402 sponsor_limit_reached
        c1 = tc.post("/v1/host/sponsorships/friend_one/charge", headers=headers, json={"usd_delta": 3.0})
        assert c1.status_code == 200 and c1.json()["meter"]["remaining_usd"] == 2.0

        c2 = tc.post("/v1/host/sponsorships/friend_one/charge", headers=headers, json={"usd_delta": 2.50})
        assert c2.status_code == 402
        assert c2.json()["reason"] == "sponsor_limit_reached"
        assert c2.json()["upgrade_options"] == ["byok", "reimburse_sponsor", "export_self_host"]

        # Sponsor summary contains ONLY aggregate spend/caps (zero private data_dir, tokens, or credentials)
        summary = tc.get("/v1/host/sponsors/sponsor_alice/summary", headers=headers)
        assert summary.status_code == 200
        sj = summary.json()
        assert sj["guest_count"] == 2
        assert sj["total_spent_usd"] == 3.0
        for forbidden in ("data_dir", "owner_token", "custody", "credentials", "api_port"):
            assert forbidden not in summary.text

        # Guest enables BYOK -> bypasses sponsor cap immediately while staying co-hosted
        byok = tc.post("/v1/host/sponsorships/friend_one/byok", headers=headers)
        assert byok.status_code == 200 and byok.json()["byok_enabled"] is True
        c3 = tc.post("/v1/host/sponsorships/friend_one/charge", headers=headers, json={"usd_delta": 10.0})
        assert c3.status_code == 200 and c3.json()["billed_to"] == "guest_byok"

        # Sponsor Portal HTML + JSON summary respect Sponsor != Owner
        portal = tc.get("/portal/sponsor/sponsor_alice")
        assert portal.status_code == 200
        assert "text/html" in portal.headers["content-type"]
        assert portal.headers.get("cache-control") == "no-store"
        body = portal.text
        for expected in (
            "ZAUM // SPONSOR PORTAL",
            "Sponsor != Owner",
            "sponsor_alice",
            "friend_one",
            "friend_local",
            "guest_person_id",
            "status",
            "monthly_limit_usd",
            "spent_usd",
            "remaining_usd",
            "local_models_only",
            "byok_enabled",
            "byok",
            "reimburse_sponsor",
            "export_self_host",
        ):
            assert expected in body
        for forbidden in ("data_dir", "owner_token", "owner-token", "custody", "credentials", "matrix", "witness", "api_port"):
            assert forbidden not in body.lower()

        portal_json = tc.get("/portal/sponsor/sponsor_alice/summary")
        assert portal_json.status_code == 200
        assert portal_json.headers.get("cache-control") == "no-store"
        pj = portal_json.json()
        assert pj["sponsor_id"] == "sponsor_alice"
        assert pj["guest_count"] == 2
        assert pj["upgrade_options"] == ["byok", "reimburse_sponsor", "export_self_host"]
        allowed_keys = {
            "guest_person_id",
            "status",
            "monthly_limit_usd",
            "spent_usd",
            "remaining_usd",
            "local_models_only",
            "byok_enabled",
        }
        for guest in pj["guests"]:
            assert set(guest.keys()) == allowed_keys
        for forbidden in ("data_dir", "owner_token", "owner-token", "custody", "credentials", "matrix", "witness", "api_port"):
            assert forbidden not in portal_json.text.lower()
