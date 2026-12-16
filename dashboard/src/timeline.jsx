import React, { useEffect, useRef, useState } from "react";
import { RequestBox } from "./request-box";
import { api, link } from "./model";
import { Icon } from "./widgets";
import { ClipImages, ClipWave, MediaBin } from "./timeline-assets";
import { RankingOverlay, RankingPanel, winnerLast } from "./ranking-editor";
import { RankFrameSettings, RankingWorkspace, RankStageTitle, rankWindow, videoBox } from "./ranking-frame";
import { cutPoints, nextCut } from "./vendor/openfilm/cut-navigation";
import { dragLifted, snapMs, snapTargetsFor } from "./vendor/openfilm/snap";
import { splitHalves } from "./vendor/openfilm/split";
import { moveStep, nextStep, pushStep } from "./vendor/openfilm/steps";

const duration = (edit) => edit.clips.reduce((sum, row) => sum + row.end - row.start, 0);
const sec = (frame, fps) => (frame / fps).toFixed(2);
const MIN_TIMELINE_HEIGHT = 24;
const MAX_TIMELINE_HEIGHT = 55;
const EMPTY_HISTORY = { done: [], undone: [] };
const makeId = () => crypto.randomUUID();
const orderClips = (clips) => {
  let at = 0;
  return clips.map((clip) => {
    const span = { ...clip, at, until: at + clip.end - clip.start };
    at = span.until;
    return span;
  });
};

function fitOverlays(edit) {
  const end = duration(edit);
  if (end < 9) return edit;
  const captions = edit.captions.filter((row) => row.start < end)
    .map((row) => ({ ...row, end: Math.min(row.end, end) }));
  const music = { ...edit.music, start: Math.min(edit.music.start, end - 1), end: Math.min(edit.music.end, end) };
  return { ...edit, captions, music };
}

function syncMedia(element, target, playing, loop = false) {
  if (!element) return;
  if (target == null) { element.pause(); return; }
  if (element.readyState) {
    const desired = loop && element.duration > 0 ? target % element.duration : target;
    if (Math.abs(element.currentTime - desired) > (playing ? .22 : .014)) element.currentTime = desired;
  }
  if (playing && element.paused) element.play().catch(() => {});
  if (!playing && !element.paused) element.pause();
}

function Preview({ doc, edit, position, playing, setPlaying, seek, jump }) {
  const video = useRef(null), speech = useRef(null), music = useRef(null);
  const [picture, setPicture] = useState(null);
  const fps = doc.fps;
  const length = duration(edit);
  const frame = Math.min(position, length - 1);
  const spans = orderClips(edit.clips);
  const clip = spans.find((row) => frame >= row.at && frame < row.until);
  const asset = clip && doc.assets[clip.asset];
  const rankItem = clip && edit.ranking?.items[clip.asset];
  const offset = clip && (clip.start + frame - clip.at) / fps;
  const cue = !edit.narration_muted && doc.voice.find((row) => frame >= row.start && frame < row.end);
  const caption = edit.captions.find((row) => frame >= row.start && frame < row.end);
  const bed = doc.bed && edit.music.enabled && frame >= edit.music.start && frame < edit.music.end;
  const rankVoice = clip && doc.rankVoice?.[clip.asset];
  const useRankVoice = rankItem && !edit.narration_muted && rankVoice?.text === rankItem.reason &&
    frame - clip.at < rankVoice.frames;
  const speechUrl = asset?.sound || (useRankVoice ? rankVoice.url : cue?.url);
  const speechOffset = asset?.sound ? offset : useRankVoice ? (frame - clip.at) / fps : cue ? (frame - cue.start) / fps : null;
  const style = edit.ranking?.frame;
  const window = style ? rankWindow(style) : doc.window;
  const captionText = rankItem ? (style.captions && `${rankItem.rank}위 · ${rankItem.reason}`) : caption?.text;
  const sync = () => {
    syncMedia(video.current, asset ? offset : null, playing);
    syncMedia(speech.current, speechUrl ? speechOffset : null, playing);
    if (music.current) music.current.volume = edit.music.volume / 100;
    syncMedia(music.current, bed ? (frame - edit.music.start) / fps : null, playing, true);
  };
  useEffect(sync);
  return <section className="timeline-player" aria-label="영상 미리보기">
    <div className="timeline-viewport">
      <div className="timeline-stage" style={{ "--clip-accent": style?.accent || doc.accent, background: style?.background }}>
        {style ? <RankStageTitle headline={edit.ranking.headline} frame={style} /> :
          <><span className="timeline-stage-mark" />
            <div className="timeline-stage-title">{doc.hook.map((text, index) => <b key={index}>{text}</b>)}</div></>}
        {asset && <video ref={video} src={asset.url} style={videoBox(window, picture?.asset === asset.url ? picture : null, rankItem?.crop || asset.crop,
          style || asset.motion ? "contain" : doc.framing)}
          playsInline preload="auto"
          muted={doc.audioMode !== "source" || Boolean(asset.sound)}
          onLoadedMetadata={(event) => {
            const media = event.currentTarget;
            setPicture({ asset: asset.url, width: media.videoWidth, height: media.videoHeight }); sync();
          }} />}
        <audio ref={speech} src={speechUrl} onLoadedMetadata={sync} preload="auto" />
        <audio ref={music} src={doc.bed?.url} onLoadedMetadata={sync} preload="metadata" />
        {edit.ranking && <RankingOverlay edit={edit} spans={spans} frame={frame} geometry={doc.rankLayout} videoWindow={window} />}
        {captionText && <span className="timeline-stage-caption"
          style={{ top: `${Math.max(1519, window[0] + window[1] + 87) / 19.2}%` }}>{captionText}</span>}
        {doc.channel && <span className="timeline-stage-channel">{doc.channel}</span>}
      </div>
    </div>
    {style && <input className="rank-preview-scrub" type="range" min={0} max={length} step={1} value={position}
      aria-label="미리보기 재생 위치" onChange={(event) => { setPlaying(false); seek(Number(event.target.value)); }} />}
    <div className="timeline-transport">
      <button className="button soft tiny timeline-jump" aria-label="이전 컷" onClick={() => jump(-1)}><Icon name="chevron" size={14} /></button>
      <button className="button soft tiny" onClick={() => { if (position >= length - 1) seek(0); setPlaying(!playing); }}>
        <Icon name={playing ? "pause" : "play"} size={15} />{playing ? "일시정지" : "재생"}</button>
      <button className="button soft tiny" aria-label="다음 컷" onClick={() => jump(1)}><Icon name="chevron" size={14} /></button>
      <span>{sec(position, fps)} / {sec(length, fps)}초</span>
    </div>
  </section>;
}

function TrackRow({ label, rows, kind, active, length, fps, onSelect, onSeek, onMove, onTrim,
  muted = false, onMute, disabled }) {
  const lane = useRef(null), dragging = useRef(null), trimming = useRef(null);
  const [guide, setGuide] = useState(null);
  function trimMove(event, row, edge, commit) {
    const gesture = trimming.current;
    if (!gesture || gesture.pointer !== event.pointerId) return;
    const dx = event.clientX - gesture.x, width = lane.current.clientWidth;
    const lifted = width > 0 && dragLifted("trim", dx, 0);
    if (lifted) {
      const result = onTrim(row, kind, edge, dx * length / width, width / (length * 1000 / fps), commit);
      if (!commit) setGuide((edge === "start" ? row.at : row.until) + result);
    }
    if (commit) { trimming.current = null; setGuide(null); }
  }
  return <div className={`timeline-track track-${kind}${muted ? " is-muted" : ""}`}>
    <div className="timeline-track-head"><b>{label}</b>
      {onMute && <button type="button" className="timeline-track-mute" aria-label={`${label} 음소거`}
        title={muted ? `${label} 다시 켜기` : `${label} 전체 끄기`} aria-pressed={muted}
        disabled={disabled} onClick={onMute}><Icon name={muted ? "volume-off" : "volume"} size={14} /></button>}
    </div>
    <div className="timeline-lane" ref={lane} onClick={(event) => {
      if (event.target !== event.currentTarget) return;
      const bounds = lane.current.getBoundingClientRect();
      onSeek(Math.round(length * (event.clientX - bounds.left) / bounds.width));
    }}>{rows.map((row) => {
      const selected = active?.kind === kind && active.id === row.id;
      return <div key={row.id} className={`timeline-item ${kind}${selected ? " current" : ""}`}
        style={{ left: `${row.at / length * 100}%`, width: `${(row.until - row.at) / length * 100}%` }}>
        <button type="button" className="timeline-block-face" draggable={kind === "clip"} title={row.label} aria-label={row.label}
          onDragStart={(event) => { dragging.current = row.id; event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", row.id); }}
          onDragOver={onMove ? (event) => event.preventDefault() : undefined}
          onDrop={onMove ? (event) => { event.preventDefault(); if (dragging.current) onMove(dragging.current, row.id); dragging.current = null; } : undefined}
          onDragEnd={() => { dragging.current = null; }}
          onClick={() => { onSelect?.({ kind, id: row.id }); onSeek(row.at); }}>
          <span className="timeline-block-label">{row.label}</span>
          {row.strip && <ClipImages strip={row.strip} inMs={row.start * 1000 / fps} durationMs={(row.end - row.start) * 1000 / fps} />}
          {row.wave && <ClipWave url={row.wave} durationMs={(row.until - row.at) * 1000 / fps} volume={row.volume} loop={kind === "music"} />}
        </button>
        {onTrim && selected && ["start", "end"].map((edge) =>
          <button type="button" className={`timeline-trim-handle ${edge}`} key={edge}
            aria-label={edge === "start" ? "시작점 다듬기" : "끝점 다듬기"}
            onPointerDown={(event) => {
              if (!event.isPrimary || event.button !== 0) return;
              event.currentTarget.setPointerCapture(event.pointerId);
              trimming.current = { pointer: event.pointerId, x: event.clientX };
            }}
            onPointerMove={(event) => trimMove(event, row, edge, false)}
            onPointerUp={(event) => trimMove(event, row, edge, true)}
            onPointerCancel={() => { trimming.current = null; setGuide(null); }}
            onKeyDown={(event) => {
              if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
              event.preventDefault();
              onTrim(row, kind, edge, event.key === "ArrowLeft" ? -1 : 1, 0, true);
            }} />)}
      </div>;
    })}
    {guide !== null && <i className="timeline-trim-guide" style={{ left: `${guide / length * 100}%` }} />}
    </div>
  </div>;
}

function FrameInput({ label, frame, fps, onChange, max }) {
  return <label>{label}<input key={frame} type="number" min="0" max={Math.ceil(max / fps * 100) / 100} step="any"
    defaultValue={sec(frame, fps)} onBlur={(event) => {
      if (event.currentTarget.value && event.currentTarget.validity.valid)
        onChange(Math.min(max, Math.round(Number(event.target.value) * fps)));
      else event.currentTarget.value = sec(frame, fps);
    }} onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); }} /></label>;
}

export function TimelinePage({ projectId, startRender, back }) {
  const route = `${link(projectId)}/film/timeline`;
  const [doc, setDoc] = useState(null), [edit, setEdit] = useState(null);
  const [selected, setSelected] = useState(null), [position, setPosition] = useState(0);
  const [playing, setPlaying] = useState(false), [history, setHistory] = useState(EMPTY_HISTORY);
  const [agent, setAgent] = useState("claude"), [request, setRequest] = useState("");
  const [suggestion, setSuggestion] = useState(null), [pending, setPending] = useState("");
  const [message, setMessage] = useState(""), [error, setError] = useState("");
  const [panelOpen, setPanelOpen] = useState(true), [assistantOpen, setAssistantOpen] = useState(true);
  const [snapping, setSnapping] = useState(true);
  const [discussion, setDiscussion] = useState([]);
  const [timelineHeight, setTimelineHeight] = useState(31);
  const [zoom, setZoom] = useState(1);
  const workbench = useRef(null);
  const scroller = useRef(null);
  const ruler = useRef(null);
  const chat = useRef(null);
  const playhead = useRef(0);
  const upload = useRef(null);
  const polling = useRef(null);
  useEffect(() => {
    let active = true;
    api(route).then((value) => {
      if (!active) return;
      setDoc(value); setEdit(value.edit); setAgent(value.agent);
      setSelected({ kind: "clip", id: value.edit.clips[0].id });
    }).catch((err) => { if (active) setError(err.message); });
    return () => { active = false; polling.current?.abort(); };
  }, [route]);

  const fps = doc?.fps || 30, length = edit ? duration(edit) : 0;
  const seek = (frame) => { const target = Math.max(0, Math.min(length, frame)); playhead.current = target; setPosition(target); };
  useEffect(() => {
    const scroll = scroller.current, scale = ruler.current;
    if (!scroll || !scale || !length) return;
    const anchor = scale.offsetLeft + scale.clientWidth * playhead.current / length;
    scroll.scrollLeft = Math.max(0, anchor - scroll.clientWidth * .5);
  }, [zoom, length]);
  useEffect(() => {
    if (chat.current) chat.current.scrollTop = chat.current.scrollHeight;
  }, [discussion, suggestion, pending, assistantOpen]);
  useEffect(() => {
    if (!playing) return;
    let handle;
    const start = performance.now(), from = playhead.current;
    const advance = (time) => {
      const frame = Math.min(length, from + Math.floor((time - start) * fps / 1000));
      playhead.current = frame; setPosition(frame);
      if (frame >= length) setPlaying(false);
      else handle = requestAnimationFrame(advance);
    };
    handle = requestAnimationFrame(advance);
    return () => cancelAnimationFrame(handle);
  }, [playing, fps, length]);

  if (!doc) return <main className="timeline-page timeline-loading"><button className="button soft" onClick={back}>프로젝트로</button>
    <p role={error ? "alert" : "status"}>{error || "타임라인을 불러오는 중입니다."}</p></main>;

  const currentClip = selected?.kind === "clip" && edit.clips.find((row) => row.id === selected.id);
  const currentRank = currentClip && edit.ranking?.items[currentClip.asset];
  const currentCaption = selected?.kind === "caption" && edit.captions.find((row) => row.id === selected.id);
  const changed = JSON.stringify(doc.edit) !== JSON.stringify(edit);
  function update(next, { pause = true } = {}) {
    if (JSON.stringify(next) === JSON.stringify(edit)) return;
    setHistory((steps) => pushStep(steps, { before: edit, after: next })); setEdit(next);
    if (pause) setPlaying(false);
    setSuggestion(null); setMessage(""); setError("");
    if (position > duration(next)) { playhead.current = duration(next); setPosition(playhead.current); }
  }
  const changeClip = (fields) => update(fitOverlays({ ...edit,
    clips: edit.clips.map((row) => row.id === currentClip.id ? { ...row, ...fields } : row) }));
  const changeCaption = (fields) => update({ ...edit,
    captions: edit.captions.map((row) => row.id === currentCaption.id ? { ...row, ...fields } : row) });
  const changeMusic = (fields) => update({ ...edit, music: { ...edit.music, ...fields } });
  const changeRankItem = (fields) => update({ ...edit, ranking: { ...edit.ranking,
    items: { ...edit.ranking.items, [currentClip.asset]: { ...currentRank, ...fields } } } });
  const inspect = (item) => { setSelected(item); setPanelOpen(true); };
  const resizeTimeline = (next) => setTimelineHeight(Math.round(Math.max(MIN_TIMELINE_HEIGHT, Math.min(MAX_TIMELINE_HEIGHT, next))));
  const dragDivider = (event) => {
    const bounds = workbench.current.getBoundingClientRect();
    resizeTimeline((bounds.bottom - event.clientY) / bounds.height * 100);
  };
  const move = (id, target) => {
    if (id === target) return;
    const rows = [...edit.clips], from = rows.findIndex((row) => row.id === id), to = rows.findIndex((row) => row.id === target);
    if (from < 0 || to < 0) return;
    rows.splice(to, 0, rows.splice(from, 1)[0]);
    update({ ...edit, clips: edit.ranking ? winnerLast(rows, edit.ranking.items) : rows });
  };
  const split = () => {
    const active = orderClips(edit.clips).find((row) => row.at <= position && position < row.until);
    if (!active || position - active.at < 3 || active.until - position < 3) {
      setError("분할할 클립의 시작점과 끝점 사이로 재생 위치를 옮겨 주세요."); return;
    }
    const halves = splitHalves({ startMs: active.at * 1000 / fps, endMs: active.until * 1000 / fps,
      anchor: { trimFrom: active.start / fps, parentStartMs: 0 } }, position * 1000 / fps, active.end / fps);
    if (!halves || !("end" in halves.left)) return;
    const pivot = Math.round(halves.left.end * fps), id = makeId();
    const clips = edit.clips.flatMap((row) => row.id === active.id ?
      [{ ...row, end: pivot }, { ...row, id, start: pivot }] : [row]);
    update({ ...edit, clips }); inspect({ kind: "clip", id });
  };
  const addCaption = () => {
    const next = [...edit.captions].sort((a, b) => a.start - b.start).find((row) => row.end > position);
    if (position >= length || (next && next.start <= position)) { setError("자막이 없는 구간으로 재생 위치를 옮겨 주세요."); return; }
    const row = { id: makeId(), start: position, end: Math.min(position + fps * 2, next?.start ?? length), text: "새 자막" };
    update({ ...edit, captions: [...edit.captions, row] }); inspect({ kind: "caption", id: row.id });
  };
  const tasks = async (name, callback) => {
    setPlaying(false); setPending(name); setMessage(""); setError("");
    try { await callback(); } catch (err) { if (err.name !== "AbortError") setError(err.message); }
    finally { setPending(""); }
  };
  const save = async () => {
    if (!changed) return doc;
    const value = await api(route, { revision: doc.revision, edit }, { method: "PUT" });
    setDoc(value); setEdit(value.edit); return value;
  };
  const ask = () => tasks("ai", async () => {
    const saved = await save(), control = new AbortController();
    polling.current = control;
    const prompt = request.trim();
    setDiscussion((items) => [...items, { prompt, agent }]);
    const job = await api(`${route}/suggest`, { revision: saved.revision, agent, request: prompt,
      selected: selected?.id || null, position }, { signal: control.signal });
    for (let attempt = 0; attempt < 100; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      const status = await api(`/api/jobs/${job.id}`, undefined, { signal: control.signal });
      if (status.status === "blocked") throw new Error(status.log?.at(-1) || "AI가 수정안을 만들지 못했습니다.");
      if (status.status !== "done") continue;
      const result = await api(`${route}/suggest/${job.suggestion}`, undefined, { signal: control.signal });
      setSuggestion(result);
      setDiscussion((items) => items.map((item, i) => i === items.length - 1 ? { ...item, reply: result.summary } : item));
      setRequest("");
      return;
    }
    throw new Error("AI 응답을 기다리는 시간이 지났습니다.");
  });
  const uploadMusic = (file) => {
    if (!file) return;
    void tasks("music", async () => {
      if (file.size > 50 * 1024 * 1024) throw new Error("BGM 파일은 50MB 이하여야 합니다.");
      const saved = await save();
      const result = await api(`/api/uploads?filename=${encodeURIComponent(file.name)}`, undefined,
        { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } });
      const value = await api(`${route}/music`, { revision: saved.revision, token: result.token, filename: result.filename.slice(0, 160) });
      setDoc(value); setEdit(value.edit); setHistory(EMPTY_HISTORY); inspect({ kind: "music", id: "music" });
    });
  };
  const spans = orderClips(edit.clips);
  const captionRows = edit.ranking ? spans.map((row) => {
    const item = edit.ranking.items[row.asset];
    return { ...row, label: `${item.rank}위 · ${item.reason}` };
  }) : edit.captions.map((row) => ({ ...row, at: row.start, until: row.end, label: row.text }));
  const voiceRows = edit.ranking ? spans.flatMap((row) => {
    const cached = doc.rankVoice?.[row.asset];
    const item = edit.ranking.items[row.asset];
    return cached?.text === item.reason ? [{
      id: row.id, at: row.at, until: Math.min(row.at + cached.frames, row.until), label: `${item.rank}위 음성`,
    }] : [];
  }) : doc.voice.filter((row) => row.start < length)
    .map((row) => ({ ...row, at: row.start, until: Math.min(length, row.end), label: `${row.id}번 음성` }));
  const tickCount = 6 * zoom;
  const ticks = Array.from({ length: tickCount + 1 }, (_, index) => Math.round(length * index / tickCount));
  const disabled = Boolean(pending);
  const showPosition = (frame) => { setPlaying(false); seek(frame); };
  const editMusic = () => inspect({ kind: "music", id: "music" });
  const rewind = (kind) => {
    const step = nextStep(history, kind);
    if (!step) return;
    const next = kind === "undo" ? step.before : step.after;
    setHistory(moveStep(history, step, kind)); setEdit(next); setPlaying(false);
    setSuggestion(null); setMessage(""); setError("");
    seek(Math.min(position, duration(next)));
  };
  const jump = (dir) => {
    const points = cutPoints([{ blocks: spans.map((row) => ({
      loc: true, startMs: row.at * 1000 / fps, endMs: row.until * 1000 / fps,
    })) }]);
    const edge = nextCut(points, position * 1000 / fps, dir);
    if (edge != null) showPosition(Math.round(edge * fps / 1000));
  };
  const selectAsset = (key) => {
    const row = spans.find((item) => item.asset === key);
    if (row) { inspect({ kind: "clip", id: row.id }); showPosition(row.at); }
    else if (!edit.ranking) appendAsset(key);
  };
  const appendAsset = (key) => {
    const end = Math.min(doc.assets[key].frames, 180 * fps - length);
    if (edit.clips.length >= 48 || end < 3) {
      setError("타임라인에는 180초 이하, 최대 48개 클립을 넣을 수 있습니다."); return;
    }
    const id = makeId();
    update({ ...edit, clips: [...edit.clips, { id, asset: key, start: 0, end }] });
    inspect({ kind: "clip", id }); showPosition(length);
  };
  const trim = (row, kind, edge, delta, pxPerMs, commit) => {
    const factor = 1000 / fps;
    const at = edge === "start" ? row.at : row.until;
    if (snapping && pxPerMs > 0) {
      const others = [...spans, ...edit.captions.map((cue) => ({ id: cue.id, at: cue.start, until: cue.end }))]
        .map((item) => ({ id: item.id, startMs: item.at * factor, endMs: item.until * factor }));
      const targets = snapTargetsFor(others, row.id, position * factor, at * factor);
      delta = snapMs((at + delta) * factor, targets, pxPerMs).ms / factor - at;
    }
    const start = edge === "start";
    let low = 0, high = length;
    if (kind === "clip") {
      const remaining = 180 * fps - length;
      low = start ? Math.max(0, row.start - remaining) : row.start + 3;
      high = start ? row.end - 3 : Math.min(doc.assets[row.asset].frames, row.end + remaining);
    } else if (kind === "caption") {
      const neighbors = edit.captions.filter((cue) => cue.id !== row.id);
      low = start ? Math.max(0, ...neighbors.filter((cue) => cue.end <= row.at).map((cue) => cue.end)) : row.at + 1;
      high = start ? row.until - 1 : Math.min(length, ...neighbors.filter((cue) => cue.start >= row.until).map((cue) => cue.start));
    } else {
      low = start ? 0 : row.at + 1;
      high = start ? row.until - 1 : length;
    }
    const base = kind === "clip" ? row[edge] : at;
    const value = Math.round(Math.max(low, Math.min(high, base + delta)));
    if (commit && value !== base) {
      if (kind === "clip") update(fitOverlays({ ...edit, clips: edit.clips.map((clip) => clip.id === row.id ? { ...clip, [edge]: value } : clip) }));
      if (kind === "caption") update({ ...edit, captions: edit.captions.map((cue) => cue.id === row.id ? { ...cue, [edge]: value } : cue) });
      if (kind === "music") changeMusic({ [edge]: value });
    }
    return value - base;
  };

  const preview = <Preview doc={doc} edit={edit} position={position} playing={playing} setPlaying={setPlaying} seek={seek} jump={jump} />;
  const status = (error || message || pending) && <div className={`timeline-status${error ? " error-inline" : ""}`} role={error ? "alert" : "status"}>
    {error || message || (pending === "ai" ? `${agent === "codex" ? "Codex" : "Claude"}가 수정안을 만들고 있습니다.` : "처리 중입니다.")}
  </div>;
  const saveActions = <>
    <button className="button soft" disabled={disabled || !changed} onClick={() => tasks("save", async () => { await save(); setMessage("편집 내용을 저장했습니다."); })}>저장</button>
    {!edit.ranking && <button className="button soft" disabled={disabled} onClick={() => tasks("export", async () => {
      const saved = await save();
      const target = document.createElement("a");
      target.href = `${route}/openfilm?revision=${saved.revision}`; target.download = ""; target.click();
    })}>OpenFilm 내보내기</button>}
    <button className="button primary" disabled={disabled} onClick={() => tasks("render", async () => {
      const saved = await save(); await startRender(`${route}/render`, { revision: saved.revision });
    })}>{pending === "render" ? "렌더 요청 중…" : "최종 렌더"}</button>
  </>;
  const inspector = <section className="timeline-inspector">
    <fieldset disabled={disabled}>
    {currentClip && <>
      <strong>{doc.assets[currentClip.asset].name}</strong>
      <div className="form-two"><FrameInput label="원본 시작(초)" frame={currentClip.start} fps={fps} max={currentClip.end - 3} onChange={(start) => changeClip({ start })} />
      <FrameInput label="원본 끝(초)" frame={currentClip.end} fps={fps} max={doc.assets[currentClip.asset].frames}
        onChange={(end) => { if (end - currentClip.start >= 3) changeClip({ end }); }} /></div>
      {currentRank ? <>
        <label>순위 문구<input maxLength={12} value={currentRank.label} onChange={(e) => changeRankItem({ label: e.target.value })} /></label>
        <label>선정 이유<input maxLength={40} value={currentRank.reason} onChange={(e) => changeRankItem({ reason: e.target.value })} /></label>
        {doc.audioMode === "narration" && doc.rankVoice[currentClip.asset]?.text !== currentRank.reason &&
          <small className="muted">이유를 바꾼 클립의 음성은 최종 렌더에서 다시 만듭니다.</small>}
        <label>출처<input maxLength={180} value={currentRank.credit} onChange={(e) => changeRankItem({ credit: e.target.value })} /></label>
        <div className="form-two">
          {Object.entries({ top: "위", bottom: "아래", left: "왼쪽", right: "오른쪽" }).map(([key, label]) =>
            <label key={key}>{label} 자르기(%)<input type="number" min={0} max={["top", "bottom"].includes(key) ? 80 : 90}
              step=".1" value={currentRank.crop[key]} onChange={(e) =>
                changeRankItem({ crop: { ...currentRank.crop, [key]: Number(e.target.value) } })} /></label>)}
        </div>
      </> : <div className="timeline-actions">
        <button className="button soft tiny" disabled={edit.clips[0].id === currentClip.id} onClick={() => move(currentClip.id, edit.clips[edit.clips.indexOf(currentClip) - 1].id)}>앞으로</button>
        <button className="button soft tiny" disabled={edit.clips.at(-1).id === currentClip.id} onClick={() => move(currentClip.id, edit.clips[edit.clips.indexOf(currentClip) + 1].id)}>뒤로</button>
        <button className="button soft tiny" disabled={edit.clips.length < 2} onClick={() => { update(fitOverlays({ ...edit, clips: edit.clips.filter((row) => row.id !== currentClip.id) })); setSelected(null); }}>삭제</button>
      </div>}</>}
    {currentCaption && <>
      <label>자막 문구<input key={currentCaption.id} value={currentCaption.text} maxLength={120}
        onChange={(event) => changeCaption({ text: event.target.value })} /></label>
      <div className="form-two"><FrameInput label="자막 시작(초)" frame={currentCaption.start} fps={fps} max={currentCaption.end - 1}
        onChange={(start) => changeCaption({ start })} /><FrameInput label="자막 끝(초)" frame={currentCaption.end} fps={fps} max={length}
        onChange={(end) => { if (end > currentCaption.start) changeCaption({ end }); }} /></div>
      <button className="button soft tiny" onClick={() => { update({ ...edit, captions: edit.captions.filter((row) => row.id !== currentCaption.id) }); setSelected(null); }}>자막 삭제</button>
    </>}
    {selected?.kind === "music" && <>
      <strong>{doc.bed?.name || "선택한 BGM 없음"}</strong>
      {doc.bed && <>
        <label className="footage-checkbox"><input type="checkbox" checked={edit.music.enabled} onChange={(event) => changeMusic({ enabled: event.target.checked })} />BGM 사용</label>
        <div className="form-two"><FrameInput label="음악 시작(초)" frame={edit.music.start} fps={fps} max={edit.music.end - 1}
          onChange={(start) => changeMusic({ start })} /><FrameInput label="음악 끝(초)" frame={edit.music.end} fps={fps} max={length}
          onChange={(end) => { if (end > edit.music.start) changeMusic({ end }); }} /></div>
        <label>볼륨 {edit.music.volume}%<input type="range" min="0" max="100" value={edit.music.volume}
          onChange={(event) => changeMusic({ volume: Number(event.target.value) })} /></label>
      </>}
      <button className="button soft tiny" onClick={() => upload.current.click()}>{doc.bed ? "음악 바꾸기" : "음악 추가"}</button>
    </>}
    {!currentClip && !currentCaption && selected?.kind !== "music" && <p className="muted">타임라인에서 영상, 자막 또는 BGM을 고르세요.</p>}
    </fieldset>
  </section>;
  const tracks = <section id="timeline-tracks" className="timeline-tracks" aria-label="편집 타임라인">
      <div className="timeline-toolbar">
        <div className="timeline-actions timeline-tools">
          <button className="button soft tiny" disabled={disabled || !history.done.length} onClick={() => rewind("undo")} title="되돌리기" aria-label="되돌리기"><Icon name="replay" size={15} /></button>
          <button className="button soft tiny timeline-redo" disabled={disabled || !history.undone.length} onClick={() => rewind("redo")} title="다시 실행" aria-label="다시 실행"><Icon name="replay" size={15} /></button>
          <button className="button soft tiny" aria-pressed={snapping} onClick={() => setSnapping(!snapping)}>스냅</button>
          {!edit.ranking && <>
            <button className="button soft tiny" disabled={disabled || edit.clips.length >= 48} onClick={split}>재생 위치에서 분할</button>
            <button className="button soft tiny" disabled={disabled || edit.captions.length >= 60} onClick={addCaption}>자막 추가</button>
          </>}
          <button className="button soft tiny" disabled={disabled} onClick={editMusic}>BGM 편집</button>
        </div>
        <div className="timeline-actions">
          <label className="timeline-zoom"><span>확대</span><select aria-label="타임라인 확대" value={zoom}
            onChange={(event) => setZoom(Number(event.target.value))}>
            <option value={1}>맞춤</option><option value={2}>2×</option><option value={4}>4×</option><option value={8}>8×</option>
          </select></label>
        </div>
      </div>
      <input type="file" accept=".mp3,.wav,.m4a,.aac,.ogg,.flac" hidden ref={upload} onChange={(event) => {
        uploadMusic(event.target.files[0]); event.target.value = "";
      }} />
      <div className="timeline-scroll" ref={scroller}>
        <div className="timeline-sheet" style={{ "--timeline-zoom": zoom }}>
          <div className="timeline-ruler">
            <span>{sec(position, fps)}초</span><div className="timeline-scale" ref={ruler}>
              <input type="range" min={0} max={length} step={1} value={position} aria-label="재생 위치"
                onChange={(event) => showPosition(Number(event.target.value))} />
              <div className="timeline-ticks" aria-hidden="true">{ticks.map((value, index) =>
                <span key={index} style={{ left: `${index / tickCount * 100}%` }}>{sec(value, fps)}</span>)}</div>
            </div>
          </div>
          <div className="timeline-playline" aria-hidden style={{ "--play-position": `${position / length * 100}%` }}><i /></div>
          <div className={`timeline-lanes${disabled ? " is-busy" : ""}`}>
            <TrackRow label="영상" kind="clip" rows={spans.map((row) => ({ ...row, label: doc.assets[row.asset].name, strip: doc.assets[row.asset].strip }))}
              active={selected} length={length} fps={fps} onSelect={inspect} onSeek={showPosition} onMove={move} onTrim={trim} />
            <TrackRow label="자막" kind="caption" rows={captionRows}
              active={selected} length={length} fps={fps} onSelect={edit.ranking ? undefined : inspect}
              onSeek={showPosition} onTrim={edit.ranking ? undefined : trim} />
            {(voiceRows.length > 0 || (edit.ranking && doc.audioMode === "narration")) && <TrackRow label="내레이션" kind="voice"
              rows={voiceRows}
              length={length} fps={fps} onSeek={showPosition} muted={edit.narration_muted} disabled={disabled}
              onMute={() => update({ ...edit, narration_muted: !edit.narration_muted }, { pause: false })} />}
            <TrackRow label="BGM" kind="music" rows={doc.bed && edit.music.enabled ? [{ id: "music",
              at: edit.music.start, until: edit.music.end, label: doc.bed.name, wave: doc.bed.wave, volume: edit.music.volume / 100 }] : []}
              length={length} fps={fps} active={selected} onSelect={inspect} onSeek={showPosition} onTrim={trim} />
          </div>
        </div>
      </div>
    </section>;

  if (edit.ranking) {
    const changeRanking = (fields) => update({ ...edit, ranking: { ...edit.ranking, ...fields } });
    return <main className="create-page rank-edit-page">
      <header className="create-page-head rank-edit-head">
        <div className="rank-project-title">
          <button className="button soft tiny" onClick={back}><Icon name="chevron" size={13} />프로젝트로</button>
          <h1>순위 쇼츠 편집</h1><p>{doc.title}</p>
        </div>
        <div className="timeline-actions">{saveActions}</div>
      </header>
      {status}
      <RankingWorkspace preview={preview}
        settings={<RankFrameSettings headline={edit.ranking.headline} frame={edit.ranking.frame} disabled={disabled}
          onHeadline={(headline) => changeRanking({ headline })} onFrame={(frame) => changeRanking({ frame })} />}>
        <section className="panel rank-card" aria-labelledby="rank-order-title">
          <header className="rank-card-head"><h2 id="rank-order-title">순위와 재생 순서</h2></header>
          <RankingPanel edit={edit} assets={doc.assets} spans={spans} selected={selected} fps={fps} disabled={disabled}
            update={update} inspect={inspect} seek={showPosition} move={move} />
        </section>
        <section className="panel rank-card rank-item-edit" aria-labelledby="rank-item-title">
          <header className="rank-card-head">
            <h2 id="rank-item-title">{selected?.kind === "music" ? "배경 음악" : "선택한 클립"}</h2>
            {currentRank && <span>{currentRank.rank}위</span>}
          </header>
          {inspector}
        </section>
        <section className="panel rank-tracks">{tracks}</section>
      </RankingWorkspace>
    </main>;
  }

  return <main ref={workbench} className={`timeline-page${assistantOpen ? "" : " assistant-closed"}`} style={{ "--timeline-height": `${timelineHeight}%` }}>
    <header className="timeline-head">
      <div className="timeline-project">
        <button className="button soft tiny" onClick={back}><Icon name="chevron" size={13} />프로젝트로</button>
        <div><small>수동 편집</small><h1 title={doc.title}>{doc.title}</h1></div>
      </div>
      <div className="timeline-actions">
        <button className="button soft tiny" aria-expanded={panelOpen} aria-controls="timeline-sidebar"
          onClick={() => setPanelOpen(!panelOpen)}><Icon name="settings" size={14} />속성</button>
        <button className="button soft tiny" aria-expanded={assistantOpen} aria-controls="timeline-panel-assistant"
          onClick={() => setAssistantOpen(!assistantOpen)}><Icon name="note" size={14} />AI</button>
        {saveActions}
      </div>
      {status}
    </header>
    <div className={`timeline-top${panelOpen ? "" : " panel-closed"}`}>
      <MediaBin doc={doc} selectedAsset={currentClip?.asset} choose={selectAsset} append={appendAsset}
        editMusic={editMusic} uploadMusic={() => upload.current.click()} disabled={disabled} />
      {preview}
      <aside id="timeline-sidebar" className="timeline-sidebar" aria-label="속성" hidden={!panelOpen}>
        <div className="timeline-pane-head"><h2>속성</h2></div>
        {inspector}
      </aside>
    </div>
    <section id="timeline-panel-assistant" aria-label="AI 편집" className="timeline-assistant" hidden={!assistantOpen}>
      <div className="timeline-pane-head"><h2>AI 편집</h2></div>
      <div className="timeline-chat" aria-live="polite" ref={chat}>
        {discussion.map((turn, index) => <div className="timeline-turn" key={index}>
          <p className="timeline-chat-prompt">{turn.prompt}</p>
          {turn.reply && <div className="timeline-chat-reply"><b>{turn.agent === "codex" ? "Codex" : "Claude"}</b><p>{turn.reply}</p></div>}
        </div>)}
        {pending === "ai" && <p className="muted">수정안을 만들고 있습니다.</p>}
        {suggestion && <div className="timeline-proposal">
          <small>길이 {sec(duration(suggestion.edit), fps)}초 · 클립 {suggestion.edit.clips.length}개 · 자막 {suggestion.edit.captions.length}개</small>
          <div className="timeline-actions">
            <button className="button soft tiny" onClick={() => setSuggestion(null)}>닫기</button>
            <button className="button primary tiny" disabled={suggestion.revision !== doc.revision ||
              JSON.stringify(suggestion.edit) === JSON.stringify(edit)} onClick={() => { update(suggestion.edit); setMessage("수정안을 타임라인에 반영했습니다."); }}>수정안 적용</button>
          </div>
        </div>}
      </div>
      <fieldset className="timeline-composer" disabled={disabled}>
        <RequestBox value={request} setValue={setRequest} rows={3} autoFocus={false}
          placeholder="예: 3초부터 5초까지 잘라내고, BGM 볼륨을 20%로 줄여 줘." />
        <div className="timeline-composer-actions">
          <select aria-label="작업 모델" value={agent} onChange={(event) => setAgent(event.target.value)}>
            <option value="claude">Claude</option><option value="codex">Codex</option>
          </select>
          <button className="button primary tiny" disabled={request.trim().length < 2} onClick={ask}>수정안 만들기</button>
        </div>
      </fieldset>
    </section>
    <div className="timeline-divider" role="separator" aria-label="타임라인 높이" aria-orientation="horizontal"
      aria-controls="timeline-tracks" aria-valuemin={MIN_TIMELINE_HEIGHT} aria-valuemax={MAX_TIMELINE_HEIGHT}
      aria-valuenow={timelineHeight} aria-valuetext={`${timelineHeight}%`} tabIndex={0}
      onPointerDown={(event) => {
        if (!event.isPrimary || event.button !== 0) return;
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => { if (event.currentTarget.hasPointerCapture(event.pointerId)) dragDivider(event); }}
      onKeyDown={(event) => {
        const sizes = { ArrowUp: timelineHeight + 3, ArrowDown: timelineHeight - 3, Home: MIN_TIMELINE_HEIGHT, End: MAX_TIMELINE_HEIGHT };
        if (!(event.key in sizes)) return;
        event.preventDefault(); resizeTimeline(sizes[event.key]);
      }}><i /></div>
    {tracks}
  </main>;
}
