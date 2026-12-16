import React, { useRef, useState } from "react";

const playerUrl = (token) => `/api/uploads/${encodeURIComponent(token.slice(7))}/preview`;
export const FOOTAGE_AUDIO = { source: "원본 소리 유지", music: "배경 음악만", narration: "새 내레이션" };

export function FootageAudioSelect({ value, onChange, keep = false }) {
  return <label>오디오<select value={value} onChange={(event) => onChange(event.target.value)}>
    {keep && <option value="">현재 설정 유지</option>}
    {Object.entries(FOOTAGE_AUDIO).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
  </select></label>;
}

export function isYouTubeLink(value) {
  try {
    const url = new URL(value?.trim() || "");
    if (url.protocol !== "https:" || url.username || url.password) return false;
    const parts = url.pathname.split("/").filter(Boolean);
    const id = url.host === "youtu.be" && parts.length === 1 ? parts[0] :
      ["youtube.com", "www.youtube.com", "m.youtube.com"].includes(url.host) ?
        (url.pathname === "/watch" ? url.searchParams.get("v") :
          parts.length === 2 && ["shorts", "live", "embed"].includes(parts[0]) ? parts[1] : "") : "";
    return /^[A-Za-z0-9_-]{11}$/.test(id || "");
  } catch {
    return false;
  }
}

function YouTubeCrop({ clip, onChange }) {
  const video = useRef(null);
  const origin = useRef(null);
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [listen, setListen] = useState(false);
  const [draft, setDraft] = useState(null);
  const [cropError, setCropError] = useState("");
  const crop = draft || clip;
  const point = (event) => {
    const box = event.currentTarget.getBoundingClientRect();
    const bound = (n) => Math.max(0, Math.min(100, n));
    return { x: bound((event.clientX - box.left) / box.width * 100), y: bound((event.clientY - box.top) / box.height * 100) };
  };
  function area(event) {
    const first = origin.current;
    const end = point(event);
    const round = (value) => Math.round(value * 100) / 100;
    return { left: round(Math.min(first.x, end.x)), right: round(100 - Math.max(first.x, end.x)),
      top: round(Math.min(first.y, end.y)), bottom: round(100 - Math.max(first.y, end.y)) };
  }
  function seek(value) {
    if (!video.current || video.current.readyState < 1) return;
    video.current.currentTime = value;
    setTime(value);
  }
  return <section className="youtube-crop">
    <b>{clip.name}</b>
    <small className="muted">가운데에 넣을 화면을 마우스나 손가락으로 드래그하세요.</small>
    <div className="youtube-crop-screen" style={{ "--preview-width": `${Math.round(430 * clip.width / clip.height)}px`,
      "--video-ratio": `${clip.width} / ${clip.height}` }}>
      <video ref={video} src={playerUrl(clip.token)} muted={!listen} playsInline preload="metadata"
        onTimeUpdate={(event) => setTime(event.currentTarget.currentTime)}
        onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} />
      <div className="youtube-crop-pad" data-testid="youtube-crop-area"
        onPointerDown={(event) => {
          if (!event.isPrimary || event.button !== 0) return;
          video.current?.pause();
          origin.current = point(event);
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => { if (origin.current) setDraft(area(event)); }}
        onPointerCancel={() => { origin.current = null; setDraft(null); }}
        onPointerUp={(event) => {
          if (!origin.current) return;
          const next = area(event);
          if (next.left + next.right <= 90 && next.top + next.bottom <= 80) {
            onChange(next);
            setCropError("");
          } else {
            setCropError("원본 너비의 10%, 높이의 20% 이상을 골라 주세요.");
          }
          origin.current = null;
          setDraft(null);
        }}>
        <div className="youtube-crop-box" style={{ left: `${crop.left}%`, right: `${crop.right}%`,
          top: `${crop.top}%`, bottom: `${crop.bottom}%` }} />
      </div>
    </div>
    <div className="youtube-crop-controls">
      <button className="button soft tiny" type="button" onClick={() => {
        if (playing) video.current?.pause();
        else video.current?.play().catch(() => {});
      }}>{playing ? "일시정지" : "재생"}</button>
      {clip.has_audio && <button className="button soft tiny" type="button" aria-pressed={listen}
        onClick={() => setListen((current) => !current)}>{listen ? "소리 끄기" : "소리 켜기"}</button>}
      <input type="range" min="0" max={clip.duration} step=".05" value={time} aria-label="미리보기 재생 위치"
        onChange={(event) => seek(Number(event.target.value))} />
      <small>{time.toFixed(1)}초</small>
      <button className="button soft tiny" type="button" onClick={() => {
        onChange({ top: 0, bottom: 0, left: 0, right: 0 });
        setCropError("");
      }}>전체 화면</button>
    </div>
    {cropError && <small className="error-inline" role="status">{cropError}</small>}
    <div className="youtube-crop-marks">
      <button className="button soft tiny" type="button" onClick={() => onChange({ start: Math.round(time * 100) / 100 })}>현재 위치를 시작으로</button>
      <button className="button soft tiny" type="button" onClick={() => onChange({ end: Math.min(clip.duration, Math.round(time * 100) / 100) })}>현재 위치를 끝으로</button>
      <button className="button soft tiny" type="button" onClick={() => { onChange({ start: 0, end: clip.duration }); seek(0); }}>원본 전체 구간</button>
    </div>
    <div className="footage-trims">
      {[["start", "시작(초)"], ["end", "끝(초)"], ["top", "위 자르기(%)"], ["bottom", "아래 자르기(%)"],
        ["left", "왼쪽 자르기(%)"], ["right", "오른쪽 자르기(%)"]].map(([key, label]) => {
        const opposite = { top: "bottom", bottom: "top", left: "right", right: "left" }[key];
        const limit = key === "top" || key === "bottom" ? 80 : 90;
        return <label key={key}>{label}<input type="number" min={0}
          max={opposite ? limit - clip[opposite] : Math.ceil(clip.duration * 100) / 100} step={opposite ? ".01" : "any"}
          value={opposite ? clip[key] : Number(clip[key].toFixed(2))} onChange={(event) => {
            const value = Number(event.target.value);
            onChange({ [key]: value });
            if (!opposite) seek(value);
          }} /></label>;
      })}
    </div>
    <small className="muted">선택한 구간 {Math.max(0, clip.end - clip.start).toFixed(2)}초 · 원래 속도로 재생
      {clip.has_audio === false ? " · 원본 소리 없음" : ""}</small>
  </section>;
}

const bounds = [
  ["start", "시작(초)", "0"], ["end", "끝(초)", "영상 끝"],
  ["top", "위 자르기(%)", "0"], ["bottom", "아래 자르기(%)", "0"],
];

export const CLIP_ACCEPT = ".mp4,.mov,.mkv,.webm,.m4v,.ogv";

function ClipTrimFields({ clip, change }) {
  return <div className="footage-trims">
    {bounds.map(([key, label, hint]) => <label key={key}>{label}<input type="number" min={0}
      max={key === "top" || key === "bottom" ? 75 : 7200} step="0.1" placeholder={hint}
      value={clip[key] ?? ""} onChange={(event) => {
        const value = event.target.value;
        change({ [key]: value === "" ? (key === "end" ? null : 0) : Number(value) });
      }} /></label>)}
  </div>;
}

export function ClipRights({ checked, onChange, disabled }) {
  return <label className="footage-checkbox"><input type="checkbox" checked={!!checked} disabled={disabled}
    onChange={(event) => onChange(event.target.checked)} />업로드한 파일의 편집·게시 권한이 있습니다.</label>;
}

export function RankClipSlot({ rank, clip, label, selected, onLabel, onUpload, onPreview, onRemove, onChange, waiting, error }) {
  const input = useRef(null);
  const uploading = waiting === `rank:${rank}`;
  return <section className={`footage-clip rank-clip-slot${selected ? " rank-clip-selected" : ""}`}
    aria-labelledby={`rank-clip-${rank}`}>
    <header className="rank-slot-head">
      <div className="rank-slot-description">
        <h3 id={`rank-clip-${rank}`}>{rank}위</h3>
        {clip && <span className="muted">{clip.name}</span>}
      </div>
      <label className="rank-slot-label">순위 문구
        <input type="text" maxLength={12} value={label} placeholder="예: 가짜 물고기"
          onChange={(event) => onLabel(event.target.value)} />
      </label>
      <div className="timeline-actions">
        {clip && <button type="button" className="button soft tiny" aria-label={`${rank}위 영상 미리보기`}
          aria-pressed={selected} disabled={waiting === "create"} onClick={onPreview}>미리보기</button>}
        <input type="file" hidden ref={input} accept={CLIP_ACCEPT} disabled={!!waiting}
          aria-label={`${rank}위 영상 파일`} onChange={(event) => {
            const file = event.target.files[0];
            event.target.value = "";
            if (file) onUpload(file);
          }} />
        <button type="button" className="button soft tiny" disabled={!!waiting}
          aria-label={`${rank}위 영상 ${clip ? "교체" : "업로드"}`} onClick={() => input.current.click()}>
          {uploading ? "업로드 중…" : clip ? "영상 교체" : "영상 업로드"}
        </button>
        {clip && <button type="button" className="button soft tiny" disabled={!!waiting}
          aria-label={`${rank}위 영상 제거`} onClick={onRemove}>빼기</button>}
      </div>
    </header>
    {uploading && <small role="status">{rank}위 영상을 업로드하고 있습니다.</small>}
    {error && <small className="error-inline" role="alert">{error}</small>}
    {clip && <>
      <div className="form-two">
        <label>출처<input required value={clip.credit || ""} maxLength={180} placeholder="예: 직접 촬영 · 내 채널"
          onChange={(event) => onChange({ credit: event.target.value })} /></label>
        <label>클립 메모<input value={clip.rank_note || ""} maxLength={160} placeholder="예: 4.4초 완주"
          onChange={(event) => onChange({ rank_note: event.target.value })} /></label>
      </div>
      <ClipTrimFields clip={clip} change={onChange} />
    </>}
  </section>;
}

export function ClipInputs({ form, linked, assign, onUpload, onImport, waiting, importNote }) {
  const fromUrl = form.sourceMethod === "url";
  const hasLink = isYouTubeLink(form.source_url);
  return <fieldset className="footage-inputs">
    <legend>가운데 넣을 영상</legend>
    <div className="form-two footage-source-switch" role="group" aria-label="가운데 넣을 영상 입력 방식">
      <button type="button" className={`button ${fromUrl ? "soft" : "primary"}`} aria-pressed={!fromUrl}
        disabled={!!waiting} onClick={() => assign("sourceMethod", "file")}>파일 업로드</button>
      <button type="button" className={`button ${fromUrl ? "primary" : "soft"}`} aria-pressed={fromUrl}
        disabled={!!waiting} onClick={() => assign("sourceMethod", "url")}>YouTube 링크</button>
    </div>
    <label>실사 화면 맞춤
      <select value={form.framing || "center"} onChange={event => assign("framing", event.target.value)}>
        <option value="center">가로폭 채우기 · 가운데 (기본)</option>
        <option value="top">가로폭 채우기 · 위쪽</option>
        <option value="bottom">가로폭 채우기 · 아래쪽</option>
        <option value="contain">선택 영역 전체 보기</option>
      </select>
      <small className="muted">{form.framing === "contain" ? "선택한 화면을 모두 표시합니다. 좌우에 여백이 생길 수 있습니다." :
        "제목과 자막 사이를 가로로 채웁니다. 세로 영상은 선택한 위치를 기준으로 위아래가 잘립니다."}</small>
    </label>
    {fromUrl && <section className="footage-clip">
      <label>원본 영상 URL<input type="url" placeholder="https://www.youtube.com/shorts/…" value={form.source_url || ""}
        disabled={!!waiting} onChange={(event) => assign("source_url", event.target.value)} /></label>
      {form.source_url?.trim() && !hasLink && <small className="error-inline">YouTube 개별 영상의 주소를 입력해 주세요.</small>}
      {hasLink && !linked && <>
        <label className="footage-checkbox"><input type="checkbox" checked={!!form.link_rights}
          disabled={!!waiting} onChange={(event) => assign("link_rights", event.target.checked)} />
          이 영상의 다운로드·편집·게시 권한이 있습니다.</label>
        <button type="button" className="button soft" disabled={!!waiting || !form.link_rights} onClick={onImport}>
          {waiting === "youtube-clip" ? "미리보기 준비 중…" : "영상 미리보기"}
        </button>
        {waiting === "youtube-clip" && importNote && <small className="muted" role="status">{importNote}</small>}
      </>}
      {linked && <>
        <YouTubeCrop key={linked.token} clip={linked} onChange={(changes) => assign("link_clip", { ...linked, ...changes })} />
        <button type="button" className="button soft tiny" disabled={!!waiting} onClick={() => assign("link_clip", null)}>미리보기 초기화</button>
      </>}
    </section>}
    {!fromUrl && <>
    <label>영상 파일 · 최대 4개<input type="file" accept={CLIP_ACCEPT}
      multiple disabled={!!waiting || form.clips.length >= 4} onChange={(event) => {
        onUpload([...event.target.files]);
        event.target.value = "";
      }} /></label>
    {waiting === "clips" && <small role="status">영상 업로드 중…</small>}
    {form.clips.map((row, index) => <section key={row.token} className="footage-clip">
      <div className="footage-row">
        <b>{index + 1}. {row.name}</b>
        <button type="button" className="button soft tiny" disabled={!!waiting}
          onClick={() => assign("clips", form.clips.filter((item) => item !== row))}>빼기</button>
      </div>
      <details><summary>원본 영상 보기</summary>
        <video controls preload="none" playsInline src={`/api/uploads/${encodeURIComponent(row.token.slice(7))}/preview`} />
      </details>
      <ClipTrimFields clip={row} change={(fields) => assign("clips", form.clips.map((item) => item === row ? { ...item, ...fields } : item))} />
    </section>)}
    <small className="muted">시간은 쓸 구간입니다. 위·아래 비율을 입력하면 원본의 제목 띠나 검은 여백을 잘라냅니다.</small>
    {form.clips.length > 0 && <ClipRights checked={form.rights_confirmed} onChange={(value) => assign("rights_confirmed", value)} />}
    {((form.duration_mode === "edited" && !form.narration_text?.trim()) || !form.clips.length) && <label className="footage-checkbox"><input type="checkbox" checked={form.find_clips}
      onChange={(event) => assign("find_clips", event.target.checked)} />
      위키미디어에서 관련 클립도 찾기</label>}
    </>}
  </fieldset>;
}

export function FootageSources({ clips, excluded, onToggle }) {
  if (!clips?.length) return <p className="muted">사용할 클립을 확보하지 못했습니다. 필요한 장면은 그래픽으로 구성할 수 있습니다.</p>;
  return <ol className="footage-sources">
    {clips.map((clip) => <li key={clip.id}>
      {onToggle && !clip.linked_source && <label className="footage-review-pick"><input type="checkbox" checked={!excluded.has(clip.id)}
        onChange={() => onToggle(clip.id)} aria-label={`${clip.name} 사용`} /> 이 클립 사용</label>}
      {clip.page ? <a href={clip.page} target="_blank" rel="noreferrer">{clip.name}</a> : <b>{clip.name}</b>}
      <small>{clip.kind === "upload" ? `${clip.linked_source ? "선택한 YouTube 원본" : "업로드"} · ${clip.start}~${Number(clip.end).toFixed(1)}초` :
        [clip.author, clip.license].filter(Boolean).join(" · ")}</small>
      {clip.preview && <details><summary>원본 영상 보기</summary>
        <video controls preload="none" playsInline src={clip.preview} />
      </details>}
    </li>)}
  </ol>;
}
