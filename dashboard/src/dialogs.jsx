import React, { useEffect, useRef, useState } from "react";
import { FOOTAGE_AUDIO, FootageAudioSelect, FootageSources } from "./footage";
import { api, clock, FILM_REVIEW, FILM_SOURCE, link } from "./model";
import { Icon, Modal } from "./widgets";
import { PersonalAI, programs } from "./ai-connections";
import { McpSettings } from "./mcp-settings";
import { TelegramSettings } from "./telegram-settings";
import { TtsApiSettings } from "./tts-api-settings";
import { FilmScriptEdit } from "./film-script-edit";
import { RequestBox } from "./request-box";
import { StepFrame } from "./step-frame";

// 목소리 고르기: 여성·남성 두 줄, ▶로 미리 듣기(처음 누를 때 샘플을 만들어 저장해 두므로 몇 초 걸릴 수 있음)
function VoicePicker({ catalog, value, onChange }) {
  const player = useRef(null);
  const [playing, setPlaying] = useState("");
  const [loading, setLoading] = useState("");
  const [error, setError] = useState("");
  useEffect(() => () => player.current?.pause(), []);
  const play = (id) => {
    setError("");
    if (playing === id) { player.current?.pause(); setPlaying(""); return; }
    player.current?.pause();
    const audio = new Audio(`/api/film/voices/${encodeURIComponent(id)}/sample`);
    player.current = audio; setLoading(id);
    audio.onplaying = () => { setLoading(""); setPlaying(id); };
    audio.onended = () => setPlaying("");
    audio.onerror = () => { setLoading(""); setPlaying(""); setError(id.startsWith("vs:")
      ? "미리 듣기를 불러오지 못했습니다. PC 워커와 Voice Studio가 켜져 있는지 확인해 주세요."
      : "미리 듣기를 불러오지 못했습니다. 인터넷 연결을 확인해 주세요."); };
    audio.play().catch(() => {});
  };
  return <div className="voice-picker">
    {[["female", "여성"], ["male", "남성"], ["other", "Voice Studio 목소리"]].filter(([gender]) => catalog.some((row) => row.gender === gender))
      .map(([gender, label]) => <div className="voice-column" key={gender}>
      <b>{label}</b>
      {catalog.filter((row) => row.gender === gender).map((row) => <div className={`voice-option ${value === row.id ? "selected" : ""}`} key={row.id}>
        <label>{onChange && <input type="radio" name="film-voice" checked={value === row.id} onChange={() => onChange(row.id)} />}
          <span><strong>{row.name}{row.default && <em className="voice-default">기본</em>}</strong><small>{[row.tone, row.kind].filter(Boolean).join(" · ")}</small></span></label>
        <button type="button" className="button soft tiny" aria-label={`${row.name} 미리 듣기`} onClick={() => play(row.id)}>
          {loading === row.id ? "…" : playing === row.id ? "■" : "▶"}</button>
      </div>)}
    </div>)}
    {error && <div className="error-inline">{error}</div>}
  </div>;
}

export function Voices({ project, onClose, onUpdate }) {
  const [payload, setPayload] = useState({ voices: [] });
  const [filter, setFilter] = useState({ query: "", category: "", tone: "", pitch: "", scene: "" });
  const [playing, setPlaying] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const audio = useRef();
  const update = (key, value) => setFilter((old) => ({ ...old, [key]: value }));
  useEffect(() => {
    api("/api/voices").then(setPayload).catch((err) => setError(err.message));
    return () => audio.current?.pause();
  }, []);
  const voices = payload.voices || [];
  const selected = filter.scene ? project.tts.find((row) => row.id === filter.scene)?.voice :
    project.voice_profile?.voice_name || project.tts[0]?.voice || payload.default_voice;
  const options = (field) => [...new Set(voices.flatMap((row) => row[field] || []))].sort();
  const list = voices.filter((row) => (!filter.query || row.name.toLowerCase().includes(filter.query.toLowerCase())) &&
    (!filter.category || row.categories.includes(filter.category)) &&
    (!filter.tone || row.tone === filter.tone) && (!filter.pitch || row.pitch === filter.pitch));
  async function play(voice) {
    try {
      if (playing === voice.name) { audio.current.pause(); setPlaying(""); return; }
      audio.current.src = voice.sample;
      await audio.current.play();
      setPlaying(voice.name);
    } catch { setError("샘플을 재생할 수 없습니다."); }
  }
  async function select(voice) {
    setBusy(voice.name); setError("");
    try { onUpdate(await api(`${link(project.id)}/voice`, { name: voice.name, scene_id: filter.scene || null })); }
    catch (err) { setError(err.message); }
    finally { setBusy(""); }
  }
  async function request(voice) {
    setBusy(voice.name);
    try {
      await api(`/api/voices/${encodeURIComponent(voice.name)}/request`, {});
      setPayload((old) => ({ ...old, voices: old.voices.map((item) => item.name === voice.name ? { ...item, requested: true } : item) }));
    } catch (err) { setError(err.message); }
    finally { setBusy(""); }
  }
  return <Modal title="내레이션 목소리" onClose={onClose} wide>
    <audio ref={audio} onEnded={() => setPlaying("")} />
    <div className="voice-toolbar">
      <label>적용 범위<select value={filter.scene} onChange={(event) => update("scene", event.target.value)}><option value="">프로젝트 기본</option>{project.tts.map((row) => <option key={row.id} value={row.id}>{row.id} 씬</option>)}</select></label>
      <label>이름<input placeholder="Kore" value={filter.query} onChange={(event) => update("query", event.target.value)} /></label>
      {[["category", "카테고리", "categories"], ["tone", "톤", "tone"], ["pitch", "음높이", "pitch"]].map(([key, title, field]) => <label key={key}>{title}<select value={filter[key]} onChange={(event) => update(key, event.target.value)}><option value="">전체</option>{options(field).map((choice) => <option key={choice}>{choice}</option>)}</select></label>)}
    </div>
    {error && <div className="error-inline" role="alert">{error}</div>}
    <div className="voice-list">{list.map((voice) => <div className={`voice-card ${selected === voice.name ? "selected" : ""}`} key={voice.name}>
      <div><h3>{voice.name}</h3><p>{voice.tone} · {voice.pitch}</p><small>{voice.categories.join(" · ")}</small></div>
      <div className="voice-actions">{voice.sample ? <button className="icon-button" onClick={() => play(voice)} aria-label={`${voice.name} 샘플 재생`}><Icon name={playing === voice.name ? "pause" : "play"} size={15} /></button> :
        <button className="button soft tiny" disabled={voice.requested || !!busy} onClick={() => request(voice)}>{voice.requested ? "요청됨" : "샘플 요청"}</button>}
        <button className="button soft tiny" aria-label={`${voice.name} 선택`} disabled={!!busy || project.status === "RUNNING" || selected === voice.name} onClick={() => select(voice)}>{selected === voice.name ? "선택됨" : "선택"}</button></div>
    </div>)}</div>
    {!list.length && <p className="empty-small">조건에 맞는 목소리가 없습니다.</p>}
    <div className="voice-footer"><span>{list.length}/{voices.length}개</span><span>현재 선택 · <b>{selected || "—"}</b></span></div>
  </Modal>;
}

export function Feedback({ project, position, source, onClose, notify }) {
  const [wording, setWording] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  return <Modal title="말로 수정" onClose={onClose} drawer>
    <form className="new-form" onSubmit={async (event) => {
      event.preventDefault(); setPending(true);
      try {
        await api(`${link(project.id)}/feedback`, { utterance: wording, timecode: position, source });
        notify("수정 요청이 로컬 대기열에 저장됐습니다."); onClose();
      } catch (err) { setError(err.message); setPending(false); }
    }}>
      <div className="feedback-clock mono"><Icon name="film" />{clock(position, true)}</div>
      <label>수정할 내용<textarea required maxLength={3000} rows={7} placeholder="예: 이 구간의 자막을 한 줄로 정리해 줘." value={wording} onChange={(event) => setWording(event.target.value)} /></label>
      {error && <div className="error-inline">{error}</div>}
      <button className="button primary" disabled={pending || !wording.trim()}>수정 요청 기록</button>
      <small className="muted">Claude가 작업을 이어받을 수 있도록 프로젝트에 저장됩니다.</small>
    </form>
  </Modal>;
}

export function Learning({ data, onRefresh, onDecide }) {
  const [working, setWorking] = useState("");
  const [exception, setException] = useState("");
  const [tag, setTag] = useState("");
  const submit = async (id, action, condition) => {
    setWorking(id);
    try { await onDecide(id, action, condition); setException(""); setTag(""); }
    finally { setWorking(""); }
  };
  const states = { pending: "승인 대기", approved: "승인됨", rejected: "거절됨" };
  return <div className="memory">
    <button className="text-link" onClick={onRefresh}>학습 후보 새로고침</button>
    {data && !data.candidates?.length && <p className="empty-small">분류된 학습 후보가 없습니다.</p>}
    {(data?.candidates || []).map((candidate) => {
      const conflicts = Array.isArray(candidate.conflicts_with) ? candidate.conflicts_with
        : candidate.conflicts_with ? [candidate.conflicts_with] : [];
      return <article key={candidate.id}>
        <b>{candidate.proposed_rule}</b><span>{states[candidate.status] || candidate.status}{conflicts.length ? ` · 충돌 ${conflicts.join(", ")}` : ""}</span>
        {!!candidate.evidence?.length && <details><summary>근거 {candidate.evidence.length}건</summary>
          <ul>{candidate.evidence.map((entry, i) => <li key={entry.feedback_id || i}>{entry.project} · {entry.utterance}</li>)}</ul>
        </details>}
        {candidate.status === "pending" && <div className="learning-actions">
          {conflicts.length ? <>
            <button className="text-link" disabled={!!working} onClick={() => submit(candidate.id, "replace")}>신규로 교체</button>
            <button className="text-link" disabled={!!working} onClick={() => { setException(candidate.id); setTag(""); }}>조건부 예외</button>
          </> : <button className="text-link" disabled={!!working} onClick={() => submit(candidate.id, "accept")}>승인</button>}
          <button className="text-link" disabled={!!working} onClick={() => submit(candidate.id, "reject")}>거절</button>
        </div>}
        {exception === candidate.id && <form onSubmit={(event) => { event.preventDefault(); submit(candidate.id, "exception", tag.trim()); }}>
          <label>프로젝트 태그<input required maxLength={48} value={tag} onChange={(e) => setTag(e.target.value)} /></label>
          <button className="button soft tiny" disabled={!!working || !tag.trim()}>예외 저장</button>
        </form>}
      </article>;
    })}
    {data?.style_note && <details><summary>내 스타일 노트</summary><pre>{data.style_note}</pre></details>}
    {data?.louis_notes && <details><summary>루이 노트</summary><pre>{data.louis_notes}</pre></details>}
  </div>;
}

// 설정 > 시스템: 지금 쓰는 음성 서비스(ElevenLabs)의 남녀 목소리 10개씩 미리 듣기와 남은 사용량
// 화면 테마: 밝게(기본) / 어둡게. 이 브라우저에 기억합니다.
export function applyTheme(theme) {
  document.documentElement.dataset.theme = theme === "dark" ? "dark" : "light";
  try { localStorage.setItem("speedcut-theme", theme); } catch { /* 저장 못 해도 이번 화면에는 적용 */ }
}
function ThemePicker() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme || "light");
  const pick = (value) => { applyTheme(value); setTheme(value); };
  return <section className="panel"><div className="section-head"><h2>화면 테마</h2></div>
    <div className="theme-picker">
      <button aria-pressed={theme === "light"} onClick={() => pick("light")}>☀ 밝게</button>
      <button aria-pressed={theme === "dark"} onClick={() => pick("dark")}>☾ 어둡게</button>
    </div></section>;
}

function VoiceSamples() {
  const [info, setInfo] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => { api("/api/film/styles").then(setInfo).catch((err) => setError(err.message)); }, []);
  const tts = info?.engines?.elevenlabs?.tts || info?.tts;
  const eleven = tts?.provider === "elevenlabs";
  const studio = info?.engines?.voicestudio?.catalog || [];
  return <div className="agents voice-samples">
    <div className="agents-head"><b>음성 · {info ? (eleven ? "ElevenLabs" : "edge-tts") : "확인 중"}</b>
      <small className="muted">{eleven ? "한국어 목소리 중 최근 1년 많이 쓰인 순서로 여성·남성 10개씩입니다. ▶로 미리 들어 보세요."
        : info ? "ElevenLabs API 키가 없어 edge-tts 목소리를 씁니다. .env에 ELEVENLABS_API_KEY를 넣으면 바뀝니다." : ""}</small>
      {eleven && tts.limit > 0 && <span className="voice-usage" title={`${tts.tier || ""} 요금제`}>
        남은 글자 <b>{tts.left.toLocaleString("ko-KR")}</b> / {tts.limit.toLocaleString("ko-KR")}</span>}</div>
    {error && <div className="error-inline">{error}</div>}
    {info && <VoicePicker catalog={info.engines?.elevenlabs?.catalog || info.catalog || []} value={info.engines?.elevenlabs?.default_voice || info.default_voice} />}
    <div className="agents-head"><b>음성 · Voice Studio (기본 엔진)</b>
      <small className="muted">{studio.length ? "PC의 Voice Studio에 저장된 목소리입니다. PC 렌더 워커가 5분마다 목록과 미리 듣기를 올려 줍니다."
        : "아직 목록이 없습니다. PC에서 Voice Studio와 렌더 워커가 켜져 있는지 확인해 주세요."}</small></div>
    {studio.length > 0 && <VoicePicker catalog={studio} value={info.engines.voicestudio.default_voice} />}
  </div>;
}

function AgentRow({ initial, local, writer, save }) {
  const [row, setRow] = useState(initial);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [waiting, setWaiting] = useState(false);
  const { name, installed, logged_in: loggedIn } = row;
  const codex = name === "codex";
  const checking = installed && loggedIn === undefined;
  const guide = programs[name];
  const status = () => api(`/api/agents/${name}/status`);

  useEffect(() => {
    if (busy || (!checking && !waiting)) return;
    let active = true, timer;
    const until = Date.now() + 180000;
    async function refresh() {
      try {
        const current = await status();
        if (!active) return;
        setRow(current);
        if (!waiting) return;
        if (current.logged_in) {
          setWaiting(false);
          setNote("로그인이 확인됐습니다. 연결 테스트로 실제 응답을 확인하세요.");
        } else if (Date.now() >= until) {
          setWaiting(false);
          setNote("로그인을 마쳤다면 상태 새로고침을 누르세요.");
        } else timer = setTimeout(refresh, 3000);
      } catch (err) {
        if (active) {
          setRow(old => ({ ...old, logged_in: null }));
          setWaiting(false);
          setNote(err.message);
        }
      }
    }
    refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [checking, waiting, busy, name]);

  async function run(kind) {
    setBusy(kind); setNote(""); setWaiting(false);
    try {
      if (kind === "test") {
        const result = await api(`/api/agents/${name}/test`, {});
        setNote(result.ok ? "연결 테스트 통과" : "응답 형식을 확인하지 못했습니다. 다시 시도하세요.");
        return;
      }
      if (kind === "install") {
        const current = await api("/api/agents/codex/install", {});
        setRow(current);
        if (current.logged_in) {
          setNote("설치와 로그인이 확인됐습니다.");
          return;
        }
      }
      const device = kind === "device";
      await api(`/api/agents/${name}/login${device ? "?device=true" : ""}`, {});
      setNote(device ? "터미널에 표시된 주소를 열고 기기 코드를 입력하세요. 코드는 다른 사람에게 알려 주지 마세요."
        : "새로 열린 창에서 로그인을 마치세요. 완료되면 자동으로 확인합니다.");
      setWaiting(true);
    } catch (err) {
      setNote(err.message);
      if (installed) status().then(setRow).catch(() => {});
    } finally { setBusy(""); }
  }

  return <div className="agent-row">
    <label className="agent-pick"><input type="radio" name="writer" checked={writer === name} disabled={!installed}
      onChange={() => save({ writer: name })} /><b>{row.label}</b></label>
    <span className={`agent-state ${loggedIn ? "ok" : ""}`}>
      {busy === "install" ? "설치 중…" : !installed ? "미설치" : checking ? "상태 확인 중…" : loggedIn ? "로그인됨"
        : waiting ? "로그인 대기 중" : loggedIn === false ? "로그인 필요" : "로그인 확인 필요"}
      {row.version && <small className="muted"> · {row.version}</small>}</span>
    <span className="agent-actions">
      {!installed ? local && codex && <button type="button" className="button primary tiny" disabled={!!busy}
        onClick={() => run("install")}>설치 후 로그인</button>
        : <>
          <button type="button" className={`button ${!loggedIn && codex && local ? "primary" : "soft"} tiny`}
            disabled={!!busy || checking || waiting} onClick={() => run("login")}>
            {loggedIn ? "다시 로그인" : codex && local ? "ChatGPT로 로그인" : "로그인"}</button>
          <button type="button" className="button soft tiny" disabled={!!busy || checking || waiting || (codex && !loggedIn)}
            onClick={() => run("test")}>{busy === "test" ? "테스트 중…" : "연결 테스트"}</button>
        </>}
      {!installed && <a className="button soft tiny" href={guide[2]} target="_blank" rel="noreferrer">설치 안내</a>}
    </span>
    {local && codex && !loggedIn && !checking && <div className="agent-note">
      {!installed ? <>이 PC에 공식 Codex CLI를 설치합니다. <a href="https://nodejs.org/en/download" target="_blank" rel="noreferrer">Node.js LTS</a>와 npm이 필요합니다.</>
        : <>브라우저가 열리지 않나요? <button type="button" disabled={!!busy} className="button soft tiny" onClick={() => run("device")}>기기 코드 로그인</button>
          {waiting && <button type="button" className="button soft tiny" onClick={() => { setWaiting(false); setNote(""); }}>상태 확인 중지</button>}</>}
    </div>}
    {note && <small className="agent-note" role="status">{note}</small>}
  </div>;
}

function AgentConnections() {
  const [info, setInfo] = useState(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    api(`/api/agents?detect=true&fresh=${revision > 0}`).then(result => { if (active) setInfo(result); })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [revision]);
  const save = async (next) => {
    try { setError(""); setInfo({ ...info, ...(await api("/api/agents/settings", { writer: info.writer, auto: info.auto, ...next })) }); }
    catch (err) { setError(err.message); }
  };
  return <div className="agents">
    <div className="agents-head"><b>{!info ? "AI 연결 확인 중…" : info.local ? "내 PC의 AI 연결" : "서버 AI 연결"}</b>
      <button type="button" className="button soft tiny" onClick={() => { setError(""); setInfo(null); setRevision(v => v + 1); }}>상태 새로고침</button>
    </div>
    {info?.local && <p className="agent-note">사용할 AI만 연결하세요. 로그인은 공식 앱에서 진행합니다. 연결 테스트는 AI 사용량을 소모합니다.</p>}
    {info?.agents.map(row => <AgentRow key={row.name} initial={row} local={info.local} writer={info.writer} save={save} />)}
    {info && <label className="system-checkbox"><input type="checkbox" checked={info.auto} onChange={(e) => save({ auto: e.target.checked })} />
      Claude 작성 대기(11단계)에 멈추면 선택한 AI로 번역·제목·설명·썸네일 문구를 자동 작성</label>}
    {info?.local && <small className="muted">영상을 만들 때는 새로 만들기의 작업 모델에서 로그인한 AI를 선택하세요.</small>}
    {error && <div className="error-inline">{error}</div>}
  </div>;
}

function SystemActions({ project, selftest, onJob, disabled }) {
  const [target, setTarget] = useState("");
  const [source, setSource] = useState("");
  const [backup, setBackup] = useState("");
  const [backups, setBackups] = useState([]);
  const [copy, setCopy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => { api("/api/system/backups").then((value) => setBackups(value.engines)).catch((err) => setError(err.message)); }, []);
  const launch = async (event) => {
    event.preventDefault(); setError("");
    const requests = {
      output: ["rollback", { project: project?.id }],
      engine: ["rollback", { engine_backup: backup }],
      update: ["update", { source: source.trim() }],
      reset: ["factory-reset", { snapshot_memory: copy }],
    };
    const [route, payload] = requests[target];
    try { await onJob(`/api/system/${route}`, { ...payload, confirm: true }, target !== "output"); setTarget(""); }
    catch (err) { setError(err.message); }
  };
  const diagnose = async () => {
    try { setError(""); setResult(await api("/api/system/diagnose", { project: project?.id || null })); }
    catch (err) { setError(err.message); }
  };
  const options = [["output", "이전 완성본 복원", !project?.deliverables?.some((row) => row.key === "final")],
    ["engine", "엔진 백업 복원", backups.length === 0], ["update", "엔진 업데이트"], ["reset", "공장 초기화"]];
  return <div className="systems">
    <AgentConnections />
    <ThemePicker />
    <VoiceSamples />
    <button className="button primary" disabled={disabled} onClick={() => selftest(false)}><Icon name="play" />합성 픽스처 자가 검사</button>
    <button className="button soft" disabled={disabled} onClick={() => selftest(true)}>13단계 전체 자가 검사</button>
    {options.map(([key, label, unavailable]) => <button className="button soft" key={key} disabled={disabled || unavailable}
      aria-expanded={target === key} onClick={() => setTarget(target === key ? "" : key)}>{label}</button>)}
    {target && <form className="system-confirm" onSubmit={launch}>
      <b>{options.find(([key]) => key === target)?.[1]} 확인</b>
      {target === "engine" && <label>백업<select required value={backup} onChange={(e) => setBackup(e.target.value)}>
        <option value="">저장된 버전 선택</option>{backups.map((row) => <option key={row}>{row}</option>)}</select></label>}
      {target === "update" && <label>배포 폴더 절대 경로<input required value={source} onChange={(e) => setSource(e.target.value)} /></label>}
      {target === "reset" && <label className="system-checkbox"><input type="checkbox" checked={copy} onChange={(e) => setCopy(e.target.checked)} />보존할 메모리의 별도 백업 사본도 만들기</label>}
      <small className="muted">{target === "output" ? "현재 산출물을 먼저 보관합니다." : "현재 엔진을 보관하고 프로젝트와 메모리를 유지합니다. 완료 후 대시보드를 다시 시작해 주세요."}</small>
      <button className="button primary tiny" disabled={disabled}>확인하고 실행</button>
    </form>}
    <button className="button soft" onClick={diagnose}>마스킹 진단 ZIP 만들기</button>
    {result?.url && <a href={result.url} className="text-link">진단 ZIP 받기</a>}
    {error && <div className="error-inline">{error}</div>}
  </div>;
}

export function Presets({ initialTab = "ai", project, recommendations, onClose, notify, selftest, onSystemJob, systemBusy }) {
  const [dataset, setDataset] = useState({ presets: [] });
  const [active, setActive] = useState("");
  const [options, setOptions] = useState({});
  const [tab, setTab] = useState(initialTab);
  const [error, setError] = useState("");
  useEffect(() => {
    api(recommendations ? `/api/presets/recommendations/${project.id}` : `/api/presets/preview${project ? `?id=${project.id}` : ""}`)
      .then((value) => {
        setDataset(value);
        setActive(value.selection?.pack_id || value.presets[0]?.key || "");
        const { color_scheme, thumbnail_accent, subtitle_font } = value.selection || {};
        setOptions(Object.fromEntries(Object.entries({ color_scheme, thumbnail_accent, subtitle_font }).filter(([,v]) => v)));
      }).catch((err) => setError(err.message));
  }, [project?.id, recommendations]);
  const style = dataset.presets.find((item) => item.key === active);
  const preview = style?.preview ? `${style.preview}?${new URLSearchParams(options)}` : dataset.poster;
  const select = (key) => { setActive(key); setOptions({}); };
  const apply = async (key, selection = options) => {
    try {
      await api(`${link(project.id)}/preset/${key}`, selection);
      notify(dataset.gen ? "색 구성을 적용했습니다." : "색 조합, 글꼴, 썸네일 강조색을 적용했습니다.");
      onClose();
    } catch (err) { setError(err.message); }
  };
  return <Modal title={recommendations ? "내 영상에 어울리는 스타일 팩" : "스튜디오 설정"} onClose={onClose} wide>
    {!recommendations && <div className="tabs"><button aria-selected={tab === "ai"} onClick={() => setTab("ai")}>AI 연결</button><button className="telegram-tab" aria-selected={tab === "telegram"} onClick={() => setTab("telegram")}>텔레그램</button><button aria-selected={tab === "design"} onClick={() => setTab("design")}>디자인</button><button aria-selected={tab === "system"} onClick={() => setTab("system")}>시스템</button><button aria-selected={tab === "mcp"} onClick={() => setTab("mcp")}>MCP</button><button aria-selected={tab === "tts"} onClick={() => setTab("tts")}>TTS · BGM API</button></div>}
    {recommendations ? <div className="style-recommend-grid">
      {dataset.presets.map((item) => <button className="style-recommend-card" key={item.key} disabled={!project || project.status === "RUNNING"} onClick={() => apply(item.key, {})}>
        {item.preview && <img src={item.preview} alt={`${item.name} 실제 영상 미리보기`} />}
        <span><i style={{ background: item.color }} />{item.name}</span>
      </button>)}
      {!dataset.presets.length && <p className="muted">받아쓰기 미리보기를 기다리는 중입니다.</p>}
    </div> : tab === "design" ? <div className="preset-layout">
      <div className="preset-screen" style={{ "--preset-accent": style?.color || "#ebbd75", "--preset-panel": style?.panel || "#22252b" }}>
        {preview ? <img key={preview} src={preview} alt="프로젝트 대표 프레임에 디자인 적용" /> : <div className="preset-empty">받아쓰기 후 실제 영상 미리보기를 볼 수 있습니다.</div>}
        {dataset.gen && preview && <><div className="preview-chapter">챕터 · 제작 과정</div>
          <div className="preview-graphic">강조 그래픽</div><div className="preview-sub">자막이 들어가는 위치입니다</div></>}
      </div>
      <div className="preset-list">
        <label>{dataset.gen ? "색 조합" : "스타일 팩"}<select value={active} onChange={(event) => select(event.target.value)}>
          {dataset.presets.map((item) => <option key={item.key} value={item.key} disabled={!item.available}>{item.name}</option>)}
        </select></label>
        {style && !dataset.gen && <>
          <label>색 조합<select value={options.color_scheme || style.color_scheme} onChange={(event) => setOptions({ ...options, color_scheme: event.target.value })}>
            {dataset.colors?.map((item) => <option key={item.key} value={item.key}>{item.name}</option>)}
          </select></label>
          <label>자막 글꼴<select value={options.subtitle_font || style.subtitle_font} onChange={(event) => setOptions({ ...options, subtitle_font: event.target.value })}>
            {Object.entries(dataset.fonts || {}).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>썸네일 강조색<select value={options.thumbnail_accent || style.thumbnail_accent} onChange={(event) => setOptions({ ...options, thumbnail_accent: event.target.value })}>
            {Object.keys(dataset.accents || {}).map((key) => <option key={key} value={key}>{{red:"레드",yellow:"옐로",orange:"오렌지",lime:"라임",cyan:"시안",hot_pink:"핫핑크",violet:"바이올렛"}[key]}</option>)}
          </select></label>
        </>}
        <button className="button primary" disabled={!project || !style?.available || project.status === "RUNNING"} onClick={() => apply(active)}>적용</button>
      </div>
    </div> : tab === "ai" ? <PersonalAI local={<AgentConnections />} /> : tab === "telegram" ? <TelegramSettings /> : tab === "tts" ? <TtsApiSettings /> : tab === "mcp" ? <McpSettings /> : <SystemActions project={project} selftest={selftest} onJob={onSystemJob} disabled={systemBusy} /> }
    {error && <div className="error-inline">{error}</div>}
  </Modal>;
}

const VERDICT = { PASS: "통과", AUTO_FIX: "자동 보정", ESCALATE: "확인 필요", BLOCK: "중단", SKIPPED: "건너뜀" };

// 작업 진행 단계를 누르면 그 단계가 만든 결과를 보여 줍니다.
export function StepDetail({ projectId, step, name, page, version, onClose, onApprove, onApproveClips, onApproveScript }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [excluded, setExcluded] = useState(new Set());
  const [submitting, setSubmitting] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api(`${link(projectId)}/steps/${encodeURIComponent(step)}`, undefined, { signal: controller.signal, cache: "no-store" })
      .then(setDetail).catch((err) => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [projectId, step, version]);
  const media = (detail?.files || []).filter((file) => ["video", "image"].includes(file.kind));
  const sources = Object.fromEntries((detail?.sources || []).filter((row) => row.id).map((row) => [row.id, row]));
  const texts = (detail?.files || []).filter((file) => file.text !== undefined && !(detail.script && file.name.endsWith("film_script.json"))
    && !(detail.voice && file.name.endsWith("film_voice.json")));
  const others = (detail?.files || []).filter((file) => !["video", "image", "audio"].includes(file.kind) && file.text === undefined);
  if (detail?.script_edit) return <FilmScriptEdit projectId={projectId} detail={detail} sources={sources}
    page={page} onClose={onClose} onApprove={onApproveScript} />;
  return <StepFrame title={`${name} · 단계 결과`} onClose={onClose} page={page} headerActions={onApprove &&
    <button className="button primary" disabled={!detail || submitting} onClick={async () => {
      setSubmitting(true);
      setError("");
      try { await onApprove(); }
      catch (error) { setError(error.message); setSubmitting(false); }
    }}>확인하고 다음 단계</button>}>
    <div className="step-detail">
      {error && <div className="error-inline">{error}</div>}
      {!detail && !error && <p className="muted">불러오는 중…</p>}
      {detail && <>
        <p className="step-meta">{({ DONE: "완료", BLOCKED: "중단", RUNNING: "진행 중", PENDING: "대기", WAITING_REVIEW: "확인 대기" })[detail.status] || detail.status}
          {detail.elapsed_sec ? ` · ${detail.elapsed_sec.toFixed(1)}초` : ""}</p>
        {detail.error && <div className="error-inline">{detail.error}</div>}
        {detail.clips && (detail.clips.length > 0 || detail.presentation === "footage") && <section>
          <h3>실사 클립 후보</h3><FootageSources clips={detail.clips} excluded={excluded}
            onToggle={onApproveClips ? (id) => setExcluded((current) => {
              const next = new Set(current);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            }) : undefined} />
          {onApproveClips && <button type="button" className="button primary" disabled={submitting} onClick={async () => {
            setSubmitting(true);
            setError("");
            try { await onApproveClips(detail.clips.filter((clip) => !excluded.has(clip.id)).map((clip) => clip.id)); }
            catch (err) { setError(err.message); setSubmitting(false); }
          }}>선택한 클립으로 계속</button>}
        </section>}
        {media.map((file) => <figure key={file.name}>
          {file.kind === "video" ? <video controls preload="metadata" src={file.url} /> : <img src={file.url} alt={file.name} />}
          <figcaption>{file.name}</figcaption></figure>)}
        {step === "film_research" && Object.keys(sources).length > 0 && <ul className="step-evidence">
          {Object.values(sources).map((source) => <li key={source.id}>
            <small>{source.id} · {FILM_SOURCE[source.source]}</small>
            <a className="text-link" href={source.url} target="_blank" rel="noreferrer">{source.title}</a>
          </li>)}
        </ul>}
        {detail.script && <section><h3>{detail.script.title}</h3>{detail.script.logline && <p className="muted">{detail.script.logline}</p>}
          {detail.script.styles?.length > 0 && <p className="muted">스타일 추천: {detail.script.styles.join(" · ")}</p>}
          <table className="step-table"><thead><tr><th>#</th><th>내레이션</th><th>자막</th><th>장면</th></tr></thead><tbody>
            {detail.script.lines.map((line) => <tr key={line.id}><td>{line.id}</td><td>{line.narration}</td><td>{line.caption}</td>
              <td className="muted">{line.visual}{line.clip && <small> · {detail.clipNames?.[line.clip] || (line.clip === "graphic" ? "그래픽" : line.clip)}</small>}
              {line.source_ids?.length > 0 && <div className="step-evidence-links">{line.source_ids.filter((id) => sources[id]).map((id) =>
                <a className="text-link" key={id} href={sources[id].url} title={sources[id].title} target="_blank" rel="noreferrer">{id}</a>)}</div>}</td></tr>)}
          </tbody></table></section>}
        {detail.voice && <section><h3>음성 {detail.voice.total_sec ? `· 합계 ${detail.voice.total_sec}초` : ""}</h3>
          <table className="step-table"><tbody>{detail.voice.lines.map((line) => <tr key={line.id}><td>{line.id}</td><td>{line.narration}</td>
            <td className="mono">{line.seconds ? `${Number(line.seconds).toFixed(1)}s` : ""}</td>
            <td>{line.url && <audio controls preload="none" src={line.url} />}</td></tr>)}</tbody></table></section>}
        {detail.checks?.length > 0 && <section><h3>품질 검사</h3><table className="step-table"><tbody>
          {detail.checks.map((check, index) => <tr key={index}><td className="mono">{check.number || ""}</td><td>{check.name || ""}</td>
            <td>{VERDICT[check.verdict] || check.verdict}</td><td className="muted">{check.message || ""}</td></tr>)}</tbody></table></section>}
        {texts.map((file) => <details key={file.name} open={texts.length <= 2}><summary>{file.name}</summary><pre>{file.text}</pre>
          <a className="text-link" href={file.url} target="_blank" rel="noreferrer">파일 열기</a></details>)}
        {others.length > 0 && <section><h3>파일</h3>{others.map((file) => <p key={file.name}><a className="text-link" href={file.url} target="_blank" rel="noreferrer">{file.name}</a> <small className="muted">{Math.round(file.size / 1024)} KB</small></p>)}</section>}
        {!detail.files.length && !detail.checks?.length && <p className="muted">이 단계에 따로 남은 결과 파일이 없습니다.</p>}
      </>}
    </div>
  </StepFrame>;
}

// 완성 영상을 말(글)로 수정
export function FilmRevise({ project, onClose, onSubmit }) {
  const [request, setRequest] = useState("");
  const [audioMode, setAudioMode] = useState("");
  const [sourceRange, setSourceRange] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState("");
  const history = project.manifest.film_revisions || [];
  const footage = project.presentation === "footage";
  const clips = footage ? project.manifest.film_clips || [] : [];
  const audio = project.manifest.film_brief?.audio_mode || "narration";
  const total = clips.reduce((seconds, clip) => seconds + clip.duration, 0);
  const changedSettings = Boolean(audioMode || sourceRange);
  return <Modal title="말로 수정" onClose={onClose} large>
    <form className="new-form" onSubmit={async (event) => {
      event.preventDefault(); setWaiting(true); setError("");
      try { await onSubmit({ request: request.trim(), ...(audioMode ? { audio_mode: audioMode } : {}),
        ...(sourceRange ? { source_range: sourceRange } : {}) }); } catch (err) { setError(err.message); setWaiting(false); }
    }}>
      <p className="muted">{footage
        ? "고칠 내용을 말하거나 아래에서 오디오와 구간을 바꿔 주세요. 이전 영상은 보관합니다."
        : "고칠 곳을 시간·장면·원하는 느낌으로 구체적으로 알려 주세요. Claude가 다시 렌더합니다. 내레이션과 전체 길이는 유지하고 이전 영상은 보관합니다."}</p>
      {clips.length > 0 && <><div className="form-two">
        <FootageAudioSelect value={audioMode} onChange={setAudioMode} keep />
        <label>길이 기준<select value={sourceRange} onChange={(event) => setSourceRange(event.target.value)}>
          <option value="">현재 설정 유지</option>
          <option value="selected">선택한 원본 구간</option>
          <option value="full" disabled={Math.round(total * 30) > 180 * 30}>원본 처음부터 끝까지 · {total.toFixed(2)}초</option>
        </select></label></div>
        <small className="muted">현재 오디오 · {FOOTAGE_AUDIO[audio]}{total > 180 ? " · 원본 전체는 쇼츠 최대 길이 180초를 넘습니다." : ""}</small>
      </>}
      <RequestBox value={request} setValue={setRequest} placeholder={footage ? "예: 화면 위쪽 제목을 더 짧게 써 줘" : "예: 시작 2초에 임팩트가 오도록 화면을 바꿔 줘"}
        examples={footage ? ["화면 위쪽 제목을 더 짧게 써 줘"] :
          ["시작 2초에 확 터지는 임팩트 있는 모션 그래픽으로 바꿔 줘", "자막 글씨를 더 크게, 화면 아래쪽 여백을 조금 더",
            "가격 비교 장면을 더 오래 보여 줘", "마지막 장면에 구독 유도 문구를 넣어 줘"]} />
      {history.length > 0 && <details><summary>수정 기록 {history.length}건</summary><ol className="revision-list">
        {history.map((row) => <li key={row.n}><b>{row.n}.</b> {row.request} <small className="muted">· {row.status === "done" ? "완료" : "실패"}</small></li>)}</ol></details>}
      {error && <div className="error-inline">{error}</div>}
      <div className="form-actions"><button type="button" className="button soft" onClick={onClose}>취소</button>
        <button className="button primary" disabled={waiting || (!changedSettings && request.trim().length < 2)}>{waiting ? "보내는 중" : "이대로 수정하기"}</button></div>
    </form>
  </Modal>;
}

// 단계별 확인 모드: 지금 단계를 요청을 반영해 다시 만들기
export function FilmRedo({ project, onClose, onSubmit }) {
  const [request, setRequest] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState("");
  const name = FILM_REVIEW[project.step] || "이 단계";
  const examples = { film_script: ["첫 줄을 더 자극적인 질문으로 시작해 줘", "숫자를 더 넣고 문장을 짧게", "마지막에 행동을 유도하는 한 줄 추가"],
    film_research: ["공식 자료 위주로 다시 찾아 줘"] }[project.step] || [];
  return <Modal title={`${name} 다시 만들기`} onClose={onClose} large>
    <form className="new-form" onSubmit={async (event) => {
      event.preventDefault(); setWaiting(true); setError("");
      try { await onSubmit(request.trim()); } catch (err) { setError(err.message); setWaiting(false); }
    }}>
      <p className="muted">무엇을 바꾸고 싶은지 적거나 말해 주세요. 비워 두면 같은 조건으로 다시 만듭니다.</p>
      <RequestBox value={request} setValue={setRequest} placeholder={`예: ${examples[0] || "다시 만들어 줘"}`} examples={examples} />
      {error && <div className="error-inline">{error}</div>}
      <div className="form-actions"><button type="button" className="button soft" onClick={onClose}>취소</button>
        <button className="button primary" disabled={waiting}>{waiting ? "보내는 중" : "다시 만들기"}</button></div>
    </form>
  </Modal>;
}

// 기획: Grok이 찾은 카테고리별 아이템을 골라 한 번에 순서대로 생성합니다.
export function Preview({ item, onClose }) {
  const [text, setText] = useState("");
  const textual = !["video", "image", "audio"].includes(item.kind);
  useEffect(() => {
    if (textual) fetch(item.url).then((result) => result.ok ? result.text() : "파일을 읽을 수 없습니다.").then(setText).catch(() => setText("파일을 읽을 수 없습니다."));
  }, [item.url, textual]);
  return <Modal title={item.label} onClose={onClose} wide>
    <div className="preview-body">
      {item.kind === "video" && <video controls preload="metadata" autoPlay playsInline src={item.url} />}
      {item.kind === "image" && <img src={item.url} alt={item.label} />}
      {item.kind === "audio" && <audio controls src={item.url} />}
      {textual && <><pre>{text}</pre><button className="button soft" onClick={() => navigator.clipboard.writeText(text)}>텍스트 복사</button></>}
    </div>
  </Modal>;
}
