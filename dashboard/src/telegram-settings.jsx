import React, { useEffect, useState } from "react";
import { api } from "./model";

const commands = [
  ["/short 달이 커 보이는 이유", "세로 쇼츠 제작"],
  ["/long 10 달 탐사의 역사", "10분 분량의 가로 영상 제작"],
  ["/find", "기획 소재 찾기"],
  ["/status", "진행 상황 확인"],
  ["/projects", "최근 프로젝트와 ID 확인"],
  ["/next ID", "검토한 단계 승인"],
  ["/stop ID", "제작 중단"],
  ["/resume ID", "제작 재개"],
  ["/upload ID", "YouTube 공개 전 확인"],
];

export function TelegramSettings() {
  const [info, setInfo] = useState(null);
  const [token, setToken] = useState("");
  const [daily, setDaily] = useState(false);
  const [pending, setPending] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const refresh = () => api("/api/telegram").then(setInfo);
  useEffect(() => { refresh().catch(err => setError(err.message)); }, []);
  async function act(task) {
    setBusy(true); setMessage(""); setError("");
    try { await task(); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  function link(event) {
    event.preventDefault();
    act(async () => {
      const data = await api("/api/telegram/link", { token: token.trim(), daily });
      setToken(""); setPending(data);
    });
  }
  function verify() {
    act(async () => {
      const data = await api("/api/telegram/confirm", { code: pending.code });
      if (!data.connected) { setMessage("아직 시작 메시지가 없습니다. 아래 링크에서 시작을 누른 뒤 다시 확인하세요."); return; }
      setPending(null); await refresh(); setMessage("연결했습니다. 텔레그램에서 /help 를 입력해 보세요.");
    });
  }
  return <section className="mcp-settings telegram-settings" aria-label="텔레그램 봇 연결">
    <div className="telegram-head"><h3>텔레그램 봇</h3>
      {info && <span className={info.connected && !info.disabled ? "online" : "muted"}>
        {info.disabled ? "사용 중지" : info.connected ? "1:1 연결됨" : "연결 전"}</span>}
    </div>
    <p>연결한 본인과 봇의 1:1 채팅에서만 알림을 받고 제작과 업로드를 지시할 수 있습니다.</p>
    {info?.disabled && <p className="error-inline">서버에서 텔레그램 사용을 꺼 두었습니다.</p>}
    {info?.connected ? <>
      <div className="telegram-head"><a href={`https://t.me/${info.username}`} target="_blank" rel="noreferrer">@{info.username}</a>
        <button className="button soft" disabled={busy || info.disabled} onClick={() => act(async () => {
          await api("/api/telegram/test", {}); setMessage("개인 채팅에 테스트 메시지를 보냈습니다.");
        })}>테스트 보내기</button>
        <button className="button soft" disabled={busy} onClick={() => {
          if (window.confirm("저장한 봇 토큰을 삭제하고 알림과 명령 수신을 중단할까요?")) act(async () => {
            await api("/api/telegram/disconnect", {}); await refresh(); setMessage("연결을 해제했습니다.");
          });
        }}>연결 해제</button>
      </div>
      <small className="muted">매일 자동 소재 검색과 채널 분석 {info.daily ? "켜짐" : "꺼짐"}</small>
    </> : info && !info.disabled && (pending ? <div className="telegram-box">
      <b>5분 안에 본인 계정을 확인하세요.</b>
      <p>아래 링크에서 <b>시작</b>을 누르고 이 화면으로 돌아오세요. 이 링크는 다른 사람에게 보내지 마세요.</p>
      <div className="telegram-head">
        <a className="button soft" href={pending.link} rel="noreferrer" target="_blank">1. 텔레그램 열기 ↗</a>
        <button className="button primary" disabled={busy} onClick={verify}>2. 연결 확인</button>
        <button className="button soft" disabled={busy} onClick={() => { setPending(null); setMessage(""); setError(""); }}>다시 설정</button>
      </div>
    </div> : <form className="telegram-box" onSubmit={link}>
      {info.saved && <b>저장된 봇으로 바로 연결할 수 있습니다.</b>}
      <details open={!info.saved}>
      <summary>{info.saved ? "다른 봇으로 연결하기" : "새 봇 만들기"}</summary>
      <p><a href="https://t.me/BotFather" target="_blank" rel="noreferrer">BotFather 열기 ↗</a>에서 <code>/newbot</code>을 입력하고 SpeedCut 전용 봇을 만드세요.</p>
      <label>봇 토큰{info.saved ? " (다른 봇을 쓸 때만 입력)" : ""}
        <input type="password" autoComplete="off" spellCheck={false} required={!info.saved}
          placeholder="BotFather가 발급한 토큰 붙여넣기" value={token} onChange={e => setToken(e.target.value)} /></label>
      </details>
      <label className="telegram-daily"><input type="checkbox" checked={daily} onChange={e => setDaily(e.target.checked)} />
        매일 소재 검색과 채널 분석 실행 (AI 사용량 차감)</label>
      <button className="button primary" disabled={busy}>{busy ? "봇 확인 중…" : "1:1 연결 링크 만들기"}</button>
    </form>)}
    {error && <p role="alert" className="error-inline">{error}</p>}
    {message && <p role="status">{message}</p>}
    <div className="telegram-box">
      <b>채팅에서 쓸 수 있는 명령</b>
      <p className="muted">제작 옵션의 작업 모델, 추론 모드, 목소리와 진행 방식을 사용합니다. ID는 프로젝트 목록에서 복사하세요.</p>
      <dl>{commands.map(([example, label]) => <div key={example}><dt><code>{example}</code></dt><dd>{label}</dd></div>)}</dl>
      <small>영상은 완성 알림이나 공개 확인 메시지에서 <b>승인 · YouTube 공개</b>를 누르거나 해당 메시지에 <b>승인</b>이라고 답해야 공개됩니다.</small>
    </div>
  </section>;
}
