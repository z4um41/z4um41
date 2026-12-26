"""First-Screen Owner Console UI (served at / and /v1/console, preserving /status intact)."""
from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import asyncpg
from fastapi.encoders import jsonable_encoder
from starlette.responses import HTMLResponse

from apis.model import envelope
from . import connectors
from .custody import CustodyStore
from witness.store import WitnessStore

CONSOLE_CSP = "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'"


async def console_snapshot(
    pool: asyncpg.Pool,
    custody_store: CustodyStore | None = None,
    witness_store: WitnessStore | None = None,
    *,
    face_url: str | None = None,
) -> dict[str, Any]:
    async with pool.acquire() as conn:
        beings_rows = await conn.fetch(
            "SELECT b.being, b.inside, b.outside, b.room, b.indexer, "
            "COALESCE(s.state, 'awake') AS state, s.reason AS state_reason, s.updated_at AS state_updated_at "
            "FROM api.beings b LEFT JOIN api.outside_state s USING (being) ORDER BY b.being ASC"
        )
        env_info = await envelope.inspect(conn)
        call_rows = await conn.fetch(
            "SELECT being, COALESCE(SUM(cost_usd), 0) AS spend_24h_usd, COUNT(*) AS calls_24h "
            "FROM models.calls WHERE at >= clock_timestamp() - interval '24 hours' "
            "GROUP BY being ORDER BY spend_24h_usd DESC, being ASC"
        )

    nodes = [jsonable_encoder(dict(r)) for r in beings_rows]
    names = {n["being"] for n in nodes}
    has_prime = "prime" in names
    edges: list[dict[str, str]] = []
    for name in sorted(names):
        if name in ("prime", "face") or not has_prime:
            edges.append({"from": "owner", "to": name, "kind": "control"})
        else:
            edges.append({"from": "prime", "to": name, "kind": "child"})

    env = env_info.get("envelope")
    total_24h = sum((Decimal(str(r["spend_24h_usd"] or 0)) for r in call_rows), Decimal(0))
    projected_monthly = (total_24h * Decimal(30)).quantize(Decimal("0.01"))
    per_being = []
    for r in call_rows:
        amt = Decimal(str(r["spend_24h_usd"] or 0))
        share = float(((amt / total_24h) * Decimal(100)).quantize(Decimal("0.1"))) if total_24h > 0 else 0.0
        per_being.append({
            "being": r["being"],
            "spend_24h_usd": str(amt),
            "calls_24h": r["calls_24h"],
            "share_pct": share,
        })

    credentials = await custody_store.list_credentials(None) if custody_store is not None else []
    connector_list = await connectors.list_connectors(custody_store)
    pending_actions = await custody_store.pending_requests(None) if custody_store is not None else []
    recent_receipts = await custody_store.recent_receipts(None, limit=30) if custody_store is not None else []

    if witness_store is not None:
        commits = witness_store.list_commits()
        head = witness_store.head()
        latest_ts = commits[-1]["commit_body"]["timestamp_utc"] if commits else None
        ots_all = witness_store.load_ots_proofs()
        head_proofs = ots_all.get(head, []) if head else []
        if any(p.get("status") == "confirmed" for p in head_proofs):
            ots_status = "confirmed"
        elif head_proofs:
            ots_status = "pending"
        else:
            ots_status = "unsubmitted"
        witness_info = {
            "configured": True,
            "head": head,
            "commit_count": len(commits),
            "latest_timestamp": latest_ts,
            "ots_status": ots_status,
        }
    else:
        witness_info = {
            "configured": False,
            "head": None,
            "commit_count": 0,
            "latest_timestamp": None,
            "ots_status": "unconfigured",
        }

    from outsides.common.pulse import load_pulses
    from .inference_config import list_inference_providers
    pulses = load_pulses()
    inference_info = await list_inference_providers(custody_store)
    return {
        "network": {"nodes": nodes, "edges": edges},
        "pulses": pulses,
        "inference": inference_info,
        "spend": {
            "envelope": env,
            "spend_24h_usd": str(total_24h),
            "projected_monthly_usd": str(projected_monthly),
            "per_being": per_being,
        },
        "credentials": credentials,
        "connectors": connector_list,
        "pending_actions": pending_actions,
        "recent_receipts": recent_receipts,
        "witness": witness_info,
        "face_url": face_url or os.environ.get("ZAUM_FACE_URL") or "http://localhost:8090",
    }


def load_face_traces(memory_dir: str | Path | None = None, *, limit: int = 30) -> dict[str, Any]:
    """Read full, untruncated OpenInference/OTLP spans and recent turns from face memory."""
    base = Path(memory_dir or os.environ.get("ZAUM_FACE_MEMORY_DIR") or "/data/face_memory")
    traces_path = base / "traces.jsonl"
    turns_path = base / "turns.jsonl"
    voice_cfg_path = base / "voice_config.json"

    spans: list[dict[str, Any]] = []
    if traces_path.is_file():
        raw_lines = traces_path.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in raw_lines:
            s = line.strip()
            if not s:
                continue
            try:
                env = json.loads(s)
                span = env["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
                attrs: dict[str, Any] = {}
                for a in span.get("attributes") or []:
                    key = a.get("key")
                    val_dict = a.get("value") or {}
                    if key and val_dict:
                        attrs[key] = next(iter(val_dict.values()))
                latency_ms = float(attrs.get("llm.latency_ms") or 0.0)
                in_tok = int(attrs.get("llm.token_count.prompt") or 0)
                out_tok = int(attrs.get("llm.token_count.completion") or 0)
                tool_notes_raw = attrs.get("llm.tool_notes")
                tool_notes: list[str] = []
                if isinstance(tool_notes_raw, str) and tool_notes_raw.strip():
                    try:
                        parsed_notes = json.loads(tool_notes_raw)
                        if isinstance(parsed_notes, list):
                            tool_notes = [str(n) for n in parsed_notes]
                    except json.JSONDecodeError:
                        tool_notes = [tool_notes_raw]
                output_text = str(attrs.get("output.value") or "")
                flags: list[str] = []
                if not output_text.strip():
                    flags.append("empty_output")
                if latency_ms >= 4000.0:
                    flags.append("slow")
                if any("error" in n.lower() or "403" in n or "failed" in n.lower() for n in tool_notes):
                    flags.append("tool_error")
                spans.append({
                    "trace_id": span.get("traceId", ""),
                    "name": span.get("name", "presence.live_turn"),
                    "start_ns": span.get("startTimeUnixNano", ""),
                    "model": str(attrs.get("llm.model_name") or ""),
                    "provider": str(attrs.get("llm.provider") or ""),
                    "decision_point": str(attrs.get("decision.point") or ""),
                    "recipe": str(attrs.get("context.recipe") or ""),
                    "latency_ms": latency_ms,
                    "prompt_tokens": in_tok,
                    "completion_tokens": out_tok,
                    "tool_rounds": int(attrs.get("llm.tool_rounds") or 0),
                    "tool_notes": tool_notes,
                    "system_prompt": str(attrs.get("llm.system_prompt") or ""),
                    "input_messages": str(attrs.get("llm.input_messages") or ""),
                    "output": output_text,
                    "flags": flags,
                })
            except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError):
                continue

    recent_turns: list[dict[str, Any]] = []
    if turns_path.is_file():
        for line in turns_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                recent_turns.append(json.loads(s))
            except json.JSONDecodeError:
                continue

    voice_cfg: dict[str, Any] = {}
    if voice_cfg_path.is_file():
        try:
            loaded = json.loads(voice_cfg_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                voice_cfg = loaded
        except json.JSONDecodeError:
            voice_cfg = {}

    total_spans = len(spans)
    error_count = sum(1 for sp in spans if "tool_error" in sp["flags"] or "empty_output" in sp["flags"])
    slow_count = sum(1 for sp in spans if "slow" in sp["flags"])
    avg_latency_ms = round(sum(sp["latency_ms"] for sp in spans) / total_spans, 1) if total_spans else 0.0
    total_in = sum(sp["prompt_tokens"] for sp in spans)
    total_out = sum(sp["completion_tokens"] for sp in spans)

    issues: list[dict[str, str]] = []
    for t in reversed(recent_turns):
        for note in t.get("tool_notes") or []:
            if "error" in str(note).lower() or "403" in str(note) or "failed" in str(note).lower():
                issues.append({"kind": "tool_error", "timestamp": str(t.get("timestamp") or ""), "detail": str(note)})
    for sp in reversed(spans):
        if "empty_output" in sp["flags"]:
            issues.append({"kind": "empty_output", "timestamp": sp["start_ns"], "detail": f"{sp['model']} returned empty reply ({sp['latency_ms']} ms)"})
        elif "slow" in sp["flags"]:
            issues.append({"kind": "slow_turn", "timestamp": sp["start_ns"], "detail": f"{sp['model']} took {sp['latency_ms']} ms ({sp['completion_tokens']} out tok)"})

    shown = list(reversed(spans[-max(1, int(limit)):]))
    return {
        "summary": {
            "total_spans": total_spans,
            "error_count": error_count,
            "slow_count": slow_count,
            "avg_latency_ms": avg_latency_ms,
            "total_prompt_tokens": total_in,
            "total_completion_tokens": total_out,
        },
        "voice_config": voice_cfg,
        "issues": issues[:20],
        "spans": shown,
        "recent_turns": list(reversed(recent_turns[-20:])),
    }


def render_console_html(snapshot: dict[str, Any] | None = None) -> HTMLResponse:
    initial_json = json.dumps(snapshot).replace("</", "<\\/") if snapshot is not None else "null"
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ZAUM Owner Console</title>
<style>
  :root {{
    --bg: #0b0e14; --panel: #131822; --border: #232c3d; --text: #e6edf3;
    --muted: #8b949e; --accent: #58a6ff; --ok: #3fb950; --warn: #d29922; --bad: #f85149;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
          background: var(--bg); color: var(--text); line-height: 1.45; }}
  header {{ display: flex; justify-content: space-between; align-items: center; padding: 14px 20px;
            border-bottom: 1px solid var(--border); background: #0f141d; position: sticky; top: 0; z-index: 10; }}
  .brand {{ font-weight: 700; letter-spacing: 0.08em; font-size: 14px; color: var(--accent); }}
  .spend-bar {{ display: flex; gap: 18px; align-items: center; flex-wrap: wrap; font-size: 13px; }}
  .pill {{ padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel); }}
  main {{ display: grid; grid-template-columns: 1.2fr 1fr; gap: 16px; padding: 18px 20px; max-width: 1400px; margin: 0 auto; }}
  @media (max-width: 960px) {{ main {{ grid-template-columns: 1fr; }} }}
  section {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }}
  h2 {{ margin: 0 0 12px 0; font-size: 14px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }}
  .card {{ border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; background: #0e131b; }}
  .row {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }}
  button {{ cursor: pointer; border-radius: 6px; border: 1px solid var(--border); background: #1c2432;
            color: var(--text); padding: 6px 10px; font-size: 12px; font-weight: 600; }}
  button.ok {{ border-color: #264f36; background: #142c1d; color: var(--ok); }}
  button.warn {{ border-color: #5c4514; background: #2d220a; color: var(--warn); }}
  button.bad {{ border-color: #5c2222; background: #2d1111; color: var(--bad); }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #c9d1d9; }}
  svg#network-svg {{ width: 100%; height: 260px; background: #0a0d13; border: 1px solid var(--border); border-radius: 8px; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }}
  .muted {{ color: var(--muted); font-size: 12px; }}
  .modal-backdrop {{ display: none; position: fixed; inset: 0; background: rgba(5, 7, 11, 0.78);
                     backdrop-filter: blur(6px); z-index: 50; align-items: center; justify-content: center; padding: 20px; }}
  .modal-backdrop.open {{ display: flex; }}
  .modal {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
            max-width: 380px; width: 100%; padding: 20px; text-align: center; }}
  .qr-frame {{ display: inline-block; background: #fff; padding: 12px; border-radius: 12px; margin: 14px 0; }}
  .qr-frame svg {{ display: block; width: 220px; height: 220px; }}
</style>
</head>
<body>
<header>
  <div class="brand">ZAUM // OWNER CONSOLE</div>
  <div id="spend-bar" class="spend-bar">Loading spend...</div>
  <div>
    <button id="pair-qr-btn">Pair Phone (QR)</button>
    <button id="refresh-btn">Refresh</button>
    <button id="export-btn" class="ok">Export Sovereignty Kit</button>
  </div>
</header>
<div id="qr-modal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="qr-title">
  <div class="modal">
    <h2 id="qr-title" style="margin-bottom:6px;">Pair Mobile App</h2>
    <div class="muted">Open ZAUM on iOS &rarr; <strong>Scan QR Code</strong></div>
    <div id="qr-frame" class="qr-frame">Loading...</div>
    <div id="qr-meta" class="mono muted" style="word-break:break-all; margin-bottom:12px;"></div>
    <div class="muted" style="margin-bottom:14px;">Keep this QR private &mdash; it encodes your owner bearer token.</div>
    <button id="qr-close-btn">Close</button>
  </div>
</div>
<main>
  <section>
    <h2>Being Network &amp; Sleep Boundaries</h2>
    <svg id="network-svg" viewBox="0 0 640 260"></svg>
    <div id="beings-list" style="margin-top:12px;"></div>
  </section>

  <section>
    <h2>Connectors (Outsides)</h2>
    <div id="connectors-list"></div>
    <h2 style="margin-top:16px;">Inference Providers (Bring Your Own Key)</h2>
    <div id="inference-list"></div>
    <div id="inference-status" class="mono muted" style="font-size:11px; margin-top:4px;"></div>
    <h2 style="margin-top:16px;">Pending Exact-Action Approvals</h2>
    <div id="pending-actions"></div>
    <h2 style="margin-top:16px;">Declared Credentials (Metadata Only)</h2>
    <div id="credentials-list"></div>
  </section>

  <section>
    <h2>3d, the witness</h2>
    <div id="witness-box"></div>
    <div style="margin-top:8px;">
      <button id="pinch-btn" class="ok">Pinch Self (Verify 3d)</button>
    </div>
    <div id="pinch-result" style="margin-top:8px;"></div>
    <h2 style="margin-top:16px;">Live Pulses (zaum.pulse/v1)</h2>
    <div id="pulses-list"></div>
    <h2 style="margin-top:16px;">Voice &amp; Web Face</h2>
    <div id="face-drawer"></div>
  </section>

  <section>
    <h2>Recent Outside Receipts</h2>
    <div id="receipts-list"></div>
  </section>

  <section style="grid-column: 1 / -1;">
    <h2>On-Page Chat &amp; Live Diagnostics</h2>
    <div style="display:grid; grid-template-columns: 1fr 1.4fr; gap:16px; align-items:start;">
      <div>
        <div id="admin-chat-log" class="card" style="max-height:360px; overflow-y:auto; margin-bottom:8px;"></div>
        <div style="display:flex; gap:8px;">
          <input id="admin-chat-input" type="text" placeholder="Message the system directly..." style="flex:1; background:#0d1117; color:var(--text); border:1px solid var(--border); border-radius:6px; padding:8px 10px; font-size:13px;" />
          <button id="admin-chat-send" class="ok">Send</button>
        </div>
        <div id="admin-readiness" style="margin-top:12px;"></div>
      </div>
      <div>
        <div id="trace-summary" class="spend-bar" style="margin-bottom:10px;">Loading traces...</div>
        <div id="issues-list" style="margin-bottom:10px;"></div>
        <div id="traces-list" style="max-height:460px; overflow-y:auto;"></div>
      </div>
    </div>
  </section>
</main>
<script>
let STATE = {initial_json};
async function apiJson(url, opts={{}}) {{
  const res = await fetch(url, {{headers: {{'Content-Type': 'application/json'}}, ...opts}});
  if (!res.ok) {{
    const txt = await res.text();
    alert('Request failed (' + res.status + '): ' + txt);
    throw new Error(txt);
  }}
  return res.json();
}}
async function refresh() {{
  STATE = await apiJson('/v1/console');
  render();
}}
async function toggleSleep(being, target) {{
  await apiJson('/v1/beings/' + encodeURIComponent(being) + '/outside-state', {{
    method: 'PUT',
    body: JSON.stringify({{operation: 'console-' + being + '-' + Date.now(), state: target, reason: 'console toggle'}})
  }});
  await refresh();
}}
async function saveInferenceKey(provider) {{
  const input = document.getElementById('inf-key-' + provider);
  const st = document.getElementById('inference-status');
  const key = (input ? input.value : '').trim();
  if (!key) {{ st.textContent = 'Paste an API key first.'; return; }}
  const res = await fetch('/v1/owner/inference/' + encodeURIComponent(provider) + '/key', {{
    method: 'PUT',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{api_key: key}})
  }});
  const data = await res.json();
  if (res.ok) {{
    input.value = '';
    st.textContent = 'Saved encrypted key for ' + provider + ' (v' + data.version + ').';
    refresh();
  }} else {{
    st.textContent = 'Error: ' + (data.detail || res.status);
  }}
}}

async function setActiveInference(provider) {{
  const input = document.getElementById('inf-model-' + provider);
  const st = document.getElementById('inference-status');
  const model = (input ? input.value : '').trim();
  if (!model) {{ st.textContent = 'Enter a model ID.'; return; }}
  const res = await fetch('/v1/owner/inference/active', {{
    method: 'PUT',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{provider: provider, model: model}})
  }});
  const data = await res.json();
  if (res.ok) {{
    st.textContent = 'Active model set to ' + data.provider + ' / ' + data.model + ' (live on next turn).';
    refresh();
  }} else {{
    st.textContent = 'Error: ' + (data.detail || res.status);
  }}
}}

async function decideAction(reqId, decision, grantStanding) {{
  await apiJson('/v1/outside/action-requests/' + encodeURIComponent(reqId) + '/decision', {{
    method: 'POST',
    body: JSON.stringify({{operation: 'console-dec-' + reqId + '-' + Date.now(), decision, grant_standing: grantStanding, reason: 'owner console decision'}})
  }});
  await refresh();
}}
async function connectOutside(id) {{
  const res = await apiJson('/v1/connectors/' + encodeURIComponent(id) + '/connect', {{method: 'POST', body: '{{}}'}});
  if (res && res.authorize_url) {{
    window.location.href = res.authorize_url;
  }}
}}
async function disconnectOutside(id) {{
  await apiJson('/v1/connectors/' + encodeURIComponent(id) + '/disconnect', {{method: 'POST', body: '{{}}'}});
  await refresh();
}}
async function exportKit() {{
  const kit = await apiJson('/v1/owner/export', {{method: 'POST', body: JSON.stringify({{reason: 'console 1-click export'}})}});
  const blob = new Blob([JSON.stringify(kit, null, 2)], {{type: 'application/json'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'zaum-sovereignty-kit.json';
  a.click();
}}
function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function render() {{
  if (!STATE) return;
  const sp = STATE.spend || {{}};
  const env = sp.envelope;
  document.getElementById('spend-bar').innerHTML =
    '<span class="pill">24h: <strong>$' + esc(sp.spend_24h_usd || '0') + '</strong></span>' +
    '<span class="pill">Projected/mo: <strong>$' + esc(sp.projected_monthly_usd || '0') + '</strong></span>' +
    (env ? '<span class="pill">Envelope: $' + esc(env.spend_usd) + ' / $' + esc(env.max_usd) + '</span>' : '<span class="pill">No open envelope</span>');

  const nodes = (STATE.network && STATE.network.nodes) || [];
  const svg = document.getElementById('network-svg');
  const cx = 320, cy = 44;
  let svgHtml = '<circle cx="320" cy="44" r="22" fill="#1f6feb"/><text x="320" y="48" text-anchor="middle" fill="#fff" font-size="11">owner</text>';
  nodes.forEach((n, idx) => {{
    const x = Math.round(90 + (idx + 0.5) * (460 / Math.max(nodes.length, 1)));
    const y = 185;
    const fill = n.state === 'asleep' ? '#d29922' : '#3fb950';
    svgHtml += '<line x1="320" y1="66" x2="' + x + '" y2="' + (y - 24) + '" stroke="#30363d" stroke-width="2"/>';
    svgHtml += '<circle cx="' + x + '" cy="' + y + '" r="24" fill="' + fill + '" opacity="0.9"/>';
    svgHtml += '<text x="' + x + '" y="' + (y + 4) + '" text-anchor="middle" fill="#0b0e14" font-weight="bold" font-size="11">' + esc(n.being) + '</text>';
  }});
  svg.innerHTML = svgHtml;

  document.getElementById('beings-list').innerHTML = nodes.map(n => {{
    const next = n.state === 'asleep' ? 'awake' : 'asleep';
    return '<div class="card row"><div><strong>' + esc(n.being) + '</strong> <span class="muted">(' + esc(n.state) + ')</span><div class="mono muted">' + esc(n.room) + '</div></div>' +
      '<button class="' + (n.state === 'asleep' ? 'ok' : 'warn') + '" onclick="toggleSleep(\\'' + esc(n.being) + '\\', \\'' + next + '\\')">' + (n.state === 'asleep' ? 'Wake' : 'Sleep') + '</button></div>';
  }}).join('') || '<div class="muted">No beings registered yet.</div>';

  const conns = STATE.connectors || [];
  document.getElementById('connectors-list').innerHTML = conns.map(c => {{
    let action = '';
    if (c.connected) {{
      action = '<button class="bad" onclick="disconnectOutside(\\'' + esc(c.id) + '\\')">Disconnect</button>';
    }} else if (c.kind === 'oauth' && c.configured) {{
      action = '<button class="ok" onclick="connectOutside(\\'' + esc(c.id) + '\\')">Connect</button>';
    }} else if (c.kind === 'oauth') {{
      action = '<span class="muted">Set ' + esc((c.missing_env || []).join(', ')) + '</span>';
    }} else {{
      action = '<span class="muted">API / Custody</span>';
    }}
    const badge = c.connected ? '<span style="color:var(--ok);">● Connected</span>' : '<span class="muted">○ Not connected</span>';
    return '<div class="card row"><div><strong>' + esc(c.name) + '</strong> ' + badge +
      '<div class="muted">' + esc(c.description) + '</div></div><div>' + action + '</div></div>';
  }}).join('') || '<div class="muted">No connectors registered.</div>';

  const pending = STATE.pending_actions || [];
  document.getElementById('pending-actions').innerHTML = pending.map(p =>
    '<div class="card"><div class="row"><strong>' + esc(p.being) + ' → ' + esc(p.action) + '</strong><span class="mono muted">' + esc(p.request_event_id) + '</span></div>' +
    '<pre class="mono">' + esc(JSON.stringify(p.arguments_json)) + '</pre>' +
    '<div class="row"><div><button class="ok" onclick="decideAction(\\'' + esc(p.request_id) + '\\', \\'allow\\', false)">Approve Once</button> ' +
    '<button class="ok" onclick="decideAction(\\'' + esc(p.request_id) + '\\', \\'allow\\', true)">Approve Standing</button> ' +
    '<button class="bad" onclick="decideAction(\\'' + esc(p.request_id) + '\\', \\'deny\\', false)">Deny</button></div></div></div>'
  ).join('') || '<div class="muted">No pending exact-action approvals.</div>';

  const creds = STATE.credentials || [];
  document.getElementById('credentials-list').innerHTML = creds.map(c =>
    '<div class="card row"><div><strong>' + esc(c.name) + '</strong> <span class="muted">(' + esc(c.provider) + ' / ' + esc(c.kind) + ' v' + esc(c.version) + ')</span></div>' +
    '<span class="mono muted">' + esc(c.being) + '</span></div>'
  ).join('') || '<div class="muted">No credentials stored in custody.</div>';

  const inf = STATE.inference || {{}};
  const infProviders = inf.providers || [];
  const activeInf = inf.active || {{}};
  document.getElementById('inference-list').innerHTML = infProviders.map(p => {{
    const badge = p.active ? '● active' : (p.configured ? '● ' + esc(p.key_source) : '○ not set');
    const col = p.active ? 'var(--ok)' : (p.configured ? 'var(--accent)' : 'var(--muted)');
    const opts = (p.example_models || []).map(m =>
      '<option value="' + esc(m) + '"' + (activeInf.provider === p.id && activeInf.model === m ? ' selected' : '') + '>' + esc(m) + '</option>'
    ).join('');
    const keyRow = p.requires_key
      ? '<div class="row" style="margin-top:6px; gap:6px;"><input id="inf-key-' + esc(p.id) + '" type="password" placeholder="Paste API key (stored in encrypted custody)" style="flex:1; background:#0d1117; color:var(--text); border:1px solid var(--border); border-radius:4px; padding:4px 8px; font-size:12px;" /><button onclick="saveInferenceKey(\\'' + esc(p.id) + '\\')">Save Key</button></div>'
      : '';
    const modelRow = '<div class="row" style="margin-top:6px; gap:6px;"><input id="inf-model-' + esc(p.id) + '" list="inf-list-' + esc(p.id) + '" value="' + esc((activeInf.provider === p.id && activeInf.model) ? activeInf.model : ((p.example_models || [])[0] || '')) + '" placeholder="model id" style="flex:1; background:#0d1117; color:var(--text); border:1px solid var(--border); border-radius:4px; padding:4px 8px; font-size:12px;" /><datalist id="inf-list-' + esc(p.id) + '">' + opts + '</datalist><button class="ok" onclick="setActiveInference(\\'' + esc(p.id) + '\\')">Use</button></div>';
    return '<div class="card"><div class="row"><strong>' + esc(p.name) + '</strong><span class="mono" style="color:' + col + '; font-size:11px;">' + badge + '</span></div>' +
      '<div class="muted" style="font-size:11px;">' + esc(p.description) + '</div>' + keyRow + modelRow + '</div>';
  }}).join('') || '<div class="muted">No inference providers configured.</div>';

  const w = STATE.witness || {{}};
  document.getElementById('witness-box').innerHTML =
    '<div class="card"><div class="mono">Status: ' + (w.configured ? 'active' : 'unconfigured') + ' | Commits: ' + esc(w.commit_count) + ' | OTS: ' + esc(w.ots_status) + '</div>' +
    '<div class="mono muted">HEAD: ' + esc(w.head || 'none') + '</div></div>';

  const pulses = STATE.pulses || [];
  document.getElementById('pulses-list').innerHTML = pulses.map(p => {{
    const loop = p.loop || {{}};
    const world = p.world || {{}};
    const attn = p.attention || {{}};
    const err = p.error || {{}};
    const col = loop.status === 'awake' ? 'var(--ok)' : (loop.status === 'error' ? 'var(--bad)' : 'var(--warn)');
    const lag = (typeof world.lag_s === 'number') ? (' | lag ' + Math.round(world.lag_s) + 's') : '';
    const errHtml = err.last_error ? '<div class="mono" style="color:var(--bad); font-size:11px; margin-top:2px;">err: ' + esc(err.last_error) + '</div>' : '';
    return '<div class="card"><div class="row"><strong>' + esc(p.being) + '-' + esc(p.side) + '</strong>' +
      '<span class="mono" style="color:' + col + ';">● ' + esc(loop.status || 'unknown') + '</span></div>' +
      '<div class="mono muted" style="font-size:11px;">ticks ' + esc(loop.ticks || 0) + lag +
      ' | reports ' + esc(attn.reports_since_wake || 0) + (world.summary ? ' | ' + esc(world.summary) : '') + '</div>' +
      errHtml + '</div>';
  }}).join('') || '<div class="muted">No live pulses found in /data/inside_state.</div>';

  document.getElementById('face-drawer').innerHTML =
    '<div class="card row"><div><strong>Unified Voice &amp; Web Face</strong><div class="muted">Speaks first with live microphone/WebRTC/Twilio onboarding</div></div>' +
    '<a href="' + esc(STATE.face_url) + '" target="_blank" rel="noopener"><button class="ok">Open Voice Face</button></a></div>';

  const receipts = STATE.recent_receipts || [];
  document.getElementById('receipts-list').innerHTML = receipts.slice(0, 12).map(r =>
    '<div class="card"><div class="row"><strong>' + esc(r.being) + ' // ' + esc(r.kind) + '</strong><span class="mono muted">' + esc(r.matrix_event_id) + '</span></div></div>'
  ).join('') || '<div class="muted">No outside receipts yet.</div>';
}}
async function showPairingQr() {{
  const modal = document.getElementById('qr-modal');
  const frame = document.getElementById('qr-frame');
  const meta = document.getElementById('qr-meta');
  frame.textContent = 'Generating QR...';
  meta.textContent = '';
  modal.classList.add('open');
  try {{
    const data = await apiJson('/v1/owner/pairing-qr');
    frame.innerHTML = data.svg;
    meta.textContent = 'API: ' + data.api + (data.face && data.face !== data.api ? ' | Face: ' + data.face : '');
  }} catch (e) {{
    modal.classList.remove('open');
  }}
}}
async function loadTraces() {{
  try {{
    const data = await apiJson('/v1/console/traces?limit=25');
    renderTraces(data);
  }} catch (e) {{
    document.getElementById('trace-summary').textContent = 'Traces unavailable';
  }}
}}
function renderTraces(data) {{
  if (!data) return;
  const s = data.summary || {{}};
  document.getElementById('trace-summary').innerHTML =
    '<span class="pill">Spans: <strong>' + esc(s.total_spans || 0) + '</strong></span>' +
    '<span class="pill">Errors: <strong style="color:' + (s.error_count > 0 ? 'var(--bad)' : 'var(--ok)') + '">' + esc(s.error_count || 0) + '</strong></span>' +
    '<span class="pill">Slow (&ge;4s): <strong style="color:' + (s.slow_count > 0 ? 'var(--warn)' : 'var(--ok)') + '">' + esc(s.slow_count || 0) + '</strong></span>' +
    '<span class="pill">Avg: <strong>' + esc(s.avg_latency_ms || 0) + ' ms</strong></span>' +
    '<span class="pill">Tokens: <strong>' + esc(s.total_prompt_tokens || 0) + ' / ' + esc(s.total_completion_tokens || 0) + '</strong></span>';

  const vc = data.voice_config || {{}};
  document.getElementById('admin-readiness').innerHTML =
    '<div class="card mono muted">Active voice: ' + esc(vc.voice_name || vc.voice_id || 'default') +
    ' | Model: ' + esc(vc.model_id || 'default') +
    ' | v3 tags: ' + (vc.v3_audio_tags_active ? 'on' : 'off') + '</div>';

  const issues = data.issues || [];
  document.getElementById('issues-list').innerHTML = issues.length
    ? issues.slice(0, 6).map(i => '<div class="card" style="border-color:var(--warn); margin-bottom:6px;"><strong style="color:var(--warn);">' + esc(i.kind) + '</strong> <span class="muted mono">' + esc(i.timestamp) + '</span><div class="mono" style="margin-top:4px; white-space:pre-wrap;">' + esc(i.detail) + '</div></div>').join('')
    : '<div class="muted" style="margin-bottom:6px;">No recent tool errors, empty replies, or slow turns detected.</div>';

  const spans = data.spans || [];
  document.getElementById('traces-list').innerHTML = spans.map(sp => {{
    const badge = (sp.flags && sp.flags.length) ? ' <span style="color:var(--warn);">[' + esc(sp.flags.join(', ')) + ']</span>' : '';
    const notes = (sp.tool_notes && sp.tool_notes.length) ? '<div class="mono" style="color:var(--warn); margin:4px 0;">Tools: ' + esc(sp.tool_notes.join(' | ')) + '</div>' : '';
    return '<details class="card" style="margin-bottom:6px;"><summary class="mono" style="cursor:pointer;"><strong>' + esc(sp.latency_ms) + 'ms</strong> | ' + esc(sp.model) + ' | in ' + esc(sp.prompt_tokens) + ' / out ' + esc(sp.completion_tokens) + badge + '<div class="muted" style="margin-top:3px;">' + esc((sp.output || '').slice(0, 140)) + '</div></summary>' +
      notes +
      '<div class="muted" style="margin-top:6px;">Output:</div><pre class="mono" style="white-space:pre-wrap; margin:4px 0;">' + esc(sp.output) + '</pre>' +
      '<div class="muted" style="margin-top:6px;">System Prompt (full, untruncated):</div><pre class="mono" style="white-space:pre-wrap; margin:4px 0; max-height:240px; overflow:auto;">' + esc(sp.system_prompt) + '</pre>' +
      '<div class="muted" style="margin-top:6px;">Input Messages (full, untruncated):</div><pre class="mono" style="white-space:pre-wrap; margin:4px 0; max-height:240px; overflow:auto;">' + esc(sp.input_messages) + '</pre>' +
      '</details>';
  }}).join('') || '<div class="muted">No trace spans recorded yet.</div>';

  const chatLog = document.getElementById('admin-chat-log');
  if (chatLog && !chatLog.dataset.seeded) {{
    const turns = (data.recent_turns || []).slice().reverse().slice(-8);
    chatLog.innerHTML = turns.map(t => '<div style="margin-bottom:8px;"><strong style="color:' + (t.role === 'user' ? 'var(--accent)' : 'var(--ok)') + '">' + esc(t.role) + ':</strong> ' + esc(t.text) + ((t.tool_notes && t.tool_notes.length) ? '<div class="mono muted" style="font-size:11px;">' + esc(t.tool_notes.join(' | ')) + '</div>' : '') + '</div>').join('') || '<div class="muted">Say something to start chatting with the system.</div>';
    chatLog.scrollTop = chatLog.scrollHeight;
    chatLog.dataset.seeded = '1';
  }}
}}
async function sendAdminChat() {{
  const input = document.getElementById('admin-chat-input');
  const btn = document.getElementById('admin-chat-send');
  const log = document.getElementById('admin-chat-log');
  const text = (input.value || '').trim();
  if (!text) return;
  input.value = '';
  btn.disabled = true;
  log.innerHTML += '<div style="margin-bottom:8px;"><strong style="color:var(--accent);">user:</strong> ' + esc(text) + '</div>';
  log.scrollTop = log.scrollHeight;
  try {{
    const res = await apiJson('/v1/console/chat', {{method: 'POST', body: JSON.stringify({{message: text}})}});
    const reply = (res && res.reply) || '';
    log.innerHTML += '<div style="margin-bottom:8px;"><strong style="color:var(--ok);">assistant:</strong> ' + esc(reply) + '</div>';
    log.scrollTop = log.scrollHeight;
    await loadTraces();
  }} catch (e) {{
    log.innerHTML += '<div style="margin-bottom:8px; color:var(--bad);"><strong>error:</strong> ' + esc(e.message || e) + '</div>';
  }} finally {{
    btn.disabled = false;
  }}
}}
async function runPinchSelf() {{
  const btn = document.getElementById('pinch-btn');
  const box = document.getElementById('pinch-result');
  btn.disabled = true;
  box.innerHTML = '<div class="muted mono">Verifying 3d witness chain...</div>';
  try {{
    const res = await apiJson('/v1/witness/pinch?limit=5');
    const col = res.real ? 'var(--ok)' : 'var(--bad)';
    const rows = (res.checks || []).map(c =>
      '<div class="mono muted" style="font-size:11px; margin-top:3px;">' +
      esc(c.kind) + ' / ' + esc(c.record_id) + ' → ' + (c.verified ? 'verified' : 'FAILED') +
      (c.ots_confirmed ? ' [BTC OTS confirmed]' : ' [OTS pending]') + '</div>'
    ).join('');
    box.innerHTML = '<div class="card" style="border-color:' + col + ';"><strong style="color:' + col + ';">' +
      (res.real ? 'VERIFIED REAL' : 'VERIFICATION FAILED') + '</strong>' +
      '<div class="mono" style="font-size:12px; margin-top:4px;">' + esc(res.explanation || '') + '</div>' + rows + '</div>';
  }} catch (e) {{
    box.innerHTML = '<div class="card" style="border-color:var(--bad); color:var(--bad);">' + esc(e.message || e) + '</div>';
  }} finally {{
    btn.disabled = false;
  }}
}}
document.getElementById('pinch-btn').addEventListener('click', runPinchSelf);
document.getElementById('admin-chat-send').addEventListener('click', sendAdminChat);
document.getElementById('admin-chat-input').addEventListener('keydown', (e) => {{ if (e.key === 'Enter') sendAdminChat(); }});
document.getElementById('pair-qr-btn').addEventListener('click', showPairingQr);
document.getElementById('qr-close-btn').addEventListener('click', () => document.getElementById('qr-modal').classList.remove('open'));
document.getElementById('qr-modal').addEventListener('click', (e) => {{ if (e.target.id === 'qr-modal') e.target.classList.remove('open'); }});
document.getElementById('refresh-btn').addEventListener('click', () => {{ refresh(); loadTraces(); }});
document.getElementById('export-btn').addEventListener('click', exportKit);
if (STATE) {{ render(); }} else {{ refresh(); }}
loadTraces();
</script>
</body>
</html>"""
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Content-Security-Policy": CONSOLE_CSP})
