import React from "react";
import { clock, num, seconds, studioName } from "./model";
import { Icon, Log } from "./widgets";
import { filmStages } from "./filmstages";

const EDIT_LABELS = [
  "SYNC", "TRANSCRIPT", "TAKES", "CLEAN CUT", "CONTENT CUT", "VISUAL FX", "ROUGH CUT",
  "RE-EDIT", "QA GATE", "MASTER", "PACKAGE", "REPORT", "UPLOAD",
];
const CATEGORY = { filler: "습관어", silence: "무음", content: "내용", manual: "수동" };

export function filmConcatActivity(events = []) {
  const run = events.findLast((row) => row.run_id)?.run_id;
  let phase = null;
  for (const row of events) {
    if (row.run_id !== run || row.type !== "live_log") continue;
    const text = row.message || "";
    if (/의 Concat 앱 연결 대기|의 Concat 앱 연결을 기다립니다/.test(text)) phase = "waiting";
    else if (/Concat 타임라인 렌더 작업을 맡겼습니다/.test(text)) phase ||= "queued";
    else if (/Concat 타임라인 렌더 작업을 시작했습니다/.test(text)) phase = "assembling";
    else if (/만든 Concat 타임라인 렌더 결과를 받았습니다/.test(text)) phase = "saving";
  }
  if (phase === "waiting") return { label: "Concat 연결 대기", detail: "영상과 음악은 준비됐습니다. PC의 Concat 앱이 연결되면 자동으로 최종 합성을 시작합니다." };
  if (phase === "queued") return { label: "Concat 합성 대기" };
  if (phase === "assembling") return { label: "Concat에서 최종 합성 중" };
  if (phase === "saving") return { label: "완성 영상 저장 중" };
  return null;
}

// 애니메이션(FILM) 단계에서 Claude가 마지막으로 한 일을 사람 말로 바꿉니다.
export function filmActivity(events) {
  const row = [...(events || [])].reverse().find((item) => /^(Claude|Codex|Grok|Gemini|Antigravity) · /.test(item.message || ""));
  if (!row) return null;
  const text = row.message.replace(/^\S+ · /, "");
  const [tool, ...rest] = text.split(" ");
  const detail = rest.join(" ");
  const file = (detail.split(/[\\/]/).pop() || "").slice(0, 40);
  let label = "작업 중";
  if (/still\.mjs/.test(detail)) label = "확인용 정지 화면 렌더";
  else if (/video\.mjs|render\/video/.test(detail)) label = "영상 렌더";
  else if (/mix\.py|mix\.wav/.test(detail)) label = "소리 믹스";
  else if (/mux\.sh|final\.mp4/.test(detail)) label = "최종 영상 합치기";
  else if (/asr_check/.test(detail)) label = "음성 확인";
  else if (/^(Write|Edit|MultiEdit)$/.test(tool)) label = /\.(js|mjs|html|css|py|sh)$/.test(detail) ? `코드 작성 · ${file}` : `문서 작성 · ${file}`;
  else if (tool === "Read") label = /\.(jpe?g|png)$/i.test(detail) ? `렌더 화면 확인 · ${file}` : `자료 읽기 · ${file}`;
  else if (/^(Bash|PowerShell)$/.test(tool)) label = "명령 실행";
  else if (/^(WebFetch|WebSearch)$/.test(tool)) label = "웹에서 사실 확인";
  else if (tool === "Agent" || tool === "Task") label = "보조 작업";
  else if (tool === "끝") label = "마무리";
  else label = text.slice(0, 60);
  return { label, at: row.at };
}

export function StageBoard({ project, assets, step, name, done, seek, now }) {
  const generating = ["gen", "film"].includes(project.mode);
  const planned = project.cut_plan?.cuts?.filter((row) => row.action === "CUT");
  const early = project.clean_cuts?.filter((row) => row.enabled);
  const cut = step >= 5 && planned?.length ? planned[0] : step >= 3 ? early?.[0] : null;
  const start = cut?.source_start ?? cut?.start ?? 0;
  const end = cut?.source_end ?? cut?.end ?? 0;
  const tile = assets?.duration ? Math.min(11, Math.max(0, Math.floor(start / assets.duration * 12))) : 0;
  const thumbnail = assets?.filmstrip && {
    backgroundImage: `url(${assets.filmstrip})`, backgroundPosition: `${tile / 11 * 100}% center`,
  };
  return <div className="stage-board stage-left">
    <section className="panel stage-now" aria-label="현재 단계">
      <div className="micro">CURRENT STAGE</div>
      <span className="stage-number">{done ? <Icon name="check" /> : step >= 0 ? num(step + 1) : "—"}</span>
      <strong className="micro stage-key">{done ? "THAT’S A WRAP" : generating ? studioName(project) : EDIT_LABELS[step] || "STANDBY"}</strong>
      <h2>{name}</h2>
    </section>
    <section className="panel stage-cut" aria-label={generating ? "씬 미리보기" : "컷 미리보기"}>
      <div className="micro">{done ? "MASTER" : generating ? "SCENE PREVIEW" : "CUT PREVIEW"}</div>
      {cut && !done ? <button type="button" className="stage-cut-button" onClick={() => seek(start)} title="원본 구간으로 이동">
        <div className="stage-thumb removed" style={thumbnail}><i /></div>
        <span className="micro cut-category">CUT {num(cut.cut_id ?? cut.id)} · {CATEGORY[cut.category ?? cut.type]}</span>
        <b>{cut.reason}</b><span className="mono cut-time">{clock(start)} <em>−{seconds(cut.duration_sec ?? (end - start))}</em></span>
      </button> : <><div className="stage-thumb" style={done ? thumbnail : undefined}><Icon name={done ? "check" : "film"} size={20} /></div>
        <p>{done ? "전체본 제작 완료" : project.mode === "film" ? <FilmNow project={project} now={now} />
          : generating ? "렌더를 시작하면 씬과 비트가 표시됩니다." : "컷을 분석하면 원본 구간이 표시됩니다."}</p></>}
    </section>
  </div>;
}

function FilmNow({ project, now }) {
  const activity = filmActivity(project.events);
  const stage = filmStages(project.events, now || Date.now());
  const last = Date.parse(project.film_live?.last_event_at || activity?.at || "");
  const idle = Number.isFinite(last) ? Math.max(0, Math.round(((now || Date.now()) - last) / 60000)) : null;
  if (project.status !== "RUNNING") return project.status === "BLOCKED" ? "중단됨 · 작업 기록을 확인해 주세요." : "대기 중";
  const concat = project.step === "film_render" ? filmConcatActivity(project.events) : null;
  if (concat) return <span className="film-now"><b>{concat.label}</b>{concat.detail && <small>{concat.detail}</small>}</span>;
  return <span className="film-now">
    {stage?.current && <b className="film-stage-now">{stage.current.index + 1}/{stage.current.count} · {stage.current.label} <em>{stage.current.minutes}분째</em></b>}
    <b>지금: {activity?.label || (project.step === "film_research" ? "자료 조사" : project.step === "film_voice" ? "음성 만들기" : "준비 중")}</b>
    <small className={idle !== null && idle >= 10 ? "film-stall" : ""}>{idle === null ? "" : idle < 1 ? "방금 전 활동" : `${idle}분 전 마지막 활동`}
      {idle !== null && idle >= 10 ? " · 10분 넘게 응답이 없습니다" : ""}</small>
  </span>;
}

export function ProcessBoard({ progress, done, events }) {
  return <div className="stage-board stage-right">
    <section className="panel progress-board">
      <div className="micro">{done ? "STATUS" : "PROGRESS"}<i /></div>
      <strong>{done ? "DONE" : <>{progress}<em>%</em></>}</strong>
      <div className="meter" role="progressbar" aria-label="파이프라인 진행" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}><span style={{ width: `${progress}%` }} /></div>
    </section>
    <section className="panel process-log"><div className="micro">LIVE LOG</div><Log events={events} compact /></section>
  </div>;
}

const STANCES = [
  { through: 1, key: "stt", actors: [0, 1], tag: "STT", text: "받아쓰기 로봇이 단어별 시각을 기록합니다." },
  { through: 4, key: "script", actors: [0, 1, 3], tag: "SCRIPT", text: "감독 로봇이 대본을 확인하고 덜어낼 구간을 고릅니다." },
  { through: 5, key: "visual", actors: [1, 2], tag: "VISUAL", text: "연출 로봇이 시각 연출과 자막을 준비합니다." },
  { through: 7, key: "review", actors: [3], tag: "REVIEW", text: "가편집 구간을 조립합니다." },
  { through: 8, key: "qa", actors: [0, 1, 2, 3], tag: "QA GATE", text: "편집 크루가 품질 기준을 검사합니다." },
  { through: 12, key: "render", actors: [2, 3], tag: "RENDER", text: "본편과 제목·목차·썸네일을 준비합니다." },
];
const ACTORS = [
  { name: "오디오", color: "#f5b82e" }, { name: "자막", color: "#8ac7ff" },
  { name: "연출", color: "#9fbcb4" }, { name: "감독 루이", color: "#ffd184" },
];

function Robot({ actor, active }) {
  const role = ACTORS[actor];
  const visors = ["M22 28h5m9 0h5", "M24 26v4m14-4v4", "M22 27 26 29m10 0 4-2", "M23 28h3m10 0h3"];
  return <svg className={`robot ${active ? "robot-active" : ""}`} viewBox="0 0 62 63" aria-hidden="true" style={{ "--robot-accent": role.color }}>
    <path d="M19 58h24M25 51l-5 7m17-7 5 7" className="robot-limb" />
    <rect x="20" y="37" width="22" height="16" rx="4" fill="#202631" stroke={role.color} />
    <path d="M26 43h10m-8 4h6" className="robot-details" />
    <path d="M20 42l-7 5m29-5 7 5" className="robot-limb robot-hands" />
    <rect x="12.5" y="15" width="37" height="24" rx="8" fill="#272d36" stroke={role.color} />
    <rect x="17" y="20" width="28" height="15" rx="5" fill="#0b0d14" />
    <path d={visors[actor]} className="robot-eye" />
    {actor === 0 && <><path d="M10 27v-4C10 7 52 7 52 23v4" className="robot-limb" /><rect x="8" y="23" width="5" height="11" rx="2" fill={role.color} /><rect x="49" y="23" width="5" height="11" rx="2" fill={role.color} /></>}
    {actor === 1 && <><path d="m30 16 5-9" className="robot-limb" /><circle cx="36" cy="6" r="2.5" fill={role.color} /><path d="m42 43 12-2-1 12-11 2Z" fill="#bbcfe8" stroke="#283a52" /></>}
    {actor === 2 && <><path d="M11 17c3-12 28-13 37-1l7 3H16Z" fill="#769d90" stroke={role.color} /><path d="M44 47h12m-6-6v12" className="robot-limb" /></>}
    {actor === 3 && <><path d="M12 18C13 5 48 5 50 18H12Z" fill="#f5b82e" stroke={role.color} /><path d="M30 9v8M9 19h44" fill="none" stroke="#a87c34" /><path d="m48 46 9-4v10l-9-4Z" fill={role.color} /></>}
  </svg>;
}

export function Crew({ running, waiting, mode, studio, step, done, approved }) {
  const generating = ["gen", "film"].includes(mode);
  const director = studio === "SHORTS" ? "앙투안" : generating ? "오귀스트" : "루이";
  const celebration = generating ? "렌더 완료!" : "컷! 수고했어";
  const phase = done ? { key: "wrap", actors: [0, 1, 2, 3], tag: generating ? "MASTER" : "CUT",
    text: `감독 ${director} · ${celebration}` }
    : approved ? { key: "ready", actors: [], tag: "REVIEW", text: "가편집이 승인됐습니다. 본편 작업을 기다립니다." }
    : waiting ? { key: "review", actors: [], tag: "REVIEW", text: step === 2 ? "대본과 테이크를 확인해 주세요." : "가편집을 확인하고 수정 내용을 남겨 주세요." }
    : !running ? { key: "idle", actors: [], tag: "STANDBY", text: "작업 시작 대기 중" }
    : mode === "gen" ? { key: "visual", actors: [1, 2], tag: "GEN", text: "내레이션과 모션그래픽을 조립합니다." }
    : STANCES.find((entry) => step <= entry.through);
  return <section className={`crew-deck crew-${phase.key}${running && !done ? " crew-working" : ""}`} aria-label={generating ? "제작 크루" : "편집 크루"}>
    <div className="crew-floor">
      {!generating && <div className="crew-prop cut-bin" aria-label="CUT 휴지통"><i /><b>CUT</b></div>}
      {ACTORS.slice(0, 3).map((actor, index) => <div key={actor.name} className={`crew-actor actor-${index}`}>
        <Robot actor={index} active={phase.actors.includes(index)} /><span>{actor.name}</span></div>)}
      <div className="keep-station"><div className={`crew-actor actor-3 ${done ? "vacant" : ""}`}><Robot actor={3} active={phase.actors.includes(3)} /><span>감독 {director}</span></div>
        <div className="crew-prop keep-desk"><b>KEEP</b><i /></div></div>
      <div className="director-station">
        {done && <><div className="wrap-quote">{celebration}</div><Robot actor={3} active /></>}
        <div className="crew-prop director-chair"><b>DIRECTOR</b><i /></div>
      </div>
      {done && <div className="confetti" aria-hidden="true">{Array.from({ length: 18 }, (_, i) => <i key={i} style={{ "--x": `${5 + (i * 29) % 90}%`, "--tick": `${i % 6 * .12}s`, "--spin": `${(i * 41) % 170}deg` }} />)}</div>}
    </div>
    <div className="film-belt" aria-hidden="true" />
    <div className="crew-caption"><b className="micro">{phase.tag}</b><span>{phase.text}</span></div>
  </section>;
}
