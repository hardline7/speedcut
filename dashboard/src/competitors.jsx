import React, { useEffect, useState } from "react";
import { api } from "./model";
import { Icon, Modal } from "./widgets";
import { CompetitorReport } from "./competitor-report";

const timeZone = "Asia/Seoul";
const date = new Intl.DateTimeFormat("ko-KR", { timeZone, month: "short", day: "numeric" });
const timestamp = new Intl.DateTimeFormat("ko-KR", { timeZone, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const number = new Intl.NumberFormat("ko-KR");
const PAGE_SIZE = 24;
const SORT_OPTIONS = [["ratio", "평소 대비"], ["views", "조회수"], ["latest", "최신"]];
const videoUrl = (id) => `https://www.youtube.com/watch?v=${id}`;
const thumbnailUrl = (id, image) => `https://i.ytimg.com/vi/${id}/${image}.jpg`;

function VideoCard({ video, queued, onEdit }) {
  const [image, setImage] = useState("oardefault");
  const published = new Date(video.published_at);
  const duration = `${Math.floor(video.seconds / 60)}:${String(video.seconds % 60).padStart(2, "0")}`;
  return <li className={`panel competitor-card${queued ? " is-queued" : ""}`}>
    <a className="competitor-thumb" href={videoUrl(video.id)} target="_blank" rel="noreferrer"
      aria-label={`${video.title} YouTube에서 보기`}>
      {image && <img src={thumbnailUrl(video.id, image)} alt="" loading="lazy" decoding="async"
        onError={() => setImage(image === "oardefault" ? "mqdefault" : "")} />}
      <span className="competitor-play"><Icon name="play" size={16} /></span>
      <span className="competitor-duration">{duration}</span>
    </a>
    <div className="competitor-card-body">
      <div className="competitor-card-meta">
        <span title={video.channel}>{video.channel}</span><time dateTime={video.published_at}>{date.format(published)}</time>
      </div>
      <h3><a href={videoUrl(video.id)} target="_blank" rel="noreferrer" title={video.title}>
        {video.title}<Icon name="external" size={12} />
      </a></h3>
      <dl className="competitor-metrics">
        <div><dt>조회수</dt><dd>{number.format(video.views)}<small>회</small></dd></div>
        <div><dt>평소 대비</dt><dd className={video.ratio >= 2 ? "above-usual" : ""}>
          {video.ratio == null ? <small className="competitor-missing" title="같은 게시 경과일의 비교 영상이 부족합니다">비교 기준 없음</small> : <>{number.format(video.ratio)}<small>배</small></>}
        </dd></div>
      </dl>
      <div className="competitor-card-actions">
        {queued && <span className="competitor-queued"><Icon name="check" size={13} />대기열에 담김</span>}
        <button type="button" className="button soft tiny" onClick={onEdit} aria-label={`${video.title} ${queued ? "소재 수정" : "내 소재로 담기"}`}>
          <Icon name={queued ? "note" : "plus"} size={14} />{queued ? "수정" : "내 소재로 담기"}
        </button>
      </div>
    </div>
  </li>;
}

export function Competitors({ queued, onQueue }) {
  const [data, setData] = useState(null);
  const [channel, setChannel] = useState("");
  const [filter, setFilter] = useState("");
  const [showAnalysis, setShowAnalysis] = useState(false);
  const [sort, setSort] = useState("ratio");
  const [visible, setVisible] = useState(PAGE_SIZE);
  const [managing, setManaging] = useState(false);
  const [editing, setEditing] = useState(null);
  const [angle, setAngle] = useState("");
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");

  async function request(label, action) {
    setPending(label);
    setError("");
    try {
      const result = await action();
      setData(result);
      return result;
    } catch (err) {
      setError(err.message);
    } finally {
      setPending("");
    }
  }

  useEffect(() => {
    request("불러오는 중", () => api("/api/competitors"));
  }, []);

  const channels = data?.channels || [];
  const selected = filter ? channels.filter((row) => row.id === filter) : channels;
  const videos = selected.flatMap((row) => row.videos.map((video) => ({ ...video, channel: row.title })));
  const latest = selected.reduce((last, row) => row.updated_at > last ? row.updated_at : last, "");
  const hasErrors = channels.some((row) => row.error);
  videos.sort((a, b) => {
    const newer = b.published_at.localeCompare(a.published_at);
    if (sort === "latest") return newer;
    if (sort === "views") return b.views - a.views || newer;
    return (b.ratio ?? -1) - (a.ratio ?? -1) || newer;
  });

  function choose(id) {
    setFilter(id);
    setShowAnalysis(Boolean(id));
    setVisible(PAGE_SIZE);
  }

  function openChannels() {
    setError("");
    setManaging(true);
  }

  async function add(event) {
    event.preventDefault();
    const result = await request("채널 등록 중", () => api("/api/competitors", { channel: channel.trim() }));
    if (result) {
      setChannel("");
      choose(result.selected_channel_id || "");
      setManaging(false);
    }
  }

  async function remove({ id, title }) {
    if (!window.confirm(`‘${title}’ 채널을 모니터링 목록에서 삭제할까요?\n수집한 채널 분석 기록이 삭제됩니다. 제작 대기열과 기존 프로젝트는 유지됩니다.`)) return;
    const result = await request("채널 삭제 중", () => api(`/api/competitors/${encodeURIComponent(id)}`, {}, { method: "DELETE" }));
    if (result && filter === id) {
      choose("");
    }
  }

  const feedback = <>
    {pending && <p className="muted competitor-feedback" role="status">{pending}…</p>}
    {error && <p className="error-inline competitor-feedback" role="alert">{error}</p>}
  </>;

  return <section className="competitor-panel" aria-label="경쟁 채널 모니터링">
    <div className="panel competitor-toolbar">
      <div className="competitor-toolbar-head">
        <div>
          <h2>영상 성과</h2>
          <p className="muted">{selected.length}개 채널 · {number.format(videos.length)}개 영상
            {latest && <> · <time dateTime={latest}>갱신 {timestamp.format(new Date(latest))}</time></>}</p>
        </div>
        <div className="competitor-toolbar-actions">
          <button type="button" className="button soft" disabled={!data?.connected || !!pending || !channels.length}
            onClick={() => request("조회수 갱신 중", () => api("/api/competitors/refresh", {}))}>
            <Icon name="replay" size={15} />지금 갱신
          </button>
          <button type="button" className="button soft" onClick={openChannels}>
            <Icon name="settings" size={15} />채널 관리
          </button>
        </div>
      </div>
      {channels.length > 0 && <>
        <div className="competitor-switcher" role="group" aria-label="경쟁 채널 전환">
          <button type="button" className="button soft tiny" aria-pressed={!filter} onClick={() => choose("")}>전체 채널</button>
          {channels.map((row) => <span className="competitor-chip" key={row.id}>
            <button type="button" className="button soft tiny" aria-pressed={filter === row.id}
              onClick={() => choose(row.id)}>{row.title}</button>
            <button type="button" className="button soft tiny channel-remove" title={`${row.title} 채널 삭제`}
              aria-label={`${row.title} 채널 삭제`} disabled={!!pending} onClick={() => remove(row)}><Icon name="close" size={14} /></button>
          </span>)}
          <button type="button" className="button soft tiny competitor-add-channel" disabled={data?.connected === false}
            onClick={openChannels}><Icon name="plus" size={14} />채널 추가</button>
        </div>
        <div className="competitor-filters">
          {filter && <div className="competitor-sort" role="group" aria-label="채널 보기">
            <button type="button" aria-pressed={showAnalysis} onClick={() => setShowAnalysis(true)}>채널 분석</button>
            <button type="button" aria-pressed={!showAnalysis} onClick={() => setShowAnalysis(false)}>영상 목록</button>
          </div>}
          {!showAnalysis && <div className="competitor-sort competitor-video-sort" role="group" aria-label="영상 정렬">
            {SORT_OPTIONS.map(([key, label]) => <button type="button" key={key} aria-pressed={sort === key}
              onClick={() => { setSort(key); setVisible(PAGE_SIZE); }}>{label}</button>)}
          </div>}
        </div>
        {!showAnalysis && <details className="competitor-method muted">
          <summary>비교 기준</summary>
          <p>채널별 최근 업로드 50개에서 3분 이하 공개 영상을 모읍니다. 평소 대비 배수는 같은 채널에서 게시 후 경과 일수가 같은 영상 3개 이상의 조회수 중앙값으로 계산합니다.</p>
        </details>}
      </>}
      {!managing && feedback}
      {hasErrors && <p className="error-inline competitor-feedback">일부 채널의 갱신에 실패했습니다. 채널 관리에서 확인할 수 있습니다.</p>}
    </div>

    {showAnalysis && filter ? <CompetitorReport key={filter} channelId={filter}
      onRefresh={() => request("불러오는 중", () => api("/api/competitors"))} /> : videos.length > 0 ? <>
      <ul className="competitor-videos">
        {videos.slice(0, visible).map((video) => <VideoCard key={video.id} video={video} queued={Boolean(queued[video.id])}
          onEdit={() => { setEditing(video); setAngle(queued[video.id] || ""); }} />)}
      </ul>
      {visible < videos.length && <button type="button" className="button soft competitor-more"
        onClick={() => setVisible((count) => count + PAGE_SIZE)}>영상 더 보기 ({visible}/{videos.length})</button>}
    </> : data && <div className="panel competitor-empty">
      <Icon name="film" size={24} />
      {!data.connected ? <>
        <b>조회수를 수집하려면 YouTube를 연결하세요.</b>
        <a className="button primary" href="/upload">YouTube 연결하기</a>
      </> : !channels.length ? <>
        <b>모니터링할 경쟁 채널을 등록하세요.</b>
        <button type="button" className="button primary" onClick={() => setManaging(true)}>
          <Icon name="plus" size={16} />채널 등록
        </button>
      </> : <b>이 채널에서 수집한 영상이 없습니다.</b>}
    </div>}

    {managing && <Modal title="경쟁 채널 관리" onClose={() => setManaging(false)}>
      <div className="competitor-dialog">
        {data?.connected === false && <p className="muted">채널을 등록하려면 <a href="/upload">YouTube를 연결하세요.</a></p>}
        <form className="competitor-add" onSubmit={add}>
          <label>채널 주소 또는 @핸들<input value={channel} onChange={(event) => setChannel(event.target.value)}
            placeholder="https://www.youtube.com/@channel" maxLength={500} required /></label>
          <button type="submit" className="button primary" disabled={!data?.connected || !channel.trim() || !!pending}>채널 등록</button>
        </form>
        {feedback}
        {channels.length > 0 && <ul className="competitor-channels">{channels.map((row) => <li key={row.id}>
          <div><a href={`https://www.youtube.com/channel/${row.id}`} target="_blank" rel="noreferrer">
            {row.title}<Icon name="external" size={13} />
          </a>
            {row.updated_at && <small className="muted">갱신 {timestamp.format(new Date(row.updated_at))}</small>}
            {row.error && <small className="error-inline">{row.error}</small>}
          </div>
          <button type="button" className="button soft tiny channel-remove" disabled={!!pending} aria-label={`${row.title} 채널 삭제`}
            onClick={() => remove(row)}>채널 삭제</button>
        </li>)}</ul>}
      </div>
    </Modal>}

    {editing && <Modal title={queued[editing.id] ? "대기열 소재 수정" : "내 소재로 담기"} onClose={() => setEditing(null)}>
      <form className="competitor-dialog competitor-angle" onSubmit={(event) => {
        event.preventDefault();
        if (!angle.trim()) return;
        onQueue(editing.id, angle.trim());
        setEditing(null);
      }}>
        <p className="competitor-angle-source"><span className="muted">{editing.channel}</span><b>{editing.title}</b></p>
        <label>우리 영상에서 다룰 질문이나 관점<textarea value={angle} onChange={(event) => setAngle(event.target.value)}
          maxLength={150} rows={3} required /></label>
        <div className="competitor-toolbar-actions">
          <button type="button" className="button soft" onClick={() => setEditing(null)}>취소</button>
          <button type="submit" className="button primary" disabled={!angle.trim()}>
            {queued[editing.id] ? "소재 수정 저장" : "대기열에 담기"}
          </button>
        </div>
      </form>
    </Modal>}
  </section>;
}
