"""双人并发：并发开单、并发改两路权重、权重/开单交错。

SQLite WAL + busy_timeout 把写事务串行化；验收点是不出现双在途单、
不出现 500/脏写，且选定源臂与加权臂始终分开记账。
"""
from __future__ import annotations
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from conftest import open_ticket


def _post_open(device_id: int, basis: str):
    with TestClient(__import__("app.main", fromlist=["app"]).app) as c:
        return c.post(
            "/api/校时单",
            json={"device_id": device_id, "source_id": 1, "mode": "缓变", "target_basis": basis},
        )


def test_concurrent_open_same_device_only_one_wins(client, divergent):
    results = []
    barrier = threading.Barrier(2)

    def worker(basis):
        barrier.wait()  # 尽量同时砸进去
        results.append((basis, _post_open(1, basis)))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(worker, "单源"), pool.submit(worker, "加权")]
        for f in futs:
            f.result()

    statuses = sorted(r.status_code for _, r in results)
    assert statuses == [200, 409]  # 一赢一冲突，顺序不保证
    # 同一设备只有一张在途单，不可能两套真源并行
    open_rows = [t for t in client.get("/api/校时单").json() if t["status"] == "在途"]
    assert len(open_rows) == 1
    winner = open_rows[0]
    # 输家明确收到冲突，而不是静默成功或 500
    loser = next(r for _, r in results if r.status_code == 409)
    assert "在途" in loser.json()["detail"]
    # 赢家口径自洽：目标等于它自己那套算法
    audit = client.get(f"/api/校时单/{winner['id']}").json()["审计"]
    assert audit["复算与库存一致"] is True


def test_concurrent_weight_edits_on_two_sources_both_land(client, divergent):
    app = __import__("app.main", fromlist=["app"]).app

    def patch(src_id, weight):
        with TestClient(app) as c:
            r = c.patch(f"/api/源钟/{src_id}", json={"weight": weight})
            return r.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(patch, [1, 2], [23, 77]))
    assert codes == [200, 200]

    sources = {s["id"]: s for s in client.get("/api/源钟").json()}
    assert sources[1]["weight"] == 23
    assert sources[2]["weight"] == 77

    # 改完两路权重再开单，两臂分开记账
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")
    assert single["target_ms"] == divergent["local"] - 30
    snap = weighted["target_evidence"]["加权快照"]
    num = sum(r["offset_ms"] * r["weight"] for r in snap)
    den = sum(r["weight"] for r in snap)
    assert den == 100
    assert weighted["target_ms"] == divergent["local"] + (
        -1 if num < 0 else 1
    ) * (abs(num) // den + (1 if 2 * (abs(num) % den) >= den else 0))
    assert weighted["target_ms"] != single["target_ms"]


def test_concurrent_weight_twist_and_open_no_corruption(client, divergent):
    app = __import__("app.main", fromlist=["app"]).app
    errors = []

    def twist():
        for w in (5, 15, 25):
            with TestClient(app) as c:
                r = c.patch("/api/源钟/2", json={"weight": w})
                if r.status_code != 200:
                    errors.append(r.status_code)

    def open_one():
        with TestClient(app) as c:
            return c.post(
                "/api/校时单",
                json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "加权"},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_twist = pool.submit(twist)
        f_open = pool.submit(open_one)
        r_open = f_open.result()
        f_twist.result()

    assert not errors
    assert r_open.status_code == 200
    t = r_open.json()
    # 无论交错到哪个权重，证据必须自洽：原样复算 == 库存目标（无脏写）
    audit = client.get(f"/api/校时单/{t['id']}").json()["审计"]
    assert audit["复算与库存一致"] is True
    # 证据里源2权重必是某次已提交的真实值之一
    s2 = next(r for r in t["target_evidence"]["加权快照"] if r["id"] == 2)
    assert s2["weight"] in (7, 5, 15, 25)  # 7 为初始，其余为并发写入值


def test_concurrent_offset_twist_does_not_drift_existing_target(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="单源")
    frozen = t["target_ms"]
    app = __import__("app.main", fromlist=["app"]).app

    def twist():
        with TestClient(app) as c:
            for off in (-100, 250, -30):
                c.patch("/api/源钟/1", json={"offset_ms": off})

    def read():
        with TestClient(app) as c:
            return [
                x["target_ms"]
                for x in c.get("/api/校时单").json()
                if x["id"] == t["id"]
            ][0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(twist)
        f2 = pool.submit(read)
        seen = f2.result()
        f1.result()

    assert seen == frozen
    final = next(x for x in client.get("/api/校时单").json() if x["id"] == t["id"])
    assert final["target_ms"] == frozen
