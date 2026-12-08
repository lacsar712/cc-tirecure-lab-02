# -*- coding: utf-8 -*-
"""TC02 红测共享夹具。

- 把 backend/ 挂上 sys.path，使测试可以 ``import db`` / ``import services...``；
- 每个用例把 sqlite 库重定向到独立 tmp_path，保证 BATC-02 夹具账实干净；
- 提供进程内 HTTP 调用器（直接走 http_core.handle）与双会话登录。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 旧用例在模块顶层导入 db，DB_PATH 在导入期定型；给一个临时默认数据目录，
# 避免污染容器 /data。TC02 用例还会在夹具内逐用例打桩 db.DB_PATH。
os.environ.setdefault("TIRECURE_DATA", tempfile.mkdtemp(prefix="tirecure-pytest-"))


@pytest.fixture()
def tc02_env(tmp_path, monkeypatch):
    import db

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "tirecure.sqlite3"
    monkeypatch.setattr(db, "DATA", data_dir)
    monkeypatch.setattr(db, "DB_PATH", db_path)

    import auth

    auth._SESSIONS.clear()

    from seed import seed_data

    seed_data()  # 建表 + 用户 + BATC-02(试硫) 等种子

    def batch_row(batch_no: str = "BATC-02") -> dict | None:
        with db.connect() as conn:
            r = conn.execute(
                "SELECT id, batch_no, status FROM cure_batch WHERE batch_no=?",
                (batch_no,),
            ).fetchone()
        return dict(r) if r else None

    def count(table: str, where: str = "", args=()) -> int:
        with db.connect() as conn:
            return conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} {where}", args
            ).fetchone()["c"]

    return {
        "tmp_path": tmp_path,
        "data_dir": data_dir,
        "db_path": db_path,
        "batch_no": "BATC-02",
        "batch_row": batch_row,
        "count": count,
    }


@pytest.fixture()
def tc02_http(tc02_env):
    from http_core import handle
    from auth import login
    from session_util import COOKIE

    def login_as(username: str = "dispatcher", password: str = "tirecure") -> str:
        token = login(username, password)
        assert token, f"登录失败: {username}"
        return token

    def call(method: str, path: str, body: dict | None = None,
             username: str = "dispatcher", token: str | None = None):
        tok = token or login_as(username)
        cookies = {COOKIE: tok}
        st, raw, _ct, _set_c, _del_c, _redir = handle(
            method, path, body if body is not None else {}, dict(cookies), {}
        )
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            data = {"_raw": raw.decode("utf-8", "replace")}
        return st, data

    return {"call": call, "login_as": login_as, "COOKIE": COOKIE, "env": tc02_env}
