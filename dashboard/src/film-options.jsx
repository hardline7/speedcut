import { usePersonalAI } from "./ai-connections";
import React, { useEffect, useId, useRef, useState } from "react";
import { api } from "./model";
import { FilmStyleSamples } from "./film-style-samples";

// 영상 제작 옵션: 기획 화면(여러 개 한 번에)과 새로 만들기 창(한 편)이 이 부품 하나를 같이 씁니다.
// 기본값은 서버(speedcut/film/options.py) 한 곳에서 정하고, 바꾼 값은 서버에 저장돼 다른 화면에도 이어집니다.

const effortLabels = { auto: "자동 (기본)", low: "낮음", medium: "보통", high: "높음", xhigh: "매우 높음", max: "최대 (Max)", ultra: "울트라 (Ultra)" };
const SYNC = "speedcut:film-options";
let pendingSave = Promise.resolve();

export function useFilmOptions(enabled = true) {
  const [catalog, setCatalog] = useState(null);
  const [options, setOptions] = useState(null);
  const [style, setStyle] = useState("auto");
  const [illustrationStyle, setIllustrationStyle] = useState("auto");
  const [defaults, setDefaults] = useState(null);
  const [rankLayout, setRankLayout] = useState(null);
  const [rankCounts, setRankCounts] = useState(null);
  const [effortLevels, setEffortLevels] = useState(null);
  const [lengths, setLengths] = useState([30, 45, 60, 90, 120, 180]);
  const [error, setError] = useState("");
  const timer = useRef(null);
  useEffect(() => {
    if (!enabled || options) return;
    Promise.all([api("/api/film/styles"), api("/api/film/options")]).then(([styles, saved]) => {
      setCatalog(styles); setDefaults(saved.defaults); setOptions(saved.options); setLengths(saved.seconds || lengths);
      setEffortLevels(saved.effortLevels || { claude: ["auto"], codex: ["auto"] });
      setRankLayout(saved.rankLayout);
      setRankCounts(saved.rankCounts);
    }).catch((err) => setError(err.message));
  }, [enabled]);
  useEffect(() => {   // 열려 있는 다른 화면(기획 ↔ 새로 만들기)에서 바꾼 값도 바로 따라갑니다
    const follow = (event) => setOptions((old) => old && event.detail);
    window.addEventListener(SYNC, follow);
    return () => { window.removeEventListener(SYNC, follow); clearTimeout(timer.current); };
  }, []);
  const change = (key, value) => {
    if (key === "illustrationStyle") return setIllustrationStyle(value);
    if (key === "style") {
      setStyle(value);
      return;
    }
    const next = { ...options, [key]: value, ...(key === "engine" ? { voice: "auto" } : {}) };
    setOptions(next);
    window.dispatchEvent(new CustomEvent(SYNC, { detail: next }));
    clearTimeout(timer.current);
    // 모델을 빠르게 바꿔도 마지막 선택이 먼저 보낸 요청에 덮이지 않게 합니다.
    const save = () => {
      pendingSave = pendingSave.then(() => api("/api/film/options", next, { method: "PUT" }))
        .catch(() => {});
    };
    if (key === "efforts" || key === "agent") save();
    else timer.current = setTimeout(save, 400);
  };
  // auto 목소리가 실제로 어떤 목소리인지(미리 듣기·요약용)
  const engineInfo = catalog?.engines?.[options?.engine];
  const voiceId = options?.voice === "auto" ? engineInfo?.default_voice : options?.voice;
  return { catalog, effortLevels, options: options && { ...options, style, illustrationStyle, reasoning_effort: options.efforts?.[options.agent] || "auto" }, defaults, rankLayout, rankCounts, lengths, change, error, voiceId };
}

const mark = (on) => on ? " (기본)" : "";

export function StylePicker({ catalog, value, onChange, illustration = false, isDefault = true }) {
  const [samples, setSamples] = useState(false);
  const samplesId = useId();
  const styles = (illustration ? catalog?.illustrationStyles : catalog?.styles) || [];
  const groups = {};
  styles.forEach(row => { (groups[row.category] ||= []).push(row); });
  const chosen = styles.find(row => row.slug === value);
  return <>
    <div className="wide film-options-style">
      <label>{illustration ? "보완 애니메이션 스타일" : "스타일"}<select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="auto">AI 추천{mark(isDefault)}</option>
        {Object.entries(groups).map(([group, rows]) => <optgroup key={group} label={group}>{rows.map((row) =>
          <option key={row.slug} value={row.slug}>{row.name}</option>)}</optgroup>)}</select></label>
      <button type="button" className="button soft" aria-expanded={samples} aria-controls={samples ? samplesId : undefined}
        disabled={!styles?.length} onClick={() => setSamples((open) => !open)}>{samples ? "샘플 닫기" : "샘플 보기"}</button>
    </div>
    {samples && styles.length > 0 && <div className="wide"><FilmStyleSamples id={samplesId} styles={styles} value={value}
      onSelect={(slug) => { onChange(slug); setSamples(false); }} /></div>}
    {!illustration && chosen && <small className="muted wide">{chosen.line}</small>}
    {illustration && <small className="muted wide">내레이션보다 촬영분이 짧으면 {value === "auto" ? "AI가 스타일을 골라 " : ""}
      부족한 장면을 일러스트 애니메이션으로 만듭니다. 샘플은 스타일 참고용입니다.</small>}
  </>;
}

export function FilmOptions({ film, footage = false, batch = false, scripted = false, sourceDuration = false, narration = true, ranking = false, children }) {
  const personal = usePersonalAI();
  const { catalog, options, defaults, lengths, change, error, voiceId } = film;
  const player = useRef(null);
  const [playing, setPlaying] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  useEffect(() => () => player.current?.pause(), []);
  if (error) return <div className="error-inline">{error}</div>;
  if (!options || !catalog) return <small className="muted">제작 옵션을 불러오는 중입니다.</small>;

  const engine = catalog.engines?.[options.engine];
  const eleven = catalog.engines?.elevenlabs;
  const elevenName = eleven?.provider === "edge" ? "edge-tts" : "ElevenLabs";
  const engineDefault = engine?.catalog?.find((row) => row.id === engine.default_voice);
  const autoVoice = (engineDefault ? engineDefault.name : "엔진 기본 목소리")
    + (options.engine === "elevenlabs" ? " · 토막 뉴스는 Jisoo" : "");
  const play = () => {
    setVoiceError("");
    if (playing) { player.current?.pause(); setPlaying(false); return; }
    if (!voiceId) return;
    player.current?.pause();
    const audio = new Audio(`/api/film/voices/${encodeURIComponent(voiceId)}/sample`);
    player.current = audio;
    audio.onplaying = () => setPlaying(true);
    audio.onended = () => setPlaying(false);
    audio.onerror = () => { setPlaying(false); setVoiceError(voiceId.startsWith("vs:")
      ? "미리 듣기를 불러오지 못했습니다. PC 워커와 Voice Studio가 켜져 있는지 확인해 주세요."
      : "미리 듣기를 불러오지 못했습니다."); };
    audio.play().catch(() => {});
  };

  return <div className="film-options">
    {!ranking && <label className="wide">방식<select value={options.autopilot ? "auto" : "confirm"} onChange={(e) => change("autopilot", e.target.value === "auto")}>
      <option value="auto">오토파일럿 · 완성까지 자동{mark(defaults?.autopilot === true)}</option>
      <option value="confirm">단계별 확인 · {narration ? "자료 조사·대본·음성" : "자료 조사·화면 제목"}마다 멈춤{mark(defaults?.autopilot === false)}</option></select></label>}
    <label>작업 모델<select value={options.agent} onChange={(e) => change("agent", e.target.value)}>
      <option value="claude">Claude{personal("claude")}{mark(defaults?.agent === "claude")}</option>
      <option value="codex">Codex{personal("codex")}{mark(defaults?.agent === "codex")}</option></select></label>
    <label>추론 모드<select value={options.reasoning_effort}
      onChange={(e) => change("efforts", { ...options.efforts, [options.agent]: e.target.value })}>
      {film.effortLevels[options.agent].map((level) => <option key={level} value={level}>{effortLabels[level]}</option>)}
    </select></label>
    {options.reasoning_effort !== "auto" && <small className="wide muted">높은 강도는 시간과 사용량이 늘 수 있습니다. 지원 범위는 모델마다 다릅니다.</small>}
    {options.reasoning_effort !== "auto" && personal(options.agent) && <small className="wide muted">내 PC에서 추론 모드를 쓰려면 최신 AI 연결 앱이 필요합니다.</small>}
    {!scripted && !ranking && <small className="wide muted">자료 조사와 {narration ? "대본 작성" : "화면 제목 작성"}은 {options.agent === "codex" ? "Codex" : "Claude"}가 맡습니다.</small>}
    {!ranking && <StylePicker illustration={footage} catalog={catalog}
      value={footage ? options.illustrationStyle : options.style} isDefault={footage || defaults?.style === "auto"}
      onChange={value => change(footage ? "illustrationStyle" : "style", value)} />}
    {children}
    <label className={sourceDuration || film.longform ? "wide" : ""}>화면<select value={footage ? "9:16" : options.aspect} disabled={footage || film.longform} onChange={(e) => change("aspect", e.target.value)}>
      <option value="9:16">세로 9:16{mark(defaults?.aspect === "9:16")}</option>
      <option value="16:9">가로 16:9{mark(defaults?.aspect === "16:9")}</option></select></label>
    {film.longform && <label className="wide">목표 길이 (분)
      <input required type="number" min="4" step="1" value={film.minutes} onChange={(e) => film.setMinutes(e.target.value)} />
      <small className="muted">4분부터 원하는 분량을 입력하세요. 실제 길이는 내레이션 속도에 따라 달라집니다. 길수록 제작 시간과 AI 사용량이 늘어납니다.</small>
    </label>}
    {!scripted && !sourceDuration && !film.longform && <label>길이<select value={options.seconds} onChange={(e) => change("seconds", e.target.value === "auto" ? "auto" : Number(e.target.value))}>
      <option value="auto">AI 판단{batch ? " (아이템마다)" : " (자료 분량에 맞춤)"}{mark(defaults?.seconds === "auto")}</option>
      {lengths.filter((value) => !footage || value <= 180).map((value) => <option key={value} value={value}>{value > 180 ? value / 60 + "분" : value + "초"}{mark(defaults?.seconds === value)}</option>)}</select></label>}
    {narration && <>
    <label className="wide">음성 엔진<select value={options.engine} onChange={(e) => change("engine", e.target.value)}>
      <option value="voicestudio">Voice Studio{mark(defaults?.engine === "voicestudio")}</option>
      <option value="elevenlabs">{elevenName}{mark(defaults?.engine === "elevenlabs")}</option></select></label>
    <div className="wide film-options-voice">
      <label>목소리<select value={options.voice} onChange={(e) => change("voice", e.target.value)}>
        <option value="auto">{autoVoice} (기본)</option>
        {(engine?.catalog || []).map((row) => <option key={row.id} value={row.id}>
          {row.name}{row.gender === "female" ? " · 여성" : row.gender === "male" ? " · 남성" : ""}</option>)}</select></label>
      <button type="button" className="button soft" disabled={!voiceId} aria-label="목소리 미리 듣기" onClick={play}>{playing ? "■ 정지" : "▶ 듣기"}</button>
    </div>
    {options.engine === "voicestudio" && !engine?.catalog?.length && <div className="error-inline wide">
      Voice Studio 목소리 목록이 아직 없습니다. PC에서 Voice Studio와 렌더 워커가 켜져 있는지 확인해 주세요(워커가 5분마다 알려 줍니다).</div>}
    {voiceError && <div className="error-inline wide">{voiceError}</div>}
    </>}
    {!footage && catalog.ready && !catalog.ready.ok && <div className="error-inline wide">준비가 덜 됐습니다: {catalog.ready.problems.join(" · ")}</div>}
  </div>;
}

// 제작 요청에 실을 값(한 편 만들기)
export function filmPayload(options, footage) {
  return { autopilot: options.autopilot, agent: options.agent, reasoning_effort: options.reasoning_effort, style: footage ? options.illustrationStyle || "auto" : options.style,
    aspect: footage ? "9:16" : options.aspect, seconds: options.seconds, engine: options.engine, voice: options.voice };
}
