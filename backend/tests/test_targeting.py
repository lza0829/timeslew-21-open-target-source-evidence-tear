"""纯算法对拍：测试自带独立口径的预期实现，不直接复用被测函数当预言机。"""
from __future__ import annotations
import pytest

from app.services.targeting import (
    BASIS_SINGLE,
    BASIS_WEIGHTED,
    TargetError,
    build_target,
    recompute_from_evidence,
    weighted_offset,
)


def _oracle_weighted(sources):
    """测试侧独立实现的加权合成（含半数远离零），与产品代码分开写。"""
    reach = [s for s in sources if s["reachable"]]
    assert reach, "夹具必须有可达源"
    num = sum(s["offset_ms"] * s["weight"] for s in reach)
    den = sum(s["weight"] for s in reach)
    sign = -1 if num < 0 else 1
    q, r = divmod(abs(num), den)
    return sign * (q + (1 if 2 * r >= den else 0))


def src(sid, off, w, reach=1):
    return {"id": sid, "offset_ms": off, "weight": w, "reachable": reach}


def test_weighted_basic_and_half_away_from_zero():
    # 120/13 = 9.23 -> 9
    assert weighted_offset([src(1, 0, 10), src(2, 40, 3)]) == 9
    # 正半数：5/2 = 2.5 -> 3
    assert weighted_offset([src(1, 1, 1), src(2, 4, 1)]) == 3
    # 负半数远离零：-5/2 = -2.5 -> -3（不是向零截断的 -2）
    assert weighted_offset([src(1, -1, 1), src(2, -4, 1)]) == -3
    # 恰好整除
    assert weighted_offset([src(1, -30, 3), src(2, 60, 7)]) == 33


def test_weighted_matches_independent_oracle_many_mixes():
    mixes = [
        [src(1, -30, 3), src(2, 60, 7)],
        [src(1, 0, 1), src(2, 1, 1), src(3, 99, 2)],
        [src(1, -7, 5), src(2, -13, 2)],
        [src(1, 100, 1)],
        [src(1, 1, 3), src(2, -1, 3)],
    ]
    for mix in mixes:
        assert weighted_offset([dict(s) for s in mix]) == _oracle_weighted(mix)


def test_weighted_ignores_unreachable():
    only = [src(1, 10, 2), src(2, 999, 99, reach=0)]
    assert weighted_offset(only) == 10


def test_weighted_no_reachable_and_bad_weight():
    with pytest.raises(TargetError):
        weighted_offset([src(1, 1, 1, reach=0)])
    with pytest.raises(TargetError):
        weighted_offset([src(1, 1, 0)])
    with pytest.raises(TargetError):
        weighted_offset([src(1, 1, -2)])


def test_build_target_single_uses_selected_source_only():
    sources = [src(1, -30, 3), src(2, 60, 7)]
    out = build_target(100_000, BASIS_SINGLE, sources[0], sources)
    assert out["target_ms"] == 100_000 - 30
    assert out["locked_offset_ms"] == -30
    # 单源真源下，合成值只作旁证，不等于目标
    assert out["composite_offset_ms"] == 33
    assert out["target_ms"] != 100_000 + out["composite_offset_ms"]


def test_build_target_weighted_uses_composite_not_selected():
    sources = [src(1, -30, 3), src(2, 60, 7)]
    out = build_target(100_000, BASIS_WEIGHTED, sources[0], sources)
    assert out["target_ms"] == 100_000 + 33
    assert out["locked_offset_ms"] == -30  # 选定源偏移仍快照留痕
    # 加权目标必须与单源臂数值分得开
    assert out["target_ms"] != 100_000 + sources[0]["offset_ms"]


def test_evidence_roundtrip_recomputes_target_for_both_basis():
    sources = [src(1, -30, 3), src(2, 60, 7)]
    for basis in (BASIS_SINGLE, BASIS_WEIGHTED):
        out = build_target(100_000, basis, sources[0], sources)
        assert recompute_from_evidence(out["evidence"]) == out["target_ms"]


def test_evidence_is_immutable_when_offsets_change_afterward():
    sources = [src(1, -30, 3), src(2, 60, 7)]
    out = build_target(100_000, BASIS_WEIGHTED, sources[0], sources)
    # 开单后把源拧花，证据快照复算结果纹丝不动
    sources[0]["offset_ms"] = 500
    sources[1]["weight"] = 1
    assert recompute_from_evidence(out["evidence"]) == 100_033
