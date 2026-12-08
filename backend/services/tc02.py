# -*- coding: utf-8 -*-
"""TC02 试档锁 · 账实同源单一事实源。

题面：试档硫化批 BATC-02 尚未抬为正式，却偷落了可进签发链的正式曲线段。
甲路择边（本模块的写口裁决）：

* 试硫/试档态下，正式曲线段写口在**一个写事务**内依次完成
  「试档门闩 → press_curve 主行 → press_curve_edge 峰值挂靠边」；
  门闩不通过即 ROLLBACK，主行与边同事务皆不落账，并写拒写审计。
* ``BEGIN IMMEDIATE`` + busy_timeout + 正式批部分唯一索引，保证同批双开
  （含双会话并发）串行收敛为一路。

读侧（硫化批册 / 温压曲线屏 / 硫变排队栏）统一由 :func:`lock_board`、
:func:`rheo_queue`、:func:`reconcile` 从 cure_batch / press_curve /
press_curve_edge / rheometer_point 跨表联算，任何一屏都不得把试档批的
曲线误标成「可记 Tc90」假绿。系统不设试档/正式并写的双轨台账。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import audit, connect, now_iso

FOCUS_BATCH = "BATC-02"
FORMAL_STATUS = "正式"
REJECT_CODE = "TC02_TRIAL_LOCK"
CONFLICT_CODE = "TC02_CURVE_CONFLICT"

# 与 services/rules.py 规程汇编的试/草稿档家族保持同一口径。
TRIAL_LOCK_STATUSES = ("草稿", "试硫", "试排", "试压", "试灰", "试酸")
TRIAL_LOCK_SET = frozenset(TRIAL_LOCK_STATUSES)


class TrialLockError(ValueError):
    """试档锁拒写：试硫/试档批不得写正式曲线段。HTTP 映射 409。"""

    http_status = 409
    code = REJECT_CODE

    def __init__(self, batch_no: str, status: str | None, reason: str | None = None):
        self.batch_no = batch_no
        self.status = status
        self.reason = reason or lock_reason(batch_no, status)
        super().__init__(self.reason)


class CurveWriteConflict(ValueError):
    """同批同键双开争用失败：只成一路。HTTP 映射 409。"""

    http_status = 409
    code = CONFLICT_CODE

    def __init__(self, message: str, batch_no: str | None = None, curve_no: str | None = None):
        self.batch_no = batch_no
        self.curve_no = curve_no
        super().__init__(message)


def is_trial_locked(status: str | None) -> bool:
    return str(status or "") in TRIAL_LOCK_SET


def lock_label_of(status: str | None) -> str | None:
    return "试档锁" if is_trial_locked(status) else None


def lock_reason(batch_no: str, status: str | None) -> str:
    return (
        f"试档锁：批次 {batch_no} 当前状态为「{status or '未知'}」，尚未抬为正式；"
        f"试硫/试档态禁止写入可进签发链的正式曲线段"
        f"（曲线主行与峰值挂靠边同事务拒写，不产生正式台账）。"
    )


def get_batch_lock(batch_no: str) -> dict[str, Any]:
    """批详情用的试档锁视图（批册席同源口径）。"""
    with connect() as conn:
        r = conn.execute(
            "SELECT id, batch_no, mold_lot, charge_pcs, status, note, actor, "
            "created_at, updated_at FROM cure_batch WHERE batch_no=?",
            (batch_no,),
        ).fetchone()
    if not r:
        return {
            "batch_no": batch_no, "exists": False, "id": None, "status": None,
            "locked": False, "lock_label": None, "reject_code": None,
            "reason": f"硫化批册中查无批次 {batch_no}",
        }
    d = dict(r)
    locked = is_trial_locked(d.get("status"))
    d.update({
        "exists": True,
        "locked": locked,
        "lock_label": "试档锁" if locked else None,
        "reject_code": REJECT_CODE if locked else None,
        "reason": lock_reason(batch_no, d.get("status")) if locked
        else f"批次 {batch_no} 已处「{d.get('status')}」档，试档门闩放行正式曲线写口。",
    })
    return d


def _recent_rejections(batch_no: str, limit: int = 8) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, table_name, row_id, action, detail, actor, created_at "
            "FROM audit_log WHERE action='formal_curve_rejected' "
            "AND detail LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{batch_no}%", limit),
        ).fetchall()
    return [dict(r) for r in rows]


def create_curve_segment(data: dict[str, Any], actor: str) -> dict[str, Any]:
    """正式/普通曲线段写口：门闩 + 主行 + 峰值边，单事务原子落账。

    被试档锁拒绝时抛 :class:`TrialLockError`，主行/边均不存在；
    同批正式曲线并发双开时由唯一索引收敛，败者抛 :class:`CurveWriteConflict`。
    返回新写入的 press_curve 主行 dict。
    """
    curve_no = str(data["curve_no"]).strip()
    batch_no = str(data["batch_no"]).strip()
    status = str(data.get("status") or "待开")
    peak_c = float(data["peak_c"])
    note = str(data.get("note") or "")
    ts = str(data.get("created_at") or now_iso())
    actor_name = actor or str(data.get("actor") or "system")
    formal_write = status == FORMAL_STATUS or str(data.get("track") or "") == FORMAL_STATUS

    conn = connect()
    conn.isolation_level = None  # 显式事务，配合 BEGIN IMMEDIATE 串行化写争用
    main_id: int | None = None
    try:
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        brow = conn.execute(
            "SELECT id, status FROM cure_batch WHERE batch_no=?", (batch_no,)
        ).fetchone()
        batch_status = brow["status"] if brow else None

        if formal_write and is_trial_locked(batch_status):
            reason = lock_reason(batch_no, batch_status)
            conn.execute("ROLLBACK")
            audit(
                "press_curve", 0, "formal_curve_rejected",
                f"{REJECT_CODE} batch={batch_no} batch_status={batch_status} "
                f"curve_no={curve_no} actor={actor_name} reason={reason}",
                actor_name,
            )
            raise TrialLockError(batch_no, batch_status, reason)

        track = "formal" if formal_write else (
            "trial" if is_trial_locked(batch_status) else "normal"
        )
        try:
            cur = conn.execute(
                "INSERT INTO press_curve(curve_no, batch_no, peak_c, status, note, "
                "actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (curve_no, batch_no, peak_c, status, note, actor_name, ts, ts),
            )
            main_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO press_curve_edge(edge_no, curve_id, curve_no, batch_no, "
                "edge_kind, seq, peak_c, track, status, note, actor, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"EDGE-{curve_no}-PEAK", main_id, curve_no, batch_no,
                    "peak", 1, peak_c, track, status,
                    f"峰值挂靠边：{note}".strip("："), actor_name, ts, ts,
                ),
            )
            conn.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            conn.execute("ROLLBACK")
            audit(
                "press_curve", main_id or 0, "curve_open_conflict",
                f"{CONFLICT_CODE} batch={batch_no} curve_no={curve_no} "
                f"actor={actor_name} error={exc}",
                actor_name,
            )
            raise CurveWriteConflict(
                f"同批双开曲线只成一路：批次 {batch_no} 已存在正式曲线段，"
                f"本次开曲线被唯一门闩拒绝（curve_no={curve_no}）。",
                batch_no=batch_no, curve_no=curve_no,
            ) from exc
    finally:
        conn.close()

    audit(
        "press_curve", main_id or 0, "create",
        f"温压曲线段写入（曲线主行+峰值挂靠边同事务）curve_no={curve_no} "
        f"batch={batch_no} status={status}",
        actor_name,
    )
    with connect() as c2:
        row = c2.execute("SELECT * FROM press_curve WHERE id=?", (main_id,)).fetchone()
    if row is None:
        raise RuntimeError("曲线主行写入后回读失败")
    return dict(row)


def reconcile() -> dict[str, Any]:
    """试档主表(cure_batch) ↔ 曲线段主行(press_curve) ↔ 峰值边(press_curve_edge) 联查对账。"""
    violations: list[dict[str, Any]] = []
    with connect() as conn:
        batches = {
            r["batch_no"]: dict(r)
            for r in conn.execute("SELECT * FROM cure_batch").fetchall()
        }
        mains = [dict(r) for r in conn.execute("SELECT * FROM press_curve ORDER BY id").fetchall()]
        edges = [dict(r) for r in conn.execute("SELECT * FROM press_curve_edge ORDER BY id").fetchall()]

    counts = {
        "cure_batch": len(batches),
        "press_curve_main": len(mains),
        "press_curve_edge": len(edges),
        "formal_main": sum(1 for m in mains if m.get("status") == FORMAL_STATUS),
        "formal_edge": sum(
            1 for e in edges
            if e.get("track") == FORMAL_STATUS or e.get("status") == FORMAL_STATUS
        ),
    }
    main_by_id = {m["id"]: m for m in mains}
    edges_by_curve: dict[Any, list[dict[str, Any]]] = {}
    for e in edges:
        edges_by_curve.setdefault(e.get("curve_id"), []).append(e)

    for m in mains:
        b = batches.get(m["batch_no"])
        b_status = b["status"] if b else None
        b_locked = is_trial_locked(b_status)
        peak_edges = [e for e in edges_by_curve.get(m["id"], []) if e.get("edge_kind") == "peak"]

        if m.get("status") == FORMAL_STATUS:
            if not peak_edges:
                violations.append({
                    "code": "formal_main_without_peak_edge", "table": "press_curve",
                    "row_id": m["id"], "batch_no": m["batch_no"],
                    "message": f"正式曲线主行 {m['curve_no']} 缺少峰值挂靠边",
                })
            if b_locked:
                violations.append({
                    "code": "formal_main_bound_trial_batch", "table": "press_curve",
                    "row_id": m["id"], "batch_no": m["batch_no"],
                    "message": f"正式曲线主行 {m['curve_no']} 绑定试档批 "
                               f"{m['batch_no']}（批状态={b_status}），试档锁未解除",
                })
            elif b is None:
                violations.append({
                    "code": "formal_main_batch_missing", "table": "press_curve",
                    "row_id": m["id"], "batch_no": m["batch_no"],
                    "message": f"正式曲线主行 {m['curve_no']} 在硫化批册中无对应批次",
                })

        for e in peak_edges:
            if e.get("batch_no") != m["batch_no"]:
                violations.append({
                    "code": "main_edge_batch_mismatch", "table": "press_curve_edge",
                    "row_id": e["id"], "batch_no": e.get("batch_no"),
                    "message": f"峰值边 {e['edge_no']} 绑批 {e.get('batch_no')} 与主行 "
                               f"{m['curve_no']} 绑批 {m['batch_no']} 不一致",
                })

    for e in edges:
        m = main_by_id.get(e.get("curve_id"))
        if m is None:
            violations.append({
                "code": "edge_without_main", "table": "press_curve_edge",
                "row_id": e["id"], "batch_no": e.get("batch_no"),
                "message": f"曲线段边 {e.get('edge_no')} 挂不到曲线主行 id={e.get('curve_id')}",
            })
            continue
        b = batches.get(e["batch_no"])
        if is_trial_locked(b["status"] if b else None):
            violations.append({
                "code": "edge_bound_trial_key", "table": "press_curve_edge",
                "row_id": e["id"], "batch_no": e["batch_no"],
                "message": f"曲线段边 {e.get('edge_no')} 仍绑试档键 {e['batch_no']}"
                           f"（批状态={b['status'] if b else '无批册'}）",
            })

    joint: list[dict[str, Any]] = []
    all_nos = set(batches) | {m["batch_no"] for m in mains} | {e["batch_no"] for e in edges}
    for no in sorted(all_nos):
        b = batches.get(no)
        b_status = b["status"] if b else None
        batch_viols = [v for v in violations if v.get("batch_no") == no]
        joint.append({
            "batch_no": no,
            "batch_exists": b is not None,
            "batch_status": b_status,
            "locked": is_trial_locked(b_status),
            "cure_batch": 1 if b else 0,
            "formal_curve_main": sum(
                1 for m in mains if m["batch_no"] == no and m.get("status") == FORMAL_STATUS
            ),
            "curve_edge": sum(1 for e in edges if e["batch_no"] == no),
            "violation_count": len(batch_viols),
            "consistent": not batch_viols,
        })

    return {"ok": not violations, "counts": counts, "violations": violations, "joint": joint}


def rheo_queue() -> list[dict[str, Any]]:
    """硫变仪读点台「待测栏」：以试档锁 + 正式曲线集合为唯一资格口径。

    试档批即使存在 status=正式 的（偷落/影子）曲线，也一律红牌
    「试档锁 · 不可记 Tc90」，杜绝影子对账假绿。
    """
    with connect() as conn:
        batches = [dict(r) for r in conn.execute("SELECT * FROM cure_batch").fetchall()]
        curves = [dict(r) for r in conn.execute("SELECT * FROM press_curve").fetchall()]
        rheos = [
            dict(r) for r in conn.execute(
                "SELECT * FROM rheometer_point ORDER BY id ASC"
            ).fetchall()
        ]

    bmap = {b["batch_no"]: b for b in batches}
    rheo_latest: dict[str, dict[str, Any]] = {}
    for r in rheos:  # 升序覆盖，保留每批最新读点
        rheo_latest[r["batch_no"]] = r
    formal_curves: dict[str, list[dict[str, Any]]] = {}
    for c in curves:
        if c.get("status") == FORMAL_STATUS:
            formal_curves.setdefault(c["batch_no"], []).append(c)

    nos = list(dict.fromkeys(
        [b["batch_no"] for b in batches]
        + list(formal_curves.keys())
        + list(rheo_latest.keys())
    ))

    queue: list[dict[str, Any]] = []
    for no in nos:
        b = bmap.get(no)
        b_status = b["status"] if b else None
        locked = is_trial_locked(b_status)
        fcs = formal_curves.get(no, [])
        fc = fcs[0] if fcs else None
        rheo = rheo_latest.get(no)
        recorded = rheo is not None

        if locked:
            tone, label, eligible = "red", "试档锁 · 不可记 Tc90", False
            reason = lock_reason(no, b_status)
            if fc is not None:
                reason += (
                    f" 跨表联查发现正式曲线 {fc['curve_no']} 已落主行，"
                    f"但批仍为「{b_status}」试档，硫变排队栏按试档锁拒认，不得记 Tc90。"
                )
            lock_label: str | None = "试档锁"
        elif recorded:
            tone, label, eligible = "ok", f"已记 Tc90（{rheo['tc90_s']}s）", False
            reason = f"批次 {no} 已有硫变读点 {rheo['rheo_no']}（Tc90={rheo['tc90_s']}s）。"
            lock_label = None
        elif fc is not None:
            tone, label, eligible = "green", "可记 Tc90", True
            reason = (
                f"批次 {no} 已抬为「{b_status or FORMAL_STATUS}」且有正式曲线 "
                f"{fc['curve_no']}，硫变改读正式曲线集合，可记 Tc90。"
            )
            lock_label = None
        else:
            tone, label, eligible = "muted", "待正式曲线", False
            reason = f"批次 {no} 当前「{b_status or '无批册'}」，尚无正式曲线段，硫变待测栏挂起。"
            lock_label = None

        queue.append({
            "batch_no": no,
            "batch_id": b["id"] if b else None,
            "batch_status": b_status,
            "batch_exists": b is not None,
            "locked": locked,
            "lock_label": lock_label,
            "reason": reason,
            "eligible_tc90": eligible,
            "tone": tone,
            "label": label,
            "formal_curve_present": fc is not None,
            "curve_no": fc["curve_no"] if fc else None,
            "curve_status": fc["status"] if fc else None,
            "formal_curve_count": len(fcs),
            "rheo_recorded": recorded,
            "rheo_no": rheo["rheo_no"] if rheo else None,
            "tc90_s": rheo["tc90_s"] if rheo else None,
        })

    order = {"red": 0, "green": 1, "muted": 2, "ok": 3}
    queue.sort(key=lambda q: (order.get(q["tone"], 9), q["batch_no"]))
    return queue


def lock_board(focus_batch: str = FOCUS_BATCH) -> dict[str, Any]:
    """三屏共用的 TC02 联查板：批册/曲线屏/硫变栏同一份账实数据。"""
    reconciliation = reconcile()
    queue = rheo_queue()

    with connect() as conn:
        batches = [dict(r) for r in conn.execute(
            "SELECT * FROM cure_batch ORDER BY id").fetchall()]
        curves = [dict(r) for r in conn.execute(
            "SELECT * FROM press_curve ORDER BY id DESC").fetchall()]
        edges = [dict(r) for r in conn.execute(
            "SELECT * FROM press_curve_edge ORDER BY id DESC").fetchall()]
        cools_focus = conn.execute(
            "SELECT COUNT(*) AS c FROM demold_cool WHERE batch_no=?", (focus_batch,)
        ).fetchone()["c"]
        unify_focus = conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_check WHERE batch_no=?", (focus_batch,)
        ).fetchone()["c"]

    lock_map = {b["batch_no"]: get_batch_lock(b["batch_no"]) for b in batches}

    curve_views: list[dict[str, Any]] = []
    for c in curves:
        lk = lock_map.get(c["batch_no"]) or get_batch_lock(c["batch_no"])
        batch_locked = bool(lk.get("locked"))
        is_formal = c.get("status") == FORMAL_STATUS
        curve_views.append({
            **c,
            "batch_status": lk.get("status"),
            "batch_exists": bool(lk.get("exists")),
            "batch_locked": batch_locked,
            "formal_badge_lit": bool(is_formal and not batch_locked and lk.get("exists")),
            "lock_label": "试档锁" if batch_locked else None,
        })

    focus = get_batch_lock(focus_batch)
    focus["recent_rejections"] = _recent_rejections(focus_batch)
    focus["related_curve_ids"] = [
        c["id"] for c in curve_views if c["batch_no"] == focus_batch
    ]
    qfocus = next((q for q in queue if q["batch_no"] == focus_batch), None)

    focus_formal_lit = any(
        c["batch_no"] == focus_batch and c["formal_badge_lit"] for c in curve_views
    )
    surfaces = {
        "batch_roster": {
            "surface": "硫化批册", "batch_no": focus_batch,
            "status": focus.get("status"), "locked": focus["locked"],
            "lock_label": focus["lock_label"], "reason": focus["reason"],
            "source_table": "cure_batch",
        },
        "curve_screen": {
            "surface": "温压曲线屏", "batch_no": focus_batch,
            "locked": focus["locked"], "lock_label": focus["lock_label"],
            "formal_badge_lit": focus_formal_lit,
            "reason": focus["reason"],
            "source_table": "press_curve + press_curve_edge + cure_batch",
        },
        "rheo_queue": {
            "surface": "硫变排队栏", "batch_no": focus_batch,
            "status": (qfocus or {}).get("batch_status") or focus.get("status"),
            "locked": bool((qfocus or {}).get("locked", focus["locked"])),
            "lock_label": (qfocus or {}).get("lock_label") or focus["lock_label"],
            "eligible_tc90": bool((qfocus or {}).get("eligible_tc90", False)),
            "tone": (qfocus or {}).get("tone"),
            "label": (qfocus or {}).get("label"),
            "reason": (qfocus or {}).get("reason") or focus["reason"],
            "source_table": "rheometer_point + press_curve(正式集合) + cure_batch",
        },
    }

    return {
        "ok": True,
        "title": "TC02 试档锁联查板（账实同源）",
        "focus_batch": focus_batch,
        "generated_at": now_iso(),
        "focus": focus,
        "batches": list(lock_map.values()),
        "curves": curve_views,
        "edges": edges,
        "rheo_queue": queue,
        "reconciliation": reconciliation,
        "surfaces": surfaces,
        "downstream": {
            "cools_for_focus": cools_focus,
            "unifys_for_focus": unify_focus,
            "prehung": bool(cools_focus or unify_focus),
            "note": "试硫批开正式曲线被拒后，出模冷却席与均匀性测席不预挂任何记录。",
        },
    }
