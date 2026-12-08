# -*- coding: utf-8 -*-
"""TC02 · 甲路红测（tests/test_tc02_jia.py）。

题面：试档硫化批 BATC-02 还没抬正式，工艺却偷落了可进签发链的正式曲线段。
甲路正确性择边：**试硫态下，正式曲线段写口在同一事务内拒写「曲线主行 + 峰值挂靠边」**，
主表与边表都不得落账；若腐败态已经存在（主行已在、批仍试硫、边表仍绑试档键），
跨表联查必须把它判为违例并在批详情给出试档拒因；BATC-02 始终保持「试硫」。

本文件在修复前必须先红：当前写口无门闩、无曲线段边表、无 TC02 联查模块。
"""
from __future__ import annotations

import threading

import pytest

from db import connect, now_iso

BATCH_NO = "BATC-02"

FORMAL_OPEN_BODY = {
    "curve_no": "CURV-TC02-JIA-1",
    "batch_no": BATCH_NO,
    "peak_c": 168.0,
    "status": "正式",
    "note": "甲路复现：试硫批偷开正式曲线",
}


def _plant_rogue_formal_segment(curve_no: str = "CURV-TC02-ROGUE-JIA") -> int:
    """复现题面前提的腐败账：正式曲线主行已偷落，峰值挂靠边仍绑试档键 BATC-02。"""
    ts = now_iso()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO press_curve(curve_no, batch_no, peak_c, status, note, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (curve_no, BATCH_NO, 166.5, "正式", "偷落正式曲线段", "rogue", ts, ts),
        )
        main_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO press_curve_edge(edge_no, curve_id, curve_no, batch_no, edge_kind, seq, "
            "peak_c, track, status, note, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("EDGE-" + curve_no + "-PEAK", main_id, curve_no, BATCH_NO, "peak", 1,
             166.5, "formal", "正式", "峰值挂靠边仍绑试档键", "rogue", ts, ts),
        )
        conn.commit()
    return main_id


def test_jia_write_port_refuses_formal_curve_while_batch_trial(tc02_env):
    """最直接的挂红：现有写口对试硫批的正式曲线请求必须抛错且零落账。"""
    from services import curves_svc

    before_main = tc02_env["count"](
        "press_curve", "WHERE batch_no=?", (BATCH_NO,)
    )
    with pytest.raises(ValueError) as exc:
        curves_svc.create_item(dict(FORMAL_OPEN_BODY), "dispatcher")
    msg = str(exc.value)
    assert "试档锁" in msg or "试硫" in msg, f"拒因必须点明试档/试硫：{msg}"
    assert "正式曲线" in msg, f"拒因必须点明正式曲线段写口：{msg}"
    assert tc02_env["count"](
        "press_curve", "WHERE batch_no=?", (BATCH_NO,)
    ) == before_main == 0
    assert tc02_env["count"](
        "press_curve_edge", "WHERE batch_no=?", (BATCH_NO,)
    ) == 0
    row = tc02_env["batch_row"]()
    assert row is not None and row["status"] == "试硫"  # 试硫未抬


def test_jia_rejection_is_same_transaction_main_and_peak_edge(tc02_env):
    """甲路契约：拒写异常是 TC02 试档锁异常，主行与峰值边同事务皆不写。"""
    from services import curves_svc
    from services import tc02

    with pytest.raises(tc02.TrialLockError) as exc:
        curves_svc.create_item(
            {**FORMAL_OPEN_BODY, "curve_no": "CURV-TC02-JIA-2"}, "dispatcher"
        )
    err = exc.value
    assert getattr(err, "code", "") == "TC02_TRIAL_LOCK"
    assert err.batch_no == BATCH_NO
    assert err.status == "试硫"
    assert tc02_env["count"]("press_curve") == 1  # 种子里的 CURV-03
    assert tc02_env["count"](
        "press_curve", "WHERE batch_no=?", (BATCH_NO,)
    ) == 0
    assert tc02_env["count"]("press_curve_edge") == 0


def test_jia_reconcile_detects_existing_main_and_trial_bound_edge(tc02_env):
    """失败测甲：主行已在而批仍试硫、边表仍绑试档键 → 跨表联查必须挂违例红。"""
    main_id = _plant_rogue_formal_segment()
    from services import tc02

    rep = tc02.reconcile()
    assert rep["ok"] is False, rep
    codes = {v.get("code") for v in rep["violations"]}
    assert "formal_main_bound_trial_batch" in codes, codes
    assert "edge_bound_trial_key" in codes, codes
    hit = [v for v in rep["violations"] if v.get("batch_no") == BATCH_NO]
    assert hit and all(v.get("table") in {"press_curve", "press_curve_edge"} for v in hit)

    board = tc02.lock_board()
    focus = board["focus"]
    assert focus["batch_no"] == BATCH_NO
    assert focus["exists"] is True and focus["locked"] is True
    assert focus["lock_label"] == "试档锁"
    assert "试硫" in focus["reason"] and "正式曲线" in focus["reason"]
    assert focus.get("reject_code") == "TC02_TRIAL_LOCK"
    assert focus["related_curve_ids"] == [main_id] or main_id in focus.get("related_curve_ids", [])

    # 三屏同源：批册 / 曲线屏 / 硫变栏读到的是同一把锁
    surfaces = board["surfaces"]
    assert surfaces["batch_roster"]["locked"] is True
    assert surfaces["curve_screen"]["locked"] is True
    assert any(
        q["batch_no"] == BATCH_NO and q["locked"] is True
        for q in board["rheo_queue"]
    )


def test_jia_http_post_rejected_and_batch_detail_carries_reason(tc02_http):
    """HTTP 端到端：双会话台面走 /api/curves 抢开被拒；批详情带试档拒因。"""
    st, data = tc02_http["call"]("POST", "/api/curves", dict(FORMAL_OPEN_BODY))
    assert st in (400, 409), data
    assert "试档锁" in data.get("error", ""), data
    assert BATCH_NO in data.get("error", ""), data
    assert data.get("code") == "TC02_TRIAL_LOCK" or st == 409

    st, lst = tc02_http["call"]("GET", "/api/batches")
    assert st == 200, lst
    row = next(r for r in lst["items"] if r["batch_no"] == BATCH_NO)
    assert row["status"] == "试硫"  # 试硫未抬

    st, detail = tc02_http["call"]("GET", f"/api/batches/{row['id']}")
    assert st == 200, detail
    assert detail["item"]["batch_no"] == BATCH_NO
    lock = detail.get("tc02_lock") or {}
    assert lock.get("locked") is True, detail
    assert "试档锁" in lock.get("reason", ""), lock

    st, curves = tc02_http["call"]("GET", "/api/curves")
    assert st == 200
    assert not [
        c for c in curves["items"]
        if c["batch_no"] == BATCH_NO and c.get("status") == "正式"
    ], curves["items"]

    # 试档拒因要能在批详情里看到最近一次拒写留痕（审计/联查板同源）
    st, board = tc02_http["call"]("GET", "/api/gate/tc02-lock")
    assert st == 200, board
    reasons = " ".join(
        str(x.get("detail", "")) for x in board["focus"].get("recent_rejections", [])
    ) + board["focus"].get("reason", "")
    assert "试档锁" in reasons and BATCH_NO in reasons


def test_jia_observer_session_cannot_open_formal_curve(tc02_http):
    """只读账号即便绕过前端按钮，写口仍须 403。"""
    token = tc02_http["login_as"]("observer", "tirecure")
    st, data = tc02_http["call"](
        "POST", "/api/curves", {**FORMAL_OPEN_BODY, "curve_no": "CURV-TC02-JIA-OBS"},
        token=token,
    )
    assert st == 403, data
    assert tc02_http["env"]["count"](
        "press_curve", "WHERE batch_no=?", (BATCH_NO,)
    ) == 0


def test_jia_promoted_batch_allows_atomic_main_and_peak_edge(tc02_env):
    """反向锚点：BATC-02 依法抬为「正式」后，正式曲线段主行+峰值边同事务落账且对账平。"""
    from services import batches_svc, curves_svc, tc02

    row = tc02_env["batch_row"]()
    batches_svc.update_status(row["id"], "正式", "dispatcher")
    item = curves_svc.create_item(
        {**FORMAL_OPEN_BODY, "curve_no": "CURV-TC02-JIA-PROMOTED"},
        "dispatcher",
    )
    assert item["status"] == "正式" and item["batch_no"] == BATCH_NO

    with connect() as conn:
        mains = conn.execute(
            "SELECT * FROM press_curve WHERE batch_no=? AND status='正式'",
            (BATCH_NO,),
        ).fetchall()
        edges = conn.execute(
            "SELECT * FROM press_curve_edge WHERE batch_no=?", (BATCH_NO,)
        ).fetchall()
    assert len(mains) == 1
    assert len(edges) == 1
    assert edges[0]["curve_id"] == mains[0]["id"]
    assert edges[0]["edge_kind"] == "peak"
    assert edges[0]["track"] == "formal"
    assert tc02.reconcile()["ok"] is True
    assert tc02.get_batch_lock(BATCH_NO)["locked"] is False
