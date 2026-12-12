"""Zero-dependency HTML Sponsor Portal respecting Sponsor != Owner."""
from __future__ import annotations

import html
from typing import Any
from urllib.parse import quote

from starlette.responses import HTMLResponse

from .sponsorship import UPGRADE_OPTIONS

ALLOWED_GUEST_FIELDS = (
    "guest_person_id",
    "status",
    "monthly_limit_usd",
    "spent_usd",
    "remaining_usd",
    "local_models_only",
    "byok_enabled",
)

UPGRADE_PATH_DETAILS: dict[str, tuple[str, str, str]] = {
    "byok": (
        "Bring Your Own Key (byok)",
        "Guest attaches their own model API key and bypasses the sponsor cap immediately while staying co-hosted.",
        "POST /v1/host/sponsorships/{guest_person_id}/byok",
    ),
    "reimburse_sponsor": (
        "Reimburse Sponsor (reimburse_sponsor)",
        "Guest and sponsor settle directly between humans (zero platform fee) and sponsor raises monthly_limit_usd.",
        "PUT /v1/host/sponsorships/{guest_person_id}",
    ),
    "export_self_host": (
        "Export Self-Host Bundle (export_self_host)",
        "Guest downloads a 1-click portable .tar.gz archive and moves to their own server or another host with zero lock-in.",
        "POST /v1/host/people/{guest_person_id}/export-bundle",
    ),
}


def sanitize_sponsor_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Return a strictly allowlisted Sponsor != Owner summary dictionary."""
    guests: list[dict[str, Any]] = []
    for raw in summary.get("guests") or []:
        limit = round(float(raw.get("monthly_limit_usd", 0.0)), 6)
        spent = round(float(raw.get("spent_usd", 0.0)), 6)
        remaining = round(float(raw.get("remaining_usd", max(0.0, limit - spent))), 6)
        guests.append({
            "guest_person_id": str(raw.get("guest_person_id", "")),
            "status": str(raw.get("status", "active")),
            "monthly_limit_usd": limit,
            "spent_usd": spent,
            "remaining_usd": remaining,
            "local_models_only": bool(raw.get("local_models_only", False)),
            "byok_enabled": bool(raw.get("byok_enabled", False)),
        })
    total_limit = round(sum(g["monthly_limit_usd"] for g in guests), 6)
    total_spent = round(sum(g["spent_usd"] for g in guests), 6)
    total_remaining = round(sum(g["remaining_usd"] for g in guests), 6)
    return {
        "sponsor_id": str(summary.get("sponsor_id", "")),
        "guest_count": len(guests),
        "total_limit_usd": total_limit,
        "total_spent_usd": total_spent,
        "total_remaining_usd": total_remaining,
        "upgrade_options": list(UPGRADE_OPTIONS),
        "guests": guests,
    }


def render_sponsor_portal_html(summary: dict[str, Any]) -> HTMLResponse:
    """Render a minimalist, zero-dependency HTML Sponsor Portal."""
    clean = sanitize_sponsor_summary(summary)
    sponsor_id = clean["sponsor_id"]
    esc_sponsor = html.escape(sponsor_id)
    summary_href = f"/portal/sponsor/{quote(sponsor_id, safe='')}/summary"

    rows_html: list[str] = []
    for g in clean["guests"]:
        gid = html.escape(g["guest_person_id"])
        status = html.escape(g["status"])
        local_flag = "true" if g["local_models_only"] else "false"
        byok_flag = "true" if g["byok_enabled"] else "false"
        rows_html.append(
            "<tr>"
            f"<td><code>{gid}</code></td>"
            f"<td><span class=\"pill\">{status}</span></td>"
            f"<td class=\"num\">${g['monthly_limit_usd']:.2f}</td>"
            f"<td class=\"num\">${g['spent_usd']:.2f}</td>"
            f"<td class=\"num\">${g['remaining_usd']:.2f}</td>"
            f"<td><code>{local_flag}</code></td>"
            f"<td><code>{byok_flag}</code></td>"
            "</tr>"
        )

    if not rows_html:
        rows_html.append(
            '<tr><td colspan="7" class="empty">No sponsored guests configured for this sponsor yet.</td></tr>'
        )

    upgrade_cards: list[str] = []
    for key in UPGRADE_OPTIONS:
        title, desc, endpoint = UPGRADE_PATH_DETAILS[key]
        esc_key = html.escape(key)
        upgrade_cards.append(
            f'<article class="card" data-upgrade="{esc_key}">'
            f'<h3>{html.escape(title)}</h3>'
            f'<p>{html.escape(desc)}</p>'
            f'<div class="endpoint"><code>{html.escape(endpoint)}</code></div>'
            f'<button type="button" class="btn" data-path="{esc_key}" '
            f'onclick="showUpgrade(\'{esc_key}\')">Show {esc_key} instructions</button>'
            "</article>"
        )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ZAUM Sponsor Portal — {esc_sponsor}</title>
<style>
  :root {{ --bg: #0b0e14; --panel: #131822; --border: #232c3d; --text: #e6edf3; --muted: #8b949e; --ok: #3fb950; --accent: #58a6ff; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
          background: var(--bg); color: var(--text); line-height: 1.5; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 24px 20px 48px; }}
  header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px;
            padding-bottom: 16px; border-bottom: 1px solid var(--border); margin-bottom: 20px; }}
  .badge {{ font-size: 12px; padding: 3px 10px; border-radius: 999px; border: 1px solid #264f36; background: #142c1d; color: var(--ok); }}
  .notice {{ font-size: 13px; color: var(--muted); margin: 0 0 20px; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 24px; }}
  .stat {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }}
  .stat-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); }}
  .stat-val {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; background: var(--panel); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin-bottom: 28px; }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: left; font-size: 13px; }}
  th {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tr:last-child td {{ border-bottom: none; }}
  .empty {{ color: var(--muted); text-align: center; padding: 20px; }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border); background: #1c2432; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }}
  .card h3 {{ margin: 0; font-size: 15px; }}
  .card p {{ margin: 0; font-size: 13px; color: var(--muted); flex: 1; }}
  .endpoint {{ font-size: 12px; padding: 6px 8px; border-radius: 6px; background: var(--bg); border: 1px solid var(--border); overflow-x: auto; }}
  .btn {{ padding: 8px 12px; border-radius: 8px; border: 1px solid var(--border); background: #1c2432; color: var(--text); font-weight: 600; cursor: pointer; }}
  .btn:hover {{ border-color: var(--accent); }}
  #upgrade-detail {{ margin-top: 16px; padding: 12px 14px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel); font-size: 13px; color: var(--muted); }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
<main>
  <header>
    <div>
      <strong>ZAUM // SPONSOR PORTAL</strong>
      <span style="color: var(--muted); margin-left: 8px;">sponsor: <code>{esc_sponsor}</code></span>
    </div>
    <div>
      <span class="badge">Sponsor != Owner</span>
      <a href="{html.escape(summary_href)}" style="margin-left: 12px; font-size: 13px;">JSON summary</a>
    </div>
  </header>
  <p class="notice">
    Aggregate spend meters only. Private guest activity, dialogue, and keys remain strictly isolated and inaccessible to sponsors.
  </p>
  <section class="stats" aria-label="Aggregate totals">
    <div class="stat"><div class="stat-label">Guests</div><div class="stat-val">{clean['guest_count']}</div></div>
    <div class="stat"><div class="stat-label">Monthly Limit</div><div class="stat-val">${clean['total_limit_usd']:.2f}</div></div>
    <div class="stat"><div class="stat-label">Spent</div><div class="stat-val">${clean['total_spent_usd']:.2f}</div></div>
    <div class="stat"><div class="stat-label">Remaining</div><div class="stat-val">${clean['total_remaining_usd']:.2f}</div></div>
  </section>
  <section aria-label="Sponsored guest meters">
    <table>
      <thead>
        <tr>
          <th>guest_person_id</th>
          <th>status</th>
          <th class="num">monthly_limit_usd</th>
          <th class="num">spent_usd</th>
          <th class="num">remaining_usd</th>
          <th>local_models_only</th>
          <th>byok_enabled</th>
        </tr>
      </thead>
      <tbody>
        {"".join(rows_html)}
      </tbody>
    </table>
  </section>
  <section aria-label="Zero-lock-in upgrade paths">
    <h2 style="font-size: 16px; margin: 0 0 12px;">Zero-Lock-In Upgrade Paths</h2>
    <div class="grid">
      {"".join(upgrade_cards)}
    </div>
    <div id="upgrade-detail">Select an upgrade path above to inspect the host API step.</div>
  </section>
</main>
<script>
const INSTRUCTIONS = {{
  byok: "Enable BYOK for a guest: POST /v1/host/sponsorships/<guest_person_id>/byok (guest pays their provider directly; sponsor cap is bypassed).",
  reimburse_sponsor: "Raise a guest cap after direct reimbursement: PUT /v1/host/sponsorships/<guest_person_id> with an updated monthly_limit_usd.",
  export_self_host: "Export a guest stack for self-hosting: POST /v1/host/people/<guest_person_id>/export-bundle to download a portable .tar.gz archive."
}};
function showUpgrade(key) {{
  const el = document.getElementById('upgrade-detail');
  if (el && INSTRUCTIONS[key]) el.textContent = INSTRUCTIONS[key];
}}
</script>
</body>
</html>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})
