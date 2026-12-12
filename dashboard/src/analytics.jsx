import React, { useEffect, useState } from "react";
import { api } from "./model";
import { Icon } from "./widgets";

// 4 · 분석: 매일 자정에 모은 채널 수치와 AI 인사이트 보고서(참고용, 기획에 자동 반영하지 않음)
const num = (n) => n == null ? "—" : Number(n).toLocaleString();
const pct = (n) => n == null ? "—" : `${Number(n).toFixed(1)}%`;
const FORMAT = { news: "토막 뉴스", explainer: "설명" };
const MODEL = { claude: "Claude", codex: "Codex" };

function Bars({ rows }) {
  if (!rows?.length) return <p className="muted an-empty">일별 조회수는 애널리틱스 연결 뒤 하루 이틀 지나면 보입니다.</p>;
  const top = Math.max(1, ...rows.map((row) => row.views || 0));
  return <div className="an-bars">{rows.slice(-28).map((row) => <div key={row.day} className="an-bar" title={`${row.day} · 조회수 ${num(row.views)}`}>
    <i style={{ height: `${Math.max(2, (row.views || 0) / top * 100)}%` }} /><small>{row.day.slice(8)}</small></div>)}</div>;
}

function Groups({ videos }) {
  const by = (pick) => {
    const groups = {};
    videos.forEach((row) => { const key = pick(row) || "기타"; (groups[key] ||= []).push(row); });
    return Object.entries(groups).map(([key, rows]) => {
      const retention = rows.map((row) => row.analytics?.averageViewPercentage).filter((value) => value != null);
      return { key, count: rows.length, views: Math.round(rows.reduce((sum, row) => sum + (row.views || 0), 0) / rows.length),
        retention: retention.length ? retention.reduce((a, b) => a + b, 0) / retention.length : null };
    }).sort((a, b) => b.views - a.views);
  };
  const blocks = [["카테고리", by((row) => row.category)], ["형식", by((row) => FORMAT[row.format] || row.format)], ["생성 모델", by((row) => MODEL[row.agent] || row.agent)]];
  return <div className="an-groups">{blocks.map(([label, rows]) => <section key={label} className="panel an-group">
    <h3>{label}별 평균</h3>
    <table><thead><tr><th /><th>영상</th><th>평균 조회</th><th>유지율</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.key}><td>{row.key}</td><td>{row.count}</td><td>{num(row.views)}</td><td>{pct(row.retention)}</td></tr>)}</tbody></table>
  </section>)}</div>;
}

function Report({ reports }) {
  const [index, setIndex] = useState(0);
  const report = reports[index];
  if (!report) return <section className="panel an-report"><h2>AI 인사이트</h2><p className="muted">아직 보고서가 없습니다. 자정에 자동으로 쓰거나, 위의 '지금 분석'을 누르면 바로 씁니다.</p></section>;
  const list = (title, rows) => rows?.length ? <div><h3>{title}</h3><ul>{rows.map((row, i) => <li key={i}>{row}</li>)}</ul></div> : null;
  return <section className="panel an-report">
    <div className="section-head"><h2>AI 인사이트</h2>
      <select className="push" value={index} onChange={(event) => setIndex(Number(event.target.value))}>
        {reports.map((row, i) => <option key={row.date} value={i}>{row.date}</option>)}</select></div>
    {report.headline && <p className="an-headline">💡 {report.headline}</p>}
    {report.summary && <p className="an-summary">{report.summary}</p>}
    {list("잘 된 점", report.wins)}{list("아쉬운 점", report.losses)}{list("패턴·가설", report.patterns)}
    {list("댓글에서 읽힌 것", report.comments)}{list("다음에 해 볼 것", report.next_actions)}{list("다음 소재 아이디어", report.topic_ideas)}
    <small className="muted">참고용 보고서입니다. 기획(소재 찾기)에는 자동으로 반영하지 않습니다.</small>
  </section>;
}

export function AnalyticsPage({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [sort, setSort] = useState("views");
  const [open, setOpen] = useState("");
  const load = () => api("/api/analytics").then(setData).catch((err) => setError(err.message));
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!data?.running) return;
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [data?.running]);
  const refresh = async () => {
    setError("");
    try { await api("/api/analytics/refresh", {}); notify("채널 수치를 모으고 AI 보고서를 씁니다. 1~2분 걸립니다."); load(); }
    catch (err) { setError(err.message); }
  };
  const latest = data?.latest;
  const videos = latest?.videos || [];
  const series = data?.series || [];
  const prev = series.length > 1 ? series[series.length - 2] : null;
  const retention = videos.map((row) => row.analytics?.averageViewPercentage).filter((value) => value != null);
  const best = [...videos].sort((a, b) => (b.views || 0) - (a.views || 0))[0];
  const key = (row) => sort === "retention" ? (row.analytics?.averageViewPercentage ?? -1) : sort === "likes" ? (row.likes || 0) / Math.max(1, row.views || 0)
    : sort === "comments" ? row.comments || 0 : sort === "date" ? Date.parse(row.uploaded_at || 0) : row.views || 0;
  const rows = [...videos].sort((a, b) => key(b) - key(a));
  return <main className="plan-page analytics-page">
    <div className="plan-head">
      <div><div className="project-path">작업 흐름 <Icon name="chevron" size={12} /><span>4 · 분석</span></div>
        <h1>채널 분석</h1>
        <p className="muted">매일 0시 5분에 올린 영상의 반응을 모으고 AI가 인사이트를 씁니다. 요약은 텔레그램으로도 갑니다.{latest ? ` 마지막 수집 ${new Date(latest.at).toLocaleString("ko-KR")}` : ""}</p></div>
      <button className="button primary" disabled={!data || data.running} onClick={refresh}><Icon name="replay" size={15} />{data?.running ? "분석 중…" : "지금 분석"}</button>
    </div>
    {error && <div className="error-inline">{error}</div>}
    {data?.youtube?.connected && !data.youtube.can_analyze && <section className="panel an-notice">
      시청 유지율·평균 시청 시간을 보려면 채널을 한 번 다시 연결해 애널리틱스 권한을 주세요. <a className="button soft tiny" href="/api/youtube/login">애널리틱스 권한 받기</a></section>}
    {!latest ? <section className="panel an-empty-box">{data ? "아직 모은 데이터가 없습니다. '지금 분석'을 누르면 바로 모읍니다." : "불러오는 중…"}</section> : <>
      <div className="an-kpis">
        <div className="panel an-kpi"><small>구독자</small><b>{num(latest.channel.subscribers)}</b>{prev && <em>{(latest.channel.subscribers - prev.subscribers) >= 0 ? "+" : ""}{num(latest.channel.subscribers - prev.subscribers)}</em>}</div>
        <div className="panel an-kpi"><small>총 조회수</small><b>{num(latest.channel.views)}</b>{prev && <em>+{num(latest.channel.views - prev.views)}</em>}</div>
        <div className="panel an-kpi"><small>분석한 영상</small><b>{videos.length}</b></div>
        <div className="panel an-kpi"><small>평균 시청 유지율</small><b>{retention.length ? pct(retention.reduce((a, b) => a + b, 0) / retention.length) : "—"}</b></div>
        <div className="panel an-kpi wide"><small>최고 영상</small><b className="an-best">{best?.title}</b><em>{num(best?.views)}회</em></div>
      </div>
      <div className="an-layout">
        <div className="an-main">
          <section className="panel an-chart"><h2>일별 조회수 (최근 28일)</h2><Bars rows={latest.daily} /></section>
          <Groups videos={videos} />
          <section className="panel an-table">
            <div className="section-head"><h2>영상별 반응</h2>
              <select className="push" value={sort} onChange={(event) => setSort(event.target.value)}>
                <option value="views">조회수순</option><option value="retention">유지율순</option><option value="likes">좋아요율순</option>
                <option value="comments">댓글순</option><option value="date">최근 올린 순</option></select></div>
            <table><thead><tr><th>영상</th><th>카테고리</th><th>형식</th><th>모델</th><th>조회</th><th>좋아요율</th><th>댓글</th><th>유지율</th><th>평균 시청</th></tr></thead>
              <tbody>{rows.map((row) => <React.Fragment key={row.video_id}>
                <tr className={open === row.video_id ? "open" : ""} onClick={() => setOpen(open === row.video_id ? "" : row.video_id)}>
                  <td className="an-title"><a href={row.url} target="_blank" rel="noreferrer noopener" onClick={(event) => event.stopPropagation()}>{row.title}</a></td>
                  <td>{row.category}</td><td>{FORMAT[row.format] || row.format}</td><td>{MODEL[row.agent] || row.agent}</td>
                  <td>{num(row.views)}</td><td>{row.views ? pct((row.likes || 0) / row.views * 100) : "—"}</td><td>{num(row.comments)}</td>
                  <td>{pct(row.analytics?.averageViewPercentage)}</td><td>{row.analytics?.averageViewDuration != null ? `${row.analytics.averageViewDuration}초` : "—"}</td>
                </tr>
                {open === row.video_id && <tr className="an-comments"><td colSpan={9}>{row.top_comments?.length
                  ? <ul>{row.top_comments.map((comment, i) => <li key={i}><span>{comment.text}</span><small>♥ {comment.likes}{comment.replies ? ` · 답글 ${comment.replies}` : ""}</small></li>)}</ul>
                  : <span className="muted">댓글이 아직 없습니다.</span>}</td></tr>}
              </React.Fragment>)}</tbody></table>
            <small className="muted">줄을 누르면 그 영상의 인기 댓글이 보입니다.</small>
          </section>
        </div>
        <Report reports={data.reports || []} />
      </div>
    </>}
  </main>;
}
