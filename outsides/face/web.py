"""Zero-chrome, full-viewport uncanny translucent shapeshifting web presence with subtle faciality & affect."""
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
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Presence</title>
<style>
  :root {{
    --void: #05060a;
    --ink: rgba(238, 242, 250, 0.90);
    --whisper: rgba(238, 242, 250, 0.36);
    --ghost: rgba(238, 242, 250, 0.14);
  }}
  * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
  html, body {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: radial-gradient(circle at 50% 44%, #0c101b 0%, var(--void) 70%);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
    overflow: hidden;
    user-select: none;
  }}
  main {{
    position: relative;
    width: 100vw; height: 100dvh;
    display: flex; flex-direction: column;
    align-items: center; justify-content: center;
    cursor: pointer;
  }}
  #being {{
    width: min(400px, 80vw);
    height: min(400px, 80vw);
    display: block;
    filter: drop-shadow(0 0 48px rgba(140, 156, 255, 0.20));
  }}
  #caption {{
    position: absolute;
    bottom: clamp(58px, 11vh, 120px);
    left: 50%; transform: translateX(-50%);
    width: min(560px, 84vw);
    text-align: center;
    font-size: clamp(16px, 2.2vw, 20px);
    font-weight: 300;
    line-height: 1.52;
    letter-spacing: 0.01em;
    color: var(--ink);
    opacity: 0;
    transition: opacity 0.65s ease;
    pointer-events: none;
  }}
  #caption.visible {{ opacity: 1; }}
  #draft {{
    position: absolute;
    bottom: clamp(22px, 5vh, 48px);
    left: 50%; transform: translateX(-50%);
    width: min(520px, 82vw);
    text-align: center;
    font-size: 14px;
    font-weight: 300;
    color: var(--whisper);
    min-height: 20px;
    pointer-events: none;
  }}
  #whisper {{
    position: fixed;
    bottom: 14px; right: 18px;
    font-size: 11px;
    letter-spacing: 0.08em;
    color: var(--ghost);
    text-decoration: none;
    transition: color 0.3s ease;
  }}
  #whisper:hover {{ color: var(--whisper); }}
</style>
</head>
<body>
<main id="stage" aria-label="Living presence">
  <canvas id="being" width="800" height="800"></canvas>
  <div id="caption"></div>
  <div id="draft"></div>
</main>
<a id="whisper" href="https://github.com/z4um41/z4um41" target="_blank" rel="noopener">source</a>
<script>
(() => {{
  const FALLBACK_GREETING = {safe_greeting};
  const canvas = document.getElementById('being');
  const ctx = canvas.getContext('2d');
  const captionEl = document.getElementById('caption');
  const draftEl = document.getElementById('draft');
  const stage = document.getElementById('stage');

  // Persistent anonymous room identity + natural arrival context
  let visitorId = localStorage.getItem('presence.visitor_id');
  if (!visitorId) {{
    visitorId = 'v_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
    localStorage.setItem('presence.visitor_id', visitorId);
  }}
  const visitCount = (parseInt(localStorage.getItem('presence.visits') || '0', 10) || 0) + 1;
  localStorage.setItem('presence.visits', String(visitCount));

  // Deterministic-yet-undetermined visual seed unique to this viewer in this moment
  const tz = (Intl.DateTimeFormat().resolvedOptions().timeZone || '').trim();
  const lang = (navigator.language || 'en').trim();
  const seedInput = visitorId + '|' + tz + '|' + lang + '|' + window.innerWidth + 'x' + window.innerHeight;
  let hash = 2166136261;
  for (let i = 0; i < seedInput.length; i++) {{
    hash ^= seedInput.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }}
  const s1 = ((hash >>> 0) % 1000) / 1000;
  const s2 = (((hash >>> 10) & 1023) / 1024);
  const s3 = (((hash >>> 20) & 1023) / 1024);
  const hueBase = 212 + (s1 - 0.5) * 68; // uniquely shifted per viewer
  const formAspectX = 0.88 + s2 * 0.16;
  const formAspectY = 1.00 + (1 - s2) * 0.14;
  const eyeBaseSep = 48 + s3 * 16;

  const arrivalContext = {{
    timezone: tz,
    local_time: new Date().toLocaleTimeString([], {{ hour: '2-digit', minute: '2-digit' }}),
    local_day: new Date().toLocaleDateString([], {{ weekday: 'long' }}),
    language: lang,
    device: /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent) ? 'mobile' : 'desktop',
    viewport: window.innerWidth + 'x' + window.innerHeight,
    color_scheme: window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light',
    visit_count: visitCount,
    referrer: document.referrer || '',
  }};

  let mode = 'present';      // present | listening | thinking | speaking
  let affect = 'calm';       // calm | curious | warm | contemplative
  let energy = 0.08;
  let targetEnergy = 0.08;
  let typedBuffer = '';
  let voiceUnlocked = false;
  let recognition = null;
  let currentAudio = null;

  // Faciality state: gaze tracking, natural blink, brow & mouth affect
  let gazeX = 0, gazeY = 0;
  let targetGazeX = 0, targetGazeY = 0;
  let pointerActiveAt = 0;
  let blinkPhase = 0;        // 0 = open, 1 = closed
  let nextBlinkAt = performance.now() + 2600 + Math.random() * 2400;
  let blinkStartAt = 0;
  let smile = 0.14, targetSmile = 0.14;
  let browLift = 0.0, targetBrowLift = 0.0;
  let mouthOpen = 0.0, targetMouthOpen = 0.0;

  function inferAffect(text) {{
    const s = (text || '').toLowerCase();
    if (s.includes('?')) return 'curious';
    if (/(glad|welcome|good to|nice|here with you|warm|hello|hey)/.test(s)) return 'warm';
    if (/(think|wonder|consider|hmm|perhaps|maybe)/.test(s)) return 'contemplative';
    return 'calm';
  }}

  function showCaption(text) {{
    if (!text) return;
    captionEl.textContent = text;
    captionEl.classList.add('visible');
  }}

  window.addEventListener('pointermove', (e) => {{
    const nx = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
    const ny = (e.clientY / Math.max(1, window.innerHeight)) * 2 - 1;
    targetGazeX = Math.max(-1, Math.min(1, nx));
    targetGazeY = Math.max(-1, Math.min(1, ny));
    pointerActiveAt = performance.now();
  }});

  // WebSocket connection to Face Outside
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(
    proto + '//' + location.host + '/ws/voice?mode=contextual&visitor_id=' + encodeURIComponent(visitorId)
  );
  ws.onopen = () => {{
    ws.send(JSON.stringify({{ type: 'open', arrival_context: arrivalContext }}));
  }};
  ws.onmessage = (ev) => {{
    let msg;
    try {{ msg = JSON.parse(ev.data); }} catch (_) {{ return; }}
    if (msg.type === 'opening' || msg.type === 'greeting' || msg.type === 'reply' || msg.type === 'assistant_turn') {{
      if (msg.silent) return;
      if (msg.text) {{
        showCaption(msg.text);
        affect = inferAffect(msg.text);
      }}
      mode = 'speaking';
      targetEnergy = 0.72;
      if (msg.audio_b64 && msg.audio_mime && voiceUnlocked) {{
        try {{
          if (currentAudio) {{ currentAudio.pause(); currentAudio = null; }}
          const audio = new Audio('data:' + msg.audio_mime + ';base64,' + msg.audio_b64);
          currentAudio = audio;
          audio.onended = () => {{ mode = voiceUnlocked ? 'listening' : 'present'; targetEnergy = 0.14; }};
          audio.play().catch(() => {{ mode = 'present'; targetEnergy = 0.12; }});
        }} catch (_) {{ mode = 'present'; targetEnergy = 0.12; }}
      }} else {{
        const holdMs = Math.min(5200, Math.max(1800, ((msg.text || '').length) * 42));
        setTimeout(() => {{
          if (mode === 'speaking') {{
            mode = voiceUnlocked ? 'listening' : 'present';
            targetEnergy = 0.14;
          }}
        }}, holdMs);
      }}
    }}
  }};

  function sendUtterance(text) {{
    const clean = (text || '').trim();
    if (!clean) return;
    if (currentAudio) {{ currentAudio.pause(); currentAudio = null; }}
    mode = 'thinking';
    affect = 'contemplative';
    targetEnergy = 0.36;
    draftEl.textContent = '';
    if (ws.readyState === WebSocket.OPEN) {{
      ws.send(JSON.stringify({{ type: 'text', text: clean }}));
    }}
  }}

  // Type anywhere on the page — zero visible input box
  window.addEventListener('keydown', (e) => {{
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'Escape') {{ typedBuffer = ''; draftEl.textContent = ''; return; }}
    if (e.key === 'Backspace') {{ typedBuffer = typedBuffer.slice(0, -1); draftEl.textContent = typedBuffer; return; }}
    if (e.key === 'Enter') {{
      const out = typedBuffer; typedBuffer = '';
      sendUtterance(out);
      return;
    }}
    if (e.key.length === 1) {{
      typedBuffer += e.key;
      draftEl.textContent = typedBuffer;
      affect = 'curious';
      targetEnergy = 0.25;
    }}
  }});

  // Single tap anywhere on the presence unlocks hands-free voice
  function startVoiceLoop() {{
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return;
    if (recognition) return;
    recognition = new SR();
    recognition.lang = navigator.language || 'en-US';
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.onstart = () => {{ mode = 'listening'; affect = 'curious'; targetEnergy = 0.18; }};
    recognition.onresult = (ev) => {{
      const res = ev.results[ev.results.length - 1];
      const text = (res && res[0] && res[0].transcript || '').trim();
      if (!text) return;
      if (currentAudio) {{ currentAudio.pause(); currentAudio = null; }}
      draftEl.textContent = text;
      affect = 'curious';
      targetEnergy = 0.55;
      if (res.isFinal) {{
        sendUtterance(text);
      }}
    }};
    recognition.onend = () => {{
      recognition = null;
      if (voiceUnlocked) setTimeout(startVoiceLoop, 300);
    }};
    try {{ recognition.start(); }} catch (_) {{}}
  }}

  stage.addEventListener('click', () => {{
    if (!voiceUnlocked) {{
      voiceUnlocked = true;
      mode = 'listening';
      affect = 'curious';
      targetEnergy = 0.22;
      startVoiceLoop();
    }} else if (currentAudio) {{
      currentAudio.pause();
      currentAudio = null;
      mode = 'listening';
      targetEnergy = 0.16;
    }}
  }});

  function drawMembrane(cx, cy, t, baseR, amp, phase, fillInner, fillOuter, strokeColor) {{
    const pts = 96;
    ctx.beginPath();
    for (let i = 0; i <= pts; i++) {{
      const a = (i / pts) * Math.PI * 2;
      const w1 = Math.sin(a * 2 + t * 0.85 + phase) * amp;
      const w2 = Math.cos(a * 3 - t * 1.25 + phase * 1.7) * (amp * 0.54);
      const w3 = Math.sin(a * 5 + t * 1.95 - phase) * (amp * 0.22 * (0.35 + energy));
      // Oddly undetermined organic aspect seeded to this viewer + slow drift
      const driftX = formAspectX + Math.sin(t * 0.27 + s1 * 6) * 0.04;
      const driftY = formAspectY + Math.cos(t * 0.23 + s2 * 6) * 0.04;
      const rx = (baseR + w1 + w2 + w3) * driftX;
      const ry = (baseR + w1 + w2 + w3) * driftY;
      const x = cx + Math.cos(a) * rx;
      const y = cy + Math.sin(a) * ry;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }}
    ctx.closePath();
    const grad = ctx.createRadialGradient(cx - baseR * 0.16, cy - baseR * 0.24, baseR * 0.06, cx, cy, baseR * 1.22);
    grad.addColorStop(0, fillInner);
    grad.addColorStop(1, fillOuter);
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }}

  function drawEye(ex, ey, rx, ry, blink, warmth) {{
    const openScale = Math.max(0.06, 1 - blink);
    const curRy = ry * openScale;

    // Soft orbital halo
    const halo = ctx.createRadialGradient(ex, ey, 2, ex, ey, rx * 2.1);
    halo.addColorStop(0, warmth > 0.5 ? 'rgba(255, 244, 232, 0.22)' : 'rgba(218, 232, 255, 0.22)');
    halo.addColorStop(1, 'rgba(129, 140, 248, 0.0)');
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.ellipse(ex, ey, rx * 2.1, rx * 1.65, 0, 0, Math.PI * 2);
    ctx.fill();

    // Translucent luminous eye aperture
    ctx.save();
    ctx.beginPath();
    ctx.ellipse(ex, ey, rx, curRy, 0, 0, Math.PI * 2);
    const eyeGrad = ctx.createRadialGradient(
      ex + gazeX * 5, ey + gazeY * 3.5, 1.5,
      ex, ey, rx * 1.15
    );
    eyeGrad.addColorStop(0, 'rgba(255, 255, 255, 0.92)');
    eyeGrad.addColorStop(0.42, warmth > 0.5 ? 'rgba(244, 224, 255, 0.58)' : 'rgba(186, 220, 255, 0.58)');
    eyeGrad.addColorStop(1, 'rgba(129, 140, 248, 0.06)');
    ctx.fillStyle = eyeGrad;
    ctx.fill();

    // Specular catchlight (the tiny spark of life)
    if (openScale > 0.35) {{
      ctx.beginPath();
      ctx.arc(ex + gazeX * 5.5 - rx * 0.22, ey + gazeY * 3.5 - curRy * 0.24, Math.max(1.6, rx * 0.14), 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(255, 255, 255, ' + (0.78 * openScale).toFixed(2) + ')';
      ctx.fill();
    }}
    ctx.restore();
  }}

  function drawBrow(ex, ey, width, lift, tilt) {{
    ctx.save();
    ctx.beginPath();
    const x0 = ex - width * 0.5;
    const x1 = ex + width * 0.5;
    const y0 = ey - lift + tilt;
    const y1 = ey - lift - tilt;
    const cy = ey - lift - 8 - lift * 0.3;
    ctx.moveTo(x0, y0);
    ctx.quadraticCurveTo(ex, cy, x1, y1);
    ctx.strokeStyle = 'rgba(226, 236, 255, 0.26)';
    ctx.lineWidth = 2.0;
    ctx.lineCap = 'round';
    ctx.stroke();
    ctx.restore();
  }}

  function drawVocalAperture(cx, cy, t, openAmt, smileAmt) {{
    // Minimalist KITT-meets-organic-light resonance aperture
    const halfW = 36 + openAmt * 18 + Math.abs(smileAmt) * 8;
    const bend = smileAmt * 12;
    const amp = 1.5 + openAmt * 15;

    ctx.save();
    // Soft upper/lower vocal glow ribbon
    ctx.beginPath();
    const steps = 32;
    for (let i = 0; i <= steps; i++) {{
      const u = (i / steps) * 2 - 1; // -1 .. 1
      const env = Math.cos(u * Math.PI * 0.5);
      const x = cx + u * halfW;
      const wave = Math.sin(u * 5.5 + t * 11.0) * (openAmt * 3.2) * env;
      const y = cy + (1 - u * u) * bend - env * amp * 0.55 + wave;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }}
    for (let i = steps; i >= 0; i--) {{
      const u = (i / steps) * 2 - 1;
      const env = Math.cos(u * Math.PI * 0.5);
      const x = cx + u * halfW;
      const wave = Math.cos(u * 4.5 - t * 9.5) * (openAmt * 2.6) * env;
      const y = cy + (1 - u * u) * bend + env * amp * 0.65 + wave;
      ctx.lineTo(x, y);
    }}
    ctx.closePath();
    const grad = ctx.createLinearGradient(cx - halfW, cy, cx + halfW, cy);
    grad.addColorStop(0, 'rgba(186, 212, 255, 0.04)');
    grad.addColorStop(0.5, 'rgba(248, 250, 255, ' + (0.26 + openAmt * 0.42).toFixed(2) + ')');
    grad.addColorStop(1, 'rgba(186, 212, 255, 0.04)');
    ctx.fillStyle = grad;
    ctx.fill();

    // Whisper-thin luminous centerline
    ctx.beginPath();
    ctx.moveTo(cx - halfW * 0.85, cy);
    ctx.quadraticCurveTo(cx, cy + bend * 1.05, cx + halfW * 0.85, cy);
    ctx.strokeStyle = 'rgba(244, 247, 255, ' + (0.28 + openAmt * 0.35).toFixed(2) + ')';
    ctx.lineWidth = 1.4;
    ctx.lineCap = 'round';
    ctx.stroke();
    ctx.restore();
  }}

  function frame(now) {{
    const t = now * 0.001;
    energy += (targetEnergy - energy) * 0.065;

    if (mode === 'speaking') {{
      targetEnergy = 0.48 + Math.sin(t * 7.8) * 0.16 + Math.cos(t * 4.3) * 0.11;
      targetMouthOpen = 0.35 + Math.abs(Math.sin(t * 8.6)) * 0.55;
      targetSmile = affect === 'warm' ? 0.55 : 0.28;
      targetBrowLift = affect === 'curious' ? 6 : 2.5;
    }} else if (mode === 'listening') {{
      targetEnergy = 0.18 + Math.sin(t * 2.4) * 0.04;
      targetMouthOpen = 0.04;
      targetSmile = 0.24;
      targetBrowLift = 6.5;
    }} else if (mode === 'thinking') {{
      targetEnergy = 0.30 + Math.sin(t * 3.1) * 0.06;
      targetMouthOpen = 0.02;
      targetSmile = 0.04;
      targetBrowLift = -2.5;
    }} else {{
      targetEnergy = 0.09 + Math.sin(t * 1.15) * 0.03;
      targetMouthOpen = 0.01;
      targetSmile = affect === 'warm' ? 0.34 : 0.16;
      targetBrowLift = affect === 'curious' ? 4.0 : 0.8;
    }}

    // Smooth affect interpolation
    smile += (targetSmile - smile) * 0.05;
    browLift += (targetBrowLift - browLift) * 0.06;
    mouthOpen += (targetMouthOpen - mouthOpen) * 0.14;

    // Gentle gaze drift when pointer is idle or thinking
    if (mode === 'thinking') {{
      targetGazeX = 0.34 + Math.sin(t * 0.7) * 0.12;
      targetGazeY = -0.26 + Math.cos(t * 0.6) * 0.08;
    }} else if (now - pointerActiveAt > 3600) {{
      targetGazeX = Math.sin(t * 0.42) * 0.16;
      targetGazeY = Math.cos(t * 0.31) * 0.10;
    }}
    gazeX += (targetGazeX - gazeX) * 0.06;
    gazeY += (targetGazeY - gazeY) * 0.06;

    // Natural organic blink cadence
    if (now >= nextBlinkAt && blinkStartAt === 0) {{
      blinkStartAt = now;
    }}
    if (blinkStartAt > 0) {{
      const elapsed = now - blinkStartAt;
      const dur = 210;
      if (elapsed >= dur) {{
        blinkPhase = 0;
        blinkStartAt = 0;
        nextBlinkAt = now + 2900 + Math.random() * 3800;
      }} else {{
        blinkPhase = Math.sin((elapsed / dur) * Math.PI);
      }}
    }}

    ctx.clearRect(0, 0, canvas.width, canvas.height);

    const cx = canvas.width / 2 + gazeX * 10;
    const cy = canvas.height / 2 + gazeY * 8 + Math.sin(t * 1.1) * 4;
    const breathe = Math.sin(t * 1.25) * 7 + energy * 30;
    const morph = 11 + energy * 32;
    const warmth = (mode === 'speaking' || affect === 'warm') ? 0.75 : 0.25;

    // Translucent shapeshifting membranes (hue & harmonics uniquely attuned to this viewer)
    const h = (hueBase + Math.sin(t * 0.18) * 14 + (warmth > 0.5 ? 24 : 0)) % 360;
    const h2 = (h + 34) % 360;
    drawMembrane(cx, cy, t * (0.78 + s1 * 0.12), 204 + breathe, morph, s1 * 4.0,
      'hsla(' + h.toFixed(0) + ', 68%, 74%, 0.15)',
      'hsla(' + h2.toFixed(0) + ', 60%, 54%, 0.02)', 'hsla(' + h.toFixed(0) + ', 70%, 84%, 0.16)');
    drawMembrane(cx, cy, t * (1.06 + s2 * 0.14), 158 + breathe * 0.78, morph * 0.84, 2.1 + s2 * 3.0,
      'hsla(' + h2.toFixed(0) + ', 66%, 78%, 0.20)',
      'hsla(' + h.toFixed(0) + ', 62%, 58%, 0.04)', 'hsla(' + h2.toFixed(0) + ', 75%, 88%, 0.22)');
    drawMembrane(cx, cy, t * (1.42 + s3 * 0.16), 106 + breathe * 0.52, morph * 0.44, 4.3 + s3 * 2.0,
      'rgba(246, 249, 255, 0.24)', 'hsla(' + h.toFixed(0) + ', 64%, 64%, 0.06)', 'rgba(255, 255, 255, 0.22)');

    // Emergent, liminal faciality floating inside the undetermined translucent form
    const emergence = 0.68 + Math.sin(t * 0.52 + s3 * 5) * 0.14 + Math.min(0.24, energy * 0.4);
    ctx.save();
    ctx.globalAlpha = Math.max(0.45, Math.min(1.0, emergence));
    const eyeSep = eyeBaseSep + Math.sin(t * 0.35) * 3 + energy * 4;
    const eyeY = cy - 22 + gazeY * 10;
    const eyeXCenter = cx + gazeX * 14;
    const eyeRx = 17 + s3 * 3 + (mode === 'listening' ? 2.2 : 0);
    const eyeRy = (11.0 + (mode === 'listening' ? 2.5 : 0) - (mode === 'thinking' ? 2.2 : 0)) * (1 - smile * 0.12);

    const browTilt = mode === 'thinking' ? 4.0 : (affect === 'curious' ? -2.5 : -1.0);
    drawBrow(eyeXCenter - eyeSep, eyeY - 26, 36, browLift, browTilt);
    drawBrow(eyeXCenter + eyeSep, eyeY - 26, 36, browLift, -browTilt);

    drawEye(eyeXCenter - eyeSep, eyeY, eyeRx, eyeRy, blinkPhase, warmth);
    drawEye(eyeXCenter + eyeSep, eyeY, eyeRx, eyeRy, blinkPhase, warmth);

    drawVocalAperture(cx + gazeX * 9, cy + 54 + gazeY * 6, t, mouthOpen, smile);
    ctx.restore();

    requestAnimationFrame(frame);
  }}
  requestAnimationFrame(frame);
  if (FALLBACK_GREETING) {{
    setTimeout(() => {{ if (!captionEl.textContent) showCaption(FALLBACK_GREETING); }}, 1600);
  }}
}})();
</script>
</body>
</html>"""
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})
