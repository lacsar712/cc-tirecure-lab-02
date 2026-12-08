/* 轮胎硫化台 · 硫变仪读点（TC02 硫变排队栏：试档曲线不得假绿可记 Tc90） */
(function () {
  const api = "/api/rheos";
  const title = "硫变仪读点";

  function renderQueue(board) {
    const box = document.getElementById("tc02-queue");
    if (!box || !board) return;
    const q = board.rheo_queue || [];
    if (!q.length) { box.innerHTML = '<p class="muted">待测栏为空</p>'; return; }
    const head = ["批号", "批态", "资格判定", "Tc90 口径", "依据"];
    let html = "<table class='tc02-table queue-table'><thead><tr>" +
      head.map((k) => `<th>${k}</th>`).join("") + "</tr></thead><tbody>";
    q.forEach((it) => {
      const tone = it.tone === "red" ? "red" : it.tone === "green" ? "green"
        : it.tone === "ok" ? "ok" : "warn";
      const verdict = it.tone === "red"
        ? TC.chip("🔒 试档锁 · 不可记 Tc90", "red")
        : it.tone === "green"
          ? TC.chip("可记 Tc90", "green")
          : it.tone === "ok"
            ? TC.chip(TC.esc(it.label || "已记"), "ok")
            : TC.chip(TC.esc(it.label || "挂起"), "warn");
      const tc90 = it.rheo_recorded ? TC.esc(it.tc90_s + " s") : (it.curve_no ? "正式曲线 " + TC.esc(it.curve_no) : "—");
      html += `<tr class='queue-row queue-${it.tone}'>` +
        `<td><strong>${TC.esc(it.batch_no)}</strong></td>` +
        `<td>${TC.esc(it.batch_status || "无批册")}${it.lock_label ? " " + TC.chip(it.lock_label, "lock") : ""}</td>` +
        `<td>${verdict}</td>` +
        `<td>${tc90}</td>` +
        `<td class='muted'>${TC.esc(it.reason || "")}</td>` +
        "</tr>";
    });
    html += "</tbody></table>";
    box.innerHTML = html;

    const recon = document.getElementById("tc02-recon");
    if (recon && board.reconciliation) {
      const r = board.reconciliation;
      const c = r.counts || {};
      const lockSurface = board.surfaces && board.surfaces.rheo_queue;
      recon.innerHTML =
        "跨表联查：" +
        TC.chip(r.ok ? "账实一致" : `存在 ${r.violations.length} 项违例`, r.ok ? "ok" : "red") +
        ` <span class="muted">批册 ${c.cure_batch ?? 0} · 曲线主行 ${c.press_curve_main ?? 0}` +
        `（正式 ${c.formal_main ?? 0}）· 峰值边 ${c.press_curve_edge ?? 0}</span>` +
        (lockSurface ? `<br/>硫变栏同源锁态：${lockSurface.locked ? TC.chip("BATC-02 试档锁", "lock") : TC.chip("BATC-02 放行", "ok")}` : "");
    }
  }

  async function refreshBoard() {
    const board = await TC.tc02Board("BATC-02");
    renderQueue(board);
    return board;
  }

  async function refresh() {
    const rows = await TC.get(api);
    TC.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await TC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    try { await refreshBoard(); }
    catch (e) { TC.flash("硫变待测栏联查失败：" + (e.message || e), true); }
  }
  function bind() {
    TC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TC.flash(e, true));
    const tb = document.getElementById("btn-tc02-refresh");
    if (tb) tb.onclick = () => refreshBoard().catch((e) => TC.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await TC.post(api, body);
        TC.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { TC.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await TC.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        TC.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { TC.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await TC.boot(title); await refresh(); }
      catch (e) { TC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
