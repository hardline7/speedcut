import React, { useEffect, useId, useRef, useState } from "react";
import { api, clock, date, MODES, num, seconds, status } from "./model";

const PATHS = {
  plus: "M12 5v14M5 12h14",
  chevron: "m9 5 7 7-7 7",
  down: "m6 9 6 6 6-6",
  play: "M8 5l12 7-12 7z",
  pause: "M9 5v14M15 5v14",
  replay: "M4 10a8 8 0 1 1 2 8M4 5v5h5",
  check: "m5 12 4 4L19 6",
  close: "m6 6 12 12M18 6 6 18",
  settings: "M4 6h16M4 12h16M4 18h16M8 3v6M15 9v6M10 15v6",
  folder: "M3 7V5h6l2 2h10v12H3z",
  file: "M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6",
  volume: "M3 9h4l5-4v14l-5-4H3zM16 9a4 4 0 0 1 0 6m2-8a7 7 0 0 1 0 10",
  "volume-off": "M3 9h4l5-4v14l-5-4H3zM16 9l6 6m0-6-6 6",
  cut: "m13 12 7 7M8 8l4 4 8-7M7 9a2.8 2.8 0 1 0 0-5.6A2.8 2.8 0 0 0 7 9Zm0 11a2.8 2.8 0 1 0 0-5.6A2.8 2.8 0 0 0 7 20Zm2-4 3-4",
  note: "M4 5h16v12h-8l-4 3v-3H4zM8 9h8m-8 4h6",
  eye: "M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12Zm13 0a3 3 0 1 0-6 0 3 3 0 0 0 6 0Z",
  image: "M3 4h18v16H3zM3 15l6-6 4 4 3-3 5 5M16 8h1",
  search: "M15.5 15.5 21 21M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z",
  mic: "M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0zM6 11a6 6 0 0 0 12 0m-6 6v4m-4 0h8",
  film: "M3 4h18v16H3zM7 4v16M17 4v16M3 9h4m-4 6h4m10-6h4m-4 6h4",
  external: "M13 4h7v7m0-7-9 9M9 4H4v16h16v-5",
  upload: "M12 17V4m-5 5 5-5 5 5M4 17v3h16v-3",
};

export function Icon({ name, size = 18 }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={PATHS[name]} /></svg>;
}
export function Status({ project }) {
  const [label, variant] = status(project);
  return <span className={`status ${variant}`} data-testid="project-status"><i />{label}</span>;
}
export function Flow({ onExplain }) {
  return <button className="flow" type="button" aria-disabled="true" onClick={onExplain}>
    <Icon name="film" size={16} /><span>Flow / Veo</span><small>비활성 · 준비 중</small>
  </button>;
}
export function Modal({ title, onClose, children, wide = false, drawer = false, large = false, headerActions }) {
  const id = useId();
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const previous = document.activeElement;
    const dialog = document.getElementById(id);
    dialog?.querySelector("button:not([disabled]), input:not([disabled]), textarea:not([disabled])")?.focus();
    const listener = (event) => {
      if (event.key === "Escape") close.current();
      if (event.key === "Tab" && dialog) {
        const candidates = [...dialog.querySelectorAll("button, input, select, textarea, [href], iframe, [tabindex='0']")].filter((item) => !item.disabled && item.offsetParent !== null);
        if (event.shiftKey && document.activeElement === candidates[0]) { event.preventDefault(); candidates.at(-1)?.focus(); }
        if (!event.shiftKey && document.activeElement === candidates.at(-1)) { event.preventDefault(); candidates[0]?.focus(); }
      }
    };
    window.addEventListener("keydown", listener);
    return () => { window.removeEventListener("keydown", listener); previous?.focus(); };
  }, [id]);
  return <div className={`overlay ${drawer ? "drawer-overlay" : ""}`} onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section id={id} className={`dialog ${wide ? "wide" : ""} ${large ? "large" : ""} ${drawer ? "drawer" : ""}`} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`}>
      <div className="dialog-head"><h2 id={`${id}-title`}>{title}</h2>
        <div className="dialog-head-actions">{headerActions}
          <button className="icon-button" onClick={onClose} aria-label="닫기"><Icon name="close" /></button>
        </div>
      </div>
      {children}
    </section>
  </div>;
}

export function Wave({ peaks, bars = 180 }) {
  if (!peaks?.length) return <div className="wave-empty" />;
  const points = peaks.slice(0, bars);
  return <svg className="wave" viewBox="0 0 720 42" preserveAspectRatio="none" aria-hidden="true">
    <path d="M0 21h720" fill="none" stroke="currentColor" strokeOpacity=".3" />
    {points.map((value, i) => {
      const x = (i + .5) * 720 / points.length;
      const size = Math.max(1, 18 * value);
      return <path key={i} d={`M${x} ${21 - size}v${size * 2}`} stroke="currentColor" strokeWidth={720 / points.length * .63} />;
    })}
  </svg>;
}
export function Timeline({ project, assets, playhead, seek }) {
  const generating = project.mode === "gen";
  const natural = generating ? project.gen_metrics?.duration_sec || assets?.duration || 0
    : project.cut_plan?.source_duration_sec || assets?.duration || 0;
  const cuts = (project.cut_plan?.cuts || []).filter((row) => row.action === "CUT" && !row.restored);
  const markers = (key) => cuts.map((row) => {
    const left = row.source_start / natural * 100;
    const size = row.duration_sec / natural * 100;
    return key === "film" ? <button key={row.cut_id} className={`cut-block ${row.category}`} style={{ left: `${left}%`, width: `${size}%` }} title={`#${row.cut_id} ${row.reason}`} aria-label={`컷 ${row.cut_id} 위치로 이동`} onClick={(event) => { event.stopPropagation(); seek(row.source_start); }} /> :
      <span key={row.cut_id} className={`cut-block ${row.category}`} style={{ left: `${left}%`, width: `${size}%` }} />;
  });
  const jump = (event) => {
    const box = event.currentTarget.getBoundingClientRect();
    seek(Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * natural);
  };
  return <section className="panel timeline" aria-label={generating ? "제작 타임라인" : "편집 타임라인"}>
    <div className="section-head"><h2 className="micro"><Icon name="film" />TIMELINE</h2>{!generating && <div className="timeline-legend"><i />제거 구간</div>}{natural > 0 && <span className="mono push">{clock(natural)}
      {!generating && <> <b>→</b> {clock(natural - (project.manifest.saved_seconds || 0))}</>}</span>}</div>
    <div className="ruler"><span>{generating ? "영상" : "원본"}</span><div>{Array.from({ length: 6 }, (_, i) => <span key={i}>{clock(natural * i / 5)}</span>)}</div></div>
    <div className="track"><span>V1</span><div className="track-bed film" aria-label="영상 프레임" onClick={jump} style={assets?.filmstrip ? { backgroundImage: `url(${assets.filmstrip})` } : {}}>
      {!!natural && markers("film")}{natural > 0 && <i className="playhead" style={{ left: `${Math.min(100, playhead / natural * 100)}%` }} />}
    </div></div>
    <div className="track"><span>A1</span><div className="track-bed" onClick={jump}><Wave peaks={assets?.peaks} />{!!natural && markers("audio")}{natural > 0 && <i className="playhead" style={{ left: `${Math.min(100, playhead / natural * 100)}%` }} />}</div></div>
  </section>;
}

// all: 작업 기록 탭처럼 처음부터 전부 보여 줍니다(최신이 위, 스크롤로 과거까지). 아니면 최근 몇 줄만.
export function Log({ events, compact = false, all = false }) {
  const rows = (events || []).filter((row) => row.message || ["RUNNING", "DONE"].includes(row.status));
  const filtered = (all ? rows : rows.slice(compact ? -6 : -22)).reverse();
  if (!filtered.length) return <p className="empty-small">작업 이벤트가 여기에 표시됩니다.</p>;
  return <ol className={`log ${compact ? "compact" : ""}`}>{filtered.map((row, index) => <li key={`${row.at}-${index}`}>
    <span className={`log-dot ${row.type === "qa_alert" ? "alert-dot" : ""}`} />
    <time>{row.at ? new Date(row.at).toLocaleTimeString("en-GB", { hour12: false }) : "—"}</time>
    <span>{row.message || `${row.step || "프로젝트"}  ·  ${row.status === "DONE" ? "완료" : "실행 중"}`}</span>
  </li>)}</ol>;
}
export function Cuts({ project, toggle, seek, busy }) {
  const rows = (project.cut_plan?.cuts || []).filter((row) => row.action !== "KEEP_FLAGGED");
  return <section className="panel cut-list" aria-label="컷 목록">
    <div className="section-head"><h2><Icon name="cut" />컷 목록</h2><span className="count">{rows.length}</span></div>
    {rows.length ? <div className="cut-scroll"><table><thead><tr><th>구간</th><th>길이</th><th>삭제</th></tr></thead><tbody>
      {rows.map((row) => {
        const active = row.action === "CUT" && !row.restored;
        const actionable = active || row.restored;
        return <tr key={row.cut_id}>
          <td><button className="cut-seek" onClick={() => seek(row.source_start)} title={row.reason}>#{num(row.cut_id)} <b>{clock(row.source_start)}</b></button><small title={row.reason}>{row.reason}</small></td>
          <td className="mono">{seconds(row.duration_sec)}</td>
          <td><button className={`switch ${active ? "is-on" : ""}`} role="switch" aria-checked={active} aria-label={`컷 ${row.cut_id} 삭제`} disabled={busy || !actionable} onClick={() => toggle(row.cut_id)}><span /></button></td>
        </tr>;
      })}
    </tbody></table></div> : <p className="empty-small">컷 계획이 생성되면 여기에 표시됩니다.</p>}
  </section>;
}

export function Review({ project, view, onSeek, onEvidence }) {
  const qa = project.qa_report || {};
  if (view === "qa") return <div className="qa-wrap"><div className="qa-score"><b>{qa.passed ?? "—"}/{qa.total ?? "—"}</b><span>적용 검사 통과</span></div>
    <table className="qa-table"><thead><tr><th>검사</th><th>결과</th></tr></thead><tbody>{(qa.checks || []).map((check) => <tr key={check.id}>
      <td><small>{check.id}</small> {check.name}</td><td className={check.verdict?.toLowerCase()}>{check.verdict || "—"}</td>
    </tr>)}</tbody></table></div>;
  if (!project.review && !qa.review_list_top?.length) return <p className="empty-small">아직 확인할 항목이 없습니다.</p>;
  return <div className="review-list">{(qa.review_list_top || []).map((row, index) => <div className={`review-item ${row.severity.toLowerCase()}`} key={index}>
    <b>{row.qg_id} · {row.severity}</b><p>{row.title}</p>
    <div className="review-links">{(row.timecodes || []).map((tc) => <button className="text-link mono" key={tc} onClick={() => {
      const parts = tc.split(":").map(Number);
      onSeek(parts.reduce((total, part) => total * 60 + part, 0));
    }}>{tc}</button>)}{(row.evidence_frames || []).map((frame) => <button className="text-link" onClick={() => onEvidence(frame)} key={frame}>증거 프레임</button>)}</div>
  </div>)}{project.review && <pre>{project.review}</pre>}</div>;
}

export function Deliverables({ items, open, folder }) {
  return <section className="panel deliveries">
    <div className="section-head"><h2 className="micro"><Icon name="folder" />DELIVERABLES</h2><button className="text-link push" onClick={folder}><Icon name="external" size={14} />폴더 열기</button></div>
    {items.length ? <div className="delivery-row">{items.map((item) => <button key={item.key} onClick={() => open(item)}><span className={`delivery-icon ${item.kind}`}><Icon name={item.kind === "video" ? "film" : item.kind === "image" ? "image" : "file"} /></span><span><b>{item.label}</b><small>{item.name}</small></span><Icon name="chevron" size={14} /></button>)}</div> : <p className="empty-small">렌더가 끝나면 결과물이 표시됩니다.</p>}
  </section>;
}
