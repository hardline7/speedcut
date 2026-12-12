import React, { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "./widgets";
import { BlockThumbs } from "./vendor/openfilm/BlockThumbs";
import { stripCell } from "./vendor/openfilm/thumb-strips";
import { normalizeWavePeaks, waveformColumns, waveBarPx } from "./vendor/openfilm/waveform-columns";

function useBox(ref) {
  const [box, setBox] = useState({ width: 0, height: 0 });
  useEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setBox({ width, height });
    });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [ref]);
  return box;
}

export function ClipImages({ strip, inMs, durationMs }) {
  const frame = useRef(null);
  const { width, height } = useBox(frame);
  const thumbs = useMemo(() => new Map(strip.times.map((time, i) => [time, stripCell(strip, i)])), [strip]);
  return <span ref={frame} className="timeline-block-media" aria-hidden>
    <BlockThumbs thumbs={thumbs} startMs={inMs} endMs={inMs + durationMs} pxPerMs={width / durationMs} height={height} />
  </span>;
}

const waves = new Map();
function getWave(url) {
  if (!waves.has(url)) {
    waves.set(url, fetch(url).then((response) => response.ok ? response.json() : null).catch(() => null));
    if (waves.size > 128) waves.delete(waves.keys().next().value);
  }
  return waves.get(url);
}

export function ClipWave({ url, durationMs, volume = 1, loop = false, tile = false }) {
  const frame = useRef(null), canvas = useRef(null);
  const { width, height } = useBox(frame);
  const [loaded, setLoaded] = useState(null);
  const wave = loaded?.url === url ? loaded.wave : null;
  useEffect(() => {
    if (!url) return;
    let active = true;
    getWave(url).then((data) => { if (active && data?.peaks?.length) setLoaded({ url, wave: data }); });
    return () => { active = false; };
  }, [url]);
  useEffect(() => {
    if (!wave || width < 1 || height < 1) return;
    const pixels = Math.min(4096, Math.ceil(width));
    const el = canvas.current;
    el.width = pixels;
    el.height = Math.ceil(height);
    const ctx = el.getContext("2d");
    if (!ctx) return;
    let shape = wave;
    const span = durationMs || wave.durationMs;
    if (tile) shape = { ...wave, peaks: normalizeWavePeaks(wave.peaks) };
    // Use the actual repeated audio in the preview when a short BGM loops.
    if (loop && wave.durationMs && span > wave.durationMs) {
      const count = Math.ceil(span / wave.durationMs);
      shape = { durationMs: wave.durationMs * count,
        peaks: Array.from({ length: wave.peaks.length * count }, (_, index) => wave.peaks[index % wave.peaks.length]) };
    }
    const columns = waveformColumns(shape, 0, span, pixels);
    ctx.fillStyle = tile ? "#a8d9f3" : "#8dd9d2";
    ctx.beginPath();
    for (let x = 0; x < pixels; x += 1) {
      const { barPx } = waveBarPx(columns[x], volume, el.height - 1);
      ctx.rect(x, el.height - barPx, 1, barPx);
    }
    ctx.fill();
  }, [wave, width, height, durationMs, volume, loop, tile]);
  return <span className={tile ? "timeline-asset-image" : "timeline-block-media"} ref={frame} aria-hidden>
    <canvas ref={canvas} />
  </span>;
}

export function MediaBin({ doc, selectedAsset, choose, append, editMusic, uploadMusic, disabled }) {
  const [query, setQuery] = useState(""), [filter, setFilter] = useState("all");
  const matches = (name) => name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  const rows = Object.entries(doc.assets).filter(([, asset]) => matches(asset.name));
  const showMusic = filter !== "video" && (!query || matches(doc.bed?.name || "BGM"));
  return <aside className="timeline-bin" aria-label="소스함">
    <div className="timeline-bin-head">
      <h2>소스함</h2>
      <button className="button soft tiny" disabled={disabled} onClick={uploadMusic}><Icon name="plus" size={13} />음악</button>
    </div>
    <div className="timeline-bin-tools">
      <input type="search" aria-label="소스 검색" placeholder="소스 검색" value={query} onChange={(event) => setQuery(event.target.value)} />
      <div role="group" aria-label="소스 종류">{[["all", "전체"], ["video", "영상"], ["audio", "오디오"]].map(([key, label]) =>
        <button key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}</div>
    </div>
    <div className="timeline-bin-grid">
      {filter !== "audio" && rows.map(([key, asset]) => <div className="timeline-asset" key={key}>
        <button className="timeline-asset-pick" aria-pressed={selectedAsset === key} disabled={disabled}
          onClick={() => choose(key)} title={asset.name}>
          <span className="timeline-asset-image" style={asset.strip ? {
            backgroundImage: `url(${JSON.stringify(asset.strip.url)})`, backgroundSize: `${asset.strip.cols * 100}% 100%`,
          } : undefined}>{!asset.strip && <Icon name="film" size={19} />}</span>
          <span className="timeline-asset-name">{asset.name}</span>
        </button>
        {append && <button className="timeline-asset-add" aria-label={`${asset.name} 타임라인에 추가`} title="타임라인에 추가"
          disabled={disabled} onClick={() => append(key)}><Icon name="plus" size={14} /></button>}
      </div>)}
      {showMusic && <div className="timeline-asset"><button className="timeline-asset-pick" disabled={disabled} onClick={editMusic}>
        {doc.bed?.wave ? <ClipWave url={doc.bed.wave} tile /> : <span className="timeline-asset-image audio"><Icon name="volume" size={19} /></span>}
        <span className="timeline-asset-name">{doc.bed?.name || "BGM 선택"}</span>
      </button></div>}
      {(filter === "audio" || !rows.length) && !showMusic && <p className="muted">검색 결과가 없습니다.</p>}
    </div>
  </aside>;
}
