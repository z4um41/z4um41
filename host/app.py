"""FastAPI Host Control Plane for multi-tenant isolated stacks and phone-to-phone onboarding."""
from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .onboarding import OnboardingCoordinator, OnboardingError
from .operator_views import ModelPolicyStore, build_setup_status_rows, render_operator_console_html
from .portal import render_sponsor_portal_html, sanitize_sponsor_summary
from .provisioner import DryRunRuntime, PersonProvisioner, RuntimeDriver
from .sponsorship import SponsorshipManager
from .store import HostStore


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProvisionPersonRequest(Input):
    person_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,24}$")
    display_name: str = Field(min_length=1, max_length=120)
    invited_by: str = Field(default="host-admin", min_length=1, max_length=120)


class StartOnboardingRequest(Input):
    caller_name: str = Field(min_length=1, max_length=120)
    caller_phone: str | None = Field(default=None, max_length=40)
    invited_by: str = Field(min_length=1, max_length=120)


class ClaimSessionRequest(Input):
    onboarding_token: str = Field(min_length=1)


class SponsorshipUpdateRequest(Input):
    sponsor_id: str = Field(min_length=1, max_length=120)
    monthly_limit_usd: float = Field(ge=0.0)
    local_models_only: bool = False


class SponsorshipChargeRequest(Input):
    usd_delta: float = Field(ge=0.0)
    is_cloud_model: bool = True


class ModelPolicyUpdateRequest(Input):
    inside_model: str | None = Field(default=None, max_length=120)
    outside_model: str | None = Field(default=None, max_length=120)
    cost_floor_mode: str | None = Field(default=None, max_length=32)
    local_models_only: bool | None = None


def create_host_app(
    *,
    root_dir: str | Path,
    admin_token: str,
    runtime: RuntimeDriver | None = None,
    base_domain: str = "zaum.local",
    public_host_url: str = "https://host.zaum.local",
    onboarding_ttl_s: int = 900,
) -> FastAPI:
    if not admin_token:
        raise ValueError("Host admin_token must be non-empty")

    root = Path(root_dir)
    store = HostStore(root / "host.db")
    provisioner = PersonProvisioner(root, store, runtime=runtime or DryRunRuntime(), base_domain=base_domain)
    coordinator = OnboardingCoordinator(store, provisioner, public_host_url=public_host_url, ttl_s=onboarding_ttl_s)
    sponsorships = SponsorshipManager(store)
    model_policies = ModelPolicyStore()

    app = FastAPI(title="ZAUM Host Control Plane", version="1")
    app.state.store = store
    app.state.provisioner = provisioner
    app.state.coordinator = coordinator
    app.state.sponsorships = sponsorships
    app.state.model_policies = model_policies
    app.state.connected_connectors: dict[str, list[str]] = {}
    app.state.trusted_link_patterns: list[str] = []

    def require_admin(request: Request) -> None:
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Host admin Bearer token required")
        token = auth.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(token, admin_token):
            raise HTTPException(status_code=401, detail="Invalid host admin token")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/v1/host/people", dependencies=[Depends(require_admin)])
    async def list_people() -> list[dict[str, Any]]:
        return store.list_people()

    @app.post("/v1/host/people", status_code=201, dependencies=[Depends(require_admin)])
    async def provision_person(body: ProvisionPersonRequest) -> dict[str, Any]:
        try:
            return provisioner.provision_person(
                body.person_id, display_name=body.display_name, invited_by=body.invited_by
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/v1/host/people/{person_id}/export-bundle", dependencies=[Depends(require_admin)])
    async def export_person_bundle(person_id: str) -> Response:
        try:
            payload = provisioner.export_self_host_bundle(person_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown person {person_id!r}") from None
        return Response(
            content=payload,
            media_type="application/gzip",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="zaum-{person_id}-selfhost.tar.gz"',
            },
        )

    @app.delete("/v1/host/people/{person_id}", dependencies=[Depends(require_admin)])
    async def deprovision_person(person_id: str, purge_data: bool = Query(default=False)) -> dict[str, Any]:
        try:
            return provisioner.deprovision_person(person_id, purge_data=purge_data)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown person {person_id!r}") from None

    @app.post("/v1/host/onboarding/sessions", status_code=201, dependencies=[Depends(require_admin)])
    async def start_onboarding(body: StartOnboardingRequest) -> dict[str, Any]:
        return coordinator.start_phone_onboarding(
            caller_name=body.caller_name,
            caller_phone=body.caller_phone,
            invited_by=body.invited_by,
        )

    @app.post("/v1/host/onboarding/sessions/{session_id}/twiml")
    async def onboarding_twiml(session_id: str) -> Response:
        try:
            xml = coordinator.render_transfer_twiml(session_id)
        except OnboardingError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None
        return Response(content=xml, media_type="application/xml", headers={"Cache-Control": "no-store"})

    @app.post("/v1/host/onboarding/sessions/{session_id}/claim")
    async def claim_onboarding(session_id: str, body: ClaimSessionRequest) -> JSONResponse:
        try:
            res = coordinator.claim_session(session_id, body.onboarding_token)
        except OnboardingError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None
        return JSONResponse(res, headers={"Cache-Control": "no-store"})

    @app.put("/v1/host/sponsorships/{guest_person_id}", dependencies=[Depends(require_admin)])
    async def put_sponsorship(guest_person_id: str, body: SponsorshipUpdateRequest) -> dict[str, Any]:
        try:
            return sponsorships.create_or_update(
                guest_person_id,
                sponsor_id=body.sponsor_id,
                monthly_limit_usd=body.monthly_limit_usd,
                local_models_only=body.local_models_only,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown guest {guest_person_id!r}") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/v1/host/sponsors/{sponsor_id}/summary", dependencies=[Depends(require_admin)])
    async def get_sponsor_summary(sponsor_id: str) -> dict[str, Any]:
        return sponsorships.sponsor_summary(sponsor_id)

    @app.get("/portal/sponsor/{sponsor_id}")
    async def sponsor_portal_page(sponsor_id: str) -> Response:
        return render_sponsor_portal_html(sponsorships.sponsor_summary(sponsor_id))

    @app.get("/portal/sponsor/{sponsor_id}/summary")
    async def sponsor_portal_summary(sponsor_id: str) -> JSONResponse:
        return JSONResponse(
            sanitize_sponsor_summary(sponsorships.sponsor_summary(sponsor_id)),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/host/sponsorships/{guest_person_id}/charge", dependencies=[Depends(require_admin)])
    async def charge_sponsorship(guest_person_id: str, body: SponsorshipChargeRequest) -> JSONResponse:
        try:
            res = sponsorships.record_spend(
                guest_person_id, body.usd_delta, is_cloud_model=body.is_cloud_model
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"No sponsorship for {guest_person_id!r}") from None
        status = 200 if res["allowed"] else 402
        return JSONResponse(res, status_code=status)

    @app.post("/v1/host/sponsorships/{guest_person_id}/byok", dependencies=[Depends(require_admin)])
    async def enable_guest_byok(guest_person_id: str) -> dict[str, Any]:
        try:
            return sponsorships.enable_guest_byok(guest_person_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"No sponsorship for {guest_person_id!r}") from None

    @app.put("/v1/host/people/{person_id}/model-policy", dependencies=[Depends(require_admin)])
    async def update_person_model_policy(person_id: str, body: ModelPolicyUpdateRequest) -> dict[str, Any]:
        try:
            pol = model_policies.set(
                person_id,
                inside_model=body.inside_model,
                outside_model=body.outside_model,
                cost_floor_mode=body.cost_floor_mode,
                local_models_only=body.local_models_only,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"person_id": person_id, "model_policy": pol.to_dict()}

    @app.get("/v1/host/operator/setup-status", dependencies=[Depends(require_admin)])
    async def operator_setup_status() -> JSONResponse:
        rows = build_setup_status_rows(
            store.list_people(),
            policies=model_policies,
            connected_by_person=app.state.connected_connectors,
        )
        return JSONResponse(
            {"people": rows, "trusted_link_patterns": list(app.state.trusted_link_patterns)},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/host/operator/console", dependencies=[Depends(require_admin)])
    async def operator_console_html() -> Response:
        rows = build_setup_status_rows(
            store.list_people(),
            policies=model_policies,
            connected_by_person=app.state.connected_connectors,
        )
        html = render_operator_console_html(
            rows,
            trusted_link_patterns=app.state.trusted_link_patterns,
        )
        return Response(
            content=html,
            media_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return app
