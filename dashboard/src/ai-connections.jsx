import React, { useEffect, useState } from "react";
import { api } from "./model";

const names = { codex: "Codex", claude: "Claude", gemini: "Gemini", grok: "Grok" };

export function usePersonalAI() {
  const [worker, setWorker] = useState(null);
  useEffect(() => {
    let current = true;
    const change = (event) => { current = false; setWorker(event.detail); };
    window.addEventListener("speedcut:personal-ai", change);
    api("/api/ai-pc").then((data) => { if (current) setWorker(data.worker); }).catch(() => {});
    return () => { current = false; window.removeEventListener("speedcut:personal-ai", change); };
  }, []);
  return (name) => worker?.enabled.includes(name) ? " · 내 PC" : "";
}

const programs = {
  codex: ["소재 검색 · 대본 작성·수정", "Codex CLI", "https://developers.openai.com/codex/cli/"],
  claude: ["소재 검색 · 대본 작성·수정", "Claude Code", "https://code.claude.com/docs/en/setup"],
  gemini: ["소재 검색 · 참고 영상 분석", "Antigravity CLI (agy)", "https://antigravity.google/docs/install/"],
  grok: ["소재·자료 검색", "Grok CLI (grok)", "https://grok.com/help/integrations/cli"],
};

function notify(worker) {
  window.dispatchEvent(new CustomEvent("speedcut:personal-ai", { detail: worker }));
}

export function PersonalAI() {
  const [info, setInfo] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [slow, setSlow] = useState(false);
  const [code, setCode] = useState("");
  const worker = info?.worker;
  const login = info?.login;
  const pending = ["opening", "waiting"].includes(login?.state);
  const opening = login?.state === "opening";
  const blocked = !!busy || pending;

  useEffect(() => {
    if (busy) return;
    let alive = true, timer;
    async function poll() {
      try {
        const next = await api("/api/ai-pc");
        if (!alive) return;
        setInfo(next);
        notify(next.worker);
        if (pending && !next.login) setError("로그인 요청이 만료됐습니다. 다시 시도하세요.");
        if (code && next.worker?.id && next.worker.id !== worker?.id) setCode("");
      } catch (err) { if (alive) setError(err.message); }
      finally { if (alive) timer = setTimeout(poll, pending || code ? 1500 : 6500); }
    }
    poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [busy, pending, code, worker?.id]);

  useEffect(() => {
    setSlow(false);
    if (!opening) return;
    const timer = setTimeout(() => setSlow(true), 4500);
    return () => clearTimeout(timer);
  }, [opening, login?.request_id]);

  async function act(name, action) {
    setError(""); setMessage(""); setBusy(name);
    try { await action(); }
    catch (err) { setError(err.message); }
    finally { setBusy(""); }
  }

  const start = (name) => act(name, async () => {
    const ticket = await api(`/api/ai-pc/login/${name}`, {});
    if (!/^[a-zA-Z0-9_-]{24}$/.test(ticket.code)) throw new Error("연결 요청을 확인하지 못했습니다.");
    setCode("");
    setInfo({ ...info, login: { request_id: ticket.request_id, provider: name, state: "opening" } });
    window.location.assign(`speedcut-ai://connect/${ticket.code}?origin=${encodeURIComponent(window.location.origin)}`);
  });

  const cancel = () => act("cancel", async () => {
    await api(`/api/ai-pc/login/${login.request_id}`, {}, { method: "DELETE" });
    setInfo({ ...info, login: null });
  });

  const change = (name, enabled) => act(name, async () => {
    const next = await api(`/api/ai-pc/providers/${name}`, { worker: worker.id, enabled });
    setInfo(next); notify(next.worker);
    setMessage(enabled ? `${names[name]} 응답을 확인했습니다.` : `${names[name]}에 서버 설정을 적용합니다.`);
  });

  const remove = () => {
    if (!window.confirm("PC 연결을 해제할까요? 진행 중인 개인 AI 요청이 중단되고 다음 요청부터 서버 설정을 사용합니다.")) return;
    act("remove", async () => {
      await api("/api/ai-pc", {}, { method: "DELETE" });
      setCode(""); setInfo({ available: true, worker: null }); notify(null);
      setMessage("PC 연결을 해제했습니다.");
    });
  };

  if (!info) return <p role="status">{error || "내 PC 연결 확인 중…"}</p>;
  if (!info.available) return <p className="muted">개인 PC 연결은 로그인한 대시보드에서 사용할 수 있습니다.</p>;
  return <section className="personal-ai">
    <div className="agents-head">
      <h2>내 PC의 AI 계정</h2>
      {worker && <><b className={worker.online ? "online" : "muted"}>{worker.device} · {worker.online ? "온라인" : "오프라인"}</b>
        <button className="button soft tiny" disabled={blocked} onClick={remove}>PC 연결 해제</button></>}
    </div>
    <p>사용할 AI를 선택하고 브라우저에서 구독 계정으로 로그인하세요. 로그인 정보는 내 PC에 남습니다.</p>
    <div className="pc-providers">{Object.entries(names).map(([name, label]) => {
      const active = worker?.enabled.includes(name);
      const ready = worker?.online && worker.installed.includes(name);
      const current = login?.provider === name;
      const [purpose, program, url] = programs[name];
      const missing = (current && login.state === "missing") || (worker?.online && !ready);
      const status = current && pending ? (opening ? "연결 앱 여는 중…" : "로그인·응답 확인 중…")
        : current && login.state === "failed" ? "응답 확인 실패"
        : current && login.state === "cancelled" ? "로그인 미완료"
        : active && ready ? "내 PC 사용 중" : missing ? "프로그램 미설치" : active ? "연결 끊김" : "";
      return <div key={name}>
        <div className="pc-name"><b>{label}</b><small>{purpose}</small></div>
        <a className="text-link pc-program" href={url} target="_blank" rel="noreferrer">{program} 설치 안내 ↗</a>
        <div className="agent-actions">
          <span role="status" className={active && ready && status === "내 PC 사용 중" ? "online" : "muted"}>{status}</span>
          {current && pending ? <button className="button soft" disabled={!!busy} onClick={cancel}>연결 취소</button>
            : <button className={`button ${active && ready ? "soft" : "primary"}`} disabled={blocked} onClick={() => start(name)}>
              {busy === name ? "확인 중…" : `${label} ${active ? (ready ? "다시 로그인" : "다시 연결") : "로그인"}`}</button>}
          {active && <button className="button soft" disabled={blocked} onClick={() => change(name, false)}>사용 해제</button>}
        </div>
      </div>;
    })}</div>
    {pending && <p role="status">{opening ? slow ? "창이 열리지 않으면 아래 연결 앱을 설치하고 연결을 취소한 뒤 다시 로그인하세요." : "브라우저에서 SpeedCut AI 열기를 허용하세요."
      : "PC에서 계정을 확인하고 로그인을 마치세요. 테스트 응답이 오면 자동으로 연결됩니다."}</p>}
    {login?.state === "failed" && <p className="error-inline">로그인 후 테스트에 실패했습니다. 프로그램 버전과 구독 한도를 확인하세요.</p>}
    {message && <p role="status" className="online">{message}</p>}
    {error && <p role="alert" className="error-inline">{error}</p>}
    <div className="pc-setup">
      <div><b>Windows에서 처음 연결하시나요?</b>
        <small>연결 앱을 한 번 실행하세요. 사용할 AI의 공식 프로그램도 필요합니다.</small></div>
      <a className="button soft" href="/api/ai-pc/windows" download>Windows 연결 앱 받기</a>
    </div>
    <small>로그인 후 연결 창을 최소화해 두세요. 창을 닫으면 내 PC의 AI 작업이 중단됩니다. 연결 테스트도 구독 한도를 사용합니다. 연결하지 않은 AI는 서버 설정을 따릅니다.</small>
    <details>
      <summary>macOS · Linux에서 연결</summary>
      <p>Claude, Codex, Grok을 지원합니다. <a className="text-link" href="/api/ai-pc/download" download>Python 연결 앱</a>의 압축을 풀고 <code>python3 speedcut_ai.py</code>를 실행하세요.</p>
      <div className="agents-head">
        <button className="button soft tiny" disabled={blocked} onClick={() => act("code", async () => {
          setCode((await api("/api/ai-pc/code", {})).code);
        })}>연결 코드 받기</button>
        {code && <code>{code}</code>}
        {worker?.online && worker.installed.filter(name => name !== "gemini" && !worker.enabled.includes(name)).map(name =>
          <button key={name} className="button soft tiny" disabled={blocked} onClick={() => change(name, true)}>{names[name]} 테스트 후 사용</button>)}
      </div>
    </details>
  </section>;
}
