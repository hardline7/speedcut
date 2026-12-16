import React, { useEffect, useRef, useState } from "react";
import { Icon } from "./widgets";
import { RankTemplateOverlay } from "./ranking-editor";

const DEFAULT_TITLE_HEIGHT = 520;
export const DEFAULT_RANK_FRAME = {
  background: "#101219", text_color: "#f7f8fd", accent: "#ffd33f",
  font: "display", align: "center", size: 94, outline: 0, outline_color: "#101219",
  highlight: "", title_height: DEFAULT_TITLE_HEIGHT, video_height: 80, captions: true,
};

export function rankWindow(frame) {
  const titleHeight = frame.title_height ?? DEFAULT_TITLE_HEIGHT;
  const bottom = DEFAULT_TITLE_HEIGHT + 2 * Math.round(frame.video_height * 850 / 160);
  return [titleHeight, bottom - titleHeight];
}

export function videoBox([y, height], picture, crop, framing = "contain") {
  if (!picture) return { top: `${y / 19.2}%`, height: `${height / 19.2}%`, width: "100%" };
  let { top = 0, right = 0, bottom = 0, left = 0 } = crop;
  const cw = picture.width * (1 - Math.min(99, left + right) / 100);
  if (framing !== "contain") {
    const extra = Math.max(0, 100 - top - bottom - 100 * cw * height / (1080 * picture.height));
    const focus = framing === "top" ? 0 : framing === "bottom" ? 1 : .5;
    top += extra * focus;
    bottom += extra * (1 - focus);
  }
  const ch = picture.height * (1 - Math.min(99, top + bottom) / 100);
  const scale = Math.min(1080 / cw, height / ch);
  const w = picture.width * scale, h = picture.height * scale;
  return {
    top: `${(y + (height - ch * scale) / 2 - h * top / 100) / 19.2}%`,
    left: `${((1080 - cw * scale) / 2 - w * left / 100) / 10.8}%`,
    width: `${w / 10.8}%`, height: `${h / 19.2}%`, clipPath: `inset(${top}% ${right}% ${bottom}% ${left}%)`,
  };
}

export function RankingWorkspace({ settings, preview, children }) {
  return <div className="rank-workspace">
    <div className="rank-workspace-frame">{settings}</div>
    <aside className="panel rank-preview" aria-labelledby="rank-preview-title">
      <header><h2 id="rank-preview-title">미리보기</h2><span>세로 9:16</span></header>
      {preview}
    </aside>
    <div className="rank-workspace-controls">{children}</div>
  </div>;
}

export function RankFrameSettings({ headline, frame, onHeadline, onFrame, disabled, countControl, draft = false }) {
  const titleHeight = frame.title_height ?? DEFAULT_TITLE_HEIGHT;
  const titleSize = Math.round(frame.size * titleHeight / DEFAULT_TITLE_HEIGHT);
  const change = (key, value) => onFrame({ ...frame, [key]: value });
  const number = (key) => (event) => change(key, Number(event.target.value));
  const color = (key, label) => <label className="rank-color">{label}
    <span><input type="color" value={frame[key]} onChange={(event) => change(key, event.target.value)} />
      <code>{frame[key].toUpperCase()}</code></span></label>;
  return <section className="panel rank-card" aria-labelledby="rank-frame-title">
    <header className="rank-card-head rank-frame-head"><h2 id="rank-frame-title">프레임 만들기</h2>
      <div className="rank-frame-actions">
        {countControl}
        <button className="button soft tiny" type="button" disabled={disabled}
          onClick={() => onFrame({ ...DEFAULT_RANK_FRAME })}>스타일 초기화</button>
      </div>
    </header>
    <fieldset className="rank-fields" disabled={disabled}>
      <legend>화면 제목</legend>
      <div className="form-two">
        {headline.map((line, index) => <label key={index}>제목 {index + 1}줄
          <input maxLength={24} placeholder={index === 0 ? "예: 이번 주 최고의 장면" : "예: 순위 공개"} value={line}
            onChange={(event) => onHeadline(headline.map((text, at) => at === index ? event.target.value : text))} />
        </label>)}
      </div>
      {draft && <small className="muted">두 줄을 모두 비워 두면 순위 초안에서 제목을 만듭니다.</small>}
      <div className="rank-type-controls">
        <label>글꼴<select value={frame.font} onChange={(event) => change("font", event.target.value)}>
          <option value="display">검은고딕</option><option value="clean">프리텐다드</option>
        </select></label>
        <label>제목 정렬<select value={frame.align} onChange={(event) => change("align", event.target.value)}>
          <option value="left">왼쪽</option><option value="center">가운데</option><option value="right">오른쪽</option>
        </select></label>
        <label className="rank-slider"><span>제목 크기 <small aria-hidden="true">{titleSize}px</small></span>
          <input type="range" min="58" max="108" value={frame.size} onChange={number("size")} aria-valuetext={`${titleSize}픽셀`} />
        </label>
      </div>
      <div className="rank-type-controls">
        <label>강조할 단어<input maxLength={24} placeholder="비워 두면 둘째 줄 강조"
          value={frame.highlight} onChange={(event) => change("highlight", event.target.value)} /></label>
        {color("text_color", "제목 색상")}
        {color("accent", "강조 색상")}
      </div>
      <details className="rank-outline"><summary>제목 테두리</summary>
        <div className="form-two">
          {color("outline_color", "테두리 색상")}
          <label className="rank-slider"><span>테두리 두께 <small aria-hidden="true">{frame.outline}px</small></span>
            <input type="range" min="0" max="8" value={frame.outline} onChange={number("outline")} aria-valuetext={`${frame.outline}픽셀`} /></label>
        </div>
      </details>
    </fieldset>
    <fieldset className="rank-fields" disabled={disabled}>
      <legend>영상 영역</legend>
      <div className="form-two">
        <label className="rank-slider"><span>제목 영역 높이 <small aria-hidden="true">{titleHeight}px</small></span>
          <input type="range" min="240" max={DEFAULT_TITLE_HEIGHT} step="10" value={titleHeight}
            onChange={number("title_height")} aria-valuetext={`${titleHeight}픽셀`} />
        </label>
        <label className="rank-slider"><span>영상 높이 <small aria-hidden="true">{frame.video_height}%</small></span>
          <input type="range" min="45" max="100" value={frame.video_height} onChange={number("video_height")}
            aria-valuetext={`${frame.video_height}%`} />
        </label>
      </div>
      <div className="rank-layout-controls">
        {color("background", "배경 색상")}
        <label className="footage-checkbox rank-captions"><input type="checkbox" checked={frame.captions}
          onChange={(event) => change("captions", event.target.checked)} />선정 이유 자막 표시</label>
      </div>
    </fieldset>
  </section>;
}

export function RankStageTitle({ headline, frame }) {
  const [measured, setMeasured] = useState(null);
  const font = frame.font === "display" ? "400 RankDisplay" : "600 Pretendard";
  const titleHeight = frame.title_height ?? DEFAULT_TITLE_HEIGHT;
  const scale = (value) => Math.round(value * titleHeight / DEFAULT_TITLE_HEIGHT);
  const maximum = scale(frame.size);
  const lines = headline.map((line) => line.trim().replace(/\s+/g, " "));
  const key = JSON.stringify([font, maximum, scale(46), lines]);
  useEffect(() => {
    const [family, upper, lower, values] = JSON.parse(key);
    let active = true;
    document.fonts.load(family.replace(" ", ` ${upper}px `), values.join(" "))
      .catch(() => {}).then(() => {
        if (!active) return;
        const context = document.createElement("canvas").getContext("2d");
        if (!context) return;
        setMeasured({ key, rows: values.map((line) => {
          let size = upper;
          for (; size >= lower; size -= 2) {
            context.font = family.replace(" ", ` ${size}px `) + ", sans-serif";
            if (context.measureText(line).width <= 940) return { line, size };
          }
          while (line && context.measureText(`${line}…`).width > 940) line = line.slice(0, -1);
          return { line: `${line}…`, size: size + 2 };
        }) });
      });
    return () => { active = false; };
  }, [key]);
  const x = { left: 70, center: 540, right: 1010 }[frame.align];
  const anchor = { left: "start", center: "middle", right: "end" }[frame.align];
  return <svg className="rank-stage-title" viewBox="0 0 1080 1920" aria-hidden="true">
    <rect x="64" y={scale(158)} width="72" height={scale(168) - scale(158)} fill={frame.accent} />
    {lines.map((line, index) => {
      const row = measured?.key === key ? measured.rows[index] : { line, size: maximum };
      const match = frame.highlight.trim();
      const at = match ? row.line.indexOf(match) : -1;
      const fill = index === 1 && !match ? frame.accent : frame.text_color;
      return <text key={index} x={x} y={scale(271 + index * 119)} textAnchor={anchor} dominantBaseline="central"
        fill={fill} stroke={frame.outline_color} strokeWidth={frame.outline * 2} paintOrder="stroke"
        strokeLinejoin="round" style={{ font: font.replace(" ", ` ${row.size}px `) + ", sans-serif" }}>
        {at === -1 ? row.line : <><tspan>{row.line.slice(0, at)}</tspan><tspan fill={frame.accent}>{match}</tspan>
          <tspan>{row.line.slice(at + match.length)}</tspan></>}
      </text>;
    })}
  </svg>;
}

export function RankCreatePreview({ headline, frame, clip, activeRank, label, rankCount, rankLayout }) {
  const video = useRef(null);
  const [picture, setPicture] = useState(null);
  const [playing, setPlaying] = useState(false);
  const window = rankWindow(frame);
  const filenameLabel = clip ? Array.from(clip.name.replace(/\.[^.]+$/, "")).slice(0, 12).join("") : "";
  const activeLabel = label?.trim() ? label : filenameLabel;
  const ranks = Array.from({ length: rankCount }, (_, index) => ({
    rank: index + 1, label: index + 1 === activeRank ? activeLabel : "",
  }));
  const offset = clip?.start ?? 0;
  useEffect(() => {
    setPlaying(false);
    if (video.current?.readyState) {
      video.current.pause();
      video.current.currentTime = Math.min(offset, video.current.duration);
    }
  }, [clip?.token, offset]);
  return <div className="rank-create-preview">
    <div className="rank-preview-viewport">
      <div className="timeline-stage" style={{ background: frame.background, "--clip-accent": frame.accent }}>
        <RankStageTitle headline={headline.some((line) => line.trim()) ? headline : ["순위 쇼츠", ""]} frame={frame} />
        {clip ? <video key={clip.token} ref={video} playsInline muted preload="auto"
          src={`/api/uploads/${encodeURIComponent(clip.token.slice(7))}/preview`}
          style={videoBox(window, picture?.token === clip.token ? picture : null, clip)}
          onLoadedMetadata={(event) => {
            const media = event.currentTarget;
            setPicture({ token: clip.token, width: media.videoWidth, height: media.videoHeight });
            media.currentTime = Math.min(offset, media.duration);
          }}
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
          onTimeUpdate={(event) => {
            if (clip.end !== null && event.currentTarget.currentTime >= clip.end) event.currentTarget.pause();
          }} /> : <div className="rank-empty-video" style={videoBox(window, null, {})}>
          <Icon name="play" size={23} /><span>영상이 들어갈 영역</span></div>}
        {frame.captions && <span className="timeline-stage-caption"
          style={{ top: `${Math.max(1519, window[0] + window[1] + 87) / 19.2}%` }}>순위 · 선정 이유</span>}
        <RankTemplateOverlay rows={ranks} activeRank={activeRank} videoWindow={window} geometry={rankLayout} />
      </div>
    </div>
    <div className="rank-create-transport">
      <button type="button" className="button soft tiny" disabled={!clip || picture?.token !== clip.token} onClick={() => {
        const media = video.current;
        if (!media.paused) { media.pause(); return; }
        if (media.ended || (clip.end !== null && media.currentTime >= clip.end)) media.currentTime = offset;
        media.play().catch(() => setPlaying(false));
      }}><Icon name={playing ? "pause" : "play"} size={15} />{playing ? "일시정지" : "재생"}</button>
      <small className="muted">{clip?.name || "영상을 추가하면 여기에 표시됩니다."}</small>
    </div>
  </div>;
}
