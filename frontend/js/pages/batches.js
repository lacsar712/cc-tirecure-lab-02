/* 轮胎硫化台 · 硫化批（TC02 试档锁批册席） */
(function () {
  const api = "/api/batches";
  const title = "硫化批";
  let board = null;

  function lockByBatch() {
    const m = {};
    (board?.batches || []).forEach((b) => { m[b.batch_no] = b; });
    if (board?.focus) m[board.focus.batch_no] = board.focus;
    return m;
  }

  function renderBanner() {
    const box = document.getElementById("tc02-lock-banner");
    if (!box || !board) return;
    const f = board.focus;
    if (f.locked) {
      box.innerHTML =
        TC.chip("🔒 " + (f.lock_label || "试档锁"), "lock") +
        TC.chip("批态：" + TC.esc(f.status || "未知"), "warn") +
        TC.chip("正式曲线写口：拒写（主行+峰值边同事务）", "red") +
        `<span class="muted">${TC.esc(f.reason)}</span>`;
    } else {
      box.innerHTML =
        TC.chip("未锁定", "ok") +
        TC.chip("批态：" + TC.esc(f.status || "未知"), "ok") +
        `<span class="muted">${TC.esc(f.reason || "")}</span>`;
    }
  }

  function renderBatchTable(rows) {
    const el = document.getElementById("data-table");
    const locks = lockByBatch();
    if (!rows || !rows.length) { el.innerHTML = '<p class="muted">暂无数据</p>'; return; }
    const head = ["id", "batch_no", "mold_lot", "charge_pcs", "status", "试档锁", "note", "操作"];
    let html = "<table class='tc02-table'><thead><tr>" + head.map((k) => `<th>${k}</th>`).join("") + "</tr></thead><tbody>";
    rows.forEach((r) => {
      const lk = locks[r.batch_no] || {};
      const locked = !!lk.locked;
      const badge = locked
        ? TC.chip("🔒 试档锁", "lock")
        : TC.chip("放行", "ok");
      html += "<tr data-batch-id='" + TC.esc(r.id) + "' data-batch-no='" + TC.esc(r.batch_no) + "' class='tc02-row'>" +
        `<td>${TC.esc(r.id)}</td>` +
        `<td><strong>${TC.esc(r.batch_no)}</strong></td>` +
        `<td>${TC.esc(r.mold_lot ?? "")}</td>` +
        `<td>${TC.esc(r.charge_pcs ?? "")}</td>` +
        `<td>${TC.esc(r.status ?? "")}</td>` +
        `<td>${badge}</td>` +
        `<td>${TC.esc(r.note ?? "")}</td>` +
        `<td class='row-actions'>` +
          `<button type='button' class='btn-mini' data-act='detail' data-batch-no='${TC.esc(r.batch_no)}'>详情</button> ` +
          `<button type='button' class='btn-mini btn-danger' data-write-only data-act='open-formal' data-batch-no='${TC.esc(r.batch_no)}'>开正式曲线</button>` +
        `</td></tr>`;
    });
    html += "</tbody></table>";
    el.innerHTML = html;
    TC.syncWriteRole();
    el.querySelectorAll("button[data-act='detail']").forEach((btn) => {
      btn.onclick = () => renderDetail(btn.dataset.batchNo);
    });
    el.querySelectorAll("button[data-act='open-formal']").forEach((btn) => {
      btn.onclick = () => openFormalCurve(btn.dataset.batchNo, btn);
    });
  }

  function renderDetail(batchNo) {
    const box = document.getElementById("tc02-batch-detail");
    if (!box || !board) return;
    const f = board.focus_batch === batchNo ? board.focus : (lockByBatch()[batchNo] || {});
    const q = (board.rheo_queue || []).find((x) => x.batch_no === batchNo);
    const curves = (board.curves || []).filter((c) => c.batch_no === batchNo);
    const rej = (f.recent_rejections || []);
    let html = `<div class="tc02-detail-head">批详情 · <strong>${TC.esc(batchNo)}</strong> ` +
      (f.locked ? TC.chip("🔒 试档锁", "lock") : TC.chip("未锁定", "ok")) +
      ` <span class="muted">批态=${TC.esc(f.status || "无")}${f.id ? " · id=" + f.id : ""}</span></div>`;
    html += `<p class="tc02-reason">${TC.esc(f.reason || "（无锁态信息）")}</p>`;
    if (q) {
      html += `<p>硫变排队栏：${TC.chip(q.label || q.tone, q.tone === "red" ? "red" : q.tone === "green" ? "green" : q.tone === "ok" ? "ok" : "warn")} ` +
        `<span class="muted">${TC.esc(q.reason || "")}</span></p>`;
    }
    html += `<p>关联曲线段（${curves.length}）：` +
      (curves.length
        ? curves.map((c) => `${TC.esc(c.curve_no)}[${TC.esc(c.status)}${c.batch_locked ? "/试档锁" : ""}${c.formal_badge_lit ? "/正式徽亮" : ""}]`).join("；")
        : "无") + `</p>`;
    if (rej.length) {
      html += "<div><strong>最近试档拒写留痕：</strong><ul class='tc02-rej'>" +
        rej.slice(0, 5).map((r) => `<li><span class="muted">${TC.esc(r.created_at || "")}</span> ${TC.esc(r.actor || "")}：${TC.esc(r.detail || "")}</li>`).join("") +
        "</ul></div>";
    } else if (f.locked) {
      html += "<p class='muted'>本会话尚无拒写留痕；可点该行「开正式曲线」复现，写口将同事务拒写。</p>";
    }
    box.innerHTML = html;
  }

  async function openFormalCurve(batchNo, btn) {
    if (btn) btn.disabled = true;
    try {
      const body = {
        curve_no: "CURV-UI-" + Date.now().toString(36).toUpperCase(),
        batch_no: batchNo,
        peak_c: 165.0,
        status: "正式",
        note: "硫化批席对试硫批点开正式曲线（TC02 复现）"
      };
      const out = await TC.post("/api/curves", body);
      TC.flash(`正式曲线已写入 ${out.item?.curve_no || ""}（${batchNo}）`, false);
      await refresh();
      renderDetail(batchNo);
    } catch (ex) {
      // 试档锁拒因必须落在批详情，并以红条提示
      TC.flash(ex.message || String(ex), true);
      await refresh();
      renderDetail(batchNo);
      const box = document.getElementById("tc02-batch-detail");
      if (box) {
        const warn = document.createElement("p");
        warn.className = "tc02-reject-line";
        warn.innerHTML = TC.chip("拒因 " + (ex.code || "TC02_TRIAL_LOCK"), "red") + " " + TC.esc(ex.message || "");
        box.prepend(warn);
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function refreshBoard() {
    board = await TC.tc02Board("BATC-02");
    renderBanner();
    return board;
  }

  async function refresh() {
    const rows = await TC.get(api);
    renderBatchTable(rows.items || []);
    const sum = await TC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    try {
      await refreshBoard();
      renderDetail("BATC-02");
    } catch (e) { TC.flash("试档锁联查板加载失败：" + (e.message || e), true); }
  }

  function bind() {
    TC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TC.flash(e, true));
    const tb = document.getElementById("btn-tc02-refresh");
    if (tb) tb.onclick = () => refreshBoard().then(() => renderDetail("BATC-02")).catch((e) => TC.flash(e, true));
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
