// Extracted from the template: the control plane's CSP is
// `script-src 'self' 'unsafe-eval'` with no 'unsafe-inline', so an
// inline <script> is refused by the browser and the page renders as
// an empty shell. Every other page here already loads its JS this way.

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

let LABELS = [], CATALOGUE = [], ENGINE_OK = true, EDITING = null, PICKED = new Set();

function notify(msg, kind) {
  document.getElementById("notice").innerHTML = msg
    ? `<div class="notice ${kind || ""}" style="margin-bottom:16px">${esc(msg)}</div>` : "";
}

async function load() {
  const [lr, cr] = await Promise.all([
    fetch("/api/v1/labels"), fetch("/api/v1/labels/catalogue")]);
  if (lr.status === 401 || cr.status === 401) { location.href = "/login?next=/labels"; return; }
  LABELS = lr.ok ? (await lr.json()).labels : [];
  if (cr.ok) {
    const c = await cr.json();
    CATALOGUE = c.entities || [];
    ENGINE_OK = c.engine_available;
  }
  if (!ENGINE_OK)
    notify("The detection engine is not answering, so the entity list is "
         + "empty. Existing labels still work; you cannot add new mappings "
         + "until it is back.");
  else notify("");
  draw();
}

function draw() {
  const q = document.getElementById("q").value.toLowerCase();
  const rows = LABELS.filter(l =>
    !q || (l.name + " " + l.slug + " " + l.description).toLowerCase().includes(q));
  document.getElementById("empty").hidden = rows.length > 0;
  document.getElementById("empty").innerHTML =
    `<div class="big">No labels match that</div>`;
  document.getElementById("labels").innerHTML = rows.map(l => `
    <div class="card">
      <div class="lab-head">
        <span class="swatch" style="background:${esc(l.colour)}"></span>
        <h2 style="margin:0">${esc(l.name)}</h2>
        <span class="chip ${esc(l.severity)}"><span class="dot"></span>${esc(l.severity)}</span>
        ${l.builtin ? '<span class="chip quiet">builtin</span>' : ""}
        ${l.sensitive ? "" : '<span class="chip quiet" title="Shown on reports but not counted as a sensitive file">not counted</span>'}
        <span style="margin-left:auto;display:flex;gap:6px">
          <button class="btn sm" data-edit="${l.id}">Edit</button>
          ${l.builtin ? "" : `<button class="btn sm danger" data-del="${l.id}">Delete</button>`}
        </span>
      </div>
      <p class="sub" style="margin:9px 0 10px">${esc(l.description) || "<em>No description.</em>"}</p>
      <div class="row" style="gap:5px">
        ${(l.entities.length ? l.entities.slice(0, 14) : []).map(e =>
          `<span class="chip quiet">${esc(e)}</span>`).join("")}
        ${l.entities.length > 14
          ? `<span class="chip quiet">+${l.entities.length - 14} more</span>` : ""}
        ${l.entities.length ? "" : (l.slug === "secret"
          ? `<span class="muted" style="font-size:12.5px">Claims every credential the
              secret detector finds. Those are matched by pattern, not by entity
              type, so there is nothing to map here.</span>`
          : `<span class="muted" style="font-size:12.5px">Claims nothing yet — nothing will be graded by it.</span>`)}
      </div>
    </div>`).join("");
}

// ── The editor ────────────────────────────────────────────────────────────

function drawPicker() {
  const q = document.getElementById("f-entq").value.toLowerCase();
  const rows = CATALOGUE.filter(e =>
    !q || (e.name + " " + e.slug + " " + e.category).toLowerCase().includes(q));
  document.getElementById("picker").innerHTML = rows.map(e => `
    <label class="opt">
      <input type="checkbox" value="${esc(e.slug)}" ${PICKED.has(e.slug) ? "checked" : ""}>
      <span>${esc(e.name)}<span class="muted" style="font-size:11.5px"> · ${esc(e.slug)}</span></span>
      <span class="chip quiet cat">${esc(e.category)}</span>
    </label>`).join("")
    || `<div class="empty" style="padding:28px">No entities match that.</div>`;
  document.getElementById("picked").textContent =
    `${PICKED.size} entity type(s) selected`;
}

function openEditor(label) {
  EDITING = label;
  PICKED = new Set(label ? label.entities : []);
  document.getElementById("dlg-title").textContent =
    label ? `Edit ${label.name}` : "New label";
  document.getElementById("f-name").value = label ? label.name : "";
  document.getElementById("f-desc").value = label ? label.description : "";
  document.getElementById("f-colour").value = label ? label.colour : "#6d5ae6";
  document.getElementById("f-sev").value = label ? label.severity : "high";
  document.getElementById("f-sensitive").checked = label ? label.sensitive : true;
  document.getElementById("f-entq").value = "";
  drawPicker();
  document.getElementById("editor").showModal();
}

async function save() {
  const body = {
    name: document.getElementById("f-name").value.trim(),
    description: document.getElementById("f-desc").value.trim(),
    colour: document.getElementById("f-colour").value,
    severity: document.getElementById("f-sev").value,
    sensitive: document.getElementById("f-sensitive").checked,
  };
  if (!body.name) { notify("A label needs a name.", "bad"); return; }

  let id = EDITING && EDITING.id;
  let r;
  if (id) {
    r = await fetch(`/api/v1/labels/${id}`, {
      method: "PATCH", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)});
  } else {
    r = await fetch("/api/v1/labels", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...body, entities: [...PICKED]})});
  }
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    notify(d.detail || `Could not save (${r.status}).`, "bad");
    return;
  }
  const saved = (await r.json()).label;
  // The mapping is a separate call on edit: PATCH changes the label, PUT
  // replaces what it claims, and conflating them would make "I only renamed
  // it" quietly rewrite the mapping too.
  if (id) {
    await fetch(`/api/v1/labels/${id}/entities`, {
      method: "PUT", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({entities: [...PICKED]})});
  }
  document.getElementById("editor").close();
  notify(`Saved ${saved.name}.`, "good");
  await load();
}

document.getElementById("picker").addEventListener("change", e => {
  if (e.target.type !== "checkbox") return;
  e.target.checked ? PICKED.add(e.target.value) : PICKED.delete(e.target.value);
  document.getElementById("picked").textContent =
    `${PICKED.size} entity type(s) selected`;
});
document.getElementById("f-entq").addEventListener("input", drawPicker);
document.getElementById("save").addEventListener("click", save);
document.getElementById("cancel").addEventListener("click",
  () => document.getElementById("editor").close());
document.getElementById("new").addEventListener("click", () => openEditor(null));
document.getElementById("q").addEventListener("input", draw);

document.getElementById("labels").addEventListener("click", async e => {
  const edit = e.target.closest("[data-edit]");
  if (edit) return openEditor(LABELS.find(l => String(l.id) === edit.dataset.edit));
  const del = e.target.closest("[data-del]");
  if (!del) return;
  const label = LABELS.find(l => String(l.id) === del.dataset.del);
  if (!confirm(`Delete "${label.name}"? Findings graded by it lose that `
             + `grading on every report.`)) return;
  const r = await fetch(`/api/v1/labels/${label.id}`, {method: "DELETE"});
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    notify(d.detail || `Could not delete (${r.status}).`, "bad");
    return;
  }
  notify(`Deleted ${label.name}.`, "good");
  await load();
});

document.getElementById("resync").addEventListener("click", async e => {
  e.target.disabled = true;
  const r = await fetch("/api/v1/labels/seed", {method: "POST"});
  const d = await r.json().catch(() => ({}));
  e.target.disabled = false;
  if (!r.ok) return notify(d.detail || `Could not re-sync (${r.status}).`, "bad");
  notify(`Re-synced: ${d.entities_mapped} new mapping(s) across `
       + `${d.taxonomy_seen} entity types.`, "good");
  await load();
});

load();
