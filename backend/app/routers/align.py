from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import now_iso, row_to_dict
from app.routers.syncs import _ticket_view
from app.services import open_mask
from app.services import open_mask_ledger
from app.services import open_mask_panel

router = APIRouter(tags=["对读屏"])


def _panel_align_impl():
    # 整屏读自同一个连接的同一快照：目标格与拧表剩余必然同一次刷新一起跳变
    with db() as conn:
        devices = [row_to_dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY id").fetchall()]
        sources = [row_to_dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]
        ticket_rows = conn.execute("SELECT * FROM sync_tickets ORDER BY id DESC LIMIT 20").fetchall()
        tickets = [_ticket_view(conn, r) for r in ticket_rows]
        latest_slew_ids = [
            r["id"]
            for r in conn.execute(
                """
                SELECT MAX(id) AS id FROM slew_runs GROUP BY ticket_id
                """
            ).fetchall()
        ]
        if latest_slew_ids:
            placeholders = ",".join("?" * len(latest_slew_ids))
            slews = [
                row_to_dict(r)
                for r in conn.execute(
                    f"SELECT * FROM slew_runs WHERE id IN ({placeholders}) ORDER BY id DESC",
                    latest_slew_ids,
                ).fetchall()
            ]
        else:
            slews = []
        stamps = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id DESC LIMIT 20").fetchall()]
        drifts = [row_to_dict(r) for r in conn.execute("SELECT * FROM drift_rows ORDER BY id DESC LIMIT 20").fetchall()]

        for d in devices:
            conn.execute(
                "INSERT INTO align_bucket(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                ("设备", d["id"], f"{d['name']}:{d['local_ms']}/{d['sync_state']}", now_iso()),
            )
        for t in tickets:
            conn.execute(
                "INSERT INTO align_bucket(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                (
                    "校时单",
                    t["id"],
                    f"{t['status']}/{t['mode']}/{t['target_basis']}/目标{t['target_ms']}/剩余{t['remain_ms']}",
                    now_iso(),
                ),
            )
        bucket = [row_to_dict(r) for r in conn.execute("SELECT * FROM align_bucket ORDER BY id DESC LIMIT 30").fetchall()]
        return {
            "设备": devices,
            "源钟": sources,
            "校时单": tickets,
            "拧表": slews,
            "写戳": stamps,
            "漂移": drifts,
            "投影桶": bucket,
        }

@router.get("/对读")
def align_view():
    out = _panel_align_impl()
    with db() as _sc:
        return open_mask_panel.panel_align_overlay(open_mask_ledger.shadow_align_counts(open_mask.overlay_overview(out, _sc)), _sc)

