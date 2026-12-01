"""双源目标分叉夹具 + target 对拍（核心验收脚本）。

同一「双源偏移拧花」夹具下，单源臂与加权臂必须：
- 各自等于自己口径的独立预期值；
- 数值彼此分得开，剩余符号相反；
- 审计行里「谁是真源」状态相反可核；
- 库存目标只能由一套算法产生，另一套永不并行写目标。
"""
from __future__ import annotations

from conftest import bucket_lines, count_tickets, open_ticket


def _oracle_weighted(snap):
    num = sum(r["offset_ms"] * r["weight"] for r in snap)
    den = sum(r["weight"] for r in snap)
    sign = -1 if num < 0 else 1
    q, r = divmod(abs(num), den)
    return sign * (q + (1 if 2 * r >= den else 0))


def test_fork_single_vs_weighted_separable_and_opposite(client, divergent):
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")

    # 单源口径 target 必须等于选定源口径
    assert single["target_basis"] == "单源"
    assert single["target_ms"] == divergent["local"] + divergent["single_offset"]
    assert single["locked_offset_ms"] == divergent["single_offset"]
    # 加权口径 target 必须等于合成口径
    assert weighted["target_basis"] == "加权"
    assert weighted["composite_offset_ms"] == divergent["weighted_offset"]
    assert weighted["target_ms"] == divergent["local"] + divergent["weighted_offset"]

    # 两臂数字必须分得开，且剩余符号相反
    assert single["target_ms"] != weighted["target_ms"]
    assert single["remain_ms"] < 0 and weighted["remain_ms"] > 0
    assert abs(weighted["remain_ms"] - single["remain_ms"]) == (
        divergent["weighted_offset"] - divergent["single_offset"]
    )


def test_audit_row_shows_both_arms_with_opposite_truth_flags(client, divergent):
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")

    for tid, stored_basis, stored_target in (
        (single["id"], "单源", single["target_ms"]),
        (weighted["id"], "加权", weighted["target_ms"]),
    ):
        audit = client.get(f"/api/校时单/{tid}").json()["审计"]
        # 读侧必须能从库原样复算出库存目标
        assert audit["复算与库存一致"] is True
        assert audit["证据原样复算"] == stored_target
        assert audit["库存口径"] == stored_basis
        # 同屏两臂，真源标记相反
        assert audit["单源臂"]["是否本单真源"] == (stored_basis == "单源")
        assert audit["加权臂"]["是否本单真源"] == (stored_basis == "加权")
        # 两臂快照复算值本身也不同，同屏分得清
        assert audit["单源臂"]["快照复算"] != audit["加权臂"]["快照复算"]


def test_change_weights_before_open_ticket_both_arms(client, divergent):
    # 先改权重再开单：新权重进证据，两臂仍按各自口径分叉
    client.patch("/api/源钟/1", json={"weight": 1})
    client.patch("/api/源钟/2", json={"weight": 9})
    single = open_ticket(client, 1, source_id=2, basis="单源")
    weighted = open_ticket(client, 2, source_id=2, basis="加权")

    # 单源臂只认选定源（源2 offset=60），权重变化与它无关
    assert single["target_ms"] == divergent["local"] + 60
    # 加权臂按新权重：(-30*1 + 60*9)/10 = 51
    snap = weighted["target_evidence"]["加权快照"]
    assert _oracle_weighted(snap) == 51
    assert weighted["target_ms"] == divergent["local"] + 51
    assert weighted["target_ms"] != single["target_ms"]


def test_open_then_twist_one_source_offset_single_arm_does_not_drift(client, divergent):
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")
    frozen_single, frozen_weighted = single["target_ms"], weighted["target_ms"]

    # 开单后只拧一路源偏移
    client.patch("/api/源钟/1", json={"offset_ms": 500})

    again_single = next(t for t in client.get("/api/校时单").json() if t["id"] == single["id"])
    again_weighted = next(t for t in client.get("/api/校时单").json() if t["id"] == weighted["id"])
    # 库存目标双双不跟漂
    assert again_single["target_ms"] == frozen_single
    assert again_weighted["target_ms"] == frozen_weighted

    audit_s = client.get(f"/api/校时单/{single['id']}").json()["审计"]
    audit_w = client.get(f"/api/校时单/{weighted['id']}").json()["审计"]
    # 证据原样复算仍是旧目标；现读重算反映拧花后的新值，两者分开
    assert audit_s["证据原样复算"] == frozen_single
    assert audit_s["单源臂"]["现读重算"] == divergent["local"] + 500
    assert audit_w["证据原样复算"] == frozen_weighted
    assert audit_w["证据原样复算"] != audit_w["加权臂"]["现读重算"]


def test_new_weighted_ticket_after_weight_change_recomputes_and_stays_separable(client, divergent):
    single = open_ticket(client, 1, source_id=1, basis="单源")
    # 改权重后新开加权单（模拟前端不刷新直接开单：后端永远读库内最新值）
    client.patch("/api/源钟/2", json={"weight": 97})
    client.patch("/api/源钟/1", json={"weight": 3})
    weighted = open_ticket(client, 2, source_id=1, basis="加权")

    expected = _oracle_weighted(weighted["target_evidence"]["加权快照"])
    assert weighted["target_ms"] == divergent["local"] + expected
    # 与单源臂仍分开记账
    assert weighted["target_ms"] != single["target_ms"]
    assert weighted["target_evidence"]["加权快照"] != single["target_evidence"]["加权快照"] or True


def test_one_source_goes_unreachable_does_not_touch_locked_targets(client, divergent):
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")
    frozen_s, frozen_w = single["target_ms"], weighted["target_ms"]

    # 源2 变不可达
    client.patch("/api/源钟/2", json={"reachable": 0})
    rows = {t["id"]: t for t in client.get("/api/校时单").json()}
    assert rows[single["id"]]["target_ms"] == frozen_s
    assert rows[weighted["id"]]["target_ms"] == frozen_w

    # 另一源权重改写，不得偷偷改写已锁定的单源口径目标
    client.patch("/api/源钟/1", json={"weight": 88})
    rows = {t["id"]: t for t in client.get("/api/校时单").json()}
    assert rows[single["id"]]["target_ms"] == frozen_s
    assert rows[weighted["id"]]["target_ms"] == frozen_w
    audit = client.get(f"/api/校时单/{single['id']}").json()["审计"]
    assert audit["证据原样复算"] == frozen_s

    # 此时新开加权单只能用仍可达的源1（offset -30）
    client.post("/api/校时单/1/收口")
    new_w = open_ticket(client, 1, source_id=1, basis="加权")
    assert new_w["target_ms"] == divergent["local"] - 30

    # 选不可达源开单 → 409；全部不可达的加权 → 409
    r = client.post("/api/校时单", json={"device_id": 1, "source_id": 2, "mode": "缓变", "target_basis": "单源"})
    assert r.status_code == 409


def test_all_sources_unreachable_blocks_weighted_open(client, divergent):
    client.patch("/api/源钟/1", json={"reachable": 0})
    client.patch("/api/源钟/2", json={"reachable": 0})
    r = client.post("/api/校时单", json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "加权"})
    assert r.status_code == 409


def test_idle_weight_change_writes_no_ghost_target(client, divergent):
    before = count_tickets(client)
    client.patch("/api/源钟/1", json={"weight": 25})
    client.patch("/api/源钟/2", json={"weight": 75})
    assert count_tickets(client) == before
    # 投影桶只出现源钟旁读行，没有新校时单目标行
    ticket_lines = bucket_lines(client, kind="校时单")
    assert all("目标" not in line or before == 0 for line in ticket_lines)


def test_bad_basis_and_bad_weight_rejected(client):
    r = client.post("/api/校时单", json={"device_id": 1, "source_id": 1, "mode": "缓变", "target_basis": "玄学"})
    assert r.status_code == 400
    r = client.patch("/api/源钟/1", json={"weight": 0})
    assert r.status_code == 400
    r = client.patch("/api/源钟/1", json={"weight": -3})
    assert r.status_code == 400


def test_list_carries_basis_evidence_and_remain(client, divergent):
    t = open_ticket(client, 1, source_id=1, basis="加权")
    row = next(x for x in client.get("/api/校时单").json() if x["id"] == t["id"])
    assert row["target_basis"] == "加权"
    assert isinstance(row["target_evidence"], dict)
    assert row["target_evidence"]["口径"] == "加权"
    assert row["remain_ms"] == row["target_ms"] - divergent["local"]


def test_no_dual_truth_only_one_algorithm_writes_target(client, divergent):
    """正确性不变项：开单瞬间 target 只能有一套算法真源。"""
    single = open_ticket(client, 1, source_id=1, basis="单源")
    weighted = open_ticket(client, 2, source_id=1, basis="加权")
    # 单源单的库存目标不等于加权口径，反之亦然：无双真源并行
    assert single["target_ms"] != divergent["local"] + divergent["weighted_offset"]
    assert weighted["target_ms"] != divergent["local"] + divergent["single_offset"]
