import React from "react";

export const winnerLast = (clips, items) => {
  const winner = clips.find((clip) => items[clip.asset].rank === 1);
  return winner ? [...clips.filter((clip) => clip !== winner), winner] : clips;
};

export function RankTemplateOverlay({ rows, activeRank, videoWindow, geometry }) {
  if (!geometry) return null;
  const [videoTop, videoHeight] = videoWindow;
  const gap = Math.min(geometry.rowGap, Math.floor((videoHeight - 2 * geometry.top) / Math.max(1, rows.length - 1)));
  return <svg className="ranking-overlay" viewBox="0 0 1080 1920" role="img" aria-label="순위표">
    <g stroke={geometry.outlineColor} strokeWidth={geometry.outline * 2} paintOrder="stroke"
      strokeLinejoin="round" dominantBaseline="central">
      {rows.map(({ rank, label }) => {
        const y = videoTop + geometry.top + (rank - 1) * gap;
        return <g key={rank} data-rank={rank} data-active={activeRank === rank}>
          <text x={geometry.numberX} y={y} fontSize={geometry.numberSize} fontFamily="RankDisplay, sans-serif"
            fill={geometry.colors[rank - 1]} data-rank-number={rank}>{rank}.</text>
          {label && <text x={geometry.labelX} y={y} fontSize={geometry.labelSize}
            fontFamily="Pretendard, sans-serif" fontWeight="600" fill={geometry.labelColor} xmlSpace="preserve"
            data-rank-label={rank}>{label}</text>}
        </g>;
      })}
    </g>
  </svg>;
}

export function RankingOverlay({ edit, spans, frame, geometry, videoWindow }) {
  const played = new Set(spans.filter((clip) => frame >= clip.at).map((clip) => clip.asset));
  const active = spans.find((clip) => frame >= clip.at && frame < clip.until);
  const rows = Object.entries(edit.ranking.items).map(([key, item]) => ({
    rank: item.rank, label: played.has(key) ? item.label : "",
  })).sort((a, b) => a.rank - b.rank);
  return <RankTemplateOverlay rows={rows} activeRank={edit.ranking.items[active?.asset]?.rank} geometry={geometry} videoWindow={videoWindow} />;
}

export function RankingPanel({ edit, assets, spans, selected, fps, disabled, update, inspect, seek, move }) {
  const { ranking, clips } = edit;
  const chooseRank = (asset, rank) => {
    const original = ranking.items[asset].rank;
    if (original === rank) return;
    const previous = Object.keys(ranking.items).find((key) => ranking.items[key].rank === rank);
    const items = { ...ranking.items, [asset]: { ...ranking.items[asset], rank },
      [previous]: { ...ranking.items[previous], rank: original } };
    update({ ...edit, clips: winnerLast(clips, items), ranking: { ...ranking, items } });
  };
  const setOrder = (preset) => {
    const descending = [...clips].sort((a, b) => ranking.items[b.asset].rank - ranking.items[a.asset].rank);
    if (preset === "second") descending.unshift(descending.splice(descending.length - 2, 1)[0]);
    update({ ...edit, clips: descending });
    seek(0);
  };
  return <div className="ranking-editor">
    <fieldset disabled={disabled}>
      <label>순위 기준<input maxLength={100} value={ranking.criterion}
        onChange={(event) => update({ ...edit, ranking: { ...ranking, criterion: event.target.value } })} /></label>
      <div className="timeline-actions">
        <button type="button" className="button soft tiny" onClick={() => setOrder("second")}>2위 먼저</button>
        <button type="button" className="button soft tiny" onClick={() => setOrder("descending")}>역순</button>
      </div>
      <ol className="ranking-order">
        {spans.map((row, index) => {
          const item = ranking.items[row.asset];
          return <li key={row.id} className={selected?.id === row.id ? "selected" : ""} data-rank-order={item.rank}>
            <button type="button" className="ranking-jump" title={assets[row.asset].name}
              aria-label={`${item.rank}위 장면 보기`} onClick={() => { inspect({ kind: "clip", id: row.id }); seek(row.at); }}>
              <b>{item.label || assets[row.asset].name}</b><small>{(row.at / fps).toFixed(2)}초 시작</small>
            </button>
            <select aria-label={`${assets[row.asset].name} 순위`} value={item.rank}
              onChange={(event) => chooseRank(row.asset, Number(event.target.value))}>
              {clips.map((_, i) => <option key={i + 1} value={i + 1}>{i + 1}위</option>)}
            </select>
            {item.rank === 1 ? <small className="ranking-locked">마지막 고정</small> :
              <div className="timeline-actions">
                <button type="button" className="button soft tiny" disabled={index === 0}
                  aria-label={`${item.label} 재생 순서 앞으로`} onClick={() => move(row.id, clips[index - 1].id)}>↑</button>
                <button type="button" className="button soft tiny" disabled={index >= clips.length - 2}
                  aria-label={`${item.label} 재생 순서 뒤로`} onClick={() => move(row.id, clips[index + 1].id)}>↓</button>
              </div>}
          </li>;
        })}
      </ol>
    </fieldset>
  </div>;
}
