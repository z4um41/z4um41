"""Owner console System tab. Data is fetched only after the owner opens it."""

STYLES = """
  #view-system { --quiet: #625f56; }
  .system-head { display:flex; justify-content:space-between; gap:12px; flex-wrap:wrap;
    align-items:baseline; margin-bottom:16px; }
  .system-head h1 { margin:0; }
  .system-head time, .stamp { font:11px/1.5 ui-monospace,monospace; color:var(--quiet); }
  .systems { display:grid; grid-template-columns:minmax(0,1.04fr) minmax(0,1fr); gap:18px; align-items:start; }
  #system-summary { margin:0 0 18px; font-size:16px; }
  .component-title strong, #prime-scope, #prime-scope option { text-transform:capitalize; }
  .systems a { color:inherit; text-underline-offset:3px; }
  .systems a:hover { text-decoration-thickness:2px; }
  .systems .report { scroll-margin-top:112px; }
  .systems .report:focus { background:#fff9ce; }
  .systems .report strong { text-transform:capitalize; }
  .systems .evidence { margin:8px 0; border-left:2px solid var(--signal); padding:2px 0 2px 10px; }
  .systems .evidence a { display:block; margin:0; color:#ffe584; }
  #system-list { border-top:2px solid; }
  .component { padding:14px 0; border-bottom:1px solid var(--rule); }
  .component:first-child { padding-top:10px; }
  .component-title { display:flex; align-items:center; justify-content:space-between; gap:6px; }
  .component-title strong { font-size:20px; letter-spacing:-.03em; }
  .pulse-line { display:grid; grid-template-columns:60px 1fr; gap:10px; margin-top:8px; font-size:13px; }
  .pulse-line .stamp { display:block; margin-top:2px; }
  .pulse-line details { min-width:0; }
  .pulse-line summary { cursor:pointer; }
  .pulse-line b { font-weight:600; }
  .state-current { color:var(--ok); }
  .state-error, .state-unreadable, .system-error { color:var(--bad); }
  .state-overdue, .state-waiting { color:#8a4800; }
  .state-missing { color:var(--quiet); }
  .prime-panel { background:#171715; color:#fcfaf1; padding:20px; }
  .prime-panel h2 { border-color:#74736b; color:inherit; }
  .prime-panel a { color:#ffe584; }
  .prime-panel .stamp, .prime-panel .muted { color:#c8c6bc; }
  #prime-form select, #prime-form textarea { background:#faf9f5; color:var(--ink); border:0;
    font:inherit; border-radius:0; padding:10px; max-width:100%; }
  #prime-form textarea { resize:vertical; display:block; width:100%; margin:12px 0; min-height:76px; }
  #prime-form button { background:var(--signal); color:var(--ink); min-height:42px; }
  #prime-form button:disabled { background:#a7a698; cursor:wait; }
  .prime-panel .system-error { color:#ffbaa8; }
  .prime-thread { border-top:1px solid #6e6d65; padding:14px 0; }
  .prime-thread p { margin:6px 0; white-space:pre-wrap; }
  .prime-thread details { margin-top:10px; }
  .prime-thread summary { cursor:pointer; }
  #prime-history { max-height:430px; overflow:auto; }
  #prime-history:empty { display:none; }
  .source-link { display:inline-block; margin:4px 10px 4px 0; font-size:13px; }
  #system-reports { margin-top:18px; }
  #report-items { max-height:520px; overflow:auto; }
  .report { padding:12px 4px; border-bottom:1px solid var(--rule); }
  .report:focus { outline:2px solid var(--accent); outline-offset:-2px; }
  .report p { margin:5px 0; font-size:15px; white-space:pre-wrap; }
  .report summary { cursor:pointer; }
  .report .stamp { overflow-wrap:anywhere; }
  #prime-note { margin:10px 0; }
  #system-entry { text-align:left; width:100%; padding:12px; margin:0 0 12px; }
  @media(max-width:900px) {
    .systems { grid-template-columns:minmax(0,1fr); }
    .prime-panel { padding:14px; }
    .system-head { gap:6px; }
    #prime-form select { max-width:60%; }
  }
"""

HTML = """
<div id="view-system" class="view">
  <div class="system-head">
    <h1 class="monument">SYSTEM<span style="color:var(--accent)">/</span></h1>
    <div class="row"><time id="system-time"></time><button id="system-refresh">Refresh</button></div>
  </div>
  <p id="system-summary" role="status"></p>
  <div class="systems">
    <section>
      <h2>Activity by component</h2>
      <p class="muted">The inside reads messages. The outside handles connections. Times are UTC.</p>
      <div id="system-list"></div>
      <p class="muted"><a href="/status">Turn records, failures and funding</a> · <button id="show-telemetry">Controls &amp; traces</button></p>
    </section>
    <div>
      <section class="prime-panel">
        <h2>Ask Prime</h2>
        <form id="prime-form">
          <div class="row"><label for="prime-scope">About</label><select id="prime-scope"><option value="">All components</option></select></div>
          <textarea id="prime-question" aria-label="Question for Prime" placeholder="What needs attention? What has Google reported?" required></textarea>
          <div class="row"><span class="muted">Read-only · Saved in Prime’s Matrix room</span>
            <button id="ask-prime" type="submit" disabled>Ask Prime →</button></div>
        </form>
        <p id="prime-note" class="muted" role="status"></p>
        <div id="prime-history"></div>
      </section>
      <section id="system-reports">
        <h2>Reports in Prime’s room</h2>
        <div id="reports-note" class="muted"></div>
        <div id="report-items"></div>
      </section>
    </div>
  </div>
</div>
"""

SCRIPT = r"""
const el = id => document.getElementById(id);
const systemTab = document.querySelector('[data-tab="system"]');
let activityVersion = 0, pendingQuestion = null, activityTimer, activityData, sending = false;
const utc = value => value && Number.isFinite(Date.parse(value))
  ? new Date(value).toISOString().slice(0,19).replace('T', ' ') : 'unknown time';
function showSystem() { systemTab.click(); }
el('system-entry').addEventListener('click', showSystem);
el('show-telemetry').addEventListener('click', () => document.querySelector('[data-tab="telemetry"]').click());
el('system-refresh').addEventListener('click', readActivity);
el('refresh-btn').addEventListener('click', () => { if (systemTab.classList.contains('active')) readActivity(); });
document.querySelectorAll('nav.tabs button').forEach(button => button.addEventListener('click', () => {
  clearTimeout(activityTimer);
  if (button === systemTab) readActivity();
  else {
    activityVersion++;
    activityData = null;
    el('ask-prime').disabled = true;
    ['system-list','report-items','prime-history','reports-note','system-time','system-summary'].forEach(id=>el(id).replaceChildren());
  }
}));
function displayName(value) { return value.charAt(0).toUpperCase() + value.slice(1); }
function pulseLine(row) {
  const labels = {current:'Checked in', missing:'No pulse', overdue:'Check-in overdue',
    unreadable:'Unreadable', error:'Error', waiting:'Waiting', 'clock mismatch':'Clock mismatch'};
  const reason = row.reason ? ' · ' + esc(row.reason) : '';
  const stamp = row.last_tick_at ? '<span class="stamp">' + utc(row.last_tick_at) + '</span>' : '';
  const extra = [['Source',row.source],['Cadence',row.cadence_s && row.cadence_s + 's'],
    ['Next due',row.next_tick_at && utc(row.next_tick_at)],['Last sync',row.last_sync_at && utc(row.last_sync_at)],
    ['Last event',row.last_event_at && utc(row.last_event_at)],['Events seen',row.events_seen],
    ['Reports or proposals received',row.proposals_received],['Batches or proposals sent',row.proposals_sent]];
  return '<div class="pulse-line"><span>'+esc(row.side)+'</span><details><summary><b class="state-'+esc(row.state)+'">'+
    esc(labels[row.state] || row.state)+reason+'</b>'+stamp+'</summary><div class="stamp">'+
    extra.filter(([,v]) => v != null).map(([k,v]) => k+' · '+esc(v)).join('<br>')+'</div></details></div>'+
    (row.reported_error && row.state !== 'error' ? '<div class="muted">Earlier error on record</div>' : '');
}
function renderActivity(data) {
  const rows = data.components, names = [...new Set(rows.map(r => r.being))];
  el('system-time').textContent = 'Snapshot · ' + utc(data.observed_at) + ' UTC';
  const count = (...states) => rows.filter(r => states.includes(r.state)).length;
  const current = count('current'), needs = count('overdue','error','clock mismatch','unreadable');
  el('system-summary').textContent = names.length ? names.length+' components · '+current+' of '+rows.length+' check-ins current · '+
    needs+(needs===1?' needs attention · ':' need attention · ')+count('missing','waiting')+' unconfirmed' : 'No components registered.';
  const focus = el('prime-scope').value;
  el('prime-scope').innerHTML = '<option value="">All components</option>' +
    names.map(name => '<option value="'+esc(name)+'">'+esc(name)+'</option>').join('');
  if (names.includes(focus)) el('prime-scope').value = focus;
  const opened = new Set([...el('system-list').querySelectorAll('details')].flatMap((d,i)=>d.open?[i]:[]));
  el('system-list').innerHTML = names.map(name => '<div class="component"><div class="component-title"><strong>'+
    esc(name)+'</strong><button data-ask="'+esc(name)+'">Ask about '+esc(name)+'</button></div>'+
    rows.filter(r => r.being === name).map(pulseLine).join('')+'</div>').join('');
  el('system-list').querySelectorAll('details').forEach((d,i) => { d.open = opened.has(i); });
  el('prime-question').maxLength = data.limits.question_chars;
  const inbox = data.inbox;
  el('ask-prime').disabled = !inbox || sending || !!pendingQuestion;
  el('reports-note').textContent = data.error || ('Newest '+inbox.scanned+' messages checked · '+
    inbox.reports.length+' reports · '+inbox.withheld+' withheld. Excerpts are reported claims.');
  el('report-items').innerHTML = inbox ? inbox.reports.map((r,i) =>
    '<article class="report" id="source-'+i+'" tabindex="-1"><div class="row"><strong>'+esc(r.being)+' / '+esc(r.topic)+
    '</strong><time class="stamp">'+utc(r.at)+'</time></div><p>'+esc(r.excerpt)+(r.truncated?'…':'')+
    '</p><details class="stamp"><summary>Matrix event</summary>'+esc(r.id)+'</details></article>').join('') ||
    '<p>No visible reports in this window.</p>' : '';
  el('prime-history').innerHTML = inbox ? inbox.questions.map(q => {
    const a = q.answer;
    const links = a ? a.sources.map(id => {
      const i = inbox.reports.findIndex(r => r.id === id);
      if(i < 0) return '';
      const r = inbox.reports[i];
      return '<div class="evidence"><a href="#source-'+i+'" class="source-link">'+esc(displayName(r.being))+
        ' / '+esc(r.topic)+' · '+utc(r.at)+'</a>'+esc(r.excerpt)+(r.truncated?'…':'')+'</div>';
    }).join('') : '';
    return '<div class="prime-thread"><div class="stamp">You · '+utc(q.at)+(q.being?' · '+esc(q.being):'')+
      '</div><p>'+esc(q.question)+'</p>'+(a?'<div class="stamp">Prime · '+utc(a.at)+'</div><p>'+esc(a.text)+'</p>'+
      links+(a.missing_sources?'<p class="muted">Some sources are no longer visible.</p>':'')+
      '<details class="stamp"><summary>Evidence and event IDs</summary>'+
      a.checks.map(r=>'<div>'+esc(r.being)+' / '+esc(r.side)+' · '+esc(r.state)+(r.at?' · '+utc(r.at):'')+'</div>').join('')+
      '<div>Question '+esc(q.id)+'</div><div>Answer '+esc(a.id)+'</div></details>':
      '<span class="muted">Delivered · No matching answer in this window</span>')+'</div>';
  }).join('') : '';
}
function note(text, failed=false) {
  el('prime-note').className = failed ? 'system-error' : 'muted';
  el('prime-note').textContent = text;
}
async function activityRequest(path, options) {
  const response = await fetch('/v1/console/activity'+path, {cache:'no-store', ...options});
  if (!response.ok) {
    if(response.status === 401) throw new Error('Session expired. Sign in again.');
    throw new Error('Request failed ('+response.status+'). '+(await response.json()).detail);
  }
  return response.json();
}
async function readActivity() {
  const version = ++activityVersion;
  clearTimeout(activityTimer);
  try {
    const data = await activityRequest('');
    if (version !== activityVersion) return;
    activityData = data;
    renderActivity(data);
    if (data.error) { note(data.error,true); pendingQuestion=null; return; }
    if (!pendingQuestion) { if(!sending) note('Ask about check-ins, recent reports or failures.'); return; }
    const question = data.inbox.questions.find(q=>q.id === pendingQuestion.id);
    if (question?.answer || Date.now() >= pendingQuestion.deadline) {
      note(question?.answer?'Prime answered.':'Delivered. No matching answer yet. Refresh to check again.');
      pendingQuestion = null;
      el('ask-prime').disabled = false;
      el('prime-history').scrollTop = 0;
    } else {
      note('Delivered to Prime. Waiting for a reply…');
      activityTimer=setTimeout(readActivity,data.limits.poll_seconds*1000);
    }
  } catch(error) {
    if(version !== activityVersion) return;
    ['system-list','report-items','prime-history','reports-note','system-time'].forEach(id=>el(id).replaceChildren());
    el('system-summary').textContent = 'Activity unavailable. '+error.message;
    el('ask-prime').disabled=true;
    note(pendingQuestion?'Question delivered. Could not check the answer. Refresh to retry.':'Activity unavailable.',true);
  }
}
el('system-list').addEventListener('click', event => {
  const button = event.target.closest('button[data-ask]');
  if(!button) return;
  el('prime-scope').value = button.dataset.ask;
  const input = el('prime-question');
  if (!input.value.trim() || input.value === input.dataset.suggestion) {
    input.value = 'What has '+displayName(button.dataset.ask)+' reported lately?';
    input.dataset.suggestion = input.value;
  }
  input.focus();
  input.select();
});
el('prime-scope').addEventListener('change', () => {
  const input = el('prime-question');
  if (input.value === input.dataset.suggestion) input.value='';
});
el('prime-form').addEventListener('submit', async event => {
  event.preventDefault();
  const input = el('prime-question'), question = input.value.trim();
  if (!question || sending || pendingQuestion || !activityData?.inbox) return;
  const being=el('prime-scope').value || null;
  sending=true;
  el('ask-prime').disabled=true;
  note('Sending to Prime…');
  try {
    const wait = activityData.wait_seconds;
    const reply = await activityRequest('/questions',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({question,being,request_id:crypto.randomUUID()})});
    pendingQuestion={id:reply.question_id,deadline:Date.now()+wait*1000};
    if(input.value.trim()===question) input.value='';
    if (systemTab.classList.contains('active')) await readActivity();
  } catch(error) {
    note('Delivery unconfirmed. '+error.message+' Check the room before resending.',true);
    el('ask-prime').disabled=false;
  } finally { sending=false; }
});
"""
