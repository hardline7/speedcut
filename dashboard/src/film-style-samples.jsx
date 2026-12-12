import React, { useEffect, useRef, useState } from "react";

const GALLERY = "https://lemomo-ai.github.io/lemo-opuscar/styles";
const SOURCE = "https://github.com/lemomo-ai/lemo-opuscar";
const FILMS = "https://lemomo-ai.github.io/lemo-opuscar-films";
const AUTHORS = { "memphis-diorama": "EianLu", "crayon-world": "2nd1st" };

export function FilmStyleSamples({ id, styles, value, onSelect }) {
  const [previewSlug, setPreviewSlug] = useState(() => styles.find((style) => style.slug === value)?.slug || styles[0].slug);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [playingSlug, setPlayingSlug] = useState(null);
  const [failedSlug, setFailedSlug] = useState(null);
  const search = useRef(null);
  const categories = [...new Set(styles.map((style) => style.category))];
  const text = query.trim().toLowerCase();
  const matches = styles.filter((style) =>
    (!category || style.category === category) &&
    [style.name, style.name_en, style.category].some((part) => part?.toLowerCase().includes(text)));
  const preview = matches.find((style) => style.slug === previewSlug) || matches[0];
  const local = preview?.slug === "living-screencast";
  const author = preview && AUTHORS[preview.slug];

  useEffect(() => { search.current?.focus(); }, []);

  return <section id={id} className="film-style-samples" aria-label="영상 스타일 샘플">
    <div className="film-style-picker">
      <div className="film-style-filters">
        <input ref={search} type="search" aria-label="스타일 검색" placeholder="스타일 검색"
          value={query} onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter") event.preventDefault(); }} />
        <select aria-label="스타일 분류" value={category} onChange={(event) => setCategory(event.target.value)}>
          <option value="">전체 분류</option>
          {categories.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
      </div>
      <ul className="film-style-list" aria-label="샘플 목록">
        {matches.map((style) => <li key={style.slug}>
          <button type="button" aria-pressed={preview?.slug === style.slug} onClick={() => {
            setPreviewSlug(style.slug);
            setFailedSlug(null);
          }}>
            <strong>{style.name}</strong>
            <small>{style.category}{value === style.slug ? " · 현재 선택" : ""}</small>
          </button>
        </li>)}
      </ul>
      {!matches.length && <p className="muted film-style-empty" role="status">검색 결과가 없습니다.</p>}
    </div>
    {preview && <div className="film-style-preview">
      <div className="film-style-preview-head">
        <h3>{preview.name}</h3>
        <button type="button" className="button primary" onClick={() => onSelect(preview.slug)}>이 스타일 선택</button>
      </div>
      {failedSlug === preview.slug ? <p className="error-inline" role="status">샘플을 불러오지 못했습니다. 아래 링크에서 원본을 열 수 있습니다.</p> :
        !local && playingSlug !== preview.slug ?
          <button className="button soft" type="button" onClick={() => setPlayingSlug(preview.slug)}>
            원본 미리보기 재생 · 외부 사이트 연결
          </button> :
        <video key={preview.slug} src={local ? "/static/style-samples/living-screencast.mp4"
          : `${FILMS}/${encodeURIComponent(preview.slug)}.mp4#t=0,12`}
          aria-label={`${preview.name} 스타일 샘플`} controls autoPlay muted playsInline preload="metadata"
          onError={() => setFailedSlug(preview.slug)} />}
      <div className="film-style-credit">
        <small className="muted">
          {local ? "SpeedCut 제작 · 12초 · 무음" : <>
            {author && `${author} · `}<a href={SOURCE} target="_blank" rel="noreferrer">Lemo-Opuscar by Lemomo (LemoLab)</a>
            {" · 외부 원본"}
          </>}
        </small>
        {!local && <a href={`${GALLERY}/${encodeURIComponent(preview.slug)}/`} target="_blank" rel="noreferrer">원본·크레딧</a>}
      </div>
    </div>}
  </section>;
}
