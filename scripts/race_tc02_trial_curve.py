#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TC02 第4槽 · 并发双请求争用脚本：双会话抢开试硫批 BATC-02 的正式曲线。

用法：
    python3 scripts/race_tc02_trial_curve.py [--base-url http://127.0.0.1:14401] \
        [--user dispatcher] [--password tirecure] [--max-seconds 20]

前置：轮胎硫化台已启动（本地 `PYTHONPATH=backend python backend/main.py`，
默认端口 14400；docker compose 映射宿主 14401→容器 14400）。

脚本只发请求与读联查板，不直接写库。验收：
  1. 两个独立会话（两个 token）在 Barrier 对齐后并发 POST /api/curves；
  2. 试档锁裁决使两路都被拒（409/400，拒因含「试档锁/BATC-02/试硫」）；
  3. cure_batch(BATC-02 仍试硫) ↔ press_curve 主行 ↔ press_curve_edge 峰值边
     跨表联查账实一致：正式主行 0、边 0、对账无违例；
  4. 并发墙钟耗时自检通过。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime


def http_request(method: str, url: str, body: dict | None = None,
                 token: str | None = None, timeout: float = 15.0):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["X-Tirecure-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        status = exc.code
    except urllib.error.URLError as exc:
        elapsed = time.perf_counter() - started
        return None, {"_connection_error": str(exc.reason)}, elapsed
    elapsed = time.perf_counter() - started
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        parsed = {"_raw": raw}
    return status, parsed, elapsed


def login(base: str, user: str, password: str) -> str:
    status, data, _ = http_request(
        "POST", base.rstrip("/") + "/api/login",
        {"username": user, "password": password},
    )
    if status != 200 or not data.get("token"):
        raise RuntimeError(f"登录失败 status={status} data={data}")
    return data["token"]


class Report:
    def __init__(self):
        self.checks: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append((name, bool(ok), detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(ok for _, ok, _ in self.checks)


def main() -> int:
    ap = argparse.ArgumentParser(description="TC02 试硫批双会话抢开正式曲线争用")
    ap.add_argument("--base-url", default=os.environ.get("TIRECURE_BASE_URL", "http://127.0.0.1:14401"))
    ap.add_argument("--user", default=os.environ.get("TIRECURE_USER", "dispatcher"))
    ap.add_argument("--password", default=os.environ.get("TIRECURE_PASSWORD", "tirecure"))
    ap.add_argument("--batch-no", default="BATC-02")
    ap.add_argument("--max-seconds", type=float, default=float(os.environ.get("TC02_RACE_MAX_SECONDS", "20")))
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    rep = Report()
    print(f"== TC02 race · base={base} batch={args.batch_no} at {datetime.now().isoformat(timespec='seconds')}")

    # 0) 服务可达 + 双会话登录
    try:
        token_a = login(base, args.user, args.password)
        token_b = login(base, args.user, args.password)
    except Exception as exc:  # noqa: BLE001
        print(f"[FATAL] 无法建立双会话：{exc}")
        print("        请先启动服务，例如：")
        print("        TIRECURE_PORT=14401 TIRECURE_DATA=/tmp/tc02-run-data \\")
        print("          PYTHONPATH=backend python3 backend/main.py")
        print("        或：docker compose up --build")
        return 2
    rep.check("双会话登录且 token 不同", token_a and token_b and token_a != token_b,
              f"tokens={token_a[:8]}…/{token_b[:8]}…")

    curve_no = "CURV-TC02-RACE-" + datetime.now().strftime("%Y%m%d%H%M%S")
    body = {
        "curve_no": curve_no,
        "batch_no": args.batch_no,
        "peak_c": 167.2,
        "status": "正式",
        "note": "race_tc02_trial_curve 双会话抢开",
    }
    results: list[dict] = []
    barrier = threading.Barrier(2)
    rlock = threading.Lock()

    def worker(idx: int, token: str) -> None:
        barrier.wait(timeout=15)
        t0 = time.perf_counter()
        status, data, elapsed = http_request(
            "POST", base + "/api/curves", body=body, token=token,
        )
        wall = time.perf_counter() - t0
        with rlock:
            results.append({"idx": idx, "status": status, "data": data,
                            "http_elapsed": elapsed, "wall": wall})

    threads = [threading.Thread(target=worker, args=(i, tok), daemon=True)
               for i, tok in enumerate((token_a, token_b))]
    race_t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    race_elapsed = time.perf_counter() - race_t0

    results.sort(key=lambda r: r["idx"])
    rep.check("两个并发请求均返回（无线程超时）", len(results) == 2 and all(not t.is_alive() for t in threads),
              f"results={len(results)}")

    all_denied = True
    reason_ok = True
    for r in results:
        d = r["data"] or {}
        denied = r["status"] is not None and r["status"] >= 400 and "_connection_error" not in d
        all_denied = all_denied and denied
        msg = str(d.get("error", ""))
        reason_ok = reason_ok and ("试档锁" in msg and args.batch_no in msg)
        print(f"  session#{r['idx']} HTTP {r['status']} in {r['http_elapsed']:.3f}s "
              f"code={d.get('code')} error={msg or d.get('_connection_error') or ''}")
    rep.check("试硫批双开正式曲线两路皆被写口拒绝", all_denied,
              f"statuses={[r['status'] for r in results]}")
    rep.check("两路拒因均含「试档锁 + 批号」", reason_ok)

    # 1) 批册列表：BATC-02 仍试硫（试硫未抬）
    st, batches, _ = http_request("GET", base + "/api/batches", token=token_a)
    batch_row = next((b for b in (batches or {}).get("items", [])
                      if b.get("batch_no") == args.batch_no), None)
    rep.check("批册中 BATC-02 仍为「试硫」（试硫未抬）",
              st == 200 and batch_row is not None and batch_row.get("status") == "试硫",
              f"http={st} status={batch_row and batch_row.get('status')}")

    # 2) 三屏同源联查板（含跨表对账）
    st, board, _ = http_request(
        "GET", base + "/api/gate/tc02-lock?batch_no=" + args.batch_no, token=token_a,
    )
    rep.check("TC02 联查板可读", st == 200 and isinstance(board, dict) and board.get("ok"),
              f"http={st}")
    if board:
        focus = board.get("focus") or {}
        rep.check("联查板 focus 锁定 BATC-02 试档锁",
                  focus.get("batch_no") == args.batch_no and focus.get("locked") is True
                  and focus.get("lock_label") == "试档锁",
                  f"status={focus.get('status')}")
        surf = board.get("surfaces") or {}
        rep.check("三屏同显试档锁（批册/曲线屏/硫变栏）",
                  all((surf.get(k) or {}).get("locked") is True
                      and (surf.get(k) or {}).get("lock_label") == "试档锁"
                      for k in ("batch_roster", "curve_screen", "rheo_queue")),
                  json.dumps({k: {"locked": (v or {}).get("locked"),
                                  "label": (v or {}).get("lock_label")}
                              for k, v in surf.items()}, ensure_ascii=False))
        rheo = surf.get("rheo_queue") or {}
        rep.check("硫变排队栏未假绿（eligible_tc90=False / red）",
                  rheo.get("eligible_tc90") is False and rheo.get("tone") == "red",
                  f"tone={rheo.get('tone')} label={rheo.get('label')}")
        curve_surf = surf.get("curve_screen") or {}
        rep.check("曲线屏正式徽不亮", curve_surf.get("formal_badge_lit") is False,
                  f"formal_badge_lit={curve_surf.get('formal_badge_lit')}")

        recon = board.get("reconciliation") or {}
        rep.check("跨表联查对账无违例（主表↔主行↔边）", recon.get("ok") is True,
                  f"violations={json.dumps(recon.get('violations', []), ensure_ascii=False)[:300]}")
        joint = next((j for j in recon.get("joint", []) if j.get("batch_no") == args.batch_no), None)
        rep.check("BATC-02 跨表账实：正式主行 0 / 峰值边 0 / consistent",
                  bool(joint) and joint.get("formal_curve_main") == 0
                  and joint.get("curve_edge") == 0 and joint.get("consistent") is True,
                  json.dumps(joint, ensure_ascii=False))
        down = board.get("downstream") or {}
        rep.check("出模冷却/均匀性测未预挂",
                  (down.get("cools_for_focus") or 0) == 0
                  and (down.get("unifys_for_focus") or 0) == 0
                  and down.get("prehung") is False,
                  json.dumps(down, ensure_ascii=False))

        print("\n-- 试档主表 × 曲线段边 跨表联查账实对账 --")
        print(f"{'batch_no':<10}{'批态':<8}{'cure_batch':>11}{'formal_main':>13}"
              f"{'curve_edge':>11}{'consistent':>12}")
        for j in recon.get("joint", []):
            print(f"{j.get('batch_no',''):<10}{str(j.get('batch_status')):<8}"
                  f"{j.get('cure_batch',0):>11}{j.get('formal_curve_main',0):>13}"
                  f"{j.get('curve_edge',0):>11}{str(j.get('consistent')):>12}")
        print("counts:", json.dumps(recon.get("counts", {}), ensure_ascii=False))
        if recon.get("violations"):
            print("violations:", json.dumps(recon["violations"], ensure_ascii=False, indent=2))

    # 3) 耗时自检（并发双请求墙钟）
    timing_ok = race_elapsed <= args.max_seconds
    rep.check(f"耗时自检：通过（并发双请求墙钟 {race_elapsed:.2f}s ≤ 阈值 {args.max_seconds:.0f}s）",
              timing_ok, f"race_elapsed={race_elapsed:.3f}s")
    print(f"\n耗时自检：{'通过' if timing_ok else '未通过'}（race wall={race_elapsed:.3f}s, "
          f"per-request={[round(r['http_elapsed'], 3) for r in results]}）")

    print("\nRACE_TC02_RESULT:", "PASS" if rep.ok else "FAIL")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
