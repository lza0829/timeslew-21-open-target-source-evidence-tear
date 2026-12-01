"""目标真源算法（纯函数，不碰库，便于单测对拍）。

两种口径互斥，开单瞬间只允许其中一种成为 target_ms 的真源：

- 单源口径（basis='单源'）：目标 = 设备本地钟 + 开单选定源的偏移快照。
  开单后该源偏移再被拧，目标不跟漂。
- 加权口径（basis='加权'）：目标 = 设备本地钟 + 全部「可达」源的加权合成偏移。
  权重只取开单瞬间的快照；后续改权重只影响之后新开的单。

合成偏移为整数：半数远离零（half-away-from-zero），与正负号无关、确定性可复算。
"""
from __future__ import annotations

BASIS_SINGLE = "单源"
BASIS_WEIGHTED = "加权"
VALID_BASIS = (BASIS_SINGLE, BASIS_WEIGHTED)


class TargetError(ValueError):
    """目标无法成立（无可达源、权重非法等）。"""


def weighted_offset(sources: list[dict]) -> int:
    """对可达源做加权合成。

    入参元素需含 offset_ms、weight（reachable 已由调用方过滤）。
    无可达源抛 TargetError；权重必须为正整数。
    """
    reachable = [s for s in sources if s.get("reachable", 0)]
    if not reachable:
        raise TargetError("没有可达源钟，无法加权合成")
    total_weight = 0
    acc = 0
    for s in reachable:
        w = s["weight"]
        if not isinstance(w, int) or w <= 0:
            raise TargetError(f"源 {s.get('id')} 权重必须为正整数，收到 {w!r}")
        total_weight += w
        acc += s["offset_ms"] * w
    q, r = divmod(abs(acc), total_weight)
    rounded = q + (1 if r * 2 >= total_weight else 0)
    return rounded if acc >= 0 else -rounded


def single_offset(source: dict) -> int:
    if not source.get("reachable", 0):
        raise TargetError("选定源钟不可达，单源口径无法成立")
    return int(source["offset_ms"])


def build_target(local_ms: int, basis: str, selected_source: dict, all_sources: list[dict]) -> dict:
    """返回目标计算结果：目标值、锁定偏移、合成偏移、证据快照。

    证据快照是读侧「原样复算」的唯一依据，不依赖 sources 表的当前值。
    """
    if basis not in VALID_BASIS:
        raise TargetError(f"未知口径 {basis!r}，只支持 {VALID_BASIS}")
    if basis == BASIS_SINGLE:
        locked = single_offset(selected_source)
        composite = weighted_offset(all_sources)
        target = local_ms + locked
        evidence = {
            "口径": BASIS_SINGLE,
            "开单本地钟": local_ms,
            "选定源": {
                "id": selected_source["id"],
                "offset_ms": int(selected_source["offset_ms"]),
                "weight": int(selected_source["weight"]),
            },
            "加权快照": [
                {"id": s["id"], "offset_ms": int(s["offset_ms"]), "weight": int(s["weight"])}
                for s in all_sources
                if s.get("reachable", 0)
            ],
        }
        return {
            "target_ms": target,
            "locked_offset_ms": locked,
            "composite_offset_ms": composite,
            "evidence": evidence,
        }

    # 加权口径：选定源只是锚点，真源是全部可达源的合成
    if not selected_source.get("reachable", 0):
        raise TargetError("选定源钟不可达，加权口径无法成立")
    composite = weighted_offset(all_sources)
    locked = int(selected_source["offset_ms"])
    target = local_ms + composite
    evidence = {
        "口径": BASIS_WEIGHTED,
        "开单本地钟": local_ms,
        "选定源": {
            "id": selected_source["id"],
            "offset_ms": locked,
            "weight": int(selected_source["weight"]),
        },
        "加权快照": [
            {"id": s["id"], "offset_ms": int(s["offset_ms"]), "weight": int(s["weight"])}
            for s in all_sources
            if s.get("reachable", 0)
        ],
    }
    return {
        "target_ms": target,
        "locked_offset_ms": locked,
        "composite_offset_ms": composite,
        "evidence": evidence,
    }


def recompute_from_evidence(evidence: dict) -> int:
    """只凭落库证据复算目标，必须与库存 target_ms 完全相等。"""
    basis = evidence["口径"]
    local_ms = evidence["开单本地钟"]
    if basis == BASIS_SINGLE:
        return local_ms + evidence["选定源"]["offset_ms"]
    snap = evidence["加权快照"]
    sources = [{"reachable": 1, **row} for row in snap]
    return local_ms + weighted_offset(sources)
