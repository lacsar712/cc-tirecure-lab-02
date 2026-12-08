# -*- coding: utf-8 -*-
"""TC02 · 争用红测（tests/test_tc02_race.py）。

同试硫批 BATC-02，两个独立会话（两个登录 token）并发抢开同一条正式曲线。
验收口径（题面「同批双开曲线只成一路」）：

1. 试档锁裁决在事务内、且以写锁串行化：两个并发请求都不得落正式曲线主行/峰值边，
   都拿到可辨识的试档锁拒因；BATC-02 仍为试硫；跨表联查账实一致。
2. 对照锚点：批次依法升正后，两个并发同键开曲线必须恰好一路落账
   （主行 1 + 峰值边 1），另一路收到冲突，绝不双写。

本文件在修复前必须先红：当前写口无锁无门闩，并发下两路都会插入 press_curve。
"""
from __future__ import annotations

import threading

import pytest

from db import connect

BATCH_NO = "BATC-02"
RACE_CURVE_NO = "CURV-TC02-RACE-SAME-KEY"


def _concurrent_http_posts(tc02_http, body: dict, n: int = 2):
    """两个独立会话 + Barrier 同时发 POST，返回 [(index, status, data, token)]。"""
    tokens = [tc02_http["login_as"]("dispatcher", "tirecure") for _ in range(n)]
    assert len(set(tokens)) == n, "双会话必须是两个不同 token"
    results: list[tuple[int, int, dict, str]] = []
    barrier = threading.Barrier(n)
    lock = threading.Lock()

    def worker(i: int, token: str) -> None:
        barrier.wait(timeout=10)
        st, data = tc02_http["call"](
            "POST", "/api/curves", dict(body), token=token
        )
        with lock:
            results.append((i, st, data, token))

    threads = [threading.Thread(target=worker, args=(i, tokens[i]), daemon=True)
               for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "并发请求线程超时未结束"
    return sorted(results, key=lambda x: x[0])


def _table_count(table: str, where: str = "", args=()) -> int:
    with connect() as conn:
        return conn.execute(
            f"SELECT COUNT(*) AS c FROM {table} {where}", args
        ).fetchone()["c"]


def test_race_trial_batch_double_open_both_denied_ledger_unchanged(tc02_http):
    body = {
        "curve_no": RACE_CURVE_NO,
        "batch_no": BATCH_NO,
        "peak_c": 167.2,
        "status": "正式",
        "note": "争用复现：双会话抢开试硫批正式曲线",
    }
    results = _concurrent_http_posts(tc02_http, body, n=2)

    statuses = [r[1] for r in results]
    assert all(st >= 400 for st in statuses), f"试硫批双开必须全部被拒，实际：{results}"
    for _i, st, data, _tok in results:
        assert "试档锁" in data.get("error", ""), (st, data)
        assert BATCH_NO in data.get("error", ""), (st, data)

    # 试档主表未抬
    with connect() as conn:
        batch_status = conn.execute(
            "SELECT status FROM cure_batch WHERE batch_no=?", (BATCH_NO,)
        ).fetchone()["status"]
    assert batch_status == "试硫"

    # 曲线主表 + 曲线段边表跨表双写联查：零正式主行、零边
    assert _table_count(
        "press_curve", "WHERE batch_no=? AND status='正式'", (BATCH_NO,)
    ) == 0
    assert _table_count(
        "press_curve_edge", "WHERE batch_no=?", (BATCH_NO,)
    ) == 0
    assert _table_count("press_curve", "WHERE curve_no=?", (RACE_CURVE_NO,)) == 0

    st, board = tc02_http["call"]("GET", "/api/gate/tc02-lock")
    assert st == 200, board
    assert board["focus"]["locked"] is True
    rec = board["reconciliation"]
    assert rec["ok"] is True, rec
    joint = [j for j in rec["joint"] if j["batch_no"] == BATCH_NO]
    assert len(joint) == 1
    assert joint[0]["consistent"] is True, joint


def test_race_three_sessions_still_single_lock_decision(tc02_http):
    """三路并发同样收敛：没有任何一路落正式账。"""
    body = {
        "curve_no": "CURV-TC02-RACE-3",
        "batch_no": BATCH_NO,
        "peak_c": 167.0,
        "status": "正式",
        "note": "三路争用",
    }
    results = _concurrent_http_posts(tc02_http, body, n=3)
    assert all(st >= 400 for _, st, _, _ in results), results
    assert _table_count(
        "press_curve", "WHERE batch_no=? AND status='正式'", (BATCH_NO,)
    ) == 0
    assert _table_count("press_curve_edge", "WHERE batch_no=?", (BATCH_NO,)) == 0


def test_race_promoted_batch_double_open_commits_exactly_one_path(tc02_env):
    """对照：升正后的同批同键双开，靠事务写锁 + 正式批唯一约束只成一路。"""
    from services import batches_svc, curves_svc

    row = tc02_env["batch_row"]()
    batches_svc.update_status(row["id"], "正式", "dispatcher")

    body = {
        "curve_no": "CURV-TC02-RACE-PROMOTED",
        "batch_no": BATCH_NO,
        "peak_c": 163.5,
        "status": "正式",
        "note": "升正后双开争用",
    }
    outcomes: list[tuple[str, str]] = []
    barrier = threading.Barrier(2)
    olock = threading.Lock()

    def worker() -> None:
        barrier.wait(timeout=10)
        try:
            item = curves_svc.create_item(dict(body), "dispatcher")
            with olock:
                outcomes.append(("ok", str(item.get("id"))))
        except Exception as exc:  # 另一路必须收到冲突/门闩类拒绝
            with olock:
                outcomes.append(("err", f"{type(exc).__name__}:{exc}"))

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)

    oks = [o for o in outcomes if o[0] == "ok"]
    errs = [o for o in outcomes if o[0] == "err"]
    assert len(oks) == 1, f"同批双开只成一路，结果：{outcomes}"
    assert len(errs) == 1, outcomes

    assert _table_count(
        "press_curve", "WHERE batch_no=? AND status='正式'", (BATCH_NO,)
    ) == 1
    assert _table_count(
        "press_curve_edge", "WHERE batch_no=? AND edge_kind='peak'", (BATCH_NO,)
    ) == 1
    from services import tc02

    assert tc02.reconcile()["ok"] is True
