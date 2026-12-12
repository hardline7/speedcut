import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, link } from "./model";
import { Icon, Modal } from "./widgets";

// 파이프라인 마지막 단계: 업로드. 완성된 영상을 확인하고 버튼을 눌러 YouTube에 올립니다(기본 비공개).
const PRIVACY = { private: "비공개", unlisted: "일부 공개", public: "공개" };
const CATEGORIES = { 28: "과학기술", 27: "교육", 25: "뉴스·정치", 26: "노하우·스타일", 22: "인물·블로그", 24: "엔터테인먼트" };
const isPublished = (row) => row.upload?.status === "done" && !row.upload.revision;

function Connect({ youtube, reload, notify }) {
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const saveClient = async () => {
    setError("");
    try { await api("/api/youtube/client", { json_text: text }); setText(""); reload(); }
    catch (err) { setError(err.message); }
  };
  const logout = async () => { await api("/api/youtube/logout", {}); notify("YouTube 연결을 끊었습니다."); reload(); };
  if (youtube?.connected) return <section className="panel upload-connect connected">
    <div><b><i className="dot-online" />YouTube 연결됨</b><span>{youtube.channel?.title || "채널"}</span>
      <small className="muted">{youtube.can_edit ? "업로드·수정 권한" : "업로드 권한만 · 올린 영상을 고치려면 다시 연결"}</small></div>
    <div className="upload-actions">{!youtube.can_edit && <a className="button soft tiny" href="/api/youtube/login">수정 권한 받기</a>}
      <button className="button soft tiny" onClick={logout}>연결 끊기</button></div>
  </section>;
  return <section className="panel upload-connect">
    <h2>YouTube 채널 연결</h2>
    {!youtube?.client ? <>
      <ol className="upload-guide">
        <li><a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" rel="noreferrer noopener">Google Cloud 콘솔</a>에서 프로젝트를 만들고 <b>YouTube Data API v3</b>를 사용 설정합니다.</li>
        <li><a href="https://console.cloud.google.com/auth/clients" target="_blank" rel="noreferrer noopener">OAuth 클라이언트</a>를 <b>데스크톱 앱</b> 유형으로 만들고 JSON을 내려받습니다(동의 화면의 테스트 사용자에 내 Google 계정을 넣어 주세요).</li>
        <li>내려받은 JSON 파일 내용을 아래에 붙여 넣습니다. 이 컴퓨터의 데이터 폴더에만 저장됩니다.</li>
      </ol>
      <textarea className="upload-json" rows={4} placeholder='{"installed": {"client_id": "...apps.googleusercontent.com", ...}}' value={text} onChange={(event) => setText(event.target.value)} />
      <button className="button primary" disabled={text.trim().length < 20} onClick={saveClient}>설정 저장</button>
    </> : <>
      <p className="muted">설정이 저장됐습니다. 버튼을 누르면 Google 로그인 창이 열립니다. 영상을 올릴 채널 계정으로 로그인해 주세요.</p>
      <a className="button primary" href="/api/youtube/login"><Icon name="external" size={15} />YouTube 채널 연결하기</a>
    </>}
    {error && <div className="error-inline">{error}</div>}
  </section>;
}

// ---- 날짜 도우미(한국 시간 기준 날짜 문자열 YYYY-MM-DD) ----
const timeZone = "Asia/Seoul";
const calendarDay = new Intl.DateTimeFormat("sv-SE", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
const fullDate = new Intl.DateTimeFormat("ko-KR", { timeZone, year: "numeric", month: "long", day: "numeric", weekday: "long" });
const clockTime = new Intl.DateTimeFormat("ko-KR", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const dayOf = (iso) => {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : calendarDay.format(date);
};
const short = (iso) => dayOf(iso).split("-").slice(1).map(Number).join("/");
const count = (n) => n == null ? "—" : n >= 10000 ? `${(n / 10000).toFixed(1)}만` : n.toLocaleString();

function DayActivity({ label, items, className }) {
  return <div className="up-cal-activity">
    <b className={className}>{label} {items.length}개</b>
    {items.length > 0 && <ul>{[...items].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).map(({ row, at }) =>
      <li key={row.id}><time dateTime={at}>{clockTime.format(new Date(at))}</time><span>{row.meta?.title || row.title}</span></li>
    )}</ul>}
  </div>;
}

// 달력: 날짜 칸마다 그날 만든 영상 수(굵게)와 올린 수(작게). 날짜를 누르면 그날로 거릅니다.
function Calendar({ videos, picked, onPick }) {
  const today = dayOf(new Date());
  const [month, setMonth] = useState(() => {
    const [year, monthNumber] = today.split("-").map(Number);
    return new Date(year, monthNumber - 1, 1);
  });
  const [preview, setPreview] = useState(null);
  const hideTimer = useRef();
  const tooltip = useRef(null);
  const made = {}, uploaded = {};
  videos.forEach((row) => {
    const day = dayOf(row.made_at), up = dayOf(row.upload?.at);
    if (day) (made[day] ??= []).push({ row, at: row.made_at });
    if (up) (uploaded[up] ??= []).push({ row, at: row.upload.at });
  });
  const first = month.getDay(), days = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const key = (n) => `${month.getFullYear()}-${String(month.getMonth() + 1).padStart(2, "0")}-${String(n).padStart(2, "0")}`;
  const monthDays = Array.from({ length: days }, (_, i) => key(i + 1));
  const monthMade = monthDays.reduce((total, day) => total + (made[day]?.length || 0), 0);
  const monthUp = monthDays.reduce((total, day) => total + (uploaded[day]?.length || 0), 0);

  const keepPreview = () => clearTimeout(hideTimer.current);
  const closePreview = () => { keepPreview(); setPreview(null); };
  const delayClose = () => { keepPreview(); hideTimer.current = setTimeout(closePreview, 180); };
  const showPreview = (day, anchor) => {
    keepPreview();
    const rect = anchor.getBoundingClientRect();
    const gap = 8;
    const viewportWidth = document.documentElement.clientWidth;
    const viewportHeight = document.documentElement.clientHeight;
    const width = Math.min(320, viewportWidth - gap * 2);
    const maxHeight = Math.min(340, viewportHeight - gap * 2);
    const right = rect.right + gap, left = rect.left - width - gap;
    const beside = right + width <= viewportWidth - gap || left >= gap;
    const style = beside
      ? { left: right + width <= viewportWidth - gap ? right : left, top: Math.max(gap, Math.min(rect.top, viewportHeight - maxHeight - gap)), maxHeight, width }
      : { left: Math.max(gap, Math.min(rect.left, viewportWidth - width - gap)), width };
    if (!beside) {
      const below = viewportHeight - rect.bottom - gap * 2;
      const above = rect.top - gap * 2;
      if (below >= maxHeight || below >= above) {
        style.top = rect.bottom + gap;
        style.maxHeight = Math.min(below, maxHeight);
      } else {
        style.bottom = viewportHeight - rect.top + gap;
        style.maxHeight = Math.min(above, maxHeight);
      }
    }
    setPreview({ day, style });
  };
  useEffect(() => () => clearTimeout(hideTimer.current), []);
  useEffect(() => {
    if (!preview) return;
    const onScroll = (event) => { if (event.target !== tooltip.current) closePreview(); };
    const onKey = (event) => {
      if (event.key === "Escape") closePreview();
      if (event.key === "ArrowUp" || event.key === "ArrowDown") {
        if (!event.target.matches?.(".up-cal-day") || !tooltip.current) return;
        event.preventDefault();
        tooltip.current.scrollTop += event.key === "ArrowDown" ? 45 : -45;
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", closePreview);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", closePreview);
    };
  }, [preview]);

  const moveMonth = (delta) => {
    closePreview();
    setMonth(new Date(month.getFullYear(), month.getMonth() + delta, 1));
  };
  return <section className="panel up-calendar">
    <div className="up-cal-head">
      <button className="icon-button" aria-label="이전 달" onClick={() => moveMonth(-1)}><Icon name="chevron" size={13} /></button>
      <b>{month.getFullYear()}년 {month.getMonth() + 1}월</b>
      <button className="icon-button" aria-label="다음 달" onClick={() => moveMonth(1)}><Icon name="chevron" size={13} /></button>
      <small className="muted push">만듦 {monthMade} · 올림 {monthUp}</small>
    </div>
    <div className="up-cal-grid">
      {["일", "월", "화", "수", "목", "금", "토"].map((name) => <span key={name} className="up-cal-week">{name}</span>)}
      {Array.from({ length: first }, (_, i) => <span key={`b${i}`} />)}
      {monthDays.map((day, i) => {
        const n = made[day]?.length || 0, u = uploaded[day]?.length || 0;
        return <button key={day} type="button" className={`up-cal-day ${picked === day ? "picked" : ""} ${day === today ? "today" : ""} ${n || u ? "has" : ""}`}
          aria-label={`${day}, 제작 ${n}개, 업로드 ${u}개`} aria-pressed={picked === day}
          aria-current={day === today ? "date" : undefined} aria-describedby={preview?.day === day ? "up-cal-preview" : undefined}
          onPointerEnter={(event) => { if (event.pointerType !== "touch") showPreview(day, event.currentTarget); }}
          onPointerLeave={delayClose}
          onFocus={(event) => { if (event.currentTarget.matches(":focus-visible")) showPreview(day, event.currentTarget); }}
          onBlur={closePreview}
          onClick={() => { closePreview(); onPick(picked === day ? "" : day); }}>
          <span>{i + 1}</span>{n > 0 && <b className="up-cal-made">{n}</b>}{u > 0 && <small className="up-cal-uploaded">↑{u}</small>}
        </button>;
      })}
    </div>
    {picked && <button className="text-link" onClick={() => onPick("")}>{picked} 거르기 해제</button>}
    {preview && createPortal(
      <div key={preview.day} ref={tooltip} id="up-cal-preview" role="tooltip" className="up-cal-preview" style={preview.style}
        onPointerEnter={keepPreview} onPointerLeave={delayClose}>
        <strong>{fullDate.format(new Date(`${preview.day}T00:00:00+09:00`))}</strong>
        <DayActivity label="제작" items={made[preview.day] || []} className="up-cal-made" />
        <DayActivity label="업로드" items={uploaded[preview.day] || []} className="up-cal-uploaded" />
      </div>,
      document.body
    )}
  </section>;
}

function Card({ row, stats, active, onSelect, onShare }) {
  const state = row.upload || {};
  const status = state.status === "uploading" ? [`올리는 중 ${Math.round((state.progress || 0) * 100)}%`, "live"]
    : state.revision ? (state.revision_error ? ["수정본 전송 실패", "stop"] : ["수정본 대기", "wait"])
    : isPublished(row) ? (state.privacy === "public" ? ["공개", "done"] : state.privacy === "unlisted" ? ["일부 공개", "wait"] : ["비공개", "wait"])
    : state.status === "failed" ? ["실패", "stop"] : ["올리기 전", ""];
  const title = row.meta?.title || row.title;
  return <article className={`up-card ${active ? "active" : ""}`}>
    <button type="button" className="up-card-select" onClick={onSelect} title={title} aria-pressed={active}>
    <div className={`up-thumb ${row.aspect === "16:9" ? "wide" : ""}`}><img src={row.cover} alt="" loading="lazy" onError={(event) => { event.currentTarget.style.visibility = "hidden"; }} />
      <span className={`plan-status ${status[1]}`}>{status[0]}</span></div>
    <div className="up-card-body">
      <b>{title}</b>
      <small>{row.seconds ? `${row.seconds}초 · ` : ""}{row.category_name || "카테고리 미정"} · {short(row.made_at)}</small>
      <small className="up-model">{row.model}</small>
      {isPublished(row) && <span className="up-stats">▶ {count(stats?.views)} · ♥ {count(stats?.likes)} · 💬 {count(stats?.comments)}</span>}
    </div>
    </button>
    <button type="button" className="button soft up-share-button" onClick={onShare} aria-label={`${title} 공유`}>
      <Icon name="external" size={14} />공유
    </button>
  </article>;
}

function ShareVideo({ row, onClose }) {
  const [share, setShare] = useState(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const field = useRef(null);
  const endpoint = `${link(row.id)}/share`;
  const url = share?.path ? new URL(share.path, window.location.origin).href : "";
  useEffect(() => {
    const abort = new AbortController();
    api(endpoint, undefined, { signal: abort.signal }).then(setShare).catch((err) => {
      if (!abort.signal.aborted) setError(err.message);
    });
    return () => abort.abort();
  }, [endpoint]);

  async function update(enabled) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      setShare(await api(endpoint, { enabled }));
      setMessage(enabled ? "공유 링크를 만들었습니다." : "공유를 중지했습니다.");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setMessage("링크를 복사했습니다.");
    } catch {
      field.current?.focus();
      field.current?.select();
      setMessage("선택한 링크를 복사해 주세요.");
    }
  }

  return <Modal title="영상 공유" onClose={onClose}>
    <section className="up-share-dialog">
      <b>{row.meta?.title || row.title}</b>
      <p className="muted">링크를 받은 사람은 로그인 없이 이 영상을 볼 수 있습니다.</p>
      {error && <p className="error-inline" role="alert">{error}</p>}
      {!share && !error && <p className="muted" role="status">불러오는 중…</p>}
      {url && <div className="up-share-link">
        <input aria-label="영상 공유 링크" readOnly value={url} ref={field} onFocus={(event) => event.target.select()} />
        <button type="button" className="button primary" onClick={copy} disabled={busy}>링크 복사</button>
      </div>}
      {share && <div className="up-share-actions">
        {url ? <>
          <button type="button" className="button soft" disabled={busy} onClick={() => update(false)}>공유 끄기</button>
          <a className="button soft" href={url} target="_blank" rel="noreferrer">공유 화면 보기</a>
        </> : <button type="button" className="button primary" disabled={busy} onClick={() => update(true)}>
          {busy ? "만드는 중…" : "공유 링크 만들기"}
        </button>}
      </div>}
      {message && <small className="muted" role="status">{message}</small>}
    </section>
  </Modal>;
}

// YouTube가 준 실패 이유를 사람이 할 일로 바꿔 보여 줍니다.
const failHint = (error) => /한도|할당량/.test(error || "") ? "YouTube 하루 한도는 첫 업로드 뒤 24시간이 지나면 풀립니다. 내일 같은 시각 이후에 다시 눌러 주세요." : "";

const tagCost = (tags) => tags.reduce((sum, tag) => sum + [...tag].length + (tag.includes(" ") ? 2 : 0), Math.max(tags.length - 1, 0));

function SeoChecks({ meta, seo, upload }) {
  if (!seo) return null;
  const titleLength = [...meta.title].length;
  const position = meta.title.toLowerCase().indexOf(seo.keyword.toLowerCase());
  const times = [...meta.description.matchAll(/^(\d{1,3}(?::\d{2}){1,2})\s+\S/gm)]
    .map((match) => match[1].split(":").reduce((seconds, part) => seconds * 60 + Number(part), 0));
  const validChapters = times.length >= 3 && times[0] === 0 && seo.duration - times.at(-1) >= 10
    && times.slice(1).every((time, i) => time - times[i] >= 10);
  const caption = upload.revision ? undefined : upload.captions?.status;
  return <section className="wide upload-seo" aria-label="공개 전 SEO 점검">
    <h3>공개 전 SEO 점검</h3>
    <dl>
      <div><dt>제목</dt><dd data-pass={titleLength >= 20 && titleLength <= 70}>{titleLength}자 · 권장 20–70자</dd></div>
      {seo.keyword && <div><dt>대표 검색어</dt><dd data-pass={position >= 0 && position < 30}>{seo.keyword}{position < 0 || position >= 30 ? " · 제목 앞부분에 배치" : ""}</dd></div>}
      {seo.shorts && <div><dt>쇼츠 표기</dt><dd data-pass={/\bshorts\b/i.test(meta.title)}>{/\bshorts\b/i.test(meta.title) ? "제목에 포함" : "올릴 때 제목에 추가"}</dd></div>}
      <div><dt>태그</dt><dd data-pass={5 <= meta.tags.length && meta.tags.length <= 15 && tagCost(meta.tags) <= 500}>{meta.tags.length}개 · {tagCost(meta.tags)}/500자</dd></div>
      <div><dt>챕터</dt><dd data-pass={validChapters || !seo.can_chapter}>{validChapters ? `${times.length}개` :
        seo.can_chapter ? "올릴 때 실제 자막 시각으로 추가" : "영상 길이·구간상 생략"}</dd></div>
      <div><dt>한국어 자막</dt><dd data-pass={caption !== "failed" && seo.caption_available}>{({
        done: "YouTube에 등록됨", uploaded: "YouTube에서 처리 중", failed: "전송 실패",
      })[caption] || (seo.caption_available ? "올릴 때 SRT 전송" : "자막 파일 없음")}</dd></div>
    </dl>
  </section>;
}

function Panel({ row, youtube, reload, onOpen, notify, onClose, onStarted }) {
  const connected = !!youtube?.connected;
  const [meta, setMeta] = useState(row.meta);
  const [seo, setSeo] = useState(row.seo);
  const [tagText, setTagText] = useState(row.meta.tags.join(", "));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    setMeta(row.meta); setSeo(row.seo); setTagText(row.meta.tags.join(", ")); setError("");
  }, [row.id, row.upload?.updated, row.upload?.at, row.upload?.revision]);
  const state = row.upload || {};
  const uploading = state.status === "uploading";
  const set = (key, value) => setMeta((old) => ({ ...old, [key]: value }));
  const call = async (path, body, message) => {
    setBusy(true); setError("");
    try { const result = await api(`/api/projects/${encodeURIComponent(row.id)}${path}`, body); if (message) notify(message); return result; }
    catch (err) { setError(err.message); return null; }
    finally { setBusy(false); }
  };
  const send = async () => {
    const query = state.revision ? `?${new URLSearchParams({ revision: state.revision })}` : "";
    if (await call(`/youtube/upload${query}`, meta, `'${meta.title}' 업로드를 시작합니다.`)) { onStarted(); reload(); }
  };
  const show = (next) => { setMeta(next); setTagText(next.tags.join(", ")); };
  const fix = async () => {
    const result = await call("/youtube/update", meta, "YouTube 영상 정보를 갱신했습니다.");
    if (result) { show(result.meta); setSeo(result.seo); reload(); }
  };
  const save = async () => {
    const result = await call("/youtube/draft", meta, "저장했습니다.");
    if (result) { show(result); reload(); }
  };
  const rewrite = async () => {
    const fresh = await call("/youtube/rewrite", {}, "새 SEO 초안을 준비했습니다.");
    if (fresh) { show({ ...fresh, privacy: meta.privacy }); setSeo(fresh.seo); }
  };
  const validTags = meta.tags.length <= 15 && meta.tags.every((tag) => [...tag].length <= 100) && tagCost(meta.tags) <= 500;
  return <aside className="panel up-panel">
    <div className="section-head"><h2>{state.revision ? "수정본 올리기" : isPublished(row) ? "올린 영상" : "올릴 영상"}</h2>
      <button className="icon-button push" aria-label="닫기" onClick={onClose}><Icon name="close" size={14} /></button></div>
    <video key={row.video} src={row.video} poster={row.cover} controls preload="metadata" playsInline className={row.aspect === "16:9" ? "wide" : ""} />
    <div className="up-panel-meta">
      <span>{row.model}</span><span>만든 날 {dayOf(row.made_at)}</span>
      {state.at && <span>{state.revision ? "이전 버전 등록" : "올린 날"} {dayOf(state.at)}</span>}
      {state.url && <a href={state.url} target="_blank" rel="noreferrer noopener">{state.revision ? "이전 버전 YouTube에서 보기" : "YouTube에서 보기"}</a>}
      <button className="text-link" onClick={() => onOpen(row.id)}>제작 화면</button>
    </div>
    {state.revision && <p className="muted">수정본은 새 영상으로 등록되고 새 YouTube 링크가 생깁니다.</p>}
    {state.previous_uploads?.length > 0 && <details className="up-panel-meta"><summary>이전 업로드 {state.previous_uploads.length}개</summary>
      {state.previous_uploads.slice().reverse().map((previous) => <div key={previous.video_id}>
        <a href={previous.url} target="_blank" rel="noreferrer noopener">{dayOf(previous.at)} · {PRIVACY[previous.privacy] || "이전 영상"}</a>
      </div>)}
    </details>}
    <div className="upload-form">
      <label className="wide">제목 <em>{meta.title.length}/100</em><input value={meta.title} maxLength={100} onChange={(event) => set("title", event.target.value)} /></label>
      <label className="wide">설명 <em>{new TextEncoder().encode(meta.description).length}/5000바이트 · <button type="button" className="text-link" disabled={busy || uploading} onClick={rewrite}>{busy ? "작업 중…" : "SEO 다시 작성"}</button></em>
        <textarea rows={10} value={meta.description} maxLength={5000} onChange={(event) => set("description", event.target.value)} /></label>
      <label className="wide">태그 (쉼표로 구분)<input value={tagText} onChange={(event) => {
        setTagText(event.target.value); set("tags", event.target.value.split(",").map((tag) => tag.trim()).filter(Boolean));
      }} /></label>
      <label>공개 범위<select value={meta.privacy} onChange={(event) => set("privacy", event.target.value)}>
        {Object.entries(PRIVACY).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>카테고리<select value={meta.category} onChange={(event) => set("category", event.target.value)}>
        {Object.entries(CATEGORIES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <SeoChecks meta={meta} seo={seo} upload={state} />
      {!validTags && <div className="error-inline wide">태그를 15개 이하로 줄여 주세요. 태그 하나는 100자, 전체는 500자까지 입력할 수 있습니다.</div>}
      {error && <div className="error-inline wide">{error}</div>}
      {!error && !state.revision && state.publication_error && <div className="error-inline wide">{state.publication_error}</div>}
      {!error && !state.revision && !state.publication_error && state.captions?.error && <div className="error-inline wide">{state.captions.error}</div>}
      {!error && state.revision_error && <div className="error-inline wide"><b>수정본 업로드 실패</b> · {state.revision_error}</div>}
      {!error && state.status === "failed" && state.error && <div className="error-inline wide">
        <b>업로드 실패</b> · {state.error}{failHint(state.error) && <><br /><small>{failHint(state.error)}</small></>}</div>}
      {uploading && <div className="wide muted">올리는 중 {Math.round((state.progress || 0) * 100)}%…</div>}
      <div className="wide upload-buttons">
        <button className="button soft" disabled={busy || uploading || !validTags} onClick={save}>저장만 하기</button>
        {isPublished(row) ? (youtube?.can_edit
          ? <button className="button primary" disabled={busy || !meta.title.trim() || !validTags} onClick={fix}><Icon name="check" size={15} />올린 영상 고치기</button>
          : <a className="button primary" href="/api/youtube/login"><Icon name="external" size={15} />수정 권한 받기</a>)
          : <button className="button primary" disabled={busy || uploading || !connected || !meta.title.trim() || !validTags} onClick={send}>
            <Icon name="upload" size={15} />{connected ? `${state.revision ? "수정본 " : ""}${PRIVACY[meta.privacy]}로 올리기` : "먼저 채널을 연결해 주세요"}</button>}
      </div>
    </div>
  </aside>;
}

export function UploadPage({ initialProject, onOpen, notify }) {
  const [data, setData] = useState(null);
  const [stats, setStats] = useState({});
  const [error, setError] = useState("");
  const [tab, setTab] = useState("todo");
  const [sort, setSort] = useState("new");
  const [day, setDay] = useState("");
  const [selected, setSelected] = useState(initialProject || "");
  const initialTab = useRef(false);
  const [sharing, setSharing] = useState(null);
  const load = () => api("/api/publish").then(setData).catch((err) => setError(err.message));
  useEffect(() => { load(); api("/api/publish/stats").then(setStats).catch(() => {}); }, []);
  useEffect(() => {
    if (!initialProject || !data || initialTab.current) return;
    initialTab.current = true;
    const row = data.videos.find((entry) => entry.id === initialProject);
    if (row && isPublished(row)) setTab("done");
  }, [data, initialProject]);
  const uploading = data?.videos?.some((row) => row.upload?.status === "uploading");
  // 버튼을 누른 직후에는 아직 '올리는 중'이 아닐 수 있어, 1분 동안은 계속 다시 읽어 성공·실패를 바로 보여 줍니다.
  const [watchUntil, setWatchUntil] = useState(0);
  const watching = watchUntil > Date.now();
  useEffect(() => {
    if (!uploading && !watching) return;
    const timer = setInterval(() => { load(); if (watchUntil && Date.now() > watchUntil) setWatchUntil(0); }, 2500);
    return () => clearInterval(timer);
  }, [uploading, watching, watchUntil]);
  const videos = data?.videos || [];
  const counts = { todo: videos.filter((row) => !isPublished(row)).length, done: videos.filter(isPublished).length, all: videos.length };
  const shown = videos
    .filter((row) => tab === "all" || (tab === "done" ? isPublished(row) : !isPublished(row)))
    .filter((row) => !day || dayOf(row.made_at) === day)
    .sort((a, b) => sort === "title" ? (a.meta?.title || "").localeCompare(b.meta?.title || "", "ko")
      : sort === "views" ? (stats[b.id]?.views || 0) - (stats[a.id]?.views || 0)
      : sort === "old" ? a.made_at.localeCompare(b.made_at) : b.made_at.localeCompare(a.made_at));
  const current = videos.find((row) => row.id === selected);
  return <main className="plan-page upload-page">
    <div className="plan-head">
      <div><div className="project-path">작업 흐름 <Icon name="chevron" size={12} /><span>3 · 업로드</span></div>
        <h1>다 만든 영상을 올립니다</h1>
        <p className="muted">카드를 누르면 오른쪽에서 확인·수정하고 올립니다. 기본은 비공개입니다.</p></div>
    </div>
    <Connect youtube={data?.youtube} reload={load} notify={notify} />
    {error && <div className="error-inline">{error}</div>}
    <div className={`up-layout ${current ? "with-panel" : ""}`}>
      <div className="up-side"><Calendar videos={videos} picked={day} onPick={setDay} /></div>
      <section className="up-main">
        <div className="up-toolbar">
          <div className="tabs" role="tablist">{[["todo", "올릴 영상"], ["done", "올린 영상"], ["all", "전체"]].map(([key, label]) =>
            <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>{label} <small>{counts[key]}</small></button>)}</div>
          {day && <span className="up-filter">{day} <button className="icon-button" aria-label="날짜 거르기 해제" onClick={() => setDay("")}><Icon name="close" size={11} /></button></span>}
          <select className="push" value={sort} onChange={(event) => setSort(event.target.value)} aria-label="정렬">
            <option value="new">최신순</option><option value="old">오래된순</option><option value="views">조회수순</option><option value="title">제목순</option></select>
        </div>
        {!data ? <p className="muted">불러오는 중…</p> : shown.length ? <div className="up-grid">{shown.map((row) =>
          <Card key={row.id} row={row} stats={stats[row.id]} active={row.id === selected}
            onSelect={() => setSelected(row.id === selected ? "" : row.id)} onShare={() => setSharing(row)} />)}</div>
          : <p className="muted queue-empty">{day ? "이 날 만든 영상이 없습니다." : "영상이 없습니다."}</p>}
      </section>
      {current && <Panel key={current.id} row={current} youtube={data.youtube} reload={load} onOpen={onOpen} notify={notify} onClose={() => setSelected("")} onStarted={() => setWatchUntil(Date.now() + 60000)} />}
    </div>
    {sharing && <ShareVideo key={sharing.id} row={sharing} onClose={() => setSharing(null)} />}
  </main>;
}
