/* 轮胎硫化台 · 温压曲线（TC02 曲线屏：试档批正式徽不亮） */
(function () {
  const api = "/api/curves";
  const title = "温压曲线";
  let board = null;

  function renderBanner() {
    const box = document.getElementById("tc02-curve-banner");
    if (!box || !board) return;
    const s = board.surfaces.curve_screen;
    if (s.locked) {
      box.innerHTML =
        TC.chip("🔒 试档锁", "lock") +
        `<span class="badge-dim">${TC.chip("正式徽（不亮）", "formal")}</span>` +
        TC.chip("BATC-02 正式曲线段写口已封", "red") +
        `<span class="muted">${TC.esc(s.reason)}</span>`;
    } else {
      box.innerHTML = TC.chip("正式徽可亮", "formal") +
        `<span class="muted">${TC.esc(s.reason || "")}</span>`;
    }
  }

  function renderCurveTable(rows) {
    const el = document.getElementById("data-table");
    const views = {};
    (board?.curves || []).forEach((c) => { views[c.id] = c; });
    if (!rows || !rows.length) { el.innerHTML = '<p class="muted">暂无数据</p>'; return; }
    const head = ["id", "curve_no", "batch_no", "peak_c", "曲线状态", "正式徽", "试档锁", "note", "详情"];
    let html = "<table class='tc02-table'><thead><tr>" + head.map((k) => `<th>${k}</th>`).join("") + "</tr></thead><tbody>";
    rows.forEach((r) => {
      const v = views[r.id] || {};
      const isFormal = r.status === "正式";
      const locked = !!v.batch_locked;
      // 关键：试档批即便曲线 status=正式，正式徽也不得点亮
      const formalBadge = isFormal
        ? (locked
            ? `<span class="badge-dim" title="试档批未抬正式，正式徽不亮">${TC.chip("正式", "formal")}</span>`
            : TC.chip("● 正式", "formal"))
        : TC.esc(r.status ?? "");
      const lockBadge = locked ? TC.chip("🔒 试档锁", "lock") : '<span class="muted">—</span>';
      html += `<tr class='tc02-row' data-curve-id='${TC.esc(r.id)}' style="cursor:pointer">` +
        `<td>${TC.esc(r.id)}</td>` +
        `<td><strong>${TC.esc(r.curve_no)}</strong></td>` +
        `<td>${TC.esc(r.batch_no)}</td>` +
        `<td>${TC.esc(r.peak_c ?? "")}</td>` +
        `<td>${TC.esc(r.status ?? "")}</td>` +
        `<td>${formalBadge}</td>` +
        `<td>${lockBadge}</td>` +
        `<td>${TC.esc(r.note ?? "")}</td>` +
        `<td><button type='button' class='btn-mini' data-act='curve-detail' data-id='${TC.esc(r.id)}'>详情</button></td>` +
        "</tr>";
    });
    html += "</tbody></table>";
    el.innerHTML = html;
    el.querySelectorAll("button[data-act='curve-detail']").forEach((btn) => {
      btn.onclick = (e) => { e.stopPropagation(); renderCurveDetail(Number(btn.dataset.id)); };
    });
    el.querySelectorAll("tr.tc02-row").forEach((tr) => {
      tr.onclick = () => renderCurveDetail(Number(tr.dataset.curveId));
    });
  }

  function renderCurveDetail(curveId) {
    const box = document.getElementById("curve-detail");
    if (!box || !board) return;
    const c = (board.curves || []).find((x) => x.id === curveId);
    if (!c) { box.textContent = "未找到曲线 " + curveId; return; }
    const edges = (board.edges || []).filter((e) => e.curve_id === curveId);
    const viols = (board.reconciliation?.violations || []).filter((v) => v.batch_no === c.batch_no);
    let html = `<div class="tc02-detail-head">曲线详情 · <strong>${TC.esc(c.curve_no)}</strong> ` +
      (c.formal_badge_lit ? TC.chip("● 正式徽亮", "formal") : (c.status === "正式" ? `<span class="badge-dim">${TC.chip("正式徽不亮", "formal")}</span>` : TC.chip(TC.esc(c.status || ""), "warn"))) +
      (c.batch_locked ? " " + TC.chip("🔒 试档锁", "lock") : "") + `</div>`;
    html += `<p>批 ${TC.esc(c.batch_no)} 当前状态=<strong>${TC.esc(c.batch_status || "无批册")}</strong>` +
      `；峰值 ${TC.esc(c.peak_c)}℃；写口演员 ${TC.esc(c.actor || "")}；更新 ${TC.esc(c.updated_at || "")}</p>`;
    html += `<p>峰值挂靠边（${edges.length}）：` +
      (edges.length
        ? edges.map((e) => `${TC.esc(e.edge_no)}[${TC.esc(e.edge_kind)}/${TC.esc(e.track)}/绑批=${TC.esc(e.batch_no)}]`).join("；")
        : "无（正式曲线缺边即为对账违例）") + `</p>`;
    if (viols.length) {
      html += "<div class='tc02-viols'><strong>跨表对账红项：</strong><ul>" +
        viols.map((v) => `<li>${TC.chip(v.code, "red")} ${TC.esc(v.message)}</li>`).join("") + "</ul></div>";
    } else {
      html += `<p>${TC.chip("主行↔边↔批账实一致", "ok")}</p>`;
    }
    if (c.batch_locked) html += `<p class="tc02-reason">${TC.esc((board.surfaces.curve_screen.reason || ""))}</p>`;
    box.innerHTML = html;
  }

  async function refreshBoard() {
    board = await TC.tc02Board("BATC-02");
    renderBanner();
    return board;
  }

  async function refresh() {
    const rows = await TC.get(api);
    renderCurveTable(rows.items || []);
    const sum = await TC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    try { await refreshBoard(); }
    catch (e) { TC.flash("试档锁联查板加载失败：" + (e.message || e), true); }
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
