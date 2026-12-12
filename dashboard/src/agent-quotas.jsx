import React, { useEffect, useId, useRef, useState } from "react";
import { api } from "./model";

const resetTime = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function mainWindow(agent) {
  const windows = agent.windows || [];
  const own = windows.filter((item) => !item.group || (agent.name === "gemini" && /^Gemini Models$/i.test(item.group)));
  return (own.length ? own : windows).reduce((lowest, item) => !lowest || item.remaining < lowest.remaining ? item : lowest, null);
}

function QuotaBar({ used, label }) {
  if (used === undefined) return <span className="agent-quota-bar unavailable" aria-hidden="true" />;
  const state = used >= 85 ? "low" : used >= 65 ? "limited" : "";
  return <span className={`agent-quota-bar ${state}`} role="meter" aria-label={label}
    aria-valuemin={0} aria-valuemax={100} aria-valuenow={used}>
    <i style={{ width: `${used}%` }} />
  </span>;
}

export function AgentQuotas() {
  const [agents, setAgents] = useState([]);
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [pinned, setPinned] = useState(false);
  const strip = useRef(null);
  const id = useId();
  const active = hovered || pinned || focused;
  useEffect(() => {
    const abort = new AbortController();
    let timer;
    async function load() {
      try {
        const result = await api("/api/agents/usage", undefined, { signal: abort.signal });
        if (!abort.signal.aborted) setAgents(result.agents || []);
      } catch {
        if (!abort.signal.aborted) setAgents([]);
      } finally {
        if (!abort.signal.aborted) timer = setTimeout(load, 60000);
      }
    }
    load();
    return () => { clearTimeout(timer); abort.abort(); };
  }, []);
  useEffect(() => {
    if (!active) return;
    const close = () => { setHovered(false); setFocused(false); setPinned(false); };
    const outside = (event) => { if (!strip.current?.contains(event.target)) close(); };
    const escape = (event) => { if (event.key === "Escape") close(); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [active]);

  if (!agents.length) return null;
  const summaries = agents.map((agent) => {
    const window = mainWindow(agent);
    return { agent, used: window ? 100 - window.remaining : undefined };
  });
  const known = summaries.filter(({ used }) => used !== undefined);
  const average = known.length ? known.reduce((sum, item) => sum + item.used, 0) / known.length : undefined;
  const peak = known.reduce((highest, item) => !highest || item.used > highest.used ? item : highest, null);
  const percent = (used) => used === undefined ? "—" : `${Math.round(used)}%`;
  return <div className="agent-quotas" role="group" aria-label="AI 사용량" ref={strip}
    onPointerEnter={(event) => { if (event.pointerType !== "touch") setHovered(true); }}
    onPointerLeave={() => setHovered(false)}>
    <button type="button" className="agent-quota-trigger" aria-expanded={active} aria-controls={id}
      onFocus={(event) => { if (event.currentTarget.matches(":focus-visible")) setFocused(true); }}
      onBlur={() => setFocused(false)} onClick={() => setPinned((value) => !value)}>
      <span className="agent-quota-summary"><b>평균</b><QuotaBar used={average} label="평균 사용량" />
        <strong>{percent(average)}</strong></span>
      <span className="agent-quota-summary"><b>{peak ? `최다 ${peak.agent.label}` : "최다"}</b>
        <QuotaBar used={peak?.used} label="가장 많이 사용한 한도" /><strong>{percent(peak?.used)}</strong></span>
    </button>
    <div id={id} className="agent-quota-details" hidden={!active}>
      <b>서버 AI 사용량</b>
      {summaries.map(({ agent, used }) => <section className="agent-quota-product" key={agent.name}>
        <header><b>{agent.label}</b><strong>{used === undefined ? "한도 조회 불가" : `사용 ${percent(used)}`}</strong></header>
        {(agent.windows || []).map((item) => <div className="agent-quota-window" key={`${item.group}/${item.label}`}>
          <div><span>{[item.group, item.label].filter(Boolean).join(" · ")}</span>
            <strong>사용 {percent(100 - item.remaining)} · 남음 {percent(item.remaining)}</strong></div>
          <QuotaBar used={100 - item.remaining} label={`${agent.label} ${item.label} 사용량`} />
          {item.resets_at && <small>갱신 {resetTime.format(new Date(item.resets_at))}</small>}
        </div>)}
      </section>)}
    </div>
  </div>;
}
