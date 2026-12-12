"""Dark-mode browser Voice & Chat Face UI (speaks first on connect)."""
from __future__ import annotations

import json
from starlette.responses import HTMLResponse

from .pipeline import DEFAULT_GREETING


def render_face_html(*, greeting: str = DEFAULT_GREETING) -> HTMLResponse:
    safe_greeting = json.dumps(greeting).replace("</", "<\\/")
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ZAUM Voice &amp; Chat Face</title>
<style>
  :root {{ --bg: #0b0e14; --panel: #131822; --border: #232c3d; --text: #e6edf3; --muted: #8b949e; --ok: #3fb950; --accent: #58a6ff; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
          background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100vh; }}
  header {{ padding: 14px 20px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }}
  .badge {{ font-size: 12px; padding: 3px 10px; border-radius: 999px; border: 1px solid #264f36; background: #142c1d; color: var(--ok); }}
  #log {{ flex: 1; overflow-y: auto; padding: 20px; max-width: 820px; width: 100%; margin: 0 auto; }}
  .msg {{ margin-bottom: 12px; padding: 12px 14px; border-radius: 10px; border: 1px solid var(--border); background: var(--panel); }}
  .msg.user {{ border-color: #1f4b7a; background: #0f1b2b; }}
  .role {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); margin-bottom: 4px; }}
  form {{ padding: 14px 20px; border-top: 1px solid var(--border); display: flex; gap: 10px; max-width: 820px; width: 100%; margin: 0 auto; }}
  input {{ flex: 1; padding: 10px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel); color: var(--text); }}
  button {{ padding: 10px 16px; border-radius: 8px; border: 1px solid var(--border); background: #1c2432; color: var(--text); font-weight: 600; cursor: pointer; }}
  button.primary {{ background: #1f6feb; border-color: #388bfd; }}
</style>
</head>
<body>
<header>
  <div><strong>ZAUM // VOICE &amp; CHAT FACE</strong></div>
  <div id="status" class="badge">Connecting...</div>
</header>
<div id="log"></div>
<form id="composer">
  <input id="text-input" placeholder="Speak with microphone or type a message..." autocomplete="off">
  <button type="button" id="mic-btn">Mic Talk</button>
  <button type="submit" class="primary">Send</button>
</form>
<script>
const GREETING = {safe_greeting};
const logEl = document.getElementById('log');
const statusEl = document.getElementById('status');
function addMsg(role, text) {{
  const d = document.createElement('div');
  d.className = 'msg ' + (role === 'you' ? 'user' : 'zaum');
  d.innerHTML = '<div class="role">' + role + '</div><div>' + String(text).replace(/[&<>]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;'}}[c])) + '</div>';
  logEl.appendChild(d);
  logEl.scrollTop = logEl.scrollHeight;
}}
const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
const ws = new WebSocket(proto + '//' + location.host + '/ws/voice');
ws.onopen = () => {{ statusEl.textContent = 'Voice Live'; }};
ws.onclose = () => {{ statusEl.textContent = 'Disconnected'; }};
ws.onmessage = (ev) => {{
  const msg = JSON.parse(ev.data);
  if (msg.type === 'greeting' || msg.type === 'reply') {{
    addMsg('zaum', msg.text);
    if (msg.audio_b64 && msg.audio_mime) {{
      try {{ new Audio('data:' + msg.audio_mime + ';base64,' + msg.audio_b64).play(); }} catch (_) {{}}
    }} else if ('speechSynthesis' in window && msg.text) {{
      try {{ window.speechSynthesis.speak(new SpeechSynthesisUtterance(msg.text)); }} catch (_) {{}}
    }}
  }}
}};
document.getElementById('composer').addEventListener('submit', (e) => {{
  e.preventDefault();
  const inp = document.getElementById('text-input');
  const txt = inp.value.trim();
  if (!txt) return;
  addMsg('you', txt);
  ws.send(JSON.stringify({{type: 'text', text: txt}}));
  inp.value = '';
}});
</script>
</body>
</html>"""
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})
