import React, { useEffect, useState } from "react";
import { api } from "./model";
import { filmStages } from "./filmstages";

// 제작 화면 맨 위 "지금 제작 중" 탭 줄: 동시에 만드는 영상들을 오가며 봅니다.
const STEP = { film_research: "자료 조사", film_script: "대본", film_voice: "음성", film_render: "애니메이션", film_publish: "완성" };

function note(row, now) {
  const minutes = Math.max(0, Math.round((now - Date.parse(row.updated_at)) / 60000));
  if (row.status === "DONE") return `완성 · ${minutes < 1 ? "방금" : `${minutes}분 전`}`;
  if (row.status === "BLOCKED") return "멈춤 · 확인 필요";
  if (row.presentation === "dub") {
    if (row.status === "WAITING_HUMAN_REVIEW") return "가편집 확인 대기";
    const phase = { film_research: "영상 분석", film_script: "대본 확인", film_voice: "더빙 맞춤", film_render: "영상 합성", film_publish: "결과 저장" };
    return (phase[row.step] || "준비") + " 중";
  }
  if (row.status === "WAITING_HUMAN_REVIEW") return `${STEP[row.step] || "결과"} 확인 대기`;
  if (row.status === "WAITING_CLAUDE") return "AI 작성 대기";
  const stages = row.step === "film_render" && row.presentation !== "footage" ? filmStages(row.events, now) : null;
  const total = row.started_at ? ` · 제작 ${Math.max(0, Math.floor((now - Date.parse(row.started_at)) / 60000))}분째` : "";
  if (stages?.current) return `${stages.revise ? "수정" : "애니"} ${stages.current.index + 1}/${stages.current.count} ${stages.current.label}${total}`;
  const name = row.step === "film_render" && row.presentation === "footage" ? "클립 합성" : STEP[row.step];
  return `${name || "준비"} 중${total}`;
}

export function ProductionTabs({ current, now, onChoose }) {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    let alive = true;
    const load = () => api("/api/production").then((data) => { if (alive) setRows(data); }).catch(() => {});
    load();
    const timer = setInterval(load, 5000);
    return () => { alive = false; clearInterval(timer); };
  }, []);
  if (!rows.length || (rows.length === 1 && rows[0].id === current)) return null;
  const running = rows.filter((row) => row.status === "RUNNING").length;
  return <nav className="prod-tabs" aria-label="지금 제작 중인 영상">
    <span className="prod-label">{running ? `제작 중 ${running}` : "최근"}</span>
    <div className="prod-scroll">{rows.map((row) => <button key={row.id} aria-current={row.id === current ? "page" : undefined}
      className={`prod-tab ${row.status.toLowerCase()}`} onClick={() => row.id !== current && onChoose(row.id)} title={row.title}>
      <i className="prod-dot" />
      <span><b>{row.title}</b><small>{note(row, now)}</small></span>
    </button>)}</div>
  </nav>;
}
