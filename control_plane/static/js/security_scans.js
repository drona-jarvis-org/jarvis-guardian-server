// Extracted from the template: the control plane's CSP is
// `script-src 'self' 'unsafe-eval'` with no 'unsafe-inline', so an
// inline <script> is refused by the browser and the page renders as
// an empty shell. Every other page here already loads its JS this way.

// The agent prints its link with ?d=<device id> on it. That parameter is
// how a report opens on a machine that has never signed in to the
// dashboard -- the common case the first time someone runs a scan. It is
// remembered so the link keeps working after the query string is gone,
// and stripped from the address bar so it is not re-shared by accident.
const _q = new URLSearchParams(location.search);
if (_q.get("d")) {
  localStorage.setItem("jg_device_id", _q.get("d"));
  history.replaceState({}, "", location.pathname);
}
const DEVICE = localStorage.getItem("jg_device_id") || "";
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function load() {
  const h = DEVICE ? {"X-Device-Id": DEVICE} : {};
  const r = await fetch("/api/v1/security-scan/list", {headers: h});
  if (!r.ok) return;
  const {scans} = await r.json();
  document.getElementById("empty").hidden = scans.length > 0;

  let crit = 0, high = 0;
  for (const s of scans) {
    crit += (s.counts || {}).critical || 0;
    high += (s.counts || {}).high || 0;
  }
  document.getElementById("n-scans").textContent = scans.length;
  document.getElementById("n-critical").textContent = crit;
  document.getElementById("n-high").textContent = high;

  document.getElementById("rows").innerHTML = scans.map(s => {
    const c = s.counts || {};
    const pills = ["critical", "high", "medium"]
      .filter(k => c[k])
      .map(k => `<span class="chip ${k}"><span class="dot"></span>${c[k]}</span>`)
      .join("") || '<span class="chip ok">clean</span>';
    const what = s.repo_name || s.project_name || s.folder_path || s.id;
    const where = s.source === "repo"
      ? esc(s.repo_url || "") : esc(s.hostname || s.device_id || "");
    const status = s.status === "running"
      ? '<span class="chip quiet"><span class="spin" style="width:9px;height:9px;border-width:1.5px"></span> running</span>'
      : s.status === "failed"
        ? '<span class="chip critical">failed</span>'
        : '<span class="chip quiet">done</span>';
    return `<tr>
      <td><a href="/security-scan/${esc(s.id)}"><b>${esc(what)}</b></a></td>
      <td><span class="chip quiet">${esc(s.source)}</span></td>
      <td class="muted" style="font-size:12px">${where}</td>
      <td>${pills}</td>
      <td>${status}</td>
      <td class="muted" style="font-size:12px">${esc(s.created_at)}</td></tr>`;
  }).join("");
}

document.getElementById("save-email").addEventListener("click", async () => {
  const email = document.getElementById("email").value.trim();
  const msg = document.getElementById("emailmsg");
  const r = await fetch("/api/v1/users/me/email", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({email})});
  const d = await r.json().catch(() => ({}));
  msg.textContent = r.ok
    ? (email ? `Saved. Reports filed against ${email} will appear here.`
             : "Email cleared.")
    : (d.detail || `Could not save (${r.status}).`);
});

// Absent whenever repo scanning is switched off -- the panel it belongs to
// is stripped from the template before the page is served.
document.getElementById("go")?.addEventListener("click", async () => {
  const target = document.getElementById("target").value.trim();
  const token = document.getElementById("token").value;
  const msg = document.getElementById("jobmsg");
  if (!target) { msg.textContent = "Enter a repository or organisation URL."; return; }
  msg.textContent = "Starting…";
  const r = await fetch("/api/v1/security-scan/repo", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({target, token})});
  if (!r.ok) { msg.textContent = `Could not start: ${r.status}`; return; }
  const d = await r.json();
  document.getElementById("token").value = "";
  msg.innerHTML = `Started. Repositories appear below as they finish — `
    + `<a href="/security-scan/job/${esc(d.job_id)}">watch the job</a>.`;
  setTimeout(load, 1500);
});

load();
setInterval(load, 8000);
