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
from . import connectors, system_view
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
    --bg: #f3f1ea;
    --panel: #faf9f5;
    --ink: #111110;
    --border: #111110;
    --rule: #c9c5ba;
    --text: #111110;
    --muted: #5a5852;
    --accent: #ff3b00;
    --ok: #007a3d;
    --warn: #b36b00;
    --bad: #c41e1e;
    --signal: #ffe600;
  }}
  * {{ box-sizing: border-box; border-radius: 0; }}
  body {{
    margin: 0;
    font-family: "Helvetica Neue", Helvetica, Inter, ui-sans-serif, -apple-system, sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
  }}
  header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 16px;
    padding: 14px 24px;
    border-bottom: 2px solid var(--border);
    background: var(--bg);
    position: sticky;
    top: 0;
    z-index: 20;
    flex-wrap: wrap;
  }}
  .brand {{
    font-weight: 900;
    letter-spacing: -0.04em;
    font-size: 22px;
    line-height: 1;
    color: var(--ink);
  }}
  .brand span {{ color: var(--accent); }}
  .spend-bar {{
    display: flex;
    gap: 12px;
    align-items: center;
    flex-wrap: wrap;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }}
  .pill {{
    padding: 3px 8px;
    border: 1px solid var(--border);
    background: var(--panel);
  }}
  nav.tabs {{
    display: flex;
    border-bottom: 1px solid var(--border);
    background: var(--bg);
    padding: 0 24px;
    overflow-x: auto;
    position: sticky;
    top: 52px;
    z-index: 15;
  }}
  nav.tabs button {{
    border: 0;
    border-right: 1px solid var(--rule);
    background: transparent;
    color: var(--muted);
    padding: 12px 18px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    cursor: pointer;
    white-space: nowrap;
  }}
  nav.tabs button:hover {{ color: var(--ink); background: #eae7de; }}
  nav.tabs button.active {{
    background: var(--ink);
    color: var(--bg);
    border-right-color: var(--ink);
  }}
  nav.tabs button.active .idx {{ color: var(--accent); }}
  .idx {{ opacity: 0.6; margin-right: 6px; }}
  main {{
    max-width: 1240px;
    margin: 0 auto;
    padding: 28px 24px 64px;
  }}
  .view {{ display: none; }}
  .view.active {{ display: block; }}
  .grid-2 {{
    display: grid;
    grid-template-columns: 1.25fr 1fr;
    gap: 24px;
    align-items: start;
  }}
  @media (max-width: 900px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  section {{
    background: var(--panel);
    border: 1px solid var(--border);
    padding: 20px;
  }}
  h2 {{
    margin: 0 0 14px 0;
    font-size: 11px;
    font-weight: 800;
    text-transform: uppercase;
    letter-spacing: 0.12em;
    color: var(--ink);
    border-bottom: 1px solid var(--border);
    padding-bottom: 8px;
  }}
  .monument {{
    font-size: clamp(28px, 4vw, 48px);
    font-weight: 900;
    letter-spacing: -0.045em;
    line-height: 0.98;
    margin: 0 0 10px 0;
  }}
  .card {{
    border: 1px solid var(--rule);
    border-left: 3px solid var(--ink);
    padding: 12px 14px;
    margin-bottom: 10px;
    background: #fff;
  }}
  .row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  button {{
    cursor: pointer;
    border: 1px solid var(--border);
    background: var(--bg);
    color: var(--ink);
    padding: 7px 12px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
  }}
  button:hover {{ background: var(--ink); color: var(--bg); }}
  button.ok {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
  button.ok:hover {{ background: var(--ink); border-color: var(--ink); color: #fff; }}
  button.warn {{ background: var(--signal); border-color: var(--border); color: var(--ink); }}
  button.bad {{ background: var(--bad); border-color: var(--bad); color: #fff; }}
  input[type=text], input[type=password], input:not([type]) {{
    background: #fff !important;
    color: var(--ink) !important;
    border: 1px solid var(--border) !important;
    border-radius: 0 !important;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 13px;
  }}
  code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12px;
    color: var(--ink);
  }}
  svg#network-svg {{
    width: 100%;
    height: 260px;
    background: #111110;
    border: 1px solid var(--border);
  }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }}
  .muted {{ color: var(--muted); font-size: 12px; }}
  #admin-chat-log {{
    min-height: 360px;
    max-height: 58vh;
    overflow-y: auto;
    border: 0;
    border-top: 2px solid var(--border);
    border-bottom: 2px solid var(--border);
    padding: 20px 4px;
    background: transparent;
    margin-bottom: 14px;
    font-size: 17px;
    line-height: 1.5;
  }}
  #admin-chat-input {{
    flex: 1;
    padding: 14px 16px;
    font-size: 16px;
    font-family: "Helvetica Neue", Helvetica, Inter, sans-serif;
  }}
  #admin-chat-send {{
    padding: 14px 24px;
    font-size: 12px;
  }}
  .talk-shell {{
    max-width: 820px;
    margin: 0 auto;
  }}
  main, .grid-2 > *, .row > *, #admin-chat-input, #face-drawer {{ min-width: 0; }}
  section, .card, #admin-chat-log {{ overflow-wrap: anywhere; }}
  section, .card pre {{ overflow-x: auto; }}
  @media (max-width: 900px) {{
    header {{ position: static; padding: 12px 14px; gap: 10px; }}
    nav.tabs {{ top: 0; padding: 0; }}
    nav.tabs button {{ padding: 12px 10px; }}
    main {{ padding: 18px 14px 44px; }}
    section {{ padding: 12px; }}
    .grid-2 {{ grid-template-columns: minmax(0, 1fr); gap: 14px; }}
    .spend-bar {{ gap: 5px; }}
    #admin-chat-log {{ min-height: 28vh; max-height: 45vh; }}
    #admin-chat-send {{ padding: 12px 16px; }}
    svg#network-svg {{ height: auto; }}
    .card {{ padding: 10px; }}
    .row input {{ min-width: 0; }}
    .modal {{ padding: 10px; }}
    .qr-frame svg {{ width: min(220px, 64vw); height: auto; }}
  }}
  .modal-backdrop {{
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(17, 17, 16, 0.85);
    z-index: 50;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }}
  .modal-backdrop.open {{ display: flex; }}
  .modal {{
    background: var(--bg);
    border: 2px solid var(--border);
    max-width: 400px;
    width: 100%;
    padding: 24px;
    text-align: center;
  }}
  .qr-frame {{ display: inline-block; background: #fff; border: 1px solid var(--border); padding: 12px; margin: 14px 0; }}
  .qr-frame svg {{ display: block; width: 220px; height: 220px; }}
{system_view.STYLES}
</style>
</head>
<body>
<header>
  <div class="brand">ZAUM<span>.</span></div>
  <div id="spend-bar" class="spend-bar">LOADING&hellip;</div>
  <div style="display:flex; gap:6px; flex-wrap:wrap;">
    <button id="pair-qr-btn">Pair QR</button>
    <button id="refresh-btn">Sync</button>
    <button id="export-btn" class="ok">Export Kit</button>
  </div>
</header>
<nav class="tabs" role="tablist">
  <button class="active" data-tab="talk"><span class="idx">01</span>Talk</button>
  <button data-tab="system"><span class="idx">02</span>System</button>
  <button data-tab="connect"><span class="idx">03</span>Connect</button>
  <button data-tab="models"><span class="idx">04</span>Models</button>
  <button data-tab="witness"><span class="idx">05</span>3d / Witness</button>
  <button data-tab="telemetry"><span class="idx">06</span>Telemetry</button>
</nav>
<div id="qr-modal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="qr-title">
  <div class="modal">
    <h2 id="qr-title">Pair Mobile App</h2>
    <div class="muted">Open ZAUM on iOS &rarr; <strong>Scan QR Code</strong></div>
    <div id="qr-frame" class="qr-frame">Loading...</div>
    <div id="qr-meta" class="mono muted" style="word-break:break-all; margin-bottom:12px;"></div>
    <div class="muted" style="margin-bottom:14px;">Keep this QR private &mdash; it encodes your owner bearer token.</div>
    <button id="qr-close-btn">Close</button>
  </div>
</div>
<main>
  <div id="view-talk" class="view active">
    <div class="talk-shell">
      <div class="row" style="align-items:baseline; margin-bottom:18px;">
        <h1 class="monument">TALK<span style="color:var(--accent);">/</span></h1>
        <div id="face-drawer"></div>
      </div>
      <button id="system-entry">See activity &amp; ask Prime →</button>
      <div id="admin-chat-log"></div>
      <div style="display:flex; gap:0;">
        <input id="admin-chat-input" type="text" placeholder="Speak or write to your ZAUM&hellip;" />
        <button id="admin-chat-send" class="ok">Send</button>
      </div>
      <div id="admin-readiness" style="margin-top:14px;"></div>
    </div>
  </div>

  {system_view.HTML}
  <div id="view-connect" class="view">
    <div class="grid-2">
      <section>
        <h2>03 / Connectors (Outsides)</h2>
        <div id="connectors-list"></div>
      </section>
      <section>
        <h2>Declared Credentials (Metadata Only)</h2>
        <div id="credentials-list"></div>
        <h2 style="margin-top:20px;">Pending Exact-Action Approvals</h2>
        <div id="pending-actions"></div>
      </section>
    </div>
  </div>

  <div id="view-models" class="view">
    <section>
      <h2>04 / Inference Providers (Bring Your Own Key)</h2>
      <div id="inference-list" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap:12px;"></div>
      <div id="inference-status" class="mono muted" style="margin-top:10px;"></div>
    </section>
  </div>

  <div id="view-witness" class="view">
    <div class="grid-2">
      <section>
        <h2>05 / 3d, the witness (&#1506;&#1461;&#1491;, ed)</h2>
        <p class="muted" style="margin-top:0;">Bitcoin is used strictly as a neutral public clock&mdash;never as currency or on-chain data storage.</p>
        <div id="witness-box"></div>
        <div style="margin-top:12px; display:flex; gap:8px; flex-wrap:wrap;">
          <button id="pinch-btn" class="ok">Pinch Self (Verify 3d)</button>
        </div>
        <div id="pinch-result" style="margin-top:12px;"></div>
      </section>
      <section>
        <h2>Recent Outside Receipts</h2>
        <div id="receipts-list"></div>
      </section>
    </div>
  </div>

  <div id="view-telemetry" class="view">
    <div class="grid-2">
      <section>
        <h2>Outside controls</h2>
        <svg id="network-svg" viewBox="0 0 640 260"></svg>
        <div id="beings-list" style="margin-top:14px;"></div>
      </section>
      <section>
        <h2>Last reported activity</h2>
        <p class="muted">A pulse records a check-in. Sleep and wake controls set permissions. <a href="/status">See turns, failures and funding</a></p>
        <div id="pulses-list"></div>
      </section>
    </div>
    <section style="margin-top:24px;">
      <h2>Overlapping Experiments</h2>
      <div id="experiments-summary" class="spend-bar" style="margin-bottom:12px;">Loading experiments...</div>
      <div id="experiments-list"></div>
    </section>
    <section style="margin-top:24px;">
      <h2>Full Untruncated Traces</h2>
      <div id="trace-summary" class="spend-bar" style="margin-bottom:12px;">Loading traces...</div>
      <div id="issues-list" style="margin-bottom:12px;"></div>
      <div id="traces-list" style="max-height:480px; overflow-y:auto;"></div>
    </section>
  </div>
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
  const env = sp.envelope?.state === 'open' && !sp.envelope.ended ? sp.envelope : null;
  const ledger = sp.per_being?.length
    ? '<span class="pill">Ledger · 24h <strong>$' + esc(sp.spend_24h_usd) + '</strong></span>' +
      '<span class="pill">Projected/mo $' + esc(sp.projected_monthly_usd) + '</span>'
    : '<span class="pill">No model calls in ledger · 24h</span>';
  document.getElementById('spend-bar').innerHTML =
    ledger +
    (env ? '<span class="pill">Envelope: $' + esc(env.spend_usd) + ' / $' + esc(env.max_usd) + '</span>' : '<span class="pill">No open envelope</span>');

  const nodes = (STATE.network && STATE.network.nodes) || [];
  const svg = document.getElementById('network-svg');
  const cx = 320, cy = 44;
  let svgHtml = '<circle cx="320" cy="44" r="22" fill="#1f6feb"/><text x="320" y="48" text-anchor="middle" fill="#fff" font-size="11">owner</text>';
  nodes.forEach((n, idx) => {{
    const x = Math.round(90 + (idx + 0.5) * (460 / Math.max(nodes.length, 1)));
    const y = 185;
    const fill = n.state === 'asleep' ? '#d29922' : '#e6e3d9';
    svgHtml += '<line x1="320" y1="66" x2="' + x + '" y2="' + (y - 24) + '" stroke="#30363d" stroke-width="2"/>';
    svgHtml += '<circle cx="' + x + '" cy="' + y + '" r="24" fill="' + fill + '" opacity="0.9"/>';
    svgHtml += '<text x="' + x + '" y="' + (y + 4) + '" text-anchor="middle" fill="#0b0e14" font-weight="bold" font-size="11">' + esc(n.being) + '</text>';
  }});
  svg.innerHTML = svgHtml;

  document.getElementById('beings-list').innerHTML = nodes.map(n => {{
    const next = n.state === 'asleep' ? 'awake' : 'asleep';
    return '<div class="card row"><div><strong>' + esc(n.being) + '</strong> <span class="muted">(control: ' + esc(n.state) + ')</span><div class="mono muted">' + esc(n.room) + '</div></div>' +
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
  const missing = nodes.flatMap(n => ['inside', 'outside']
    .filter(side => !pulses.some(p => p.being === n.being && p.side === side))
    .map(side => esc(n.being) + ' ' + side));
  const gaps = missing.length ? '<div class="card muted">No pulse recorded for ' + missing.join(', ') + '.</div>' : '';
  document.getElementById('pulses-list').innerHTML = pulses.map(p => {{
    const loop = p.loop || {{}};
    const world = p.world || {{}};
    const err = p.error || {{}};
    const time = value => value && Number.isFinite(Date.parse(value))
      ? new Date(value).toISOString().replace('T', ' ').slice(0, 19) + ' UTC' : 'unknown';
    const badge = loop.status === 'error' ? 'var(--bad)' : 'var(--ink)';
    return '<div class="card"><div class="row"><strong>' + esc(p.being) + ' / ' + esc(p.side) + '</strong>' +
      '<span class="mono" style="color:' + badge + ';">' + esc(loop.status || 'unknown') + '</span></div>' +
      '<div class="mono muted">Last tick · ' + time(loop.last_tick_at) + '</div>' +
      (loop.next_tick_at ? '<div class="mono muted">Next due · ' + time(loop.next_tick_at) + '</div>' : '') +
      (world.last_event_at ? '<div class="mono muted">Last event · ' + time(world.last_event_at) + '</div>' : '') +
      (world.summary ? '<div class="muted">' + esc(world.summary) + '</div>' : '') +
      (err.last_error ? '<div class="mono" style="color:var(--bad)">Last recorded error · ' + esc(err.last_error) + '</div>' : '') +
      '</div>';
  }}).join('') + gaps || '<div class="muted">No pulses recorded.</div>';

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
async function loadExperiments() {{
  const box = document.getElementById('experiments-list');
  const bar = document.getElementById('experiments-summary');
  if (!box || !bar) return;
  try {{
    const data = await apiJson('/v1/owner/experiments');
    const ov = data.overall || {{}};
    bar.innerHTML =
      '<span class="pill">Active: <strong>' + esc(data.active_count || 0) + '</strong></span>' +
      '<span class="pill">Samples: <strong>' + esc(ov.n || 0) + '</strong></span>' +
      '<span class="pill">Avg Latency: <strong>' + esc(ov.avg_latency_ms != null ? ov.avg_latency_ms + ' ms' : '—') + '</strong></span>' +
      '<span class="pill">Recorded cost <strong>' + (ov.avg_cost_usd == null ? 'unavailable' : '$' + esc(ov.total_cost_usd.toFixed(4))) + '</strong></span>';
    const exps = data.experiments || [];
    if (!exps.length) {{ box.innerHTML = '<div class="muted">No experiments configured.</div>'; return; }}
    box.innerHTML = exps.map(e => {{
      const nextStatus = e.status === 'active' ? 'paused' : 'active';
      const rows = (e.variants || []).map(v => {{
        const st = v.stats || {{}};
        return '<tr><td>' + esc(v.name) + '</td><td>' + esc(v.weight) + '%</td><td>' + esc(st.n || 0) + '</td>' +
          '<td>' + esc(st.avg_latency_ms != null ? st.avg_latency_ms + ' ms' : '—') + '</td>' +
          '<td>' + esc(st.avg_cost_usd != null ? '$' + Number(st.avg_cost_usd).toFixed(5) : '—') + '</td>' +
          '<td>' + esc(Math.round((st.barge_in_rate || 0) * 100)) + '%</td>' +
          '<td>' + esc(Math.round((st.error_rate || 0) * 100)) + '%</td></tr>';
      }}).join('');
      return '<div class="card" style="margin-bottom:12px;">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">' +
        '<div><strong>' + esc(e.id) + '</strong> <span class="muted">[' + esc(e.subsystem) + ' &middot; primary: ' + esc(e.primary_metric) + ']</span></div>' +
        '<button data-experiment="' + esc(e.id) + '" data-next="' + nextStatus + '">' + esc(e.status) + ' &rarr; ' + nextStatus + '</button>' +
        '</div>' +
        '<table style="width:100%;border-collapse:collapse;font-size:12px;">' +
        '<thead><tr class="muted" style="text-align:left;border-bottom:1px solid var(--border);">' +
        '<th>Variant</th><th>Weight</th><th>n</th><th>Avg Latency</th><th>Avg Cost</th><th>Barge-in</th><th>Error</th></tr></thead>' +
        '<tbody>' + rows + '</tbody></table></div>';
    }}).join('');
  }} catch (e) {{
    bar.textContent = 'Experiments unavailable';
  }}
}}
document.getElementById('experiments-list').addEventListener('click', event => {{
  const button = event.target.closest('button[data-experiment]');
  if (button) toggleExperiment(button.dataset.experiment, button.dataset.next);
}});
async function toggleExperiment(id, status) {{
  await apiJson('/v1/owner/experiments/' + encodeURIComponent(id), {{
    method: 'PUT',
    body: JSON.stringify({{status}}),
  }});
  await loadExperiments();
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

  if (!s.total_spans) document.getElementById('trace-summary').textContent =
    'No Face spans recorded. Trace latency, errors and token usage are unknown.';
  const vc = data.voice_config || {{}};
  document.getElementById('admin-readiness').innerHTML =
    '<div class="card mono muted">Active voice: ' + esc(vc.voice_name || vc.voice_id || 'default') +
    ' | Model: ' + esc(vc.model_id || 'default') +
    ' | v3 tags: ' + (vc.v3_audio_tags_active ? 'on' : 'off') + '</div>';

  const issues = data.issues || [];
  document.getElementById('issues-list').innerHTML = issues.length
    ? issues.slice(0, 6).map(i => '<div class="card" style="border-color:var(--warn); margin-bottom:6px;"><strong style="color:var(--warn);">' + esc(i.kind) + '</strong> <span class="muted mono">' + esc(i.timestamp) + '</span><div class="mono" style="margin-top:4px; white-space:pre-wrap;">' + esc(i.detail) + '</div></div>').join('')
    : (s.total_spans ? '<div class="muted">No issues flagged in recorded spans.</div>' : '');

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
  if (!text || btn.disabled) return;
  input.value = '';
  btn.disabled = true;
  log.dataset.seeded = '1';
  log.innerHTML += '<div style="margin-bottom:8px;"><strong style="color:var(--accent);">user:</strong> ' + esc(text) + '</div>';
  log.scrollTop = log.scrollHeight;
  try {{
    const res = await apiJson('/v1/console/chat', {{method: 'POST', body: JSON.stringify({{message: text}})}});
    const reply = res?.reply;
    if (typeof reply !== 'string' || !reply.trim()) throw new Error('Face returned no reply.');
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
document.querySelectorAll('nav.tabs button[data-tab]').forEach(btn => {{
  btn.addEventListener('click', () => {{
    const target = btn.getAttribute('data-tab');
    document.querySelectorAll('nav.tabs button[data-tab]').forEach(b => b.classList.toggle('active', b === btn));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + target));
  }});
}});
document.getElementById('refresh-btn').addEventListener('click', () => {{ refresh(); loadTraces(); loadExperiments(); }});
document.getElementById('export-btn').addEventListener('click', exportKit);
{system_view.SCRIPT}
if (STATE) {{ render(); }} else {{ refresh(); }}
loadTraces();
loadExperiments();
</script>
</body>
</html>"""
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Content-Security-Policy": CONSOLE_CSP})
