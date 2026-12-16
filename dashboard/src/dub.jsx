import React, { useRef, useState } from "react";
import { api, link } from "./model";
import { StylePicker } from "./film-options";
import "./dub.css";

const VIDEO = ".mp4,.m4v,.mov,.mkv,.webm";
const AUDIO = ".mp3,.wav,.m4a,.aac,.ogg,.flac";
const seconds = (frames) => (frames / 30).toFixed(2);
const fileKey = (file) => [file.webkitRelativePath || file.name, file.size, file.lastModified].join("/");

export const emptyDub = { files: [], text: "", audio: null, music: null, musicMode: "none", volume: 12,
  silence: "normal", removeFillers: true, analyze: true, style: "auto", fade: false, agent: "claude", model: "small", review: true };

export async function uploadDub(draft, upload, report, tokens) {
  if (!draft.files.length || !draft.audio || !draft.text.trim()) throw new Error("촬영 영상, 더빙 파일, 대본을 모두 넣어 주세요.");
  if (draft.files.length > 500) throw new Error("한 편에 영상은 최대 500개까지 넣을 수 있습니다.");
  const custom = draft.musicMode === "file";
  if (custom && !draft.music) throw new Error("배경 음악 파일을 선택해 주세요.");
  const pending = [...draft.files, draft.audio, ...(custom ? [draft.music] : [])].filter(file => !tokens.has(file));
  await api("/api/uploads/dub-space?size=" + pending.reduce((sum, file) => sum + file.size, 0));
  let sent = 0;
  async function send(file) {
    report("업로드 " + (++sent) + " / " + (draft.files.length + 1 + Number(custom)) + " · " + file.name);
    if (!tokens.has(file)) {
      try { tokens.set(file, (await upload(file)).token); }
      catch (e) { throw new Error(file.name + " 업로드 실패 · " + (e.status === 413 ? "파일 크기가 서버 허용량을 넘었습니다." : e.message)); }
    }
    return tokens.get(file);
  }
  const clips = [];
  for (const file of draft.files) clips.push({ name: file.name, token: await send(file) });
  return { mode: "longform", style: draft.analyze ? draft.style : "auto", agent: draft.agent, model: draft.model, autopilot: !draft.review,
    dub: { clips, audio: await send(draft.audio), music: custom ? await send(draft.music) : null,
      silence: draft.silence, remove_fillers: draft.removeFillers,
      text: draft.text, volume: draft.volume, fade: draft.fade, auto_music: draft.musicMode === "auto", analyze: draft.analyze } };
}

function Mix({ draft, change, showMusic }) {
  return <>
    {showMusic && <label>배경 음악 크기 {draft.volume}%
      <input type="range" min="0" max="100" value={draft.volume} onChange={e => change({volume: Number(e.target.value)})} /></label>}
    <label className="footage-checkbox"><input type="checkbox" checked={draft.fade}
      onChange={e => change({fade: e.target.checked})} />장면 전환 시 짧게 어두워졌다 밝아지기</label>
  </>;
}

export function DubFields({ catalog, draft, update, title, setTitle, busy, error }) {
  const change = patch => update(old => ({ ...old, ...patch }));
  const folder = useRef();
  const individual = useRef();
  function add(input) {
    const files = new Map(draft.files.map(f => [fileKey(f), f]));
    const videos = [...input.files].filter(f => VIDEO.split(",").includes(f.name.slice(f.name.lastIndexOf(".")).toLowerCase()))
      .sort((a, b) => fileKey(a).localeCompare(fileKey(b), "ko", {numeric: true}));
    input.value = "";
    if (!videos.length) return error("선택한 곳에 지원하는 영상이 없습니다. MP4, MOV, MKV, M4V, WebM을 사용해 주세요.");
    videos.forEach(f => files.set(fileKey(f), f));
    if (files.size > 500) return error("영상은 500개 이하로 선택해 주세요.");
    error("");
    change({files: [...files.values()]});
  }
  return <fieldset disabled={busy} className="dub-grid">
    <section className="panel create-panel">
      <h2>촬영 영상 {draft.files.length}개</h2>
      <div className="form-two">
        <input ref={folder} type="file" hidden multiple webkitdirectory="" onChange={e => add(e.target)} />
        <input ref={individual} type="file" hidden multiple accept={VIDEO} onChange={e => add(e.target)} />
        <button type="button" className="button soft" onClick={() => folder.current.click()}>폴더 선택</button>
        <button type="button" className="button soft" onClick={() => individual.current.click()}>영상 개별 추가</button>
      </div>
      <small>하위 폴더까지 영상 파일만 가져옵니다. 원본 소리는 빼고 더빙을 사용합니다.</small>
      {!!draft.files.length && <details className="dub-files"><summary>선택 목록 · {(draft.files.reduce((s, f) => s + f.size, 0) / 1048576).toFixed(2)} MB</summary>
        {draft.files.map((f, i) => <div key={fileKey(f)}><span>{f.webkitRelativePath || f.name}</span>
          <button type="button" className="button tiny soft" onClick={() => change({files: draft.files.filter((_, n) => n !== i)})}>제외</button></div>)}
      </details>}
      <div className="form-two">
        <label>더빙 음성<input type="file" accept={AUDIO} onChange={e => change({audio: e.target.files[0]})} /></label>
        <label>대본 파일 (선택)<input type="file" accept=".txt" onChange={async e => {
          const file = e.target.files[0];
          if (!file) return;
          try { change({text: (await file.text()).replace(/\t/g, " ")}); }
          catch { error("대본을 읽지 못했습니다. 텍스트를 붙여 넣어 주세요."); }
        }} /></label>
      </div>
      <label>대본<textarea required rows={9} maxLength={100000} value={draft.text}
        placeholder="더빙한 대본을 그대로 붙여 넣으세요. 문장 끝이나 줄바꿈을 기준으로 자막을 나눕니다."
        onChange={e => change({text: e.target.value})} /></label>
    </section>
    <section className="panel create-panel">
      <h2>편집 설정</h2>
      <label>프로젝트 제목<input value={title} maxLength={150} placeholder="촬영 영상 더빙" onChange={e => setTitle(e.target.value)} /></label>
      <label>장면 배치<select value={draft.analyze ? draft.agent : "local"} onChange={e => change(e.target.value === "local" ?
        {analyze: false} : {analyze: true, agent: e.target.value})}>
        <option value="claude">Gemini 영상 분석 · Claude 편집</option><option value="codex">Gemini 영상 분석 · Codex 편집</option>
        <option value="local">파일 순서대로 · AI 전송 안 함</option>
      </select></label>
      {draft.analyze ? <>
        <small>Gemini에 대표 화면을, 편집 AI에 대본과 파일명, 장면 설명을 보냅니다.</small>
        <StylePicker illustration catalog={catalog} value={draft.style} onChange={style => change({style})} />
      </> : <small>선택한 순서대로 자릅니다. 촬영분이 부족하면 기본 문구·숫자 그래픽을 넣습니다.</small>}
      <div className="form-two">
        <label>더빙 받아쓰기<select value={draft.model} onChange={e => change({model: e.target.value})}>
          <option value="small">빠르게 · small</option><option value="large-v3">정밀하게 · large-v3</option>
        </select></label>
        <label>무음 제거 강도<select value={draft.silence} onChange={e => change({silence: e.target.value})}>
          <option value="off">끄기</option><option value="light">약하게</option>
          <option value="normal">보통 (기본)</option><option value="strong">강하게</option>
        </select></label>
      </div>
      <label className="footage-checkbox"><input type="checkbox" checked={draft.removeFillers}
        onChange={e => change({removeFillers: e.target.checked})} />대본에 없는 습관어와 말 반복 제거</label>
      <small>{draft.silence === "off" ? "무음 구간을 유지합니다." :
        "더빙 앞뒤의 무음을 줄이고, 문장 사이에는 약 " + ({light: "0.75", normal: "0.5", strong: "0.3"})[draft.silence] + "초를 남깁니다. 긴 쉼은 조금 더 남깁니다."}
        {" "}원본 길이를 유지하려면 두 옵션을 모두 끄세요.</small>
      <label>배경 음악<select value={draft.musicMode} onChange={e => change({musicMode: e.target.value})}>
        <option value="none">더빙만 사용</option><option value="auto">보관함에서 자동 선택</option><option value="file">내 파일 사용</option>
      </select></label>
      {draft.musicMode === "file" && <label>음악 파일<input type="file" accept={AUDIO} onChange={e => change({music: e.target.files[0]})} /></label>}
      <Mix draft={draft} change={change} showMusic={draft.musicMode !== "none"} />
      <label className="footage-checkbox"><input type="checkbox" checked={draft.review} onChange={e => change({review: e.target.checked})} />미리보기 확인 후 최종 렌더</label>
      <small>가로 16:9 · 1920 × 1080 · {draft.silence === "off" && !draft.removeFillers ? "원본 더빙 길이" : "편집한 더빙 길이"}</small>
    </section>
  </fieldset>;
}

const phases = { film_research: "촬영 영상 분석", film_script: "대본 확인", film_voice: "더빙과 장면 맞추기", film_render: "영상 합성", film_publish: "결과 저장" };

export function DubWorkspace({ project, editorButtons, busy, stop, retry, submit, upload }) {
  const { dub, film_clips: clips, last_error: error } = project.manifest;
  const [draft, update] = useState(dub.plan);
  const [dirty, setDirty] = useState(false);
  const change = patch => { setDirty(true); update(old => ({ ...old, ...patch })); };
  const player = useRef();
  const [active, setActive] = useState(-1);
  const [issue, setIssue] = useState("");
  const patch = (key, index, fields) => change({[key]: draft[key].map((row, i) => i === index ? {...row, ...fields} : row)});
  const movie = project.deliverables.find(x => x.key === (dub.output === "preview" ? "rough" : "final"));
  const srt = project.deliverables.find(x => x.key === "srt");
  const complete = project.status === "DONE";
  const latest = project.events?.findLast(row => row.message)?.message;
  async function render(output) {
    setIssue("");
    try {
      await submit({output, revision: dub.revision, volume: draft.volume, fade: draft.fade,
        cues: draft.cues.map(({start, text}) => ({start, text})), shots: draft.shots.map(({clip, offset}) => ({clip, offset}))});
    } catch (e) { setIssue(e.message); }
  }
  return <section className="dub-work">
    <div className="project-head">
      <div className="project-title"><div className="project-path">롱폼 · 폴더 영상 + 더빙</div><h1>{project.title}</h1></div>
      <div className="project-actions">
        {editorButtons}
        {busy ? <button className="button soft stop-work" onClick={stop}>작업 중단</button> : <>
          {(!draft || project.status === "BLOCKED") && <button className="button soft" onClick={retry}>작업 재개</button>}
          {draft && <><button className="button soft" onClick={() => render("preview")}>미리보기 갱신</button>
            <button className="button primary" onClick={() => render("final")}>{complete ? "수정본 렌더" : "최종 렌더"}</button></>}
          {complete && <button className="button soft" disabled={dirty} onClick={upload}>업로드로 보내기</button>}
        </>}
      </div>
    </div>
    {(error || issue) && <p className="error-inline" role="alert">{issue || error}</p>}
    {(busy || !draft) && <div className="panel create-panel" role="status"><b>{phases[project.step] || "제작 준비"}</b>{latest}</div>}
    {draft && <div className="dub-grid">
      <section className="panel create-panel dub-player">
        <h2>{complete ? "완성 영상" : "미리보기"} · {seconds(draft.frames)}초</h2>
        {movie && <video key={movie.url} src={movie.url} controls ref={player} onTimeUpdate={e => setActive(draft.shots.findLastIndex(s => s.start <= e.currentTarget.currentTime*30))} />}
        <div>촬영 영상 {clips.length}개 · AI 분석 {dub.analyzed}/{dub.windows}구간 · {dub.analyze ? "보완 애니메이션" : "기본 그래픽"} {draft.shots.filter(s => s.clip === "graphic").length}개</div>
        {dub.cleanup && <div>무음 {dub.cleanup.silence}곳 · 습관어와 반복 {dub.cleanup.filler}곳 · {seconds(dub.cleanup.saved_frames)}초 단축</div>}
        {dub.warnings.map(w => <small key={w}>{w}</small>)}
        {dirty && <small role="status">수정한 내용은 미리보기 갱신 또는 렌더를 누르면 저장됩니다.</small>}
        <fieldset className="new-form" disabled={busy}><Mix draft={draft} change={change} showMusic={!!draft.music} /></fieldset>
        {complete && movie && <div className="form-actions"><a className="button soft" download="final.mp4" href={movie.url}>영상 다운로드</a>
          {srt && <a className="button soft" download="final.srt" href={srt.url}>자막 다운로드</a>}</div>}
      </section>
      <fieldset className="panel create-panel dub-edit new-form" disabled={busy}>
        <h2>장면과 자막</h2>
        <small>시간을 누르면 해당 장면으로 이동합니다. 자막 시작 시간과 원본을 자를 위치는 초 단위입니다. 수정 후 미리보기를 갱신해 주세요.</small>
        {draft.shots.map((shot, i) => {
          const cue = draft.cues[shot.line];
          const first = draft.shots[i-1]?.line !== shot.line;
          return <div key={i} className={"dub-shot" + (active === i ? " playing" : "")}>
            <div><button className="button soft tiny" onClick={() => { if (player.current) player.current.currentTime = shot.start / 30; }}>{seconds(shot.start)}초 ▶</button>
              <small>{shot.line+1}번 · {seconds(shot.length)}초 {first && cue.estimated && " · 시간 추정"}</small></div>
            {first && <div>
              <label>자막<input value={cue.text} onChange={e => patch("cues", shot.line, {text: e.target.value})} /></label>
              <label>자막 시작<TimeField frames={cue.start} set={start => patch("cues", shot.line, {start})} /></label>
            </div>}
            <div><label>사용할 영상<select value={shot.clip} onChange={e => patch("shots", i, {clip: e.target.value, offset: 0})}>
              <option value="graphic">{dub.analyze ? "보완 애니메이션" : "기본 그래픽"}</option>
              {clips.map(c => <option key={c.id} value={c.id} disabled={c.frames < shot.length}>{c.id.slice(1)}. {c.name} · {seconds(c.frames)}초</option>)}
            </select></label>
            {shot.clip !== "graphic" && <label>원본 시작<TimeField frames={shot.offset} set={offset => patch("shots", i, {offset})} /></label>}
            </div>
            {shot.clip !== "graphic" && <a target="_blank" rel="noreferrer" href={link(project.id)+"/film/clips/"+shot.clip+"#t="+seconds(shot.offset)}>원본 구간 보기 ↗</a>}
          </div>;
        })}
      </fieldset>
    </div>}
  </section>;
}

function TimeField({ frames, set }) {
  const [value, setValue] = useState(null);
  return <input type="number" min="0" step=".01" value={value ?? seconds(frames)}
    onChange={e => { setValue(e.target.value); set(Math.round(Number(e.target.value)*30)); }} onBlur={() => setValue(null)} />;
}
