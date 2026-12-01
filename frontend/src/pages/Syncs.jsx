import React, { useEffect, useState } from "react";
import { api } from "../api";

const panel_mark_ot21 = true
const panelRead_ot21 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Syncs() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [sources, setSources] = useState([]);
  const [deviceId, setDeviceId] = useState(1);
  const [sourceId, setSourceId] = useState(1);
  const [mode, setMode] = useState("缓变");
  const [basis, setBasis] = useState("单源");
  const [audit, setAudit] = useState(null);
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api("/校时单"), api("/设备"), api("/源钟")])
      .then(([a, b, c]) => {
        setRows(a);
        setDevices(b);
        setSources(c);
        if (b[0]) setDeviceId(b[0].id);
        if (c[0]) setSourceId(c[0].id);
      })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => {
    load();
  }, []);

  const openAudit = (id) =>
    api(`/校时单/${id}`)
      .then((d) => setAudit(d))
      .catch((e) => setErr(String(e.message || e)));

  return (
    <div>
      <h1>校时单</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="row">
          <select value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}>
            {devices.map((d) => (
              <option key={d.id} value={d.id}>{d.name}</option>
            ))}
          </select>
          <select value={sourceId} onChange={(e) => setSourceId(Number(e.target.value))}>
            {sources.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </select>
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option>缓变</option>
            <option>步进</option>
          </select>
          <select value={basis} onChange={(e) => setBasis(e.target.value)} title="目标听谁">
            <option value="单源">目标锁开单选定单源</option>
            <option value="加权">按可达源加权合成</option>
          </select>
          <button
            className="primary"
            onClick={() =>
              api("/校时单", {
                method: "POST",
                body: JSON.stringify({ device_id: deviceId, source_id: sourceId, mode, target_basis: basis }),
              })
                .then(load)
                .catch((e) => setErr(String(e.message || e)))
            }
          >
            开校时单
          </button>
        </div>
        <p className="muted" style={{ fontSize: "0.78rem", marginTop: "0.5rem", marginBottom: 0 }}>
          开单瞬间只有所选口径是目标真源；单源=本地钟+选定源偏移快照，加权=本地钟+全部可达源权重合成。
        </p>
      </div>

      <table style={{ marginTop: "1rem" }}>
        <thead>
          <tr>
            <th>ID</th><th>设备</th><th>模式</th><th>听谁</th><th>状态</th>
            <th>目标ms</th><th>剩余ms</th><th>动作</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id}>
              <td>
                <button className="linklike" onClick={() => openAudit(t.id)} title="翻开审计行">#{t.id}</button>
              </td>
              <td>{t.device_id}</td>
              <td>{t.mode}</td>
              <td>
                <span className={t.target_basis === "单源" ? "badge" : "badge ok"}>{t.target_basis}</span>
              </td>
              <td>{t.status}</td>
              <td className="mono">{t.target_ms}</td>
              <td className="mono">{t.remain_ms}</td>
              <td className="row">
                <button
                  disabled={t.status !== "在途"}
                  onClick={() => api(`/校时单/${t.id}/收口`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}
                >
                  收口
                </button>
                <button
                  className="warn"
                  disabled={t.status !== "在途"}
                  onClick={() => api(`/校时单/${t.id}/失败回滚`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}
                >
                  回滚
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {audit && (
        <div className="card" style={{ marginTop: "1rem" }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>审计行 · 单 #{audit.id}</h2>
            <button onClick={() => setAudit(null)}>收起</button>
          </div>
          <div className="row" style={{ marginTop: "0.5rem" }}>
            <span className="badge">库存口径：{audit.审计.库存口径}</span>
            <span className="mono">库存目标：{audit.审计.库存目标}</span>
            <span className={audit.审计.复算与库存一致 ? "badge ok" : "badge warn"}>
              证据原样复算{audit.审计.复算与库存一致 ? "一致" : "不一致"}：{audit.审计.证据原样复算}
            </span>
          </div>
          <table style={{ marginTop: "0.75rem" }}>
            <thead>
              <tr><th>口径臂</th><th>快照复算（开单证据）</th><th>现读重算（源已可能被拧）</th><th>本单真源</th></tr>
            </thead>
            <tbody>
              <tr>
                <td>选定源口径（单源臂）</td>
                <td className="mono">{audit.审计.单源臂.快照复算}</td>
                <td className="mono">{audit.审计.单源臂.现读重算 ?? "—"}</td>
                <td>{audit.审计.单源臂.是否本单真源 ? "✅ 真源" : "—"}</td>
              </tr>
              <tr>
                <td>加权合成口径（加权臂）</td>
                <td className="mono">{audit.审计.加权臂.快照复算}</td>
                <td className="mono">{audit.审计.加权臂.现读重算 ?? "无可达源"}</td>
                <td>{audit.审计.加权臂.是否本单真源 ? "✅ 真源" : "—"}</td>
              </tr>
            </tbody>
          </table>
          <p className="muted" style={{ fontSize: "0.78rem", marginTop: "0.5rem", marginBottom: 0 }}>
            两臂同屏分得清；快照复算凭库内证据独立复原，现读重算只作对照、永不回写库存目标。
          </p>
        </div>
      )}
      {err && <div className="err">{err}</div>}
    </div>
  );
}
