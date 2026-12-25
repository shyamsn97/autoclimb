"""Zero-dependency live web dashboard for inspecting autoresearch runs, lineage, and diffs."""

from __future__ import annotations

import json
import shutil
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .archive import Archive
from .renders import MEDIA_TYPES, read_renders
from .scaffold import CLI_NAME


def is_run_dir(path: Path) -> bool:
    return path.is_dir() and (path / "archive" / "status.json").is_file()


def discover_runs(target: str | Path) -> list[dict[str, Any]]:
    root = Path(target).resolve()
    candidates: list[Path] = []
    if is_run_dir(root):
        candidates = [root]
    elif root.is_dir():
        candidates = [p for p in sorted(root.iterdir()) if is_run_dir(p)]

    out: list[dict[str, Any]] = []
    for run_dir in candidates:
        st_path = run_dir / "archive" / "status.json"
        try:
            st = json.loads(st_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out.append(
            {
                "id": run_dir.name,
                "path": str(run_dir),
                "mtime": st_path.stat().st_mtime,
                "task": st.get("task", ""),
                "direction": st.get("direction", "maximize"),
                "budget": st.get("budget", 0),
                "evals_used": st.get("evals_used", 0),
                "best_score": st.get("best_score"),
                "best_ref": st.get("best_ref"),
                "valid_count": st.get("valid_count", 0),
                "failed_count": st.get("failed_count", 0),
                "rejected_count": st.get("rejected_count", 0),
            }
        )
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out


def read_run_payload(run_dir: Path) -> dict[str, Any]:
    arc = Archive(run_dir)
    st = arc.status()
    trials = [t.to_dict() for t in arc.load_trials()]
    lin_path = arc.root / "lineage.json"
    lineage = json.loads(lin_path.read_text(encoding="utf-8")) if lin_path.is_file() else {"nodes": [], "edges": []}
    notes = arc.load_notes(tail=100)
    notebook = run_dir / "notes.md"
    return {
        "id": run_dir.name,
        "status": st,
        "trials": trials,
        "lineage": lineage,
        "notes": notes,
        "notebook": notebook.read_text(encoding="utf-8", errors="replace")
        if notebook.is_file() and not notebook.is_symlink() else "",
    }


def read_trial_payload(run_dir: Path, ref: str) -> dict[str, Any]:
    arc = Archive(run_dir)
    trial = arc.get_trial(ref)
    diff_path = arc.root / trial.diff_rel
    diff_text = diff_path.read_text(encoding="utf-8", errors="replace") if diff_path.is_file() else ""
    art_path = arc.root / trial.artifact_rel
    if art_path.is_file():
        artifact_text = art_path.read_text(encoding="utf-8", errors="replace")[:80_000]
    elif art_path.is_dir():
        parts = []
        for p in sorted(art_path.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                rel = p.relative_to(art_path).as_posix()
                parts.append(f"=== {rel} ===\n{p.read_text(encoding='utf-8', errors='replace')[:12_000]}")
        artifact_text = "\n\n".join(parts)[:80_000]
    else:
        artifact_text = ""
    media = arc.trials_dir / trial.id / "renders"
    previews = []
    for label, name in read_renders(media).items():
        path = media / name
        url = "/api/run/{}/trial/{}/media/{}".format(
            urllib.parse.quote(run_dir.name, safe=""), trial.id, urllib.parse.quote(name, safe="")
        )
        previews.append({
            "label": label,
            "type": MEDIA_TYPES[path.suffix.lower()],
            "url": f"{url}?v={path.stat().st_mtime_ns}",
        })
    return {
        "trial": trial.to_dict(),
        "renders": previews,
        "render_command": f"{CLI_NAME} render {trial.id}",
        "diff": diff_text[:80_000],
        "artifact": artifact_text,
    }


_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Autoresearch Dashboard</title>
<style>
  :root {
    --bg: #0d1117; --panel: #161b22; --border: #30363d;
    --text: #e6edf3; --muted: #8b949e; --accent: #58a6ff;
    --good: #3fb950; --bad: #f85149; --warn: #d29922;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--text); }
  header { display: flex; align-items: center; gap: 14px; padding: 12px 18px; border-bottom: 1px solid var(--border); background: var(--panel); }
  header h1 { font-size: 16px; margin: 0; font-weight: 600; }
  select { background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; font-size: 13px; }
  .pill { font-size: 12px; color: var(--muted); margin-left: auto; }
  main { padding: 16px 18px; display: grid; gap: 14px; max-width: 1440px; margin: 0 auto; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; }
  .card { min-width: 0; background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }
  .kpi-label { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
  .kpi-val { font-size: 22px; font-weight: 600; margin-top: 4px; }
  .grid2 { display: grid; grid-template-columns: 1.15fr 1fr; gap: 14px; }
  @media (max-width: 960px) { .grid2 { grid-template-columns: 1fr; } }
  h2 { font-size: 13px; margin: 0 0 10px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
  svg { width: 100%; height: 240px; display: block; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 500; font-size: 12px; }
  tr.trial-row { cursor: pointer; }
  tr.trial-row:hover { background: #1f2630; }
  tr.selected { background: #1f2d3d; }
  .good { color: var(--good); } .bad { color: var(--bad); } .muted { color: var(--muted); }
  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
  .tab:hover, .tab:focus-visible { border-color: var(--accent); color: var(--text); }
  #media:not([hidden]) { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(130px, 100%), 1fr)); gap: 14px; max-height: 420px; overflow: auto; }
  figure { margin: 0; min-width: 0; }
  figcaption { font-size: 12px; margin-bottom: 6px; overflow-wrap: anywhere; }
  figure img, figure video { width: 100%; max-height: 350px; object-fit: contain; background: var(--bg); }
  figure:has(video) { grid-column: 1 / -1; }
  @media (max-width: 620px) {
    header { flex-wrap: wrap; gap: 8px; }
    select { max-width: 100%; }
    .pill { margin-left: 0; }
    .kpis { grid-template-columns: 1fr 1fr; }
    main, .grid2 { grid-template-columns: minmax(0, 1fr); }
  }
  .tab { background: var(--bg); color: var(--muted); border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; cursor: pointer; font-size: 12px; }
  .tab.active { color: var(--text); border-color: var(--accent); }
  pre { background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 10px; overflow: auto; max-height: 420px; font: 12px/1.45 ui-monospace, SFMono-Regular, Menlo, monospace; margin: 0; white-space: pre; }
  .note { padding: 6px 0; border-bottom: 1px solid var(--border); font-size: 13px; }
  .note:last-child { border-bottom: none; }
</style>
</head>
<body>
<header>
  <h1>Autoresearch Archive</h1>
  <select id="runSelect" aria-label="Run"></select>
  <span class="pill" id="metaPill">Loading...</span>
</header>
<main>
  <section class="kpis" id="kpis"></section>
  <section class="grid2">
    <div class="card"><h2>Score Curve</h2><svg id="curveSvg" viewBox="0 0 600 240"></svg></div>
    <div class="card"><h2>Lineage DAG (click a node)</h2><svg id="dagSvg" viewBox="0 0 600 240"></svg></div>
  </section>
  <section class="grid2">
    <div class="card" style="overflow:auto; max-height: 520px;">
      <h2>Trials</h2>
      <table>
        <thead><tr><th>ID</th><th>Parent</th><th>Score</th><th>Delta</th><th>Time</th><th>Hypothesis</th></tr></thead>
        <tbody id="trialBody"></tbody>
      </table>
    </div>
    <div class="card">
      <div class="tabs">
        <button class="tab active" data-tab="metrics">Metrics</button>
        <button class="tab" data-tab="renders">Renders</button>
        <button class="tab" data-tab="diff">Diff</button>
        <button class="tab" data-tab="artifact">Artifact</button>
        <button class="tab" data-tab="notes">Notes</button>
      </div>
      <div id="detailTitle" class="muted" style="margin-bottom:8px; font-size:12px;">Select a trial</div>
      <pre id="detailPre">No trial selected.</pre>
      <div id="media" hidden></div>
    </div>
  </section>
</main>
<script>
let currentRun = null, selectedRef = null, activeTab = 'metrics', runData = null, trialDetail = null;
let followBest = true;

document.querySelectorAll('.tab').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    activeTab = btn.dataset.tab;
    renderDetail();
  };
});

async function fetchJson(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.statusText);
  return r.json();
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

async function loadRuns() {
  const runs = await fetchJson('/api/runs');
  const sel = document.getElementById('runSelect');
  const prev = currentRun;
  sel.innerHTML = runs.map(r => `<option value="${esc(r.id)}">${esc(r.id)}</option>`).join('');
  if (!runs.length) {
    document.getElementById('metaPill').textContent = 'No runs found';
    return;
  }
  currentRun = runs.some(r => r.id === prev) ? prev : runs[0].id;
  sel.value = currentRun;
  sel.onchange = () => { currentRun = sel.value; followBest = true; selectedRef = null; trialDetail = null; loadRun(); };
  await loadRun();
}

async function loadRun() {
  if (!currentRun) return;
  const run = currentRun;
  const data = await fetchJson('/api/run/' + encodeURIComponent(run));
  if (run !== currentRun) return;
  runData = data;
  const st = runData.status;
  document.getElementById('metaPill').textContent =
    `task=${st.task || '-'} · ${st.direction} · updated ${st.updated_at || '-'}`;
  document.getElementById('kpis').innerHTML = [
    ['Best Score', st.best_score != null ? Number(st.best_score).toFixed(4) : '-', st.best_ref || ''],
    ['Budget', `${st.evals_used} / ${st.budget}`, `${st.evals_remaining} remaining`],
    ['Valid', st.valid_count, 'graded'],
    ['Failed', st.failed_count, `${st.rejected_count} pre-flight rejected`],
  ].map(([l, v, sub]) => `<div class="card"><div class="kpi-label">${esc(l)}</div><div class="kpi-val">${esc(v)}</div><div class="muted" style="font-size:12px">${esc(sub)}</div></div>`).join('');

  if (followBest && runData.trials.length) {
    selectedRef = st.best_ref || runData.trials[runData.trials.length - 1].id;
  }
  renderTable();
  renderCurve();
  renderDag();
  if (selectedRef) await selectTrial(selectedRef, followBest);
  else renderDetail();
}

function renderTable() {
  const bestRef = runData.status.best_ref;
  const rows = [...runData.trials].reverse().map(t => {
    const cls = `trial-row ${t.id === selectedRef ? 'selected' : ''}`;
    const sc = t.valid && t.score != null ? Number(t.score).toFixed(4) : '<span class="bad">FAIL</span>';
    const d = t.delta_vs_parent != null ? (t.delta_vs_parent >= 0 ? '+' : '') + Number(t.delta_vs_parent).toFixed(4) : '-';
    const par = (t.parents || []).join(',') || 'root';
    const star = t.id === bestRef ? ' ★' : '';
    return `<tr class="${cls}" data-ref="${esc(t.id)}"><td>${esc(t.id)}${star}</td><td class="muted">${esc(par)}</td><td>${sc}</td><td class="muted">${esc(d)}</td><td class="muted">${Number(t.elapsed_s || 0).toFixed(1)}s</td><td>${esc((t.hypothesis || t.error || '').slice(0, 72))}</td></tr>`;
  }).join('');
  const body = document.getElementById('trialBody');
  body.innerHTML = rows || '<tr><td colspan="6" class="muted">No trials yet.</td></tr>';
  body.querySelectorAll('tr.trial-row').forEach(tr => tr.onclick = () => selectTrial(tr.dataset.ref));
}

function renderCurve() {
  const svg = document.getElementById('curveSvg');
  const valid = runData.trials.filter(t => t.valid && t.score != null);
  if (!valid.length) { svg.innerHTML = '<text x="20" y="30" fill="#8b949e">No valid trials yet</text>'; return; }
  const W = 600, H = 240, pad = 38;
  const scores = valid.map(t => t.score);
  let lo = Math.min(...scores), hi = Math.max(...scores);
  if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
  const x = i => pad + (valid.length === 1 ? (W - 2*pad)/2 : i * (W - 2*pad) / (valid.length - 1));
  const y = v => H - pad - ((v - lo) / (hi - lo)) * (H - 2*pad);
  const dir = runData.status.direction;
  let bestSoFar = null;
  const bestPts = valid.map((t, i) => {
    if (bestSoFar === null || (dir === 'maximize' ? t.score > bestSoFar : t.score < bestSoFar)) bestSoFar = t.score;
    return `${x(i).toFixed(1)},${y(bestSoFar).toFixed(1)}`;
  }).join(' ');
  const dots = valid.map((t, i) => {
    const isSel = t.id === selectedRef, isBest = t.id === runData.status.best_ref;
    const fill = isBest ? '#3fb950' : (isSel ? '#58a6ff' : '#8b949e');
    return `<circle cx="${x(i).toFixed(1)}" cy="${y(t.score).toFixed(1)}" r="${isSel || isBest ? 5.5 : 4}" fill="${fill}" style="cursor:pointer" onclick="selectTrial('${esc(t.id)}')"><title>${esc(t.id)}: ${t.score.toFixed(4)}</title></circle>`;
  }).join('');
  svg.innerHTML = `
    <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${H-pad}" stroke="#30363d"/>
    <line x1="${pad}" y1="${H-pad}" x2="${W-pad}" y2="${H-pad}" stroke="#30363d"/>
    <text x="6" y="${pad+4}" fill="#8b949e" font-size="11">${hi.toFixed(2)}</text>
    <text x="6" y="${H-pad}" fill="#8b949e" font-size="11">${lo.toFixed(2)}</text>
    <polyline fill="none" stroke="#3fb950" stroke-width="2" points="${bestPts}"/>
    ${dots}`;
}

function renderDag() {
  const svg = document.getElementById('dagSvg');
  const nodes = (runData.lineage && runData.lineage.nodes) || [];
  const edges = (runData.lineage && runData.lineage.edges) || [];
  if (!nodes.length) { svg.innerHTML = '<text x="20" y="30" fill="#8b949e">No lineage yet</text>'; return; }
  const depth = {};
  nodes.forEach(n => {
    const ps = (n.parents || []).filter(p => p in depth);
    depth[n.id] = ps.length ? Math.max(...ps.map(p => depth[p])) + 1 : 0;
  });
  const cols = {};
  nodes.forEach(n => { (cols[depth[n.id]] = cols[depth[n.id]] || []).push(n); });
  const maxD = Math.max(1, ...Object.keys(cols).map(Number));
  const W = 600, H = 240, pad = 34;
  const pos = {};
  Object.entries(cols).forEach(([d, arr]) => {
    const cx = pad + (Number(d) / maxD) * (W - 2*pad);
    arr.forEach((n, idx) => {
      const cy = pad + ((idx + 1) / (arr.length + 1)) * (H - 2*pad);
      pos[n.id] = [cx, cy];
    });
  });
  const eSvg = edges.filter(e => pos[e.parent] && pos[e.child]).map(e => {
    const [x1,y1] = pos[e.parent], [x2,y2] = pos[e.child];
    return `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#30363d" stroke-width="1.5"/>`;
  }).join('');
  const nSvg = nodes.map(n => {
    const [cx, cy] = pos[n.id];
    const isBest = n.id === runData.status.best_ref, isSel = n.id === selectedRef;
    const fill = isBest ? '#3fb950' : (isSel ? '#58a6ff' : '#21262d');
    const stroke = isSel ? '#e6edf3' : '#58a6ff';
    return `<g style="cursor:pointer" onclick="selectTrial('${esc(n.id)}')">
      <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="10" fill="${fill}" stroke="${stroke}" stroke-width="${isSel?2:1.2}"/>
      <text x="${cx.toFixed(1)}" y="${(cy-14).toFixed(1)}" text-anchor="middle" fill="#c9d1d9" font-size="10">${esc(n.id)}</text>
      <title>${esc(n.id)}: ${n.score != null ? n.score.toFixed(4) : 'FAIL'} — ${esc(n.hypothesis)}</title>
    </g>`;
  }).join('');
  svg.innerHTML = eSvg + nSvg;
}

async function selectTrial(ref, follow = false) {
  followBest = follow;
  selectedRef = ref;
  renderTable(); renderCurve(); renderDag();
  const run = currentRun;
  const detail = await fetchJson(`/api/run/${encodeURIComponent(run)}/trial/${encodeURIComponent(ref)}`);
  if (run !== currentRun || selectedRef !== ref) return;
  trialDetail = detail;
  renderDetail();
}

function renderDetail() {
  const title = document.getElementById('detailTitle');
  const pre = document.getElementById('detailPre');
  const media = document.getElementById('media');
  const previews = trialDetail?.renders || [];
  const showMedia = activeTab === 'renders' && previews.length > 0;
  pre.hidden = showMedia;
  media.hidden = !showMedia;
  if (!showMedia) media.querySelectorAll('video').forEach(video => video.pause());
  if (activeTab === 'notes') {
    const notes = (runData && runData.notes) || [];
    title.textContent = 'Research notes';
    pre.textContent = [runData?.notebook, ...notes.map(n =>
      `[${n.timestamp}] (${n.author})${n.ref ? ' ['+n.ref+']' : ''}: ${n.message}`
    )].filter(Boolean).join('\n') || 'No notes recorded yet.';
    return;
  }
  if (!trialDetail) { title.textContent = 'Select a trial'; pre.textContent = 'No trial selected.'; return; }
  const t = trialDetail.trial;
  title.textContent = `${t.id} · score=${t.score != null ? t.score.toFixed(4) : 'FAIL'} · parents=${(t.parents||[]).join(',') || 'root'} · ${t.hypothesis || ''}`;
  if (activeTab === 'renders') {
    if (!previews.length) {
      pre.textContent = `No previews yet. If supported, run:\n${trialDetail.render_command}`;
      return;
    }
    // Keep playing videos intact across dashboard polling.
    const key = JSON.stringify(previews);
    if (media.dataset.key === key) return;
    media.dataset.key = key;
    media.innerHTML = previews.map(({label, type, url}) => {
      const content = type.startsWith('video/')
        ? `<video controls preload="metadata" src="${esc(url)}" aria-label="${esc(label)}"></video>`
        : `<a href="${esc(url)}" target="_blank" rel="noopener"><img src="${esc(url)}" alt="${esc(label)}"></a>`;
      return `<figure><figcaption>${esc(label)}</figcaption>${content}</figure>`;
    }).join('');
  }
  else if (activeTab === 'metrics') pre.textContent = JSON.stringify(t, null, 2);
  else if (activeTab === 'diff') pre.textContent = trialDetail.diff || '(empty diff)';
  else if (activeTab === 'artifact') pre.textContent = trialDetail.artifact || '(empty artifact)';
}

loadRuns();
setInterval(loadRun, 3000);
</script>
</body>
</html>
"""


def make_handler(root: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _resolve_run(self, run_id: str) -> Path | None:
            for item in discover_runs(root):
                if item["id"] == run_id:
                    return Path(item["path"])
            return None

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, _HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/runs":
                self._json(discover_runs(root))
                return
            parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/") if p]
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "run":
                rdir = self._resolve_run(parts[2])
                if rdir is None:
                    self._json({"error": "run not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._json(read_run_payload(rdir))
                return
            if len(parts) in (5, 7) and parts[:2] == ["api", "run"] and parts[3] == "trial":
                rdir = self._resolve_run(parts[2])
                if rdir is None:
                    self._json({"error": "run not found"}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    if len(parts) == 5:
                        self._json(read_trial_payload(rdir, parts[4]))
                        return
                    arc = Archive(rdir)
                    directory = arc.trials_dir / arc.resolve_ref(parts[4]) / "renders"
                    if parts[5] != "media" or parts[6] not in read_renders(directory).values():
                        raise LookupError("preview not found")
                    path = directory / parts[6]
                    with path.open("rb") as stream:
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", MEDIA_TYPES[path.suffix.lower()])
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("Content-Length", str(path.stat().st_size))
                        self.end_headers()
                        shutil.copyfileobj(stream, self.wfile)
                except (LookupError, FileNotFoundError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                return
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


def serve_ui(
    path: str | Path = "runs",
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    root = Path(path).resolve()
    server = ThreadingHTTPServer((host, port), make_handler(root))
    url = f"http://{host}:{port}"
    print(f"Serving autoresearch UI for {root} at {url} (Ctrl-C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
