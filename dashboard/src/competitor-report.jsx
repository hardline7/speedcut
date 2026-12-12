import React, { useEffect, useState } from "react";
import { api } from "./model";
import { Icon } from "./widgets";

const timeZone = "Asia/Seoul";
const dateLabel = new Intl.DateTimeFormat("ko-KR", { timeZone, month: "short", day: "numeric" });
const liveTime = new Intl.DateTimeFormat("ko-KR", { timeZone, month: "short", day: "numeric", weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const number = new Intl.NumberFormat("ko-KR");
const days = (iso) => dateLabel.format(new Date(`${iso}T00:00:00+09:00`));
const qty = (value, unit) => value == null ? "—" : `${number.format(value)}${unit}`;
const videoUrl = (id, comment) => `https://www.youtube.com/watch?v=${encodeURIComponent(id)}${comment ? `&lc=${encodeURIComponent(comment)}` : ""}`;

function Chart({ points, label, unit }) {
  const [activeIndex, setActiveIndex] = useState(null);
  if (!points.length) return null;
  const maximum = Math.max(1, ...points.map((point) => Math.abs(point.value)));
  const active = points[activeIndex] || points.at(-1);
  const describe = (point) => `${point.from ? `${days(point.from)}–` : ""}${days(point.date)} · ${qty(point.value, unit)}${point.videos ? ` · ${point.videos}편` : ""}`;
  return <div className="competitor-chart">
    <output aria-live="polite">{describe(active)}</output>
    <div className="competitor-chart-bars" role="group" aria-label={label}>
      {points.map((point, index) => <button key={point.date} type="button" className={active === point ? "active" : ""}
        aria-label={describe(point)} onMouseEnter={() => setActiveIndex(index)} onFocus={() => setActiveIndex(index)}
        onClick={() => setActiveIndex(index)}>
        <i className={point.value < 0 ? "negative" : ""} style={{ height: `${point.value === 0 ? 2 : Math.max(5, Math.abs(point.value) / maximum * 100)}%` }} />
      </button>)}
    </div>
    <div className="competitor-chart-labels"><span>{days(points[0].from || points[0].date)}</span><span>{days(points.at(-1).date)}</span></div>
  </div>;
}

const comparisonRows = [
  ["uploads", "공개 업로드", "편"], ["short", "3분 이하 영상", "편"], ["lives", "공개 라이브", "회"],
  ["short_views_median", "3분 이하 조회수 중앙값", "회"], ["comments_median", "영상당 댓글 중앙값", "개"],
  ["short_seconds_median", "3분 이하 길이 중앙값", "초"],
];

function Comparison({ channel, own }) {
  return <section className="panel competitor-report-box competitor-comparison">
    <h3>내 채널과 비교</h3>
    {own ? <>
      <table>
        <thead><tr><th scope="col">지표</th><th scope="col">{channel.title}</th><th scope="col">{own.title}</th></tr></thead>
        <tbody>{comparisonRows.map(([key, label, unit]) => <tr key={key}><th scope="row">{label}</th>
          <td>{qty(channel[key], unit)}</td><td>{qty(own[key], unit)}</td></tr>)}</tbody>
      </table>
      <p className="muted">조회수는 수집 시점까지 누적된 값입니다. 게시 후 경과일에 따라 달라질 수 있습니다.</p>
      {(channel.start !== own.start || channel.end !== own.end) && <p className="muted">내 채널 집계 기간은 {days(own.start)}–{days(own.end)}입니다.</p>}
      {own.partial && <p className="muted">내 채널 데이터는 최근 공개 업로드 1,000개까지 집계했습니다.</p>}
    </> : <p className="muted">내 채널의 비교 자료를 아직 수집하지 못했습니다. <a href="/upload">YouTube 연결</a>을 확인하고 분석을 갱신하세요.</p>}
  </section>;
}

function Reactions({ comments }) {
  const examples = comments.examples || [];
  const [expanded, setExpanded] = useState(false);
  return <section className="panel competitor-report-box">
    <h3>공개 댓글 반응</h3>
    {examples.length ? <>
      <p className="muted">영상 {comments.checked_videos - comments.unavailable_videos}편에서 관련도 순 댓글 {examples.length}개를 읽었습니다. 전체 댓글을 대표하는 표본은 아닙니다.</p>
      <ul className="competitor-reports-list">
        {examples.slice(0, expanded ? examples.length : 4).map((row) => <li key={row.id}>
          <p>{row.text}</p>
          <small><a href={videoUrl(row.video_id, row.id)} target="_blank" rel="noreferrer">{row.video_title}</a>
            <span className="muted"> · 좋아요 {qty(row.likes, "")} · 답글 {qty(row.replies, "")}</span></small>
        </li>)}
      </ul>
      {examples.length > 4 && <button type="button" className="button soft tiny" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>{expanded ? "댓글 접기" : `댓글 ${examples.length - 4}개 더 보기`}</button>}
    </> : <p className="muted">{comments.at ? "표본으로 표시할 공개 댓글을 찾지 못했습니다." : "댓글 표본을 수집 중입니다."}</p>}
    {comments.unavailable_videos > 0 && <p className="muted">{comments.unavailable_videos}편은 공개 댓글을 읽지 못했습니다.</p>}
  </section>;
}

function Guidance({ report, onGuide }) {
  const { experiments, guide, guide_pending: pending, guide_error: error } = report;
  return <section className="panel competitor-report-box competitor-guidance">
    <header><h3>내 채널에서 해볼 실험</h3>
      <button type="button" className="button soft tiny" onClick={onGuide} disabled={pending}>
        {pending ? "AI 가이드 작성 중…" : guide ? "AI 가이드 다시 만들기" : "댓글·제목으로 AI 가이드 만들기"}
      </button>
    </header>
    {error && <p className="error-inline" role="alert">{error}</p>}
    {guide && <>
      <p>{guide.summary}</p>
      {guide.data_at !== report.channel.at && <p className="muted">이 가이드는 직전 수집 자료를 사용했습니다.</p>}
      <ul className="competitor-experiments">
        {guide.tests.map((item, index) => <li key={index}>
          <b>{item.title}</b><p className="muted">{item.reason}</p><p>{item.action}</p><small>측정 · {item.metric}</small>
          {item.example_ids.length > 0 && <div className="competitor-example-links">{item.example_ids.map((id, i) =>
            <a key={id} href={videoUrl(id)} target="_blank" rel="noreferrer">참고 영상 {i + 1}</a>)}</div>}
        </li>)}
      </ul>
    </>}
    {experiments.length ? <ul className="competitor-experiments">
      {experiments.map((idea) => <li key={idea.title}>
        <b>{idea.title}</b>
        <p className="muted">{idea.video_id ? <a href={videoUrl(idea.video_id)} target="_blank" rel="noreferrer">{idea.evidence}</a> : idea.evidence}</p>
        <p>{idea.action}</p>
      </li>)}
    </ul> : !guide && <p className="muted">비교할 공개 영상이나 댓글이 쌓이면 실험을 제안합니다.</p>}
  </section>;
}

export function CompetitorReport({ channelId, onRefresh }) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const endpoint = `/api/competitors/${encodeURIComponent(channelId)}`;

  async function collect(signal, force = false) {
    return api(`${endpoint}/analysis${force ? "?force=true" : ""}`, {}, { signal });
  }

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    api(`${endpoint}/analysis`, undefined, { signal }).then(async (saved) => {
      if (signal.aborted) return;
      setReport(saved);
      if (!saved.ready || !saved.comments?.at || Date.now() - Date.parse(saved.comments.at) >= 24 * 60 * 60 * 1000) {
        const fresh = await collect(signal);
        if (!signal.aborted) setReport(fresh);
      }
    }).catch((err) => { if (!signal.aborted) setError(err.message); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [endpoint]);

  useEffect(() => {
    if (!report?.guide_pending) return;
    const controller = new AbortController();
    let timer;
    async function check() {
      try {
        const result = await api(`${endpoint}/analysis`, undefined, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setReport(result);
        if (result.guide_pending) timer = setTimeout(check, 3500);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err.message);
        setReport((current) => ({ ...current, guide_pending: false }));
      }
    }
    timer = setTimeout(check, 3500);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [endpoint, report?.guide_pending]);

  async function refresh() {
    setError("");
    setLoading(true);
    try {
      setReport(await collect(undefined, true));
      onRefresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function guide() {
    setError("");
    setReport((current) => ({ ...current, guide_pending: true }));
    try {
      await api(`${endpoint}/guide`, {});
    } catch (err) {
      setError(err.message);
      setReport((current) => ({ ...current, guide_pending: false }));
    }
  }

  if (!report?.ready) return <section className="panel competitor-report-box">
    {loading ? <p role="status">최근 30일 공개 데이터를 수집 중입니다…</p> : <button type="button" className="button soft" onClick={refresh}>분석 다시 불러오기</button>}
    {error && <p className="error-inline" role="alert">{error}</p>}
  </section>;

  const { channel, own, comments } = report;
  const history = channel.view_history;
  const changes = history.slice(1).map((point, index) => ({
    date: point.date, from: history[index].date, value: point.views - history[index].views,
  }));
  return <div className="competitor-report">
    <section className="panel competitor-report-box competitor-report-head">
      <header>
        <div><h3>{channel.title}</h3><p className="muted">{days(channel.start)}–{days(channel.end)} · 한국 시간 · 공개 데이터</p></div>
        <button type="button" className="button soft" disabled={loading} onClick={refresh}>
          <Icon name="replay" size={15} />{loading ? "갱신 중…" : "분석 갱신"}
        </button>
      </header>
      {error && <p className="error-inline" role="alert">{error}</p>}
      {channel.error && <p className="error-inline">마지막 갱신에 실패했습니다. 이전 집계를 표시합니다.</p>}
      {channel.partial && <p className="muted">최근 업로드 1,000개까지 집계했습니다. 기간 전체를 포함하지 못할 수 있습니다.</p>}
      <div className="competitor-report-kpis">
        {comparisonRows.slice(0, 4).map(([key, label, unit]) => <div key={key}><span>{label}</span><strong>{qty(channel[key], unit)}</strong></div>)}
      </div>
    </section>
    <div className="competitor-report-grid">
      <section className="panel competitor-report-box">
        <h3>조회수 추이</h3>
        <p className="muted">채널 전체 누적 조회수 {qty(history.at(-1)?.views, "회")}</p>
        {changes.length ? <>
          <Chart points={changes} label="관측일 사이 누적 조회수 변화" unit="회" />
          <p className="muted">수집일 사이의 조회수 차이입니다. 날짜가 여러 날에 걸친 막대는 그 기간의 합계입니다.</p>
        </> : channel.sampled_changes?.length ? <>
          <Chart points={channel.sampled_changes} label="같은 3분 이하 영상의 조회수 변화" unit="회" />
          <p className="muted">두 수집일 모두에 포함된 3분 이하 영상의 변화입니다. 막대마다 비교한 영상 수가 다를 수 있습니다.</p>
        </> : <p className="muted">관측일 {history.length}일. 수집일이 두 번 이상 쌓이면 변화를 표시합니다.</p>}
      </section>
      <section className="panel competitor-report-box">
        <h3>업로드 일정</h3>
        <Chart points={channel.upload_days.map((day) => ({ date: day.date, value: day.count }))} label="날짜별 공개 업로드 수" unit="편" />
        <p className="muted">일반 공개 영상과 3분 이하 영상의 게시일을 집계했습니다.</p>
      </section>
      <Comparison channel={channel} own={own} />
      <section className="panel competitor-report-box">
        <h3>라이브 시작 시간 <span className="muted">· {channel.lives}회</span></h3>
        {channel.live_schedule.length ? <>
          <p className="muted">공개 영상에서 확인한 실제 시작 시각입니다.</p>
          <ul className="competitor-reports-list">
            {channel.live_schedule.map((row) => <li key={row.id}>
              <time dateTime={row.live_start}>{liveTime.format(new Date(row.live_start))}</time>
              <a href={videoUrl(row.id)} target="_blank" rel="noreferrer">{row.title}</a>
            </li>)}
          </ul>
        </> : <p className="muted">기간 내 공개 영상에서 시작 시각이 확인된 라이브가 없습니다.</p>}
      </section>
    </div>
    {channel.top.length > 0 && <section className="panel competitor-report-box">
      <h3>최근 30일에 게시한 인기 영상</h3>
      <ul className="competitor-reports-list competitor-top-videos">
        {channel.top.slice(0, 5).map((row) => <li key={row.id}>
          <a href={videoUrl(row.id)} target="_blank" rel="noreferrer">{row.title}</a>
          <small className="muted">{qty(row.views, "회")}{row.ratio != null && ` · 평소 대비 ${row.ratio}배`}</small>
        </li>)}
      </ul>
    </section>}
    <Guidance report={report} onGuide={guide} />
    <Reactions comments={comments} />
  </div>;
}
