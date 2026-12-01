"""半截脏目标回滚 + 权重编辑/开单交错脚本。

开单目标写入与源旁读刷新若做到一半失败，必须回到开单前水位：
单事务回滚要把校时单、设备状态、投影桶全部还原，不留脏目标。
"""
from __future__ import annotations

import app.routers.syncs as syncs_mod
from conftest import bucket_lines, count_tickets, open_ticket


def _watermark(client):
    """开单前水位：目标数、设备状态、校时单类投影（设备投影是 /对读 自身刷新产生，不计）。"""
    align = client.get("/api/对读").json()
    devices = {d["id"]: d["sync_state"] for d in align["设备"]}
    ticket_bucket = [r for r in align["投影桶"] if r["kind"] == "校时单"]
    return {
        "tickets": count_tickets(client),
        "devices": devices,
        "ticket_bucket": ticket_bucket,
    }


def test_half_failure_rolls_back_to_pre_open_watermark(client, divergent, monkeypatch):
    wm = _watermark(client)
    calls = {"n": 0}
    real_now = syncs_mod.now_iso

    def flaky_now():
        calls["n"] += 1
        # INSERT 校时单已成功后、写投影桶时炸（开单内第 2 次取时间戳）
        if calls["n"] == 2:
            raise RuntimeError("注入：投影桶写入半截失败")
        return real_now()

    monkeypatch.setattr(syncs_mod, "now_iso", flaky_now)
    with __import__("fastapi").testclient.TestClient(
        client.app, raise_server_exceptions=False
    ) as c2:
        r = c2.post(
            "/api/校时单",
            json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "加权"},
        )
        assert r.status_code == 500

    # 回到开单前水位：无脏目标、设备仍空闲、校时单投影无新增
    assert count_tickets(client) == wm["tickets"]
    align = client.get("/api/对读").json()
    assert {d["id"]: d["sync_state"] for d in align["设备"]} == wm["devices"]
    assert all(d["sync_state"] == "空闲" for d in align["设备"])
    after_bucket = [r for r in align["投影桶"] if r["kind"] == "校时单"]
    assert after_bucket == wm["ticket_bucket"]


def test_failure_between_target_and_device_update_leaves_nothing(client, divergent, monkeypatch):
    real_now = syncs_mod.now_iso
    calls = {"n": 0}

    def boom_on_first(_=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("注入：目标已构造、落单第一步失败")
        return real_now()

    monkeypatch.setattr(syncs_mod, "now_iso", boom_on_first)
    with __import__("fastapi").testclient.TestClient(
        client.app, raise_server_exceptions=False
    ) as c2:
        r = c2.post(
            "/api/校时单",
            json={"device_id": 1, "source_id": 1, "mode": "步进", "target_basis": "单源"},
        )
        assert r.status_code == 500

    assert count_tickets(client) == 0
    assert all(d["sync_state"] == "空闲" for d in client.get("/api/对读").json()["设备"])


def test_weight_edit_interleaved_then_failed_open_keeps_weight_drops_target(client, divergent, monkeypatch):
    # 先改权重（独立事务，成功保留），紧接着开单半截失败
    client.patch("/api/源钟/1", json={"weight": 41})
    wm = _watermark(client)

    real_now = syncs_mod.now_iso
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("注入：交错场景半截失败")
        return real_now()

    import app.routers.syncs as sm
    monkeypatch.setattr(sm, "now_iso", flaky)
    with __import__("fastapi").testclient.TestClient(
        client.app, raise_server_exceptions=False
    ) as c2:
        r = c2.post(
            "/api/校时单",
            json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "加权"},
        )
        assert r.status_code == 500

    # 权重改动还在，脏目标不在，水位仅多出源钟旁读行
    assert client.get("/api/源钟").json()[0]["weight"] == 41
    assert count_tickets(client) == wm["tickets"]
    src_lines = bucket_lines(client, kind="源钟")
    assert any("权重3->41" in line for line in src_lines)
    assert all("加权" not in line for line in bucket_lines(client, kind="校时单"))


def test_successful_open_after_interleaved_weight_edits_uses_latest_weights(client, divergent):
    # 权重编辑与开单同窗交错：前端不刷新，后端读库内最新权重
    client.patch("/api/源钟/1", json={"weight": 1})
    t = open_ticket(client, 1, source_id=1, basis="加权")
    client.patch("/api/源钟/2", json={"weight": 9})
    client.post(f"/api/校时单/{t['id']}/收口")
    t2 = open_ticket(client, 1, source_id=1, basis="加权")
    # 第二单证据反映最新权重（源1=1，源2=9）
    snap = {(r["id"]): r["weight"] for r in t2["target_evidence"]["加权快照"]}
    assert snap == {1: 1, 2: 9}
    # 合成：(-30*1 + 60*9)/10 = 51
    assert t2["target_ms"] == divergent["local"] + 51


def test_explicit_rollback_restores_device_and_keeps_no_dirty_target(client, divergent):
    wm = _watermark(client)
    t = open_ticket(client, 1, source_id=1, basis="加权")
    assert client.get("/api/设备/1").json()["sync_state"] == "校时中"
    r = client.post(f"/api/校时单/{t['id']}/失败回滚")
    assert r.status_code == 200
    assert r.json()["status"] == "已回滚"
    assert client.get("/api/设备/1").json()["sync_state"] == "空闲"
    # 回滚不删单（留痕），但目标冻结、设备回空闲；源旁读读数不受影响
    assert count_tickets(client) == wm["tickets"] + 1
    row = next(x for x in client.get("/api/校时单").json() if x["id"] == t["id"])
    assert row["target_ms"] == t["target_ms"]
    assert client.get("/api/源钟").json()[0]["offset_ms"] == -30


def test_half_dirty_then_retry_open_succeeds_with_dual_arms_distinct(client, divergent, monkeypatch):
    # 一次半截失败后，重试开单必须能成，且两臂依旧分开
    real_now = syncs_mod.now_iso
    state = {"n": 0, "armed": True}

    def maybe_fail():
        state["n"] += 1
        if state["armed"] and state["n"] == 2:
            state["armed"] = False
            raise RuntimeError("注入：仅第一次失败")
        return real_now()

    monkeypatch.setattr(syncs_mod, "now_iso", maybe_fail)
    with __import__("fastapi").testclient.TestClient(
        client.app, raise_server_exceptions=False
    ) as c2:
        first = c2.post(
            "/api/校时单",
            json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "单源"},
        )
        assert first.status_code == 500
    monkeypatch.undo()

    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")
    assert single["target_ms"] != weighted["target_ms"]
    assert single["target_ms"] == divergent["local"] - 30
