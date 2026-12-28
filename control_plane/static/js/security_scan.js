// Extracted from the template: the control plane's CSP is
// `script-src 'self' 'unsafe-eval'` with no 'unsafe-inline', so an
// inline <script> is refused by the browser and the page renders as
// an empty shell. Every other page here already loads its JS this way.

const SCAN_ID = location.pathname.split("/").pop();

// The agent prints its link with ?d=<device id>. That parameter is how a
// report opens on a machine that has never signed in to the dashboard --
// the common case the first time anyone runs a scan. It is remembered so
// the link keeps working, then stripped so it is not re-shared by accident.
const _q = new URLSearchParams(location.search);
if (_q.get("d")) {
  localStorage.setItem("jg_device_id", _q.get("d"));
  history.replaceState({}, "", location.pathname);
}
const DEVICE = localStorage.getItem("jg_device_id") || "";
const HDRS = DEVICE ? {"X-Device-Id": DEVICE} : {};

let ALL = [], TREE = null, OPEN = new Set([""]), VIEW = "tree";

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const bytes = n => n > 1048576 ? (n/1048576).toFixed(1) + " MB"
                 : n > 1024 ? (n/1024).toFixed(0) + " KB" : n + " B";

function labelChips(labels) {
  return (labels || []).map(l =>
    `<span class="chip label" style="--c:${esc(l.colour)}">${esc(l.name)}</span>`
  ).join("");
}

async function load() {
  const [rep, tree] = await Promise.all([
    fetch(`/api/v1/security-scan/${SCAN_ID}`, {headers: HDRS}),
    fetch(`/api/v1/security-scan/${SCAN_ID}/tree`, {headers: HDRS}),
  ]);
  if (rep.status === 403) return fail("This report belongs to someone else.");
  if (rep.status === 404) return fail("No such scan.");
  if (!rep.ok) return fail("Could not load this report.");
  const d = await rep.json();
  TREE = tree.ok ? await tree.json() : null;
  render(d.scan, d.summary, d.findings, d.files || {});
  if (d.scan.status === "running") setTimeout(load, 3000);
}

function fail(msg) {
  document.getElementById("banner").innerHTML =
    `<div class="notice bad" style="margin-bottom:16px">${esc(msg)}</div>`;
}

function render(scan, sum, findings, files) {
  ALL = findings;
  const what = scan.repo_name || scan.project_name || scan.folder_path || "project";
  document.getElementById("title").textContent = what;
  document.getElementById("sub").textContent =
    `${scan.source === "repo" ? "Repository" : "Agent"} scan · started ${scan.created_at}`
    + (scan.finished_at ? ` · finished ${scan.finished_at}` : "");

  const b = document.getElementById("banner");
  const unread = (files.unreadable || 0);
  let notices = "";
  if (scan.status === "running")
    notices += `<div class="notice" style="margin-bottom:12px"><span class="spin"></span>
      &nbsp;Scanning — ${scan.files_scanned} file(s) so far. This page updates itself.</div>`;
  else if (scan.status === "failed")
    notices += `<div class="notice bad" style="margin-bottom:12px">Scan failed:
      ${esc(scan.error || "unknown error")}</div>`;
  else if (!findings.length)
    notices += `<div class="notice good" style="margin-bottom:12px">Nothing sensitive
      found in ${scan.files_scanned} file(s).</div>`;
  // Unreadable files are called out even on a clean scan: "we found nothing"
  // and "we could not read these" are different answers and only one of
  // them should reassure anyone.
  if (unread)
    notices += `<div class="notice" style="margin-bottom:12px">${unread} file(s)
      could not be read — they are listed in the tree, marked
      <em>unreadable</em>. A scan cannot clear a file it never saw.</div>`;
  b.innerHTML = notices;

  const rows = [
    ["User", scan.username || "—"], ["Email", scan.email || "—"],
    ["Device", scan.device_id || "—"], ["Hostname", scan.hostname || "—"],
    ["Operating system", scan.os || "—"],
    ["Repository", scan.repo_name || "—"],
    ["Folder on device", scan.folder_path || "—"],
    ["Branch", scan.repo_branch || "—"],
    ["Files scanned", `${scan.files_scanned} of ${scan.files_seen || scan.files_scanned}`],
    ["Documents extracted", `${files.extracted || 0}${files.ocr ? ` (${files.ocr} by OCR)` : ""}`],
    ["Unreadable", String(unread)],
    ["Duration", scan.duration_ms ? `${(scan.duration_ms/1000).toFixed(1)} s` : "—"],
  ];
  document.getElementById("meta").innerHTML = rows
    .map(([k, v]) => `<div><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`)
    .join("");

  const s = sum.by_severity || {};
  const t = (TREE && TREE.totals) || {};
  document.getElementById("cards").innerHTML = `
    <div class="card stat ${t.sensitive_files ? "critical" : "ok"}">
      <div class="n">${t.sensitive_files ?? 0}</div>
      <div class="k">Sensitive files</div></div>
    <div class="card stat"><div class="n">${sum.total||0}</div>
      <div class="k">Findings</div></div>
    <div class="card stat critical"><div class="n">${s.critical||0}</div>
      <div class="k">Critical</div></div>
    <div class="card stat high"><div class="n">${s.high||0}</div>
      <div class="k">High</div></div>`;
  draw();
}

// ── The folder tree ───────────────────────────────────────────────────────
// Rendered from a flat map of folders, each already carrying its subtree's
// totals, so opening a folder is a re-render and never another request.

function matches(f) {
  const sev = document.getElementById("f-sev").value;
  const kind = document.getElementById("f-kind").value;
  const q = document.getElementById("f-q").value.toLowerCase();
  const hay = (f.file + " " + f.entity_type + " " + (f.name || "") + " "
    + (f.labels || []).map(l => l.name).join(" ")).toLowerCase();
  return (!sev || f.severity === sev) && (!kind || f.kind === kind)
      && (!q || hay.includes(q));
}

function filtering() {
  return !!(document.getElementById("f-q").value
         || document.getElementById("f-sev").value
         || document.getElementById("f-kind").value);
}

function sevChips(sevs) {
  return ["critical", "high", "medium", "low"]
    .filter(k => sevs[k]).map(k =>
      `<span class="chip ${k}"><span class="dot"></span>${sevs[k]}</span>`).join("");
}

function drawTree() {
  const host = document.getElementById("tree");
  const empty = document.getElementById("tree-empty");
  if (!TREE || !TREE.folders || !Object.keys(TREE.folders).length) {
    host.innerHTML = "";
    empty.hidden = false;
    empty.innerHTML = `<div class="big">No files recorded</div>
      <div>This scan stored findings but not a file list — it ran before the
      folder view existed.</div>`;
    return;
  }
  empty.hidden = true;
  const out = [];

  const folderRow = (path, depth) => {
    const f = TREE.folders[path];
    if (!f) return;
    const open = OPEN.has(path);
    const pct = f.files ? Math.round(100 * f.sensitive_files / f.files) : 0;
    out.push(`<div class="tnode ${open ? "open" : ""} ${f.sensitive_files ? "" : "clean"}"
        data-folder="${esc(path)}" style="padding-left:${14 + depth * 18}px">
      <span class="label">
        <span class="caret">▸</span><span class="icon">📁</span>
        <span class="nm">${esc(f.name || "/")}</span>
        ${f.unreadable_files ? `<span class="chip quiet">${f.unreadable_files} unreadable</span>` : ""}
      </span>
      <span class="counts">${sevChips(f.severities)}</span>
      <span class="counts">
        <span class="muted" style="font-size:12px">${f.sensitive_files} / ${f.files}</span>
        <span class="meter" title="${pct}% of files in here are sensitive">
          <i style="width:${pct}%"></i></span>
      </span>
    </div>`);
    if (!open) return;
    for (const child of f.children) folderRow(child, depth + 1);
    for (const file of f.direct_files) fileRow(file, depth + 1);
  };

  const fileRow = (rec, depth) => {
    const hits = (rec.findings || []).filter(matches);
    // With a filter on, a file earns its row by matching it. With no filter
    // every file is listed -- including the clean ones, because "scanned and
    // clean" is information and an empty folder is not.
    if (filtering() && !hits.length) return;
    const key = "f:" + rec.file;
    const open = OPEN.has(key);
    out.push(`<div class="tnode is-file ${open ? "open" : ""} ${hits.length ? "" : "clean"}"
        data-file="${esc(rec.file)}" style="padding-left:${14 + depth * 18}px">
      <span class="label">
        <span class="caret">${hits.length ? "▸" : "&nbsp;"}</span>
        <span class="icon">${rec.extracted ? (rec.ocr ? "🔍" : "📄") : "📄"}</span>
        <span class="nm">${esc(rec.file.split("/").pop())}</span>
        ${rec.readable ? "" : `<span class="chip quiet" title="${esc(rec.note)}">unreadable</span>`}
        ${rec.ocr ? `<span class="chip quiet">OCR</span>` : ""}
        ${labelChips(rec.labels)}
      </span>
      <span class="counts">${rec.severity ? `<span class="chip ${esc(rec.severity)}">
        <span class="dot"></span>${esc(rec.severity)}</span>` : ""}</span>
      <span class="counts"><span class="muted" style="font-size:12px">${
        hits.length ? hits.length + " finding" + (hits.length > 1 ? "s" : "") : bytes(rec.bytes)
      }</span></span>
    </div>`);
    if (open && hits.length) {
      out.push(`<div class="findings-in-file">` + hits.map(f => `
        <div class="finding">
          <span class="chip ${esc(f.severity)}"><span class="dot"></span>${esc(f.severity)}</span>
          <span><b>${esc(f.name || f.entity_type)}</b>
            ${f.occurrences > 1 ? `<span class="muted"> · ${f.occurrences}×</span>` : ""}
            ${labelChips(f.labels)}
            ${(f.labels || []).length ? "" :
              `<span class="chip quiet" title="No label claims this entity type">unlabelled</span>`}
          </span>
          <span class="where">line ${f.line || "?"} · <span class="prev">${esc(f.preview)}</span></span>
        </div>`).join("") + `</div>`);
    }
  };

  folderRow("", 0);
  host.innerHTML = out.join("");
}

function drawList() {
  const rows = ALL.filter(matches);
  document.getElementById("rows").innerHTML = rows.map(f => `
    <tr><td><span class="chip ${esc(f.severity)}"><span class="dot"></span>${esc(f.severity)}</span></td>
      <td><b>${esc(f.name || f.entity_type)}</b>
        <div class="muted" style="font-size:11.5px">${esc(f.kind)}${
          f.occurrences > 1 ? ` · ${f.occurrences}×` : ""}</div></td>
      <td>${labelChips(f.labels) || '<span class="chip quiet">unlabelled</span>'}</td>
      <td class="mono" style="font-size:12px">${esc(f.file)}</td>
      <td>${f.line || ""}</td>
      <td class="mono" style="font-size:12px">${esc(f.preview)}</td></tr>`).join("");
  const e = document.getElementById("list-empty");
  e.hidden = rows.length > 0;
  e.innerHTML = ALL.length ? `<div class="big">Nothing matches that filter</div>`
                           : `<div class="big">No findings in this scan</div>`;
}

function draw() {
  document.getElementById("view-tree").hidden = VIEW !== "tree";
  document.getElementById("view-list").hidden = VIEW !== "list";
  for (const b of [["tab-tree", "tree"], ["tab-list", "list"]])
    document.getElementById(b[0]).classList.toggle("primary", VIEW === b[1]);
  const shown = ALL.filter(matches).length;
  document.getElementById("count").textContent =
    `${shown} of ${ALL.length} finding(s)`;
  VIEW === "tree" ? drawTree() : drawList();
}

document.getElementById("tree").addEventListener("click", e => {
  const node = e.target.closest(".tnode");
  if (!node) return;
  const key = node.dataset.file ? "f:" + node.dataset.file : node.dataset.folder;
  if (key === undefined) return;
  OPEN.has(key) ? OPEN.delete(key) : OPEN.add(key);
  drawTree();
});

document.getElementById("expand").addEventListener("click", () => {
  if (!TREE) return;
  const all = Object.keys(TREE.folders);
  // Collapse when everything is already open, so one button does both.
  if (all.every(p => OPEN.has(p))) OPEN = new Set([""]);
  else for (const p of all) OPEN.add(p);
  drawTree();
});

for (const [id, view] of [["tab-tree", "tree"], ["tab-list", "list"]])
  document.getElementById(id).addEventListener("click", () => { VIEW = view; draw(); });
for (const id of ["f-sev", "f-kind", "f-q"])
  document.getElementById(id).addEventListener("input", draw);

load();
