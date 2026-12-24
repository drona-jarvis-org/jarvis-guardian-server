/* Jarvis Guardian — management portal.
 *
 * No framework and no build step. Everything the page needs is in this file,
 * index.html and style.css, which means the UI of a data-protection tool has
 * no third-party JavaScript in it at all.
 */
'use strict';

// ── state ────────────────────────────────────────────────────────────────
const S = {
  // Same origin as the dashboard. This page used to call the detection
  // engine directly, which meant publishing the engine and asking a human to
  // paste its admin token into a browser. Now every call goes to this server
  // over the ordinary session cookie, and the engine credentials stay on the
  // server where they belong.
  api: '/api/v1/entities',
  entities: [],
  current: null,      // the entity open in the drawer
  user: null,         // {username, role} — decides what is editable
  // Whether the ENGINE has somewhere to put an edit. Without the entity
  // store the definitions are still read and still scanned with; there is
  // just nothing to save to, so saying so beats letting an admin type into
  // a form whose Save can only fail.
  storeEditable: true,
  get canEdit() { return this.user && this.user.role === 'admin' && this.storeEditable; },
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/** Escape before interpolating anything into innerHTML.
 *
 *  Entity definitions and regexes are operator-supplied text that contains
 *  angle brackets by nature — a pattern like `<[^>]+>` is entirely ordinary —
 *  so every interpolation has to go through this, or the entity table becomes
 *  a stored-XSS sink against whoever opens it next.
 */
const esc = (s) => String(s ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// ── api ──────────────────────────────────────────────────────────────────
async function api(path, { method = 'GET', body, admin = false, headers = {} } = {}) {
  const h = { ...headers };
  if (body) h['Content-Type'] = 'application/json';
  if (admin && !S.canEdit) {
    throw new Error('Your account cannot change entity definitions. '
      + 'An administrator can.');
  }
  let res;
  try {
    res = await fetch(S.api + path, {
      method, headers: h, body: body ? JSON.stringify(body) : undefined,
      credentials: 'same-origin',   // the dashboard session is the credential
    });
  } catch (e) {
    throw new Error('Cannot reach the server. Is it still running?');
  }
  if (res.status === 401) {
    // The session expired while the tab was open.
    window.location = '/login?next=/entities';
    return null;
  }
  if (res.status === 204) return null;
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* non-JSON error body */ }
  if (!res.ok) {
    const detail = (data && (data.detail || data.message)) || text || res.statusText;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

// ── helpers ──────────────────────────────────────────────────────────────
const RISK_CLASS = { critical: 'crit', high: 'high', medium: 'med', low: 'low' };
const riskPill = (r) => `<span class="pill pill--${RISK_CLASS[r] || 'low'}">${esc(r)}</span>`;

function detectionCell(e) {
  const bits = [];
  if (e.has_regex) bits.push('<span class="pill pill--med">regex</span>');
  if (e.validator) bits.push(`<span class="pill pill--ok">${esc(e.validator)}</span>`);
  if (!bits.length) bits.push('<span class="pill pill--muted">model only</span>');
  return bits.join('');
}

function setStatus(el, msg, kind) {
  el.textContent = msg || '';
  el.className = kind === 'err' ? 'note note--err'
    : kind === 'ok' ? 'note note--ok' : 'muted';
}

// ── entity list ──────────────────────────────────────────────────────────
async function loadEntities() {
  const p = new URLSearchParams();
  const q = $('#f-q').value.trim();
  if (q) p.set('q', q);
  const map = [['f-category', 'category'], ['f-jurisdiction', 'jurisdiction'],
               ['f-regulation', 'regulation'], ['f-risk', 'risk']];
  for (const [id, key] of map) {
    const v = $('#' + id).value;
    if (v) p.set(key, v);
  }
  if ($('#f-enabled').checked) p.set('enabled_only', 'true');

  const body = $('#entity-body');
  const empty = $('#entity-empty');
  try {
    S.entities = await api('?' + p);
  } catch (e) {
    body.innerHTML = '';
    empty.hidden = false;
    // The session already got us here, so a refusal now is about the
    // account's role, not about missing credentials.
    empty.textContent = /403|permission|administrator/i.test(e.message)
      ? 'Your account cannot view entity definitions.'
      : e.message;
    $('#count').textContent = '';
    return;
  }
  $('#count').textContent = `${S.entities.length} entities`;
  empty.hidden = S.entities.length > 0;
  if (!S.entities.length) empty.textContent = 'No entities match these filters.';

  body.innerHTML = S.entities.map((e) => `
    <tr data-slug="${esc(e.slug)}"${e.enabled ? '' : ' class="pill--off"'}>
      <td><span class="ent-name">${esc(e.entity_name)}</span>
          <code class="ent-slug">${esc(e.slug)}</code></td>
      <td><span class="pill pill--muted">${esc(e.category)}</span></td>
      <td>${esc(e.jurisdictions)}</td>
      <td class="muted">${esc(e.regulations) || '—'}</td>
      <td>${riskPill(e.risk)}</td>
      <td>${detectionCell(e)}</td>
      <td><button class="btn--link" data-open="${esc(e.slug)}">Edit</button></td>
    </tr>`).join('');
}

/** Populate the filter dropdowns from the data itself, rather than from a
 *  hardcoded list that drifts the moment an entity is added.
 *
 *  Runs again whenever the list is loaded for the first time with data —
 *  at boot there may be none yet, because credentials had not been entered.
 *  Existing options are kept and only new values appended, so a filter the
 *  user has already chosen is not reset underneath them.
 */
function buildFilters() {
  const add = (sel, values) => {
    const el = $(sel);
    const present = new Set([...el.options].map((o) => o.value));
    [...new Set(values)].map((v) => v.trim()).filter(Boolean).sort()
      .filter((v) => !present.has(v))
      .forEach((v) => {
        const o = document.createElement('option');
        o.value = v;
        o.textContent = v;
        el.appendChild(o);
      });
  };
  add('#f-category', S.entities.map((e) => e.category));
  add('#f-jurisdiction', S.entities.flatMap((e) => e.jurisdictions.split(',')));
  add('#f-regulation', S.entities.flatMap((e) => e.regulations.split(',')));
  add('#f-risk', ['critical', 'high', 'medium', 'low']);
}

// ── drawer ───────────────────────────────────────────────────────────────
async function openEntity(slug) {
  const d = await api('/' + encodeURIComponent(slug));
  S.current = d;
  $('#d-title').textContent = d.entity_name;
  $('#d-slug').textContent = d.slug;
  $('#d-description').value = d.description;
  $('#d-regex').value = d.regex_patterns;
  $('#d-validator').value = d.validator || '';
  $('#d-risk').value = d.risk;
  $('#d-category').value = d.category;
  $('#d-jurisdictions').value = d.jurisdictions;
  $('#d-regulations').value = d.regulations;
  $('#d-context').value = d.context_keywords;
  $('#d-enabled').checked = d.enabled;
  $('#d-label-required').checked = d.label_required;
  $('#d-llm-validated').checked = d.llm_validated;
  $('#d-reset').hidden = !d.is_builtin;
  $('#t-results').innerHTML = '';
  setStatus($('#t-status'), '');
  setStatus($('#d-status'), '');
  applyAuthState();
  $('#drawer').hidden = false;
  loadRevisions(slug);
}

async function loadRevisions(slug) {
  const box = $('#d-revisions');
  box.textContent = '…';
  try {
    const revs = await api(`/${encodeURIComponent(slug)}/revisions?limit=25`);
    if (!revs.length) {
      box.textContent = 'No changes since this entity was seeded.';
      return;
    }
    box.innerHTML = revs.map((r) => `
      <div class="rev">
        <b>${esc(r.field)}</b> — ${esc(r.changed_by)},
        ${esc(new Date(r.changed_at).toLocaleString())}<br>
        <del>${esc((r.old_value || '').slice(0, 160))}</del>
        <ins>${esc((r.new_value || '').slice(0, 160))}</ins>
      </div>`).join('');
  } catch (e) {
    box.textContent = e.message;
  }
}

function closeDrawer() {
  $('#drawer').hidden = true;
  S.current = null;
}

async function saveEntity() {
  const btn = $('#d-save');
  const st = $('#d-status');
  const patch = {
    description: $('#d-description').value,
    regex_patterns: $('#d-regex').value,
    validator: $('#d-validator').value,
    risk: $('#d-risk').value,
    category: $('#d-category').value,
    jurisdictions: $('#d-jurisdictions').value.trim(),
    regulations: $('#d-regulations').value.trim(),
    context_keywords: $('#d-context').value,
    enabled: $('#d-enabled').checked,
    label_required: $('#d-label-required').checked,
    llm_validated: $('#d-llm-validated').checked,
  };
  btn.disabled = true;
  setStatus(st, 'Saving…');
  try {
    await api('/' + encodeURIComponent(S.current.slug),
      { method: 'PATCH', body: patch, admin: true });
    setStatus(st, 'Saved — the pipeline picked this up immediately.', 'ok');
    loadRevisions(S.current.slug);
    loadEntities();
  } catch (e) {
    setStatus(st, e.message, 'err');
  } finally {
    btn.disabled = false;
  }
}

async function resetEntity() {
  const ok = confirm(`Restore "${S.current.entity_name}" to its shipped definition?\n\n`
    + 'Your edits to it are kept in the change history.');
  if (!ok) return;
  try {
    await api(`/${encodeURIComponent(S.current.slug)}/reset`,
      { method: 'POST', admin: true });
    await openEntity(S.current.slug);
    setStatus($('#d-status'), 'Restored to the shipped definition.', 'ok');
    loadEntities();
  } catch (e) {
    setStatus($('#d-status'), e.message, 'err');
  }
}

async function testPattern() {
  const st = $('#t-status');
  const out = $('#t-results');
  out.innerHTML = '';
  setStatus(st, 'Running…');
  try {
    const r = await api('/test-pattern', {
      method: 'POST',
      admin: true,
      body: {
        regex_patterns: $('#d-regex').value,
        text: $('#t-text').value,
        validator: $('#d-validator').value || null,
      },
    });
    const n = r.pattern_count;
    const plural = n === 1 ? '' : 's';
    if (!r.matches.length) {
      setStatus(st, `No matches (${n} pattern${plural}).`);
      return;
    }
    const m = r.matches.length;
    setStatus(st, `${m} match${m === 1 ? '' : 'es'} from ${n} pattern${plural}.`);
    out.innerHTML = r.matches.map((hit) => {
      const v = hit.validator_passed;
      const pill = v === null || v === undefined ? ''
        : v ? '<span class="pill pill--ok">checksum ok</span>'
          : '<span class="pill pill--crit">checksum failed</span>';
      return `<div class="hit"><code>${esc(hit.value)}</code>${pill}
                <span class="pos">${hit.start}–${hit.end}</span></div>`;
    }).join('');
  } catch (e) {
    setStatus(st, e.message, 'err');
  }
}

// ── scan console ─────────────────────────────────────────────────────────
async function runScan() {
  const st = $('#scan-status');
  const out = $('#scan-results');
  out.innerHTML = '';
  setStatus(st, 'Scanning…');
  try {
    const r = await api('/scan', {
      method: 'POST',
      body: { text: $('#scan-text').value },
    });
    const ents = r.entities || r.results || [];
    if (!ents.length) {
      setStatus(st, 'No entities found.', 'ok');
      return;
    }
    setStatus(st, `${ents.length} entit${ents.length === 1 ? 'y' : 'ies'} found.`);
    out.innerHTML = ents.map((e) => {
      const type = e.type || e.entity_type || '?';
      const value = e.value || e.entity_value || '';
      const bucket = e.bucket
        ? `<span class="pill pill--${RISK_CLASS[e.bucket] || 'low'}">${esc(e.bucket)}</span>`
        : '';
      return `<div class="hit">
        <span class="pill pill--muted">${esc(type)}</span>
        <code>${esc(value)}</code>${bucket}</div>`;
    }).join('');
  } catch (e) {
    setStatus(st, e.message, 'err');
  }
}

// ── status ───────────────────────────────────────────────────────────────
async function loadStatus() {
  const dl = $('#status-list');
  try {
    const h = await api('/engine-health');
    // "seed csv", "seed csv (database unreachable)" — either way an edit has
    // nowhere to land, and the drawer should say so before Save is pressed.
    S.storeEditable = !String(h.entity_source || '').startsWith('seed csv');
    applyAuthState();
    const rows = Object.entries(h).filter(([, v]) => typeof v !== 'object');
    dl.innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')
      || '<dt>status</dt><dd>reachable</dd>';
    if (h.mode) {
      const p = $('#mode-pill');
      p.textContent = h.mode;
      p.className = 'pill ' + (h.mode === 'local' ? 'pill--ok' : 'pill--med');
      p.title = h.mode === 'local'
        ? 'local — no network call; scanned text never leaves the host'
        : `${h.mode} mode`;
    }
  } catch (e) {
    dl.innerHTML = `<dt>error</dt><dd>${esc(e.message)}</dd>`;
  }
}

// ── auth ─────────────────────────────────────────────────────────────────
function applyAuthState() {
  const has = S.canEdit;
  const who = $('#who');
  if (who) {
    who.textContent = S.user
      ? `${S.user.username}${has ? ' · admin' : ''}`
      : 'not signed in';
  }
  // Read-only for non-admins, and for everyone when the engine has no entity
  // store: the fields are disabled rather than hidden, so anyone signed in
  // can still read exactly what a definition says.
  const note = $('#d-readonly-note');
  note.hidden = has;
  note.textContent = S.storeEditable
    ? 'Read-only — an admin account can edit this.'
    : 'Read-only — this engine reads its definitions from the seed CSV and has '
      + 'no entity store to save an edit to. Edit the seed CSVs and restart, or '
      + 'configure JG_DATABASE_URL.';
  ['#d-description', '#d-regex', '#d-validator', '#d-risk', '#d-category',
    '#d-jurisdictions', '#d-regulations', '#d-context', '#d-enabled',
    '#d-label-required', '#d-llm-validated'].forEach((s) => { $(s).disabled = !has; });
  $('#d-save').disabled = !has;
  $('#d-reset').disabled = !has;
  $('#t-run').disabled = !has;
}

// ── wiring ───────────────────────────────────────────────────────────────
function wire() {
  $$('.tab').forEach((t) => t.addEventListener('click', () => {
    $$('.tab').forEach((x) => x.classList.toggle('is-active', x === t));
    $$('.view').forEach((v) => v.classList.toggle('is-active', v.id === 'view-' + t.dataset.view));
    if (t.dataset.view === 'status') loadStatus();
  }));

  let timer;
  $('#f-q').addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(loadEntities, 220);
  });
  ['#f-category', '#f-jurisdiction', '#f-regulation', '#f-risk', '#f-enabled']
    .forEach((s) => $(s).addEventListener('change', loadEntities));

  $('#entity-body').addEventListener('click', (e) => {
    const row = e.target.closest('tr');
    const slug = e.target.dataset.open || (row && row.dataset.slug);
    if (slug) openEntity(slug).catch((err) => alert(err.message));
  });

  $$('[data-close]').forEach((b) => b.addEventListener('click', closeDrawer));
  $('#d-save').addEventListener('click', saveEntity);
  $('#d-reset').addEventListener('click', resetEntity);
  $('#t-run').addEventListener('click', testPattern);
  $('#scan-run').addEventListener('click', runScan);

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (!$('#drawer').hidden) closeDrawer();
  });
}

// ── boot ─────────────────────────────────────────────────────────────────
(async function boot() {
  // Who is signed in decides what is editable. No configured API base any
  // more: this page is served by the same server it calls.
  try {
    const res = await fetch('/api/v1/auth/me', { credentials: 'same-origin' });
    if (res.status === 401) { window.location = '/login?next=/entities'; return; }
    const me = await res.json();
    if (!me.authenticated) { window.location = '/login?next=/entities'; return; }
    S.user = { username: me.username, role: me.role };
  } catch {
    S.user = null;
  }

  wire();
  applyAuthState();
  await loadEntities();
  buildFilters();
  loadStatus();
})();
