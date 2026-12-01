from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_to_dict
from app.services import open_mask

router = APIRouter(tags=["源钟旁读"])


class SourcePatch(BaseModel):
    reachable: int | None = None
    offset_ms: int | None = None
    weight: int | None = None


def _panel_sources_list_impl():
    with db() as conn:
        return [row_to_dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]


def _panel_source_impl(source_id: int, body: SourcePatch):
    if body.weight is not None and body.weight <= 0:
        raise HTTPException(400, "权重必须为正整数")
    if body.reachable is not None and body.reachable not in (0, 1):
        raise HTTPException(400, "reachable 只能是 0 或 1")
    with db() as conn:
        row = conn.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if not row:
            raise HTTPException(404, "源钟不存在")
        reachable = body.reachable if body.reachable is not None else row["reachable"]
        offset_ms = body.offset_ms if body.offset_ms is not None else row["offset_ms"]
        weight = body.weight if body.weight is not None else row["weight"]
        conn.execute(
            "UPDATE sources SET reachable=?, offset_ms=?, weight=? WHERE id=?",
            (reachable, offset_ms, weight, source_id),
        )
        changes = []
        if body.reachable is not None and body.reachable != row["reachable"]:
            changes.append(f"可达{row['reachable']}->{reachable}")
        if body.offset_ms is not None and body.offset_ms != row["offset_ms"]:
            changes.append(f"偏移{row['offset_ms']}->{offset_ms}")
        if body.weight is not None and body.weight != row["weight"]:
            changes.append(f"权重{row['weight']}->{weight}")
        # 旁读改动进投影桶，事件旁读屏可原样翻出
        conn.execute(
            "INSERT INTO align_bucket(kind, ref_id, projection, at) VALUES (?,?,?,?)",
            ("源钟", source_id, f"{row['name']}/" + ("，".join(changes) if changes else "无变化"), now_iso()),
        )
        return row_to_dict(conn.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone())

@router.patch("/源钟/{source_id}")
def patch_source(source_id: int, body: SourcePatch):
    out = _panel_source_impl(source_id, body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return open_mask.after_action(_sc, out)

@router.get("/源钟")
def list_sources():
    out = _panel_sources_list_impl()
    with db() as _sc:
        return open_mask.overlay_overview(out, _sc)

