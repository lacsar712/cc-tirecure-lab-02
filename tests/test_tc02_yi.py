# -*- coding: utf-8 -*-
"""TC02 · 乙路红测（tests/test_tc02_yi.py）。

题面乙路关切的是**硫变排队栏的影子对账假绿**：若对账只看曲线主行 status=正式，
就会把仍处试硫档的 BATC-02 影子/偷落曲线误标成「可记 Tc90」的假绿。
假绿分属三处：硫化批册、温压曲线屏、硫变排队栏；只改批册状态机救不齐三红，
硫变读点台必须用同一把试档锁独立重算排队口径。

本文件在修复前必须先红：当前没有 pending_queue / lock_board / tc02 模块，
硫变页只有裸 rheometer_point 表，不存在待测栏资格判定。
"""
from __future__ import annotations

from db import connect, now_iso

BATCH_NO = "BATC-02"


def _plant_shadow_trial_curve(curve_no: str = "CURV-TC02-YI-SHADOW") -> int:
    """植入乙路失败场景的数据形状：影子对账可见一条 status=正式 的试档曲线票，
    但其批 BATC-02 仍是试硫。朴素（只认曲线状态）对账会把它判成可记 Tc90 假绿。"""
    ts = now_iso()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO press_curve(curve_no, batch_no, peak_c, status, note, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (curve_no, BATCH_NO, 165.0, "正式", "影子轨试档曲线票（对账陷阱）", "shadow", ts, ts),
        )
        main_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO press_curve_edge(edge_no, curve_id, curve_no, batch_no, edge_kind, seq, "
            "peak_c, track, status, note, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("EDGE-" + curve_no + "-PEAK", main_id, curve_no, BATCH_NO, "peak", 1,
             165.0, "trial-shadow", "试硫", "影子峰值边绑试档键", "shadow", ts, ts),
        )
        conn.commit()
    return main_id


def _queue_item(queue: list[dict], batch_no: str = BATCH_NO) -> dict:
    hits = [q for q in queue if q.get("batch_no") == batch_no]
    assert hits, f"排队栏缺少 {batch_no}：{queue}"
    return hits[0]


def test_yi_rheo_queue_must_not_false_green_trial_curve(tc02_env):
    _plant_shadow_trial_curve()
    from services import tc02

    queue = tc02.rheo_queue()
    item = _queue_item(queue)
    # 关键断言：尽管曲线主行是「正式」，试档批不得获得 Tc90 可记资格
    assert item["locked"] is True, item
    assert item["eligible_tc90"] is False, item
    assert item["tone"] == "red", item
    assert item["lock_label"] == "试档锁"
    assert "不可记" in item["label"] or "试档锁" in item["label"], item
    assert item["curve_status"] == "正式"  # 陷阱确实存在，证明断言不是空转
    # 整条排队栏里 BATC-02 永远不得出现 green/可记
    assert not [
        q for q in queue
        if q["batch_no"] == BATCH_NO and (q.get("eligible_tc90") or q.get("tone") == "green")
    ]


def test_yi_rheos_service_owns_queue_not_just_batch_state(tc02_env):
    """半修防线：硫变读点台自己的 pending_queue 必须跨表 join 批状态，
    不能只靠批册页改状态机。"""
    _plant_shadow_trial_curve()
    from services import rheos_svc

    queue = rheos_svc.pending_queue()
    item = _queue_item(queue)
    assert item["locked"] is True
    assert item["eligible_tc90"] is False
    assert item["tone"] == "red"
    assert "试硫" in item["reason"]


def test_yi_http_lock_board_queue_and_three_surfaces_同源(tc02_http):
    _plant_shadow_trial_curve()
    st, board = tc02_http["call"]("GET", "/api/gate/tc02-lock")
    assert st == 200, board
    assert board["focus"]["batch_no"] == BATCH_NO
    assert board["focus"]["locked"] is True

    item = _queue_item(board["rheo_queue"])
    assert item["eligible_tc90"] is False and item["tone"] == "red"

    surfaces = board["surfaces"]
    assert set(surfaces) >= {"batch_roster", "curve_screen", "rheo_queue"}
    for name, surf in surfaces.items():
        if surf.get("batch_no") == BATCH_NO:
            assert surf["locked"] is True, (name, surf)
            assert surf["lock_label"] == "试档锁", (name, surf)
    # 温压曲线屏上那条影子正式徽不得点亮
    curve_view = next(c for c in board["curves"] if c["batch_no"] == BATCH_NO)
    assert curve_view["status"] == "正式"
    assert curve_view["batch_locked"] is True
    assert curve_view["formal_badge_lit"] is False
    assert curve_view["lock_label"] == "试档锁"


def test_yi_reconciliation_flags_shadow_track_not_parallel_formal_write(tc02_env):
    """乙路边界：影子轨数据只能被对账判违例/隔离，绝不允许在正式台账并写一条正式轨。"""
    _plant_shadow_trial_curve()
    from services import tc02

    rep = tc02.reconcile()
    codes = {v.get("code") for v in rep["violations"]}
    assert "formal_main_bound_trial_batch" in codes
    assert "edge_bound_trial_key" in codes
    # 正式台账里那条是被植入的腐败行；系统修复动作本身不得新增任何双写
    assert tc02.create_curve_segment  # 写口存在且受门闩约束（甲路裁决）
    with __import__("pytest").raises(tc02.TrialLockError):
        tc02.create_curve_segment(
            {"curve_no": "CURV-TC02-YI-NEW", "batch_no": BATCH_NO,
             "peak_c": 160.0, "status": "正式", "note": "再开仍须拒"},
            "dispatcher",
        )
    assert tc02_env["count"](
        "press_curve", "WHERE batch_no=?", (BATCH_NO,)
    ) == 1  # 只有植入的那条影子主行，没有新增并写


def test_yi_after_promotion_rheo_reads_formal_curve_set_and_greens(tc02_env):
    """升正切换：BATC-02 抬为正式 + 合法正式曲线段后，硫变排队栏改读正式曲线集合，
    此时才允许亮「可记 Tc90」绿；记点后转为已记。"""
    from services import batches_svc, curves_svc, rheos_svc

    row = tc02_env["batch_row"]()
    batches_svc.update_status(row["id"], "正式", "dispatcher")
    curves_svc.create_item(
        {"curve_no": "CURV-TC02-YI-PROMOTED", "batch_no": BATCH_NO,
         "peak_c": 162.0, "status": "正式", "note": "升正后正式曲线"},
        "dispatcher",
    )

    queue = rheos_svc.pending_queue()
    item = _queue_item(queue)
    assert item["locked"] is False, item
    assert item["formal_curve_present"] is True
    assert item["eligible_tc90"] is True, item
    assert item["tone"] == "green"
    assert "Tc90" in item["label"]

    rheos_svc.create_item(
        {"rheo_no": "RHEO-TC02-YI-1", "batch_no": BATCH_NO,
         "tc90_s": 128.4, "status": "正式", "note": "Tc90 读点"},
        "dispatcher",
    )
    item2 = _queue_item(rheos_svc.pending_queue())
    assert item2["rheo_recorded"] is True
    assert item2["eligible_tc90"] is False
    assert item2["tone"] in {"ok", "recorded"}
