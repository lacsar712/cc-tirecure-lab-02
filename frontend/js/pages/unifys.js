/* 轮胎硫化台 · 均匀性测 */
(function () {
  const api = "/api/unifys";
  const title = "均匀性测";
  async function refreshChainStrip() {
    try {
      const b = await TC.tc02Board("BATC-02");
      const el = document.getElementById("tc02-chain-strip");
      if (!el) return;
      const d = b.downstream || {};
      el.innerHTML =
        (b.focus.locked ? TC.chip("🔒 试档锁 BATC-02", "lock") : TC.chip("BATC-02 放行", "ok")) +
        TC.chip("均匀性测预挂 " + (d.unifys_for_focus ?? 0) + " 条", d.unifys_for_focus ? "warn" : "ok") +
        `<span class="muted">${TC.esc(d.note || "试硫批开正式曲线被拒，本席不预挂。")}</span>`;
    } catch (_) { /* 条带为辅助面，不阻断本席台账 */ }
  }
  async function refresh() {
    const rows = await TC.get(api);
    TC.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await TC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await refreshChainStrip();
  }
  function bind() {
    TC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TC.flash(e, true));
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
