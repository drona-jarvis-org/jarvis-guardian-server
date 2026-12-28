// Extracted from the template: the control plane's CSP is
// `script-src 'self' 'unsafe-eval'` with no 'unsafe-inline', so an
// inline <script> is refused by the browser and the page renders as
// an empty shell. Every other page here already loads its JS this way.

const JOB = location.pathname.split("/").filter(Boolean).pop();
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function load() {
  const r = await fetch(`/api/v1/security-scan/job/${JOB}`);
  if (!r.ok) { document.getElementById("err").textContent =
      r.status === 403 ? "This job belongs to someone else." : "Job not found.";
    return; }
  const {job} = await r.json();
  document.getElementById("title").textContent = `Repository scan — ${job.target}`;
  document.getElementById("sub").textContent =
    `${job.kind === "org" ? "Organisation" : "Repository"} · started ${job.created_at}`;
  const pct = job.total ? Math.round(100 * job.completed / job.total) : 0;
  document.getElementById("bar").style.width = pct + "%";
  document.getElementById("prog").textContent =
    `${job.completed} of ${job.total || "?"} repositories · ${job.status}`;
  const err = document.getElementById("err");
  if (job.error) { err.textContent = job.error; err.style.display = ""; }
  else { err.style.display = "none"; }

  document.getElementById("rows").innerHTML = (job.scans || []).map(s => `
    <tr><td><a href="/security-scan/${esc(s.id)}">${esc(s.repo_name || s.id)}</a></td>
      <td id="f-${esc(s.id)}" class="muted">—</td>
      <td>${s.files_scanned}</td>
      <td><span class="chip ${s.status === "done" ? "ok" : s.status === "failed" ? "critical" : "quiet"}"><span class="dot"></span>${esc(s.status)}</span>${s.error ? ` <span class="muted">— ${esc(s.error)}</span>` : ""}</td>
    </tr>`).join("");

  if (job.status === "running") setTimeout(load, 3000);
}
load();
