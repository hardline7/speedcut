import React, { useEffect, useState } from "react";
import { api } from "./model";
import { Icon, Modal } from "./widgets";
import { FilmOptions, useFilmOptions } from "./film-options";
import { Competitors } from "./competitors";

// 파이프라인 첫 단계: 기획. 선택한 AI가 주제별 아이템을 찾고, 고른 것을 한 번에 제작 대기열로 넘깁니다.
const FALLBACK = { it: "IT", finance: "금융", life: "생활" };
const INPUT_SOURCES = { search: "주제별 소재", competitors: "경쟁 채널" };
const STATUS = {
  RUNNING: ["제작 중", "live"], DONE: ["완료", "done"], WAITING_HUMAN_REVIEW: ["확인 대기", "wait"],
  WAITING_CLAUDE: ["작성 대기", "wait"], BLOCKED: ["중단", "stop"],
};
const since = (at) => {
  if (!at) return "";
  const minutes = Math.round((Date.now() - new Date(at).getTime()) / 60000);
  return minutes < 1 ? "방금" : minutes < 60 ? `${minutes}분 전` : minutes < 1440 ? `${Math.round(minutes / 60)}시간 전` : new Date(at).toLocaleDateString("ko-KR");
};

// 서버(ideas.format_of / seconds_of)와 같은 규칙: 금융·생활의 보도성 아이템은 토막 뉴스
const isNews = (category, item) => item.format ? item.format === "news" : category !== "it" && item.kind === "이슈";
const lengthOf = (category, item) => item.seconds || (isNews(category, item) ? 40 : 60);

const SEARCH_MODELS = { grok: "Grok", claude: "Claude", codex: "Codex", gemini: "Gemini" };
const modelOptions = Object.entries(SEARCH_MODELS).map(([key, label]) => <option key={key} value={key}>{label}</option>);

const SITES = { "reddit.com": "레딧", "news.ycombinator.com": "해커뉴스", "threads.com": "스레드", "instagram.com": "인스타그램" };

function siteHost(text) {
  const value = text.trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  if (!value || /[\s\\/@?#:%]/.test(value)) return "";
  try {
    const host = new URL("https://" + value).hostname.replace(/^www\./, "");
    if (!/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})$/.test(host) ||
        /\.(localhost|internal|local|test|invalid|onion|lan)$/.test(host)) return "";
    return ({ "threads.net": "threads.com", "old.reddit.com": "reddit.com", "m.instagram.com": "instagram.com" })[host] || host;
  } catch { return ""; }
}

function SearchSkill({ data, onInstalled }) {
  const [ready, setReady] = useState(data.search_skill);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const install = async () => {
    setBusy(true); setError("");
    try {
      const result = await api("/api/ideas/search-skill", {});
      setReady(result.installed);
      if (result.installed) onInstalled();
    }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  return <div className="topic-skill">
    <div><strong>검색 스킬 · last30days</strong>
      {ready ? <span>설치됨</span> : <button type="button" className="button soft tiny" disabled={busy} onClick={install}>{busy ? "설치 중" : "설치"}</button>}
    </div>
    <small className="muted">{ready ? "스킬에서 글을 찾지 못하면 선택한 AI가 공개 글을 검색합니다." : "설치 전에는 선택한 AI가 공개 글을 검색합니다."}
      {!data.social_api && " 스레드와 인스타그램은 공개 검색에 노출된 글만 가져옵니다."}</small>
    {error && <p role="alert">{error}</p>}
  </div>;
}

function Topics({ data, close, save, saving, error, reload }) {
  const [rows, setRows] = useState(() => data.config.topics.map(t => ({ ...t, key: t.id, sites: t.sites || [], input: "" })));
  const [model, setModel] = useState(data.config.model);
  const [first, setFirst] = useState(data.start);
  const update = (i, fields) => setRows(prev => prev.map((row, n) => n === i ? { ...row, ...fields } : row));
  const names = rows.map(row => row.label.trim().replace(/\s+/g, " ").toLowerCase());
  const duplicate = names.length !== new Set(names).size;
  const invalid = row => row.input.trim() && (!siteHost(row.input) || (row.sites.length >= 10 && !row.sites.includes(siteHost(row.input))));
  const sitesWithInput = row => [...new Set([...row.sites, siteHost(row.input)].filter(Boolean))];
  const submit = e => {
    e.preventDefault();
    if (rows.some(invalid)) return;
    const topics = rows.map(row => ({ id: row.id, label: row.label, scope: row.scope, model: row.model, sites: sitesWithInput(row) }));
    const index = rows.findIndex(row => row.key === first);
    save({ model, topics, first: index >= 0 ? index : first }, data.revision);
  };
  return <Modal title="기획 설정" large onClose={close}>
    <form className="new-form topic-form" onSubmit={submit}>
      <div className="topic-defaults">
        <label>기본 검색 AI<select value={model} disabled={saving} onChange={e => setModel(e.target.value)}>{modelOptions}</select></label>
        <label>기획 첫 화면<select value={first} disabled={saving} onChange={e => setFirst(e.target.value)}>
          <option value="search">주제별 소재</option>
          {rows.map((row, i) => <option key={row.key} value={row.key}>{row.label || `새 주제 ${i + 1}`} 먼저</option>)}
          <option value="competitors">경쟁 채널</option>
        </select></label>
      </div>
      <div className="topic-heading"><b>주제 관리</b><small className="muted">첫 화면은 내 계정에만 적용됩니다. 검색 설정은 스튜디오에서 함께 사용합니다.</small></div>
      <p className="muted">일반 웹 검색에 추가할 사이트를 고르세요. 키워드를 비우면 주제 이름으로 검색합니다.</p>
      {rows.map((row, i) => <fieldset key={row.key} disabled={saving || data.searching.includes(row.id)}>
        <label>주제 이름<input value={row.label} required maxLength={40} placeholder="예: 원예"
          onChange={e => update(i, { label: e.target.value })} /></label>
        <label>검색 키워드 · 범위<input value={row.scope} maxLength={300} placeholder="예: AI 에이전트"
          onChange={e => update(i, { scope: e.target.value })} /></label>
        <label>검색 AI<select value={row.model || ""} onChange={e => update(i, { model: e.target.value || null })}>
          <option value="">기본 · {SEARCH_MODELS[model]}</option>{modelOptions}
        </select></label>
        <button type="button" className="button soft topic-delete" aria-label={`${row.label || i + 1} 주제 삭제`}
          onClick={() => { if (first === row.key) setFirst("search"); setRows(prev => prev.filter((_, n) => n !== i)); }}>삭제</button>
        <div className="topic-sites" role="group" aria-label={`${row.label} 추가 검색 사이트`}>
          <span>추가 사이트</span>
          {[...new Set([...Object.keys(SITES), ...row.sites])].map(site => {
            const on = row.sites.includes(site);
            return <button type="button" key={site} aria-pressed={on} title={site} disabled={!on && row.sites.length >= 10}
              onClick={() => update(i, { sites: on ? row.sites.filter(s => s !== site) : [...row.sites, site] })}>
              {on && "✓ "}{SITES[site] || site}{!SITES[site] && " ×"}</button>;
          })}
          <div className="topic-domain">
            <input value={row.input} placeholder="예: news.hada.io" maxLength={261} aria-label={`${row.label} 사이트 주소`}
              onChange={e => update(i, { input: e.target.value })} aria-invalid={!!invalid(row)}
              onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); if (!invalid(row)) update(i, { sites: sitesWithInput(row), input: "" }); } }} />
            <button className="button soft" type="button" disabled={!row.input.trim() || !!invalid(row)}
              onClick={() => update(i, { sites: sitesWithInput(row), input: "" })}>추가</button>
          </div>
          {invalid(row) && <small className="error-inline" role="alert">{row.sites.length >= 10 ? "주제별로 최대 10개까지 추가할 수 있습니다." : "사이트 주소는 도메인만 입력하세요."}</small>}
        </div>
      </fieldset>)}
      <button type="button" className="button soft" disabled={saving}
        onClick={() => setRows(prev => [...prev, { key: crypto.randomUUID(), label: "", scope: "", model: null, sites: [], input: "" }])}>＋ 주제 추가</button>
      <SearchSkill data={data} onInstalled={reload} />
      {data.config.topics.some(t => !rows.some(r => r.id === t.id)) &&
        <span role="status">저장하면 삭제한 주제의 소재가 목록에서 사라집니다. 이미 만든 영상은 유지됩니다.</span>}
      {(error || duplicate) && <span className="error-inline" role="alert">{error || "주제 이름이 중복됩니다."}</span>}
      <div className="form-actions">
        <button type="button" className="button soft" onClick={close}>취소</button>
        <button className="button primary" disabled={saving || duplicate || names.includes("") || rows.some(invalid)}>변경 사항 저장</button>
      </div>
    </form>
  </Modal>;
}

function SiteResults({ results }) {
  if (!results?.length) return null;
  return <details className="topic-results">
    <summary>추가 사이트 {results.length}곳 · 후보 {results.reduce((n, r) => n + r.posts.length, 0)}건</summary>
    {results.map(({site, posts, failed, pending}) => <section key={site}>
      <b>{SITES[site] || site}</b> · {pending ? "검색 중" : failed ? "검색 중단" : posts.length ? `${posts.length}건` : "공개 글을 찾지 못했습니다"}
      {posts.map(post => <a key={post.url} href={post.url} target="_blank" rel="noreferrer noopener">{post.title}</a>)}
    </section>)}
  </details>;
}

function IdeaCard({ item, category, picked, onToggle, fresh }) {
  const news = isNews(category, item);
  return <label className={`idea-card ${picked ? "selected" : ""}`}>
    <div className="idea-top"><input type="checkbox" checked={picked} onChange={(event) => onToggle(event.target.checked)} />
      <span className={`idea-kind ${item.kind === "이슈" ? "hot" : ""}`}>{item.kind}</span>{fresh && <span className="idea-new">NEW</span>}<b>{item.title}</b></div>
    <div className="idea-meta">{news && <span className="idea-news">토막 뉴스</span>}<span>{item.seconds ? `AI 추천 ${item.seconds}초` : `${lengthOf(category, item)}초`}</span></div>
    <ol>{item.summary.map((line, index) => <li key={index}>{line}</li>)}</ol>
    <div className="idea-links">
      {item.reference && <a href={item.reference.url} target="_blank" rel="noreferrer noopener" title={item.reference.title}>
        <Icon name="play" size={10} />{item.reference.title || "참고 영상"}</a>}
      {item.sources.map((url, index) => <a key={index} href={url} target="_blank" rel="noreferrer noopener" title={url}>출처 {index + 1}</a>)}
    </div>
  </label>;
}

export function PlanPage({ projects, onOpen, onGenerated, refreshProjects }) {
  const [data, setData] = useState(null);
  const [picked, setPicked] = useState([]);   // 고른 순서대로 "카테고리:id"
  const [current, setSource] = useState(null);
  const [editing, setEditing] = useState(null);
  const [saving, setSaving] = useState(false);
  const [angles, setAngles] = useState({});
  const film = useFilmOptions();
  const settings = film.options || {};
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [queued, setQueued] = useState(0);
  const load = () => api("/api/ideas").then(setData).catch((err) => setError(err.message));
  useEffect(() => {
    load();
  }, []);
  const busy = !!(data?.searching?.length || data?.generating);
  useEffect(() => {   // 찾는 중이거나 만드는 중이면 목록과 대기열을 계속 새로 읽습니다.
    if (!busy) return;
    const timer = setInterval(() => { load(); if (data?.generating) refreshProjects(); }, data?.searching?.length ? 2500 : 6000);
    return () => clearInterval(timer);
  }, [busy, data?.searching?.length, data?.generating, refreshProjects]);

  const saveTopics = async (config, revision) => {
    setSaving(true);
    setError("");
    try {
      const next = await api("/api/ideas/topics", { ...config, revision }, { method: "PUT" });
      setData(next);
      if (next.start !== data.start) setSource(null);
      setPicked(prev => prev.filter(name => name.startsWith("competitor:") || Object.hasOwn(next.categories, name.split(":")[0])));
      setEditing(null);
    } catch (err) { setError(err.message); }
    finally { setSaving(false); }
  };
  const categories = data?.categories || FALLBACK;
  const first = data?.start || "search";
  const source = current || (Object.hasOwn(INPUT_SOURCES, first) ? first : "search");
  const columns = Object.entries(categories).sort(([a], [b]) => Number(b === first) - Number(a === first));
  // 찾는 중이면 새로 찾은 것을 위에, 기존 목록을 아래에 붙여 보여 줍니다(리셋하지 않고 쌓임).
  const rowsOf = (category) => {
    const list = data?.lists?.[category];
    const fresh = list?.draft?.items || [];
    const seen = new Set(fresh.map((row) => row.id));
    return [...fresh, ...(list?.items || []).filter((row) => !seen.has(row.id))];
  };
  const isFresh = (category, item) => { const list = data?.lists?.[category]; return !!(list?.draft?.items || []).find((row) => row.id === item.id) || (list?.new || []).includes(item.id); };
  const categoryLabel = (key) => key === "competitor" ? INPUT_SOURCES.competitors : key === "article" ? "뉴스 기사" : categories[key] || "";
  const find = (key) => {
    const [category, id] = key.split(":");
    if (category === "competitor") return angles[id] && { title: angles[id] };
    return rowsOf(category).find((row) => row.id === id);
  };
  const chosen = picked.filter(find);
  const toggle = (key, on) => setPicked((old) => on ? [...old.filter((row) => row !== key), key] : old.filter((row) => row !== key));
  const discover = async (category) => {
    setError("");
    try { await api(`/api/ideas/${category}/discover`, {}); await load(); } catch (err) { setError(err.message); }
  };
  const generate = async () => {
    setSending(true); setError("");
    try {
      const items = chosen.map((key) => {
        const [category, id] = key.split(":");
        if (category === "competitor") return { category, id, angle: angles[id] };
        return { category, id };
      });
      const result = await api("/api/ideas/generate", { items, settings });
      film.change("style", "auto");
      setPicked([]); setSending(false); setQueued(result.projects.length); load();
      onGenerated(result);
    } catch (err) { setError(err.message); setSending(false); }
  };
  const fromPlan = projects.filter((row) => row.idea);
  const made = [...fromPlan.filter((row) => row.status === "RUNNING"),
    ...fromPlan.filter((row) => row.queued).reverse(),
    ...fromPlan.filter((row) => row.status !== "RUNNING" && !row.queued).slice(0, 12)];

  return <main className="plan-page">
    <div className="plan-head">
      <div><div className="project-path">작업 흐름 <Icon name="chevron" size={12} /><span>1 · 기획</span></div>
        <h1>{source === "competitors" ? "경쟁 채널 모니터링" : "무엇을 만들까요?"}</h1>
        <div className="competitor-tabs" role="group" aria-label="소재 찾기 방식">
          {Object.entries(INPUT_SOURCES).map(([key, label]) => <button key={key}
            aria-pressed={source === key} className={`button ${source === key ? "primary" : "soft"}`}
            onClick={() => setSource(key)}>{label}</button>)}
          <button className="button soft" disabled={!data?.config || saving} onClick={() => { setError(""); setEditing(data); }}>
            <Icon name="settings" size={15} />설정</button>
        </div></div>
      <div className="plan-controls">
      {source === "search" && <button className="button soft" disabled={!data || saving || Object.keys(categories).every((key) => data.searching?.includes(key))}
        onClick={() => Object.keys(categories).filter((key) => !data?.searching?.includes(key)).forEach(discover)}>
        <Icon name="search" size={15} />모든 주제 더 찾기</button>}
      </div>
    </div>

    {editing && <Topics data={editing} reload={load} close={() => { setEditing(null); setError(""); }} error={error} saving={saving} save={saveTopics} />}
    {!editing && error && <div role="alert" className="error-inline">{error}</div>}
    <div className={`plan-body${source === "competitors" ? " plan-competitor-body" : ""}`}>
      {source === "competitors" ? <Competitors queued={Object.fromEntries(chosen.filter((key) => key.startsWith("competitor:"))
        .map((key) => { const id = key.split(":")[1]; return [id, angles[id]]; }))}
        onQueue={(id, angle) => {
          setAngles((old) => ({ ...old, [id]: angle }));
          const key = `competitor:${id}`;
          setPicked((old) => old.includes(key) ? old : [...old, key]);
        }} /> : <div className="plan-columns">
        {!columns.length && <div className="panel plan-empty"><p>검색할 주제를 추가하세요.</p>
          <button className="button primary" onClick={() => setEditing(data)}>주제 관리</button></div>}
        {columns.map(([key, label]) => {
          const list = data?.lists?.[key];
          const searching = data?.searching?.includes(key);
          const draft = searching ? list?.draft : null;
          const model = draft?.model || data?.config?.topics.find(t => t.id === key)?.model || data?.config?.model || "grok";
          const items = rowsOf(key);
          const count = chosen.filter((name) => name.startsWith(`${key}:`)).length;
          return <section className="panel plan-column" key={key}>
            <div className="plan-column-head">
              <h2>{label}{count > 0 && <em>{count}</em>}</h2>
              <small className="muted">{SEARCH_MODELS[model]} · {searching ? `찾는 중 · 새로 ${draft?.items?.length || 0}/10 · 전체 ${items.length}개` : list?.at ? `${items.length}개 · ${since(list.at)} 더함` : "아직 없음"}</small>
              <button className="button soft tiny push" disabled={searching || !data || saving} onClick={() => discover(key)}>
                {searching ? "찾는 중" : items.length ? "더 찾기" : "아이템 찾기"}</button>
            </div>
            <SiteResults results={(searching ? draft : list)?.site_results} />
            {searching && <div className="plan-live">
              <div className="plan-meter"><i style={{ width: `${Math.max(4, (draft?.items?.length || 0) * 10)}%` }} /></div>
              <p><i className="plan-spinner small" /><span title={draft?.activity}>{draft?.activity || `${SEARCH_MODELS[model]} 검색 중`}</span></p>
              <small className="muted">{model === "grok" ? `검색 ${draft?.searches || 0}번` : "웹 검색"}{draft?.started ? ` · ${since(draft.started)} 시작` : ""} · 찾는 대로 아래에 하나씩 올라옵니다</small>
            </div>}
            {!searching && list?.search_notice && <div className="plan-live" role="status"><p>{list.search_notice}</p></div>}
            <div className="plan-list">
              {!data && <p className="muted plan-empty">불러오는 중…</p>}
              {data && !items.length && <div className="plan-empty">
                {searching ? <><i className="plan-spinner" /><p>{SEARCH_MODELS[model]}에서 웹을 검색하고 있습니다.<br />첫 아이템이 확인되면 바로 여기에 나타납니다.</p></> :
                  <><p>아직 찾은 아이템이 없습니다.</p><button className="button primary" disabled={saving} onClick={() => discover(key)}><Icon name="search" size={15} />{label} 아이템 찾기</button></>}
              </div>}
              {items.map((item) => {
                const name = `${key}:${item.id}`;
                return <IdeaCard key={item.id} item={item} category={key} fresh={isFresh(key, item)} picked={chosen.includes(name)} onToggle={(on) => toggle(name, on)} />;
              })}
            </div>
          </section>;
        })}
      </div>}

      <aside className="plan-side">
        <section className="panel plan-queue">
          <div className="section-head"><h2>제작 대기열</h2><span className="micro">{chosen.length} ITEMS</span></div>
          {chosen.length ? <ol className="queue-list">{chosen.map((key, index) => {
            const item = find(key);
            const category = key.split(":")[0];
            const longform = settings.seconds > 180;
            const news = !longform && isNews(category, item);
            const detail = [categoryLabel(category), longform ? "롱폼" : news ? "토막 뉴스" : "설명",
              longform ? `${settings.seconds / 60}분` : settings.seconds === "auto" ? `${lengthOf(category, item)}초` : null,
              settings.voice === "auto" && news && settings.engine === "elevenlabs" ? "Jisoo" : null, settings.agent === "codex" ? "Codex" : null].filter(Boolean).join(" · ");
            return <li key={key}><span className="step-number">{index + 1}</span>
              <span className="queue-title"><small>{detail}</small>{item.title}</span>
              <button className="icon-button" aria-label="대기열에서 빼기" onClick={() => toggle(key, false)}><Icon name="close" size={13} /></button></li>;
          })}</ol> : <p className="muted queue-empty">왼쪽에서 만들 아이템을 고르세요.</p>}

          <div className="film-options-head"><b>제작 옵션</b></div>
          <FilmOptions film={film} batch />

          <button className="button primary plan-generate" disabled={!chosen.length || sending || !film.options} onClick={generate}>
            <Icon name="play" size={15} />{sending ? "대기열에 추가 중…" : `선택한 ${chosen.length}개 대기열에 추가`}</button>
          {queued > 0 && <small role="status" className="muted">{queued}개를 제작 대기열에 추가했습니다.</small>}
          <small className="muted">앞선 작업이 끝나면 추가한 순서대로 자동 시작합니다. 화면을 닫아도 계속 제작합니다.</small>
        </section>

        <section className="panel plan-made">
          <div className="section-head"><h2>기획에서 넘긴 영상</h2><span className="micro">2 · 제작</span></div>
          {made.length ? <ul>{made.map((row) => {
            const [label, tone] = row.queued ? ["제작 대기", "wait"] : STATUS[row.status] || ["대기", ""];
            return <li key={row.id}><button onClick={() => onOpen(row.id)}>
              <span className="queue-title"><small>{row.idea.category_label || categoryLabel(row.idea.category) || "이전 주제"}</small>{row.title}</span>
              <span className={`plan-status ${tone}`}>{label}</span></button></li>;
          })}</ul> : <p className="muted queue-empty">아직 없습니다.</p>}
        </section>
      </aside>
    </div>
  </main>;
}
