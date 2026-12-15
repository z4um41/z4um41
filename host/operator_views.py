"""Operator setup status, per-person model policy dial, and trusted link rules console for multi-tenant hosts."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any, Mapping, Sequence

VALID_COST_FLOOR_MODES: frozenset[str] = frozenset({"cheapest", "balanced", "frontier"})


@dataclass(frozen=True)
class ModelPolicy:
    inside_model: str = "auto"
    outside_model: str = "auto"
    cost_floor_mode: str = "cheapest"  # cheapest | balanced | frontier
    local_models_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "inside_model": self.inside_model,
            "outside_model": self.outside_model,
            "cost_floor_mode": self.cost_floor_mode,
            "local_models_only": self.local_models_only,
        }


class ModelPolicyStore:
    """In-memory per-person model policy store with org-wide defaults."""

    def __init__(self, default_policy: ModelPolicy | None = None) -> None:
        self.default_policy = default_policy or ModelPolicy()
        self._overrides: dict[str, ModelPolicy] = {}

    def get(self, person_id: str) -> ModelPolicy:
        return self._overrides.get(person_id, self.default_policy)

    def set(
        self,
        person_id: str,
        *,
        inside_model: str | None = None,
        outside_model: str | None = None,
        cost_floor_mode: str | None = None,
        local_models_only: bool | None = None,
    ) -> ModelPolicy:
        cur = self.get(person_id)
        mode = (cost_floor_mode or cur.cost_floor_mode).strip().lower()
        if mode not in VALID_COST_FLOOR_MODES:
            raise ValueError(f"Unsupported cost_floor_mode '{mode}'; expected one of {sorted(VALID_COST_FLOOR_MODES)}")
        updated = ModelPolicy(
            inside_model=(inside_model.strip() if inside_model is not None else cur.inside_model) or "auto",
            outside_model=(outside_model.strip() if outside_model is not None else cur.outside_model) or "auto",
            cost_floor_mode=mode,
            local_models_only=cur.local_models_only if local_models_only is None else bool(local_models_only),
        )
        self._overrides[person_id] = updated
        return updated


def build_setup_status_rows(
    people: Sequence[Mapping[str, Any]],
    *,
    policies: ModelPolicyStore,
    connected_by_person: Mapping[str, Sequence[str]] | None = None,
    required_connectors: Sequence[str] = ("google", "slack"),
) -> list[dict[str, Any]]:
    """Summarize each hosted person's readiness for corporate operators."""
    conn_map = connected_by_person or {}
    req = list(required_connectors)
    rows: list[dict[str, Any]] = []
    for p in people:
        pid = str(p.get("person_id") or "")
        connected = list(conn_map.get(pid, ()))
        missing = [c for c in req if c not in connected]
        status = str(p.get("status") or "unknown")
        pol = policies.get(pid)
        rows.append({
            "person_id": pid,
            "display_name": str(p.get("display_name") or pid),
            "stack_status": status,
            "connected_connectors": connected,
            "missing_connectors": missing,
            "model_policy": pol.to_dict(),
            "ready": status in ("running", "provisioned", "active") and len(missing) == 0,
        })
    return rows


def render_operator_console_html(
    setup_rows: Sequence[Mapping[str, Any]],
    *,
    trusted_link_patterns: Sequence[str] = (),
    org_name: str = "Organization",
) -> str:
    """Render a clean, brand-neutral operator setup status & model policy page."""
    table_rows: list[str] = []
    for r in setup_rows:
        ready_badge = (
            '<span class="ok">Ready</span>'
            if r.get("ready")
            else '<span class="warn">Setup incomplete</span>'
        )
        conns = ", ".join(r.get("connected_connectors") or ()) or "none"
        missing = ", ".join(r.get("missing_connectors") or ()) or "none"
        pol = r.get("model_policy") or {}
        policy_str = (
            f"{pol.get('cost_floor_mode', 'cheapest')} "
            f"(in: {pol.get('inside_model', 'auto')}, out: {pol.get('outside_model', 'auto')})"
        )
        table_rows.append(
            "<tr>"
            f"<td><strong>{escape(str(r.get('display_name', '')))}</strong> "
            f"<span class='muted'>({escape(str(r.get('person_id', '')))})</span></td>"
            f"<td>{escape(str(r.get('stack_status', '')))}</td>"
            f"<td>{escape(conns)}</td>"
            f"<td class='muted'>{escape(missing)}</td>"
            f"<td><code>{escape(policy_str)}</code></td>"
            f"<td>{ready_badge}</td>"
            "</tr>"
        )
    rows_html = "\n".join(table_rows) or '<tr><td colspan="6" class="muted">No people provisioned yet.</td></tr>'
    links_html = (
        "".join(f"<li><code>{escape(pat)}</code></li>" for pat in trusted_link_patterns)
        or "<li class='muted'>Default strict policy (tool-returned URLs only)</li>"
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(org_name)} // Operator Setup Status</title>
<style>
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; background:#0b0e14; color:#e6edf3; padding:24px; }}
  h1 {{ font-size:18px; letter-spacing:0.06em; text-transform:uppercase; color:#58a6ff; margin:0 0 18px 0; }}
  h2 {{ font-size:13px; text-transform:uppercase; letter-spacing:0.06em; color:#8b949e; margin:24px 0 10px 0; }}
  table {{ width:100%; border-collapse:collapse; background:#131822; border:1px solid #232c3d; border-radius:10px; overflow:hidden; }}
  th, td {{ padding:10px 12px; border-bottom:1px solid #232c3d; text-align:left; font-size:13px; }}
  th {{ color:#8b949e; font-size:11px; text-transform:uppercase; }}
  .ok {{ color:#3fb950; font-weight:600; }}
  .warn {{ color:#d29922; font-weight:600; }}
  .muted {{ color:#8b949e; font-size:12px; }}
  code {{ font-family:ui-monospace,Menlo,monospace; font-size:12px; }}
</style>
</head>
<body>
  <h1>{escape(org_name)} // Operator Setup Status</h1>
  <table>
    <thead>
      <tr><th>Person</th><th>Stack</th><th>Connected</th><th>Missing</th><th>Model Policy</th><th>Status</th></tr>
    </thead>
    <tbody>
      {rows_html}
    </tbody>
  </table>
  <h2>Trusted Link Patterns</h2>
  <ul>{links_html}</ul>
</body>
</html>"""
