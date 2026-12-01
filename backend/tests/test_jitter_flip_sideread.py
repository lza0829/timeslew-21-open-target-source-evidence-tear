"""双源权重抖动夹具、开单后源可达翻转、事件旁读翻开单行（可复跑脚本）。

独立成脚本，便于验收时单独重跑这三类「状态会翻」的场景。
"""
from __future__ import annotations

from conftest import bucket_lines, open_ticket


def test_dual_source_weight_jitter_keeps_arms_separable(client, divergent):
    # 抖动序列：来回改两路权重，期间交替开单/收口，单源臂恒定、加权臂随快照变
    jitter = [
        (1, 1, 2, 9),
        (1, 4, 2, 6),
        (1, 9, 2, 1),
        (1, 2, 2, 8),
    ]
    single_targets, weighted_targets = [], []
    for i, (s1, w1, s2, w2) in enumerate(jitter):
        client.patch(f"/api/源钟/{s1}", json={"weight": w1})
        client.patch(f"/api/源钟/{s2}", json={"weight": w2})
        if i:
            # 上一轮的两张单收口，腾出设备
            for tid in (prev_s, prev_w):
                client.post(f"/api/校时单/{tid}/收口")
        prev_s = open_ticket(client, 1, source_id=1, basis="单源")["id"]
        prev_w = open_ticket(client, 2, source_id=1, basis="加权")["id"]
        s_row = next(t for t in client.get("/api/校时单").json() if t["id"] == prev_s)
        w_row = next(t for t in client.get("/api/校时单").json() if t["id"] == prev_w)
        # 单源臂在整段抖动里恒定（只认选定源偏移 -30）
        assert s_row["target_ms"] == divergent["local"] - 30
        single_targets.append(s_row["target_ms"])
        # 加权臂随权重快照变化，且始终与单源臂分开
        assert w_row["target_ms"] != s_row["target_ms"]
        weighted_targets.append(w_row["target_ms"])
        audit = client.get(f"/api/校时单/{prev_w}").json()["审计"]
        assert audit["复算与库存一致"] is True

    assert len(set(single_targets)) == 1
    assert len(set(weighted_targets)) == len(jitter)  # 权重不同，加权目标随之不同


def test_reachability_flip_after_open_freezes_both_arms(client, divergent):
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")
    fs, fw = single["target_ms"], weighted["target_ms"]

    # 开单后源可达翻转：可达 -> 不可达 -> 可达
    client.patch("/api/源钟/2", json={"reachable": 0})
    client.patch("/api/源钟/1", json={"reachable": 0})
    rows = {t["id"]: t for t in client.get("/api/校时单").json()}
    assert rows[single["id"]]["target_ms"] == fs
    assert rows[weighted["id"]]["target_ms"] == fw
    # 两源全不可达期间，在途拧表/写戳仍按锁定目标工作
    r = client.post(f"/api/拧表/{weighted['id']}", json={"apply_ms": 5})
    assert r.status_code == 200
    assert r.json()["remain_ms"] == divergent["weighted_offset"] - 5
    stamp = client.post("/api/写戳", json={"device_id": 2}).json()
    assert stamp["stamp_ms"] == fw

    client.patch("/api/源钟/1", json={"reachable": 1})
    client.patch("/api/源钟/2", json={"reachable": 1})
    rows = {t["id"]: t for t in client.get("/api/校时单").json()}
    assert rows[single["id"]]["target_ms"] == fs
    assert rows[weighted["id"]]["target_ms"] == fw

    # 翻转回可达后新开单，恢复双源合成。设备2 的本地钟刚被拧表推进过，
    # 因此以新单自己证据里的「开单本地钟」为基复原，不得硬套初始水位。
    client.post(f"/api/校时单/{weighted['id']}/收口")
    new_w = open_ticket(client, 2, source_id=1, basis="加权")
    ev = new_w["target_evidence"]
    snap = ev["加权快照"]
    a = sum(r["offset_ms"] * r["weight"] for r in snap)
    b = sum(r["weight"] for r in snap)
    sign = -1 if a < 0 else 1
    q, rem = divmod(abs(a), b)
    exact_offset = sign * (q + (1 if 2 * rem >= b else 0))
    assert new_w["target_ms"] == ev["开单本地钟"] + exact_offset
    # 源偏移在翻转期间未改，合成偏移仍是夹具值 33；变的只是设备本地钟
    assert exact_offset == divergent["weighted_offset"]
    assert new_w["target_ms"] != fw  # 新单目标随本地钟变化，旧单目标仍冻结


def test_event_side_read_reopens_any_ticket_row(client, divergent):
    # 三张单（两种口径），事件旁读投影桶都能按单号翻出，且与详情目标一致
    t1 = open_ticket(client, 1, source_id=1, basis="单源")
    client.post(f"/api/校时单/{t1['id']}/收口")
    t2 = open_ticket(client, 1, source_id=2, basis="加权")
    client.post(f"/api/校时单/{t2['id']}/失败回滚")
    t3 = open_ticket(client, 1, source_id=1, basis="加权")

    ticket_lines = bucket_lines(client, "校时单")
    for t, basis in ((t1, "单源"), (t2, "加权"), (t3, "加权")):
        assert any(f"/{basis}/目标{t['target_ms']}" in line for line in ticket_lines)

    # 详情接口对历史在途/收口/回滚单都能翻开复算
    for t in (t1, t2, t3):
        detail = client.get(f"/api/校时单/{t['id']}").json()
        assert detail["审计"]["复算与库存一致"] is True
        assert detail["target_ms"] == t["target_ms"]


def test_weight_jitter_then_half_dirty_retry_leaves_no_ghost(client, divergent, monkeypatch):
    # 权重抖动 + 半截失败组合：失败不留幽灵目标，重试后两臂仍可分
    for w in (3, 11, 4):
        client.patch("/api/源钟/1", json={"weight": w})
    import app.routers.syncs as sm
    real = sm.now_iso
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] == 2:
            raise RuntimeError("注入：抖动后开单半截失败")
        return real()

    monkeypatch.setattr(sm, "now_iso", flaky)
    from fastapi.testclient import TestClient
    with TestClient(client.app, raise_server_exceptions=False) as c2:
        r = c2.post("/api/校时单", json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "加权"})
        assert r.status_code == 500
    monkeypatch.undo()

    before = len(client.get("/api/校时单").json())
    t = open_ticket(client, 1, source_id=1, basis="加权")
    assert len(client.get("/api/校时单").json()) == before + 1
    assert client.get(f"/api/校时单/{t['id']}").json()["审计"]["复算与库存一致"] is True
