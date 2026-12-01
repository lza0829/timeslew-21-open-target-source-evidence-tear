import React, { useEffect, useState } from "react";
import { api } from "../api";

const panel_mark_ot21 = true
const panelRead_ot21 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Sources() {
  const [rows, setRows] = useState([]);
  const [drafts, setDrafts] = useState({});
  const [err, setErr] = useState("");
  const load = () =>
    api("/源钟")
      .then((r) => {
        setRows(r);
        setDrafts(Object.fromEntries(r.map((s) => [s.id, { weight: s.weight, offset_ms: s.offset_ms }])));
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);

  const patch = (id, body) =>
    api(`/源钟/${id}`, { method: "PATCH", body: JSON.stringify(body) })
      .then(load)
      .catch((e) => setErr(String(e.message || e)));

  const setDraft = (id, field, value) =>
    setDrafts((d) => ({ ...d, [id]: { ...d[id], [field]: value } }));

  return (
    <div>
      <h1>源钟旁读</h1>
      <p className="lead">参考源可达性、偏移与权重；权重直接参与加权口径合成，改完即落库。</p>
      <div className="grid">
        {rows.map((s) => {
          const draft = drafts[s.id] || { weight: s.weight, offset_ms: s.offset_ms };
          return (
            <div className="card" key={s.id}>
              <h2>{s.name}</h2>
              <div className="metric-label">偏移</div>
              <div className="metric">{s.offset_ms} ms</div>
              <div className="row">
                <span className="badge">权重 {s.weight}</span>
                <span className={s.reachable ? "badge ok" : "badge warn"}>{s.reachable ? "可达" : "不可达"}</span>
              </div>

              <div className="row" style={{ marginTop: "0.6rem" }}>
                <label className="muted" style={{ fontSize: "0.8rem" }}>
                  权重
                  <input
                    type="number"
                    min="1"
                    value={draft.weight}
                    onChange={(e) => setDraft(s.id, "weight", Number(e.target.value))}
                    style={{ width: "5.5rem", marginLeft: "0.4rem" }}
                  />
                </label>
                <button
                  className="primary"
                  disabled={!Number.isInteger(draft.weight) || draft.weight <= 0 || draft.weight === s.weight}
                  onClick={() => patch(s.id, { weight: draft.weight })}
                >
                  存权重
                </button>
              </div>
              <div className="row">
                <button onClick={() => patch(s.id, { weight: s.weight + 10 })}>权重 +10</button>
                <button onClick={() => patch(s.id, { weight: Math.max(1, s.weight - 10) })}>权重 -10</button>
              </div>

              <div className="row" style={{ marginTop: "0.6rem" }}>
                <label className="muted" style={{ fontSize: "0.8rem" }}>
                  偏移 ms
                  <input
                    type="number"
                    value={draft.offset_ms}
                    onChange={(e) => setDraft(s.id, "offset_ms", Number(e.target.value))}
                    style={{ width: "6.5rem", marginLeft: "0.4rem" }}
                  />
                </label>
                <button
                  className="primary"
                  disabled={!Number.isInteger(draft.offset_ms) || draft.offset_ms === s.offset_ms}
                  onClick={() => patch(s.id, { offset_ms: draft.offset_ms })}
                >
                  存偏移
                </button>
              </div>
              <div className="row">
                <button onClick={() => patch(s.id, { offset_ms: s.offset_ms + 20 })}>偏移 +20ms</button>
                <button onClick={() => patch(s.id, { reachable: s.reachable ? 0 : 1 })}>
                  {s.reachable ? "置不可达" : "置可达"}
                </button>
              </div>
            </div>
          );
        })}
      </div>
      {err && <div className="err">{err}</div>}
    </div>
  );
}
