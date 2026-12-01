from __future__ import annotations
import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 测试必须在导入应用前钉死独立 DB，绝不碰开发库 data/timeslew.db
_TMP = tempfile.mkdtemp(prefix="timeslew-test-")
_DB = Path(_TMP) / "test.db"
os.environ["TIMESLEW_DB"] = str(_DB)

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.db import db, init_schema  # noqa: E402
from app.main import app  # noqa: E402


def _reset_db() -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(_DB) + suffix)
        if p.exists():
            p.unlink()
    with db() as conn:
        init_schema(conn)
        conn.execute(
            "INSERT INTO devices(name, local_ms, drift_ppm, sync_state, note) VALUES (?,?,?,?,?)",
            ("边缘门禁-A", 1_700_000_000_000 - 3200, 180, "空闲", "本地钟慢约 3.2 秒"),
        )
        conn.execute(
            "INSERT INTO devices(name, local_ms, drift_ppm, sync_state, note) VALUES (?,?,?,?,?)",
            ("仓温探针-B", 1_700_000_000_000 + 900, -60, "空闲", "本地钟快约 0.9 秒"),
        )
        conn.execute(
            "INSERT INTO sources(name, reachable, offset_ms, weight) VALUES (?,?,?,?)",
            ("厂区主源", 1, 0, 10),
        )
        conn.execute(
            "INSERT INTO sources(name, reachable, offset_ms, weight) VALUES (?,?,?,?)",
            ("备路卫星源", 1, 40, 3),
        )
        conn.execute(
            "INSERT INTO clock_rules(id, default_mode, step_threshold_ms, slew_rate_ppm, stamp_follow) "
            "VALUES (1,?,?,?,?)",
            ("缓变", 5000, 200, "跟新钟"),
        )


@pytest.fixture()
def client():
    _reset_db()
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


@pytest.fixture()
def divergent(client):
    """双源偏移拧花夹具：两源都可达，偏移与权重让两臂必然分岔且符号相反。

    每次返回独立 dict（pytest 按函数名收集，模块级可变对象会被前序用例污染）。
    设备本地钟 L=100000：
      单源臂（锚定源1，offset=-30）  -> target = L-30，剩余 -30
      加权臂（-30*3 + +60*7)/10=33   -> target = L+33，剩余 +33
    两臂数字不同、剩余符号相反，状态（谁是真源）也相反，可对拍。
    """
    client.patch("/api/设备/1", json={"local_ms": 100_000, "drift_ppm": 0})
    client.patch("/api/设备/2", json={"local_ms": 100_000, "drift_ppm": 0})
    client.patch("/api/源钟/1", json={"offset_ms": -30, "weight": 3, "reachable": 1})
    client.patch("/api/源钟/2", json={"offset_ms": 60, "weight": 7, "reachable": 1})
    return {"local": 100_000, "single_offset": -30, "weighted_offset": 33}


def open_ticket(client, device_id: int, source_id: int = 1, basis: str = "单源", mode: str = "缓变"):
    r = client.post(
        "/api/校时单",
        json={
            "device_id": device_id,
            "source_id": source_id,
            "mode": mode,
            "target_basis": basis,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def bucket_lines(client, kind: str | None = None) -> list[str]:
    rows = client.get("/api/对读").json()["投影桶"]
    return [r["projection"] for r in rows if kind is None or r["kind"] == kind]


def count_tickets(client) -> int:
    return len(client.get("/api/校时单").json())
