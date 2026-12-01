from __future__ import annotations
import json
import sqlite3
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now_iso, row_to_dict
from app.services.targeting import (
    BASIS_SINGLE,
    BASIS_WEIGHTED,
    VALID_BASIS,
    TargetError,
    build_target,
    recompute_from_evidence,
    weighted_offset,
)
from app.services import open_mask

router = APIRouter(tags=["校时单"])


class OpenSync(BaseModel):
    device_id: int
    source_id: int
    mode: str = Field(description="步进 或 缓变")
    target_basis: str = Field(default=BASIS_SINGLE, description="目标听谁：单源 或 加权")


def _parse_evidence(t: dict) -> dict | None:
    raw = t.get("target_evidence")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _ticket_view(conn, t) -> dict:
    """列表/对读共用的目标列：库存口径 + 现读剩余，证据原样带出。"""
    d = conn.execute("SELECT local_ms FROM devices WHERE id=?", (t["device_id"],)).fetchone()
    out = row_to_dict(t)
    out["target_evidence"] = _parse_evidence(out)
    out["remain_ms"] = (t["target_ms"] - d["local_ms"]) if d else None
    return out


def _panel_tickets_impl():
    with db() as conn:
        rows = conn.execute("SELECT * FROM sync_tickets ORDER BY id DESC").fetchall()
        return [_ticket_view(conn, r) for r in rows]


@router.get("/校时单/{ticket_id}")
def get_ticket(ticket_id: int):
    """校时单详情：两臂同屏，且每臂都能从库原样复算。"""
    with db() as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        view = _ticket_view(conn, t)
        evidence = view["target_evidence"] or {}

        # 单源臂：证据快照复算（必须等于库存目标，当本单就是单源口径时）
        single_snapshot = (
            evidence.get("开单本地钟", 0) + evidence["选定源"]["offset_ms"]
            if evidence
            else None
        )
        # 加权臂：用证据里的加权快照复算
        weighted_snapshot = None
        if evidence and evidence.get("加权快照"):
            weighted_snapshot = evidence["开单本地钟"] + weighted_offset(
                [{"reachable": 1, **row} for row in evidence["加权快照"]]
            )

        # 现读重算：反映开单后源旁读被拧成什么样，但绝不回写库存目标
        sources = [row_to_dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]
        device = conn.execute("SELECT * FROM devices WHERE id=?", (t["device_id"],)).fetchone()
        selected = next((s for s in sources if s["id"] == t["source_id"]), None)
        live_single = device["local_ms"] + selected["offset_ms"] if selected and selected["reachable"] else None
        try:
            live_weighted = device["local_ms"] + weighted_offset(sources)
        except TargetError:
            live_weighted = None

        # 原样复算：仅凭库内证据，必须与 target_ms 一致
        stored_recompute = recompute_from_evidence(evidence) if evidence else None

        view["审计"] = {
            "库存目标": t["target_ms"],
            "库存口径": t["target_basis"],
            "证据原样复算": stored_recompute,
            "复算与库存一致": stored_recompute == t["target_ms"] if stored_recompute is not None else None,
            "单源臂": {
                "快照复算": single_snapshot,
                "现读重算": live_single,
                "是否本单真源": t["target_basis"] == BASIS_SINGLE,
            },
            "加权臂": {
                "快照复算": weighted_snapshot,
                "现读重算": live_weighted,
                "是否本单真源": t["target_basis"] == BASIS_WEIGHTED,
            },
        }
        return view


def _panel_open_impl(body: OpenSync):
    if body.mode not in ("步进", "缓变"):
        raise HTTPException(400, "mode 只能是 步进 或 缓变")
    if body.target_basis not in VALID_BASIS:
        raise HTTPException(400, f"target_basis 只能是 {VALID_BASIS[0]} 或 {VALID_BASIS[1]}")
    with db() as conn:
        device = conn.execute("SELECT * FROM devices WHERE id=?", (body.device_id,)).fetchone()
        source = conn.execute("SELECT * FROM sources WHERE id=?", (body.source_id,)).fetchone()
        if not device or not source:
            raise HTTPException(404, "设备或源钟不存在")
        if not source["reachable"]:
            raise HTTPException(409, "源钟不可达")
        open_n = conn.execute(
            "SELECT COUNT(*) AS c FROM sync_tickets WHERE device_id=? AND status='在途'",
            (body.device_id,),
        ).fetchone()["c"]
        if open_n:
            raise HTTPException(409, "该设备已有在途校时单")

        sources = [row_to_dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]
        try:
            calc = build_target(device["local_ms"], body.target_basis, row_to_dict(source), sources)
        except TargetError as exc:
            raise HTTPException(409, str(exc))

        # 开单瞬间：只有 target_basis 指定的那一套算法是真源，写唯一 target_ms
        try:
            cur = conn.execute(
                """
                INSERT INTO sync_tickets(
                  device_id, source_id, mode, status, target_ms, locked_offset_ms,
                  target_basis, composite_offset_ms, target_evidence, opened_at, detail
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    body.device_id,
                    body.source_id,
                    body.mode,
                    "在途",
                    calc["target_ms"],
                    calc["locked_offset_ms"],
                    body.target_basis,
                    calc["composite_offset_ms"],
                    json.dumps(calc["evidence"], ensure_ascii=False, sort_keys=True),
                    now_iso(),
                    f"开单模式={body.mode}/口径={body.target_basis}",
                ),
            )
        except sqlite3.IntegrityError:
            # 唯一索引兜底：并发双开时后者拿 409，事务随 db() 回滚，无脏目标
            raise HTTPException(409, "该设备已有在途校时单（并发冲突）")
        tid = cur.lastrowid
        conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("校时中", body.device_id))
        conn.execute(
            "INSERT INTO align_bucket(kind, ref_id, projection, at) VALUES (?,?,?,?)",
            (
                "校时单",
                tid,
                f"在途/{body.mode}/{body.target_basis}/目标{calc['target_ms']}",
                now_iso(),
            ),
        )
        return _ticket_view(
            conn, conn.execute("SELECT * FROM sync_tickets WHERE id=?", (tid,)).fetchone()
        )


def _panel_close_impl(ticket_id: int):
    with db() as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        if t["status"] != "在途":
            raise HTTPException(409, "校时单不在途")
        conn.execute(
            "UPDATE sync_tickets SET status=?, closed_at=? WHERE id=?",
            ("已收口", now_iso(), ticket_id),
        )
        conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("空闲", t["device_id"]))
        return _ticket_view(
            conn, conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        )


def _panel_rollback_impl(ticket_id: int):
    with db() as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        if t["status"] != "在途":
            raise HTTPException(409, "仅在途单可回滚")
        conn.execute(
            "UPDATE sync_tickets SET status=?, closed_at=?, detail=? WHERE id=?",
            ("已回滚", now_iso(), (t["detail"] or "") + " | 失败回滚", ticket_id),
        )
        conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("空闲", t["device_id"]))
        return _ticket_view(
            conn, conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        )

@router.post("/校时单")
def open_ticket(body: OpenSync):
    out = _panel_open_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return open_mask.after_action(_sc, out)

@router.get("/校时单")
def list_tickets():
    out = _panel_tickets_impl()
    with db() as _sc:
        return open_mask.overlay_overview(out, _sc)

@router.post("/校时单/{ticket_id}/收口")
def close_ticket(ticket_id: int):
    out = _panel_close_impl(ticket_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return open_mask.after_action(_sc, out)

@router.post("/校时单/{ticket_id}/失败回滚")
def rollback_ticket(ticket_id: int):
    out = _panel_rollback_impl(ticket_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return open_mask.after_action(_sc, out)

