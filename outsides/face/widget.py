"""Brand-neutral, zero-dependency embeddable browser voice + text chat widget (/widget.js)."""
from __future__ import annotations

WIDGET_JS = r"""(function () {
  'use strict';
  if (window.__OPEN_AGENT_WIDGET_LOADED__) return;
  window.__OPEN_AGENT_WIDGET_LOADED__ = true;

  var script = document.currentScript || document.querySelector('script[src*="/widget.js"]');
  var scriptUrl = script ? new URL(script.src, window.location.href) : new URL(window.location.href);
  var apiBase = (script && script.getAttribute('data-api-base')) || scriptUrl.origin;
  var title = (script && script.getAttribute('data-title')) || 'Talk with us';
  var subtitle = (script && script.getAttribute('data-subtitle')) || 'Type or tap mic to speak live';
  var accent = (script && script.getAttribute('data-accent')) || '#6366f1';
  var position = (script && script.getAttribute('data-position')) || 'right';

  var wsBase = apiBase.replace(/^http/, 'ws').replace(/\/$/, '') + '/ws/voice?mode=contextual';
  var ws = null;
  var open = false;
  var listening = false;
  var recognition = null;

  var style = document.createElement('style');
  style.textContent =
    '.oa-w-btn{position:fixed;bottom:22px;' + (position === 'left' ? 'left:22px;' : 'right:22px;') +
    'z-index:2147483000;width:58px;height:58px;border-radius:50%;border:none;cursor:pointer;' +
    'background:' + accent + ';color:#fff;box-shadow:0 10px 28px rgba(0,0,0,.35);' +
    'font-size:22px;display:flex;align-items:center;justify-content:center;transition:transform .15s}' +
    '.oa-w-btn:hover{transform:scale(1.06)}' +
    '.oa-w-panel{position:fixed;bottom:92px;' + (position === 'left' ? 'left:22px;' : 'right:22px;') +
    'z-index:2147483000;width:360px;max-width:calc(100vw - 32px);height:480px;max-height:75vh;' +
    'background:#0b0e14;color:#e6edf3;border:1px solid #232c3d;border-radius:16px;' +
    'box-shadow:0 20px 50px rgba(0,0,0,.55);display:none;flex-direction:column;overflow:hidden;' +
    'font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}' +
    '.oa-w-panel.open{display:flex}' +
    '.oa-w-hdr{padding:14px 16px;background:#111622;border-bottom:1px solid #232c3d;display:flex;justify-content:space-between;align-items:center}' +
    '.oa-w-title{font-weight:600;font-size:15px}' +
    '.oa-w-sub{font-size:12px;color:#8b949e}' +
    '.oa-w-log{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px;font-size:14px}' +
    '.oa-w-msg{padding:9px 12px;border-radius:12px;max-width:85%;line-height:1.4;white-space:pre-wrap}' +
    '.oa-w-msg.user{align-self:flex-end;background:' + accent + ';color:#fff}' +
    '.oa-w-msg.assistant{align-self:flex-start;background:#161c2a;border:1px solid #232c3d}' +
    '.oa-w-bar{padding:10px;border-top:1px solid #232c3d;display:flex;gap:8px;background:#111622}' +
    '.oa-w-in{flex:1;background:#0b0e14;color:#e6edf3;border:1px solid #232c3d;border-radius:10px;padding:8px 10px;font-size:14px}' +
    '.oa-w-act{border:none;border-radius:10px;padding:8px 12px;cursor:pointer;font-weight:600;color:#fff;background:' + accent + '}' +
    '.oa-w-mic{background:#1f2937}';
  document.head.appendChild(style);

  var btn = document.createElement('button');
  btn.className = 'oa-w-btn';
  btn.setAttribute('aria-label', title);
  btn.textContent = '\u2728';

  var panel = document.createElement('div');
  panel.className = 'oa-w-panel';
  panel.innerHTML =
    '<div class="oa-w-hdr"><div><div class="oa-w-title"></div><div class="oa-w-sub"></div></div>' +
    '<button type="button" class="oa-w-close" style="background:none;border:none;color:#8b949e;font-size:18px;cursor:pointer">&times;</button></div>' +
    '<div class="oa-w-log"></div>' +
    '<form class="oa-w-bar"><input class="oa-w-in" type="text" placeholder="Ask a question..." />' +
    '<button type="button" class="oa-w-act oa-w-mic" title="Speak">Mic</button>' +
    '<button type="submit" class="oa-w-act">Send</button></form>';

  panel.querySelector('.oa-w-title').textContent = title;
  panel.querySelector('.oa-w-sub').textContent = subtitle;
  var log = panel.querySelector('.oa-w-log');
  var form = panel.querySelector('.oa-w-bar');
  var input = panel.querySelector('.oa-w-in');
  var micBtn = panel.querySelector('.oa-w-mic');

  function addMsg(role, text) {
    if (!text) return;
    var el = document.createElement('div');
    el.className = 'oa-w-msg ' + role;
    el.textContent = text;
    log.appendChild(el);
    log.scrollTop = log.scrollHeight;
  }

  function playAudio(b64, mime) {
    if (!b64) return;
    try {
      var audio = new Audio('data:' + (mime || 'audio/mpeg') + ';base64,' + b64);
      audio.play().catch(function () {});
    } catch (e) {}
  }

  function ensureWS() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    ws = new WebSocket(wsBase);
    ws.onmessage = function (ev) {
      try {
        var msg = JSON.parse(ev.data);
        if (msg.text && (msg.type === 'assistant_turn' || msg.type === 'greeting')) {
          addMsg('assistant', msg.text);
          if (msg.audio_b64) playAudio(msg.audio_b64, msg.audio_mime);
        }
      } catch (e) {}
    };
  }

  function sendText(text) {
    var clean = (text || '').trim();
    if (!clean) return;
    ensureWS();
    addMsg('user', clean);
    var payload = JSON.stringify({ type: 'user_text', text: clean });
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(payload);
    } else {
      ws.addEventListener('open', function () { ws.send(payload); }, { once: true });
    }
  }

  btn.addEventListener('click', function () {
    open = !open;
    panel.classList.toggle('open', open);
    if (open) ensureWS();
  });
  panel.querySelector('.oa-w-close').addEventListener('click', function () {
    open = false;
    panel.classList.remove('open');
  });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    sendText(input.value);
    input.value = '';
  });

  var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SpeechRec) {
    micBtn.addEventListener('click', function () {
      if (listening && recognition) {
        recognition.stop();
        return;
      }
      recognition = new SpeechRec();
      recognition.lang = 'en-US';
      recognition.interimResults = false;
      recognition.onstart = function () { listening = true; micBtn.textContent = 'Stop'; };
      recognition.onend = function () { listening = false; micBtn.textContent = 'Mic'; };
      recognition.onresult = function (ev) {
        var transcript = ev.results && ev.results[0] && ev.results[0][0] && ev.results[0][0].transcript;
        if (transcript) sendText(transcript);
      };
      recognition.start();
    });
  } else {
    micBtn.style.display = 'none';
  }

  document.body.appendChild(btn);
  document.body.appendChild(panel);
})();
"""
