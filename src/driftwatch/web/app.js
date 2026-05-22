const $ = (q) => document.querySelector(q);
const $$ = (q) => [...document.querySelectorAll(q)];

const fmtBytes = (n) => {
  if (n === 0 || n == null) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
};

const fmtAge = (iso) => {
  if (!iso) return "—";
  const diff = (Date.now() - new Date(iso + "Z").getTime()) / 1000;
  if (diff < 60)    return `${diff|0}s ago`;
  if (diff < 3600)  return `${(diff/60)|0}m ago`;
  if (diff < 86400) return `${(diff/3600)|0}h ago`;
  return `${(diff/86400)|0}d ago`;
};

const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, { headers: { "content-type": "application/json" }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  // DELETE 204 has no body
  if (r.status === 204 || r.headers.get("content-length") === "0") return {};
  return r.json();
}

// ----- Watches -----

async function loadWatches() {
  const list = await api("/watches");
  const el = $("#watches-list");
  el.innerHTML = "";
  for (const w of list) {
    const card = document.createElement("div");
    card.className = "card";
    const phase = w.last_run ? w.last_run.phase : "—";
    const last = w.last_run ? fmtAge(w.last_run.started_at) : "never";
    card.innerHTML = `
      <h3>${esc(w.name)}</h3>
      <div class="meta">${esc(w.source)} → ${esc(w.destination)}</div>
      <div class="meta">mode: ${esc(w.mode)} · every ${w.interval_seconds ? (w.interval_seconds/60)+"m" : "manual"}</div>
      <div class="meta">last run: <span class="phase ${esc(phase)}">${esc(phase)}</span> ${last}</div>
      <div class="actions">
        <button data-run="${esc(w.name)}" class="primary">Run now</button>
      </div>
    `;
    el.appendChild(card);
  }
  $$("[data-run]").forEach(b => b.onclick = () => triggerRun(b.dataset.run));
}

async function triggerRun(name) {
  await api(`/watches/${name}/run`, { method: "POST", body: "{}" });
}

// ----- Progress helpers -----

function progressBar(pct) {
  const filled = Math.round(pct / 100 * 8);
  return "█".repeat(filled) + "░".repeat(8 - filled);
}

function progressCellHtml(run) {
  if (run.phase === "completed" && run.transferred_bytes) {
    return `<span class="prog-done">✓ ${esc(fmtBytes(run.transferred_bytes))}</span>`;
  }
  if (run.phase === "syncing") {
    const pct = run.planned_bytes > 0
      ? Math.min(100, run.transferred_bytes / run.planned_bytes * 100) : 0;
    return `<span class="prog-bar" data-total="${esc(run.planned_bytes)}">`
         + `<progress value="${pct.toFixed(0)}" max="100"></progress>`
         + ` <span class="prog-pct">${pct.toFixed(0)}%</span>`
         + `</span>`;
  }
  if (run.planned_bytes) {
    return `<span class="prog-planned">${esc(fmtBytes(run.planned_bytes))} planned</span>`;
  }
  return `<span class="muted">—</span>`;
}

function pidBadgeHtml(pid) {
  return pid ? `<code class="pid-badge" title="rclone PID">pid&nbsp;${esc(String(pid))}</code>` : `<code class="pid-badge"></code>`;
}

// ----- Runs -----

async function loadRuns() {
  const rows = await api("/runs?limit=30");
  const tbody = $("#runs-table tbody");
  tbody.innerHTML = "";
  for (const r of rows) {
    tbody.appendChild(buildRunRow(r));
  }
  bindRunActions();
}

function buildRunRow(r) {
  const actions = [];
  if (r.phase === "awaiting_approval") {
    actions.push(`<button class="primary" data-approve="${esc(r.id)}">Approve</button>`);
    actions.push(`<button class="warn" data-skip="${esc(r.id)}">Skip</button>`);
  }
  actions.push(`<button data-tree="${esc(r.id)}">Tree</button>`);
  actions.push(pidBadgeHtml(r.rclone_pid));
  const isDeletable = ["completed","failed","skipped","aborted","awaiting_approval"].includes(r.phase);
  if (isDeletable) {
    actions.push(`<button class="danger" data-delete="${esc(r.id)}" title="Delete run">×</button>`);
  }

  const tr = document.createElement("tr");
  tr.dataset.runId = r.id;
  tr.innerHTML = `
    <td>${esc(r.watch)}</td>
    <td><span class="phase ${esc(r.phase)}">${esc(r.phase)}</span></td>
    <td>${fmtAge(r.started_at)}</td>
    <td class="td-progress">${progressCellHtml(r)}</td>
    <td>${esc(r.approved_by) || "—"}${r.approval_reasons ? ` <span class="muted">(${r.approval_reasons.split("\\n").map(esc).join("; ")})</span>` : ""}</td>
    <td class="td-actions">${actions.join(" ")}</td>
  `;
  return tr;
}

function bindRunActions() {
  $$("[data-approve]").forEach(b => b.onclick = () => api(`/runs/${b.dataset.approve}/approve`, { method: "POST" }));
  $$("[data-skip]").forEach(b => b.onclick = () => api(`/runs/${b.dataset.skip}/skip`, { method: "POST" }));
  $$("[data-tree]").forEach(b => b.onclick = () => showTree(b.dataset.tree));
  $$("[data-delete]").forEach(b => b.onclick = () => deleteRun(b.dataset.delete));
}

async function deleteRun(id) {
  try {
    await api(`/runs/${id}`, { method: "DELETE" });
    const tr = $(`tr[data-run-id="${id}"]`);
    if (tr) tr.remove();
  } catch (e) {
    alert(`Cannot delete run ${id}: ${e.message}`);
  }
}

// ----- In-place SSE updates -----

function updateRunProgress({run_id, transferred_bytes, total_bytes, speed_bps}) {
  const tr = $(`tr[data-run-id="${run_id}"]`);
  if (!tr) return;
  const td = tr.querySelector(".td-progress");
  if (!td) return;
  const pct = total_bytes > 0 ? Math.min(100, transferred_bytes / total_bytes * 100) : 0;
  const speed = speed_bps > 0 ? ` · ${fmtBytes(speed_bps)}/s` : "";
  td.innerHTML = `<span class="prog-bar">`
    + `<progress value="${pct.toFixed(0)}" max="100"></progress>`
    + ` <span class="prog-pct">${pct.toFixed(0)}%${speed}</span>`
    + `</span>`;
}

function updateRunPid({run_id, pid}) {
  const tr = $(`tr[data-run-id="${run_id}"]`);
  if (!tr) return;
  const badge = tr.querySelector(".pid-badge");
  if (badge) badge.innerHTML = `pid&nbsp;${esc(String(pid))}`;
}

function removeRunRow(run_id) {
  const tr = $(`tr[data-run-id="${run_id}"]`);
  if (tr) tr.remove();
}

// ----- Diff tree -----

async function showTree(runId) {
  const tree = await api(`/runs/${runId}/tree`);
  $("#diff-run").textContent = runId;
  $("#diff").hidden = false;
  $("#diff-tree").innerHTML = "";
  $("#diff-tree").appendChild(renderNode(tree, ""));
  $("#diff").scrollIntoView({ behavior: "smooth" });
}
$("#diff-close").onclick = () => $("#diff").hidden = true;

function renderNode(node, prefix) {
  const wrap = document.createElement("div");
  wrap.className = "tree";
  const label = `${esc(node.name) || "(root)"} ${node.op ? `<span class="op ${esc(node.op)}">${esc(node.op)}</span>` : ""}`;
  if (!node.children?.length) {
    wrap.innerHTML = `${label}<span class="size">${fmtBytes(node.size)}</span>`;
    return wrap;
  }
  const det = document.createElement("details");
  det.open = !prefix;
  det.innerHTML = `<summary>${label}<span class="size">${fmtBytes(node.size)}</span></summary>`;
  for (const child of node.children) det.appendChild(renderNode(child, prefix + "/" + child.name));
  wrap.appendChild(det);
  return wrap;
}

// ----- Event stream -----

function connectEvents() {
  const es = new EventSource("/api/events");
  const out = $("#event-stream");
  const conn = $("#conn");
  es.onopen = () => { conn.className = "conn ok"; conn.textContent = "live"; };
  es.onerror = () => { conn.className = "conn err"; conn.textContent = "disconnected"; };

  const handler = (ev) => {
    const payload = JSON.parse(ev.data);
    const data = payload.data ?? {};
    const line = `[${payload.at.slice(11,19)}] ${ev.type} ${JSON.stringify(data)}\n`;
    out.textContent = (line + out.textContent).slice(0, 8000);

    // In-place updates — no reload needed
    if (ev.type === "run.progress") { updateRunProgress(data); return; }
    if (ev.type === "run.rclone_pid") { updateRunPid(data); return; }
    if (ev.type === "run.deleted") { removeRunRow(data.run_id); return; }

    // State-change events — reload affected panels
    if (ev.type.startsWith("run.") || ev.type === "config.applied") {
      loadRuns();
      if (ev.type === "config.applied") loadWatches();
    }
    if (ev.type === "daemon.started" || ev.type === "daemon.stopped") loadWatches();
  };

  [
    "daemon.started", "daemon.stopped", "config.applied",
    "run.started", "run.scouting", "run.scouted", "run.awaiting_approval",
    "run.syncing", "run.progress", "run.rclone_pid",
    "run.completed", "run.failed", "run.skipped", "run.aborted", "run.deleted",
  ].forEach(k => es.addEventListener(k, handler));
}

// ----- Boot -----

loadWatches();
loadRuns();
connectEvents();
setInterval(loadRuns, 15000);
