"""对读目标格 + 拧表剩余同刷跳变；旁读偏移与在途目标交错；事件旁读翻单。

另覆盖步进/缓变两轨与在途写戳跟随，保证 target 分叉不破坏下游口径。
"""
from __future__ import annotations

from conftest import bucket_lines, open_ticket


def _align_ticket(client, tid):
    data = client.get("/api/对读").json()
    row = next(t for t in data["校时单"] if t["id"] == tid)
    slew = next((s for s in data["拧表"] if s["ticket_id"] == tid), None)
    return data, row, slew


def test_target_cell_and_slew_remain_jump_in_same_refresh(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="加权", mode="缓变")
    data0, row0, slew0 = _align_ticket(client, t["id"])
    assert row0["remain_ms"] == divergent["weighted_offset"]
    assert slew0 is None  # 还没拧过

    r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 20})
    assert r.status_code == 200

    # 同一次刷新：目标格剩余与拧表最新行一起跳变，且数值自洽
    data1, row1, slew1 = _align_ticket(client, t["id"])
    assert slew1 is not None
    assert slew1["remain_ms"] == row1["remain_ms"]
    assert row1["remain_ms"] == row0["remain_ms"] - 20
    assert slew1["remain_ms"] == r.json()["remain_ms"]
    # 目标本体不随拧表变（变的是设备本地钟，不是目标）
    assert row1["target_ms"] == t["target_ms"]
    # 同一响应内拧表行与目标格来自同一快照，不存在一前一后
    assert "拧表" in data1 and "校时单" in data1


def test_slew_clamps_at_target_and_bucket_reflects_remain(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="单源", mode="缓变")
    # 单源剩余 -30，拧一次 500 会被夹到恰好归零
    r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})
    assert r.json()["remain_ms"] == 0
    _, row, slew = _align_ticket(client, t["id"])
    assert row["remain_ms"] == 0
    assert slew["remain_ms"] == 0
    # 投影桶校时单行带剩余读数
    assert any(f"/目标{t['target_ms']}/剩余0" in line for line in bucket_lines(client, "校时单"))


def test_offset_twist_while_ticket_in_flight_keeps_target_movable(client, divergent):
    # 旁读偏移与在途目标交错：先开单，再拧另一源、再拧本锚源，目标全程冻结，拧表仍可达
    t = open_ticket(client, 1, source_id=1, basis="加权", mode="缓变")
    client.patch("/api/源钟/2", json={"offset_ms": 999})
    client.patch("/api/源钟/1", json={"offset_ms": 999})

    row = next(x for x in client.get("/api/校时单").json() if x["id"] == t["id"])
    assert row["target_ms"] == t["target_ms"]
    r = client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 10})
    assert r.status_code == 200
    assert r.json()["remain_ms"] == divergent["weighted_offset"] - 10


def test_event_side_read_reveals_ticket_audit_and_bucket_same_screen(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="单源")
    client.patch("/api/源钟/1", json={"offset_ms": 77})  # 事件旁读
    client.patch("/api/源钟/2", json={"weight": 31})

    # 事件旁读（投影桶）能翻出源钟改动与这张单
    src_lines = bucket_lines(client, "校时单")
    assert any(f"/目标{t['target_ms']}" in line for line in src_lines)
    change_lines = bucket_lines(client, "源钟")
    assert any("偏移-30->77" in line for line in change_lines)
    assert any("权重7->31" in line for line in change_lines)

    # 校时单详情同屏给出选定源口径与合成口径
    audit = client.get(f"/api/校时单/{t['id']}").json()["审计"]
    assert audit["单源臂"]["快照复算"] is not None
    assert audit["加权臂"]["快照复算"] is not None
    assert audit["单源臂"]["快照复算"] != audit["加权臂"]["快照复算"]
    assert audit["复算与库存一致"] is True


def test_step_mode_jumps_to_locked_target_not_live_offset(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="单源", mode="步进")
    client.patch("/api/源钟/1", json={"offset_ms": 500})  # 开单后拧花
    r = client.post(f"/api/拨表/{t['id']}")
    assert r.status_code == 200
    assert r.json()["after_ms"] == t["target_ms"]  # 跳到锁定目标，不跟漂到 +500
    assert client.get("/api/设备/1").json()["local_ms"] == t["target_ms"]


def test_weighted_step_uses_composite_target(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="加权", mode="步进")
    r = client.post(f"/api/拨表/{t['id']}")
    assert r.json()["after_ms"] == divergent["local"] + divergent["weighted_offset"]


def test_stamp_follows_locked_target_inside_ticket(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="加权")
    client.patch("/api/源钟/1", json={"offset_ms": 500})  # 旁读拧花不影响在途写戳
    r = client.post("/api/写戳", json={"device_id": 1, "payload": "现场事件"})
    assert r.status_code == 200
    stamp = r.json()
    assert stamp["follow"] == "跟新钟"
    assert stamp["stamp_ms"] == t["target_ms"]  # 跟锁定目标，不跟现读偏移
    assert stamp["ticket_id"] == t["id"]

    # 无单时写戳跟本地钟，不产生幽灵目标
    client.post(f"/api/校时单/{t['id']}/收口")
    r2 = client.post("/api/写戳", json={"device_id": 1, "payload": "空闲事件"})
    assert r2.json()["ticket_id"] is None
    assert r2.json()["stamp_ms"] == client.get("/api/设备/1").json()["local_ms"]


def test_align_snapshot_contains_target_basis_and_remain_columns(client, divergent):
    t_s = open_ticket(client, 1, source_id=1, basis="单源")
    t_w = open_ticket(client, 2, source_id=1, basis="加权")
    data = client.get("/api/对读").json()
    rows = {t["id"]: t for t in data["校时单"]}
    assert rows[t_s["id"]]["target_basis"] == "单源"
    assert rows[t_w["id"]]["target_basis"] == "加权"
    assert isinstance(rows[t_s["id"]]["remain_ms"], int)
    # 目标格直接带证据，前端无需二次拼装
    assert rows[t_w["id"]]["target_evidence"]["口径"] == "加权"
