import React, { useEffect, useRef, useState } from "react";
import { api, FILM_REVIEW, FILM_SOURCE, FILM_STEPS, link } from "./model";
import { Icon, Log } from "./widgets";
import { filmActivity, filmConcatActivity } from "./control";
import { filmStages } from "./filmstages";
import { FOOTAGE_AUDIO, FootageSources } from "./footage";

// 애니메이션(FILM) 프로젝트 작업 화면.
// 위: 제작 단계 진행 줄 · 왼쪽: 화면(완성 영상 → 실시간 확인 화면 → 첫 화면 제목 미리보기)
// 가운데: 대본·자료·입력 · 오른쪽: 지금 하는 일과 작업 기록. 빈 검은 화면 없이 그때그때 가장 쓸모 있는 내용을 채웁니다.

const ago = (at, now) => {
  const minutes = Math.max(0, Math.round((now - Date.parse(at)) / 60000));
  return minutes < 1 ? "방금" : `${minutes}분 전`;
};
const length = (sec) => !sec ? "" : sec < 60 ? `${sec.toFixed(1)}초` : `${Math.floor(sec / 60)}분 ${Math.round(sec % 60)}초`;
const plain = (text) => (text || "").replace(/\[[^\]]{1,60}\]\s*/g, "");

function Pipeline({ view, now, openStep }) {
  const footage = view.manifest.film_brief?.presentation === "footage";
  const silentNarration = footage && ["source", "music"].includes(view.manifest.film_brief?.audio_mode);
  const stages = footage ? null : filmStages(view.events, now);
  const concat = view.status === "RUNNING" && view.step === "film_render" ? filmConcatActivity(view.events) : null;
  return <section className="panel fw-pipeline">
    <ol className={`fw-steps${silentNarration ? " no-narration" : ""}`}>{FILM_STEPS
      .filter(([key]) => !silentNarration || key !== "film_voice").map(([key, label], index) => {
      const name = footage && key === "film_render" ? "클립 합성" :
        silentNarration && key === "film_script" ? "화면 제목" : label;
      const state = view.manifest.steps[key];
      const current = view.step === key && view.status !== "DONE";
      const needsReview = current && view.status === "WAITING_HUMAN_REVIEW";
      const status = needsReview ? "wait" : state?.status === "DONE" ? "done" : state?.status === "BLOCKED" ? "blocked" : current ? "now" : "todo";
      const note = status === "done" ? length(state.elapsed_sec) || "완료" : status === "wait" ? "확인 필요" : status === "blocked" ? "중단" :
        status === "now" ? (concat?.label || (key === "film_render" && stages?.current ? `${stages.current.index + 1}/${stages.current.count} ${stages.current.label}` : "진행 중")) : "대기";
      return <li key={key} className={`fw-step ${status}`}>
        <button disabled={!state || state.status === "PENDING"} onClick={() => openStep([key, name])} title="눌러서 이 단계 결과 보기">
          <span className="fw-step-mark">{status === "done" ? <Icon name="check" size={13} /> : status === "now" ? <i className="plan-spinner small" /> : index + 1}</span>
          <span><b>{name}</b><small>{note}</small></span>
        </button>
      </li>;
    })}</ol>
    {stages && <div className="fw-substeps" aria-label={stages.revise ? "수정 세부 단계" : "애니메이션 세부 단계"}>
      <span className="fw-sub-title">{stages.revise ? "수정" : "애니메이션"} · {stages.finished ? `${stages.total}분 걸림` : `${stages.total}분째`}</span>
      <div className="fw-sub-bar">{stages.stages.map((row) => <span key={row.key} className={`fw-sub ${row.state}`} title={`${row.label}${row.minutes != null ? ` · ${row.minutes}분` : ""}`}>
        <i /><em>{row.label}</em></span>)}</div>
    </div>}
  </section>;
}

function HookPoster({ hook, title, note }) {
  return <div className="fw-poster">
    <div className="fw-poster-text">
      {hook?.length === 2 ? <><b>{hook[0]}</b><b className="yellow">{hook[1]}</b></> : <b>{title}</b>}
    </div>
    <small>{note}</small>
  </div>;
}

function Screen({ project, view, script, assets, now, open, folder, goUpload }) {
  const final = project.deliverables.find((item) => item.key === "final");
  const preview = view.film_live?.preview;
  const [mode, setMode] = useState("auto");
  const showVideo = final && (mode === "final" || (mode === "auto" && view.status !== "RUNNING"));
  const files = project.deliverables.filter((item) => item.key !== "final");
  return <section className="panel fw-screen">
    <div className="section-head"><h2>화면</h2>
      {final && preview && <div className="fw-toggle push">
        <button aria-pressed={showVideo} onClick={() => setMode("final")}>완성 영상</button>
        <button aria-pressed={!showVideo} onClick={() => setMode("live")}>확인 화면</button></div>}
    </div>
    <div className={`fw-frame ${project.manifest.film_brief?.aspect === "16:9" ? "wide" : ""}`}>
      {showVideo ? <video key={final.url} src={final.url} poster={assets?.poster || undefined} controls preload="metadata" playsInline /> :
        preview ? <figure><img src={preview.url} alt="AI가 렌더한 최신 확인 화면" /><figcaption>확인 화면 · {ago(preview.at, now)}</figcaption></figure> :
        <HookPoster hook={script?.hook_title} title={project.title}
          note={script?.hook_title ? "첫 화면 제목 미리보기" : "대본이 나오면 첫 화면 제목이 여기에 보입니다"} />}
    </div>
    <div className="fw-files">
      {final && <button className="button primary" onClick={goUpload}><Icon name="upload" size={15} />업로드로 보내기</button>}
      {files.map((item) => <button key={item.key} className="fw-file" onClick={() => open(item)}><Icon name={item.kind === "image" ? "image" : "file"} size={14} />{item.label}</button>)}
      <button className="fw-file" onClick={folder}><Icon name="folder" size={14} />폴더 열기</button>
    </div>
  </section>;
}

function ScriptView({ script, voice }) {
  const player = useRef(null);
  const [playing, setPlaying] = useState(null);
  useEffect(() => () => player.current?.pause(), []);
  if (!Array.isArray(script?.lines)) return <p className="fw-empty">대본을 쓰는 중이거나 아직 대본 단계 전입니다.</p>;
  const audio = Object.fromEntries((voice?.lines || []).map((row) => [row.id, row]));
  const play = (row) => {
    player.current?.pause();
    if (playing === row.id || !audio[row.id]?.url) { setPlaying(null); return; }
    const sound = new Audio(audio[row.id].url);
    player.current = sound; setPlaying(row.id);
    sound.onended = () => setPlaying(null);
    sound.play().catch(() => setPlaying(null));
  };
  return <div className="fw-script-body">
    {script.hook_title?.length === 2 && <div className="fw-hook"><small>첫 화면 제목</small><b>{script.hook_title[0]}</b><b className="yellow">{script.hook_title[1]}</b></div>}
    {script.logline && <p className="fw-logline">{script.logline}</p>}
    {script.keywords?.length > 0 && <div className="fw-keywords">{script.keywords.map((word) => <span key={word}>#{word}</span>)}</div>}
    <ol className="fw-lines">{script.lines.map((row) => <li key={row.id}>
      <span className="fw-line-no">{row.id}</span>
      <div><p>{row.narration}</p>
        <small>{row.caption}{row.tts && row.tts !== row.narration ? ` · 연출 ${row.tts.match(/\[[^\]]+\]/)?.[0] || ""}` : ""}</small></div>
      <span className="fw-line-time">{audio[row.id]?.seconds ? `${audio[row.id].seconds.toFixed(1)}s` : ""}</span>
      {audio[row.id]?.url && <button className="icon-button" aria-label={`${row.id}번 줄 듣기`} onClick={() => play(row)}><Icon name={playing === row.id ? "pause" : "play"} size={13} /></button>}
    </li>)}</ol>
  </div>;
}

function Sources({ research }) {
  if (!research) return <p className="fw-empty">자료 조사가 끝나면 찾은 영상과 분석이 여기에 보입니다.</p>;
  const sources = research.sources || [];
  return <div className="fw-sources">
    {research.presentation === "footage" && <section><h3>실사 클립 후보</h3><FootageSources clips={research.clips} /></section>}
    {research.edit_reference && <section>
      <h3><a href={research.edit_reference.url} target="_blank" rel="noreferrer">편집 참고 영상</a></h3>
      <small>{research.edit_reference.analysis?.visual_style || "분석 자료가 없어 기본 편집 방식을 사용합니다."}</small>
    </section>}
    {sources.length > 0 && <ol>{sources.map((row, index) => <li key={index}>
        {row.url ? <a href={row.url} target="_blank" rel="noreferrer noopener">{row.title}</a> : <b>{row.title}</b>}
        <small>{[row.id, row.uploader, FILM_SOURCE[row.source] || "검색"].filter(Boolean).join(" · ")}</small>
      </li>)}</ol>}
  </div>;
}

function Brief({ brief, live, clips = [], choices, scripted, shots }) {
  if (!brief) return null;
  const style = brief.style === "auto" ? (live?.styles?.[0] ? `${live.styles[0]} (AI 추천)` : "AI 추천") : brief.style;
  return <dl className="fw-brief">
    <dt>{brief.edit_reference ? "원본 영상" : "참고 링크"}</dt><dd>{brief.link ? <a href={brief.link} target="_blank" rel="noreferrer noopener">{brief.link.replace(/^https?:\/\/(www\.)?/, "")}</a> : "없음"}</dd>
    {brief.edit_reference && <><dt>편집 참고 영상</dt><dd><a href={brief.edit_reference} target="_blank" rel="noreferrer">
      {brief.edit_reference.replace(/^https?:\/\/(www\.)?/, "")}
    </a></dd></>}
    <dt>주제</dt><dd>{brief.topic}</dd>
    <dt>스타일</dt><dd>{brief.presentation === "footage" ? "실사 클립 쇼츠" : style}</dd>
    <dt>{brief.presentation === "footage" ? "오디오" : "목소리"}</dt>
    <dd>{["source", "music"].includes(brief.audio_mode) ? FOOTAGE_AUDIO[brief.audio_mode] : live?.voice_label || brief.voice}</dd>
    <dt>작업 모델</dt><dd>{brief.agent === "codex" ? "Codex" : "Claude"}</dd>
    <dt>화면</dt><dd>{brief.aspect === "9:16" ? "세로 9:16" : "가로 16:9"} · {scripted ?
      (shots?.length ? `내레이션 기준 ${shots.reduce((s, c) => s + c.end - c.start, 0).toFixed(2)}초` : "내레이션 길이에 맞춤")
      : brief.duration_mode === "source" ?
      `원본 구간 ${(clips.filter((clip) => !choices || choices.includes(clip.id))
        .reduce((frames, clip) => frames + Math.round((clip.end - clip.start) * 30), 0) / 30).toFixed(2)}초` : `${brief.seconds}초`}
      {brief.format === "news" ? " · 토막 뉴스" : ""}</dd>
  </dl>;
}

function Now({ view, now }) {
  const activity = filmActivity(view.events);
  const footage = view.manifest.film_brief?.presentation === "footage";
  const stages = footage ? null : filmStages(view.events, now);
  const last = Date.parse(view.film_live?.last_event_at || activity?.at || "");
  const idle = Number.isFinite(last) ? Math.max(0, Math.round((now - last) / 60000)) : null;
  const unstarted = view.status === "READY" && !view.step;
  const waiting = view.status === "WAITING_HUMAN_REVIEW";
  const editing = footage && view.step === "film_render";
  const pickClips = footage && view.step === "film_research";
  const concat = view.status === "RUNNING" && view.step === "film_render" ? filmConcatActivity(view.events) : null;
  const headline = view.status === "DONE" ? "완성됐습니다" : view.status === "BLOCKED" ? "멈췄습니다" :
    waiting ? (editing ? "수동 편집을 기다립니다" : `${FILM_REVIEW[view.step] || "결과"} 확인을 기다립니다`) :
    unstarted ? "자료 조사 시작 전" :
    view.status !== "RUNNING" ? "대기 중" : concat ? concat.label : stages?.current ? `${stages.current.label}` :
    editing ? "클립 합성" : FILM_STEPS.find(([key]) => key === view.step)?.[1] || "준비 중";
  return <section className={`panel fw-now ${view.status === "BLOCKED" ? "blocked" : view.status === "RUNNING" ? "running" : ""}`}>
    <small className="micro">지금</small>
    <h2>{view.status === "RUNNING" && <i className="plan-spinner small" />}{headline}{!concat && stages?.current && view.status === "RUNNING" && <em>{stages.current.minutes}분째</em>}</h2>
    {unstarted && <p className="muted">상단의 ‘자료 조사 시작’으로 진행할 수 있습니다.</p>}
    {waiting && !editing && <p className="muted">{pickClips ? "클립을 선택하면 다음 단계가 시작됩니다." : "결과를 확인한 뒤 상단의 ‘확인하고 다음 단계’를 누르세요."}</p>}
    {view.status === "BLOCKED" && view.manifest.last_error && <p className="error-inline">{view.manifest.last_error}</p>}
    {concat?.detail && <p className="muted">{concat.detail}</p>}
    {view.status === "RUNNING" && !concat && activity && <p className="fw-activity">{activity.label}</p>}
    {view.status === "RUNNING" && !concat && idle !== null && <small className={idle >= 10 ? "film-stall" : "muted"}>{idle < 1 ? "방금 전 활동" : `${idle}분 전 마지막 활동`}{idle >= 10 ? " · 10분 넘게 응답이 없습니다" : ""}</small>}
  </section>;
}

export function FilmWorkspace({ project, view, assets, now, openStep, open, folder, goUpload }) {
  const [tab, setTab] = useState("script");
  const [script, setScript] = useState(null);
  const [voiceResult, setVoice] = useState(null);
  const [research, setResearch] = useState(null);
  const silentNarration = ["source", "music"].includes(view.manifest.film_brief?.audio_mode);
  const done = (key) => view.manifest.steps[key]?.status === "DONE";
  const stamp = (key) => {
    const step = view.manifest.steps[key];
    return `${step?.status}-${step?.revision ?? step?.input_hash}`;
  };
  const voiceStamp = `${project.id}/${stamp("film_voice")}`;
  const voice = done("film_voice") && voiceResult?.stamp === voiceStamp ? voiceResult.voice : null;
  useEffect(() => {
    if (!done("film_script")) { setScript(null); return; }
    const controller = new AbortController();
    api(`${link(project.id)}/steps/film_script`, undefined, { signal: controller.signal, cache: "no-store" })
      .then((row) => { if (!controller.signal.aborted) setScript(row.script); })
      .catch(() => { if (!controller.signal.aborted) setScript(null); });
    return () => controller.abort();
  }, [project.id, stamp("film_script")]);
  useEffect(() => {
    if (!done("film_voice")) { setVoice(null); return; }
    const controller = new AbortController();
    api(`${link(project.id)}/steps/film_voice`, undefined, { signal: controller.signal, cache: "no-store" })
      .then((row) => { if (!controller.signal.aborted) setVoice({ stamp: voiceStamp, voice: row.voice }); })
      .catch(() => { if (!controller.signal.aborted) setVoice(null); });
    return () => controller.abort();
  }, [voiceStamp]);
  useEffect(() => {
    if (!done("film_research")) { setResearch(null); return; }
    api(`${link(project.id)}/steps/film_research`).then(setResearch).catch(() => setResearch(null));
  }, [project.id, stamp("film_research")]);
  // 대본 단계 전이면 자료 탭을 먼저 보여 줍니다(대본을 불러오는 중에는 바꾸지 않음).
  useEffect(() => { if (tab === "script" && !done("film_script") && done("film_research")) setTab("sources"); }, [stamp("film_script"), stamp("film_research")]);

  return <main className="film-work">
    <Pipeline view={view} now={now} openStep={openStep} />
    <div className="fw-grid">
      <Screen project={project} view={view} script={script} assets={assets} now={now} open={open} folder={folder} goUpload={goUpload} />
      <section className="panel fw-content">
        <div className="tabs" role="tablist">{[["script", silentNarration ? "화면 제목" : "대본"], ["sources", "자료"], ["brief", "입력"]].map(([key, label]) =>
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>{label}{key === "script" && voice?.total_sec ? <small> · {voice.total_sec.toFixed(1)}초</small> : null}</button>)}</div>
        <div className="fw-content-body">
          {tab === "script" && <ScriptView script={script} voice={voice} />}
          {tab === "sources" && <Sources research={research} />}
          {tab === "brief" && <Brief brief={project.manifest.film_brief} live={project.film_live} clips={project.manifest.film_clips}
            choices={project.manifest.film_clip_choices} scripted={script?.timing === "narration"} shots={project.manifest.film_script_clips} />}
        </div>
      </section>
      <div className="fw-side">
        <Now view={view} now={now} />
        <section className="panel fw-log"><div className="section-head"><h2>작업 기록</h2></div><Log events={view.events} compact all /></section>
      </div>
    </div>
  </main>;
}
