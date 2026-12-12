import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, link } from "./model";
import { RequestBox } from "./request-box";
import "./openfilm-assistant.css";

const projectId = decodeURIComponent(location.pathname.split("/")[2]);
const endpoint = `${link(projectId)}/film/timeline/openfilm-studio/assistant`;
const host = parent.speedcutOpenFilmAssistant;
const lastAgent = "speedcut.openfilm.agent";

function Assistant() {
  const [agent, setAgent] = useState(() => localStorage.getItem(lastAgent) === "codex" ? "codex" : "claude");
  const [request, setRequest] = useState("");
  const [turns, setTurns] = useState([]);
  const [pending, setPending] = useState(null);
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const scroll = useRef(null);

  useEffect(() => {
    const sync = () => { document.documentElement.dataset.theme = parent.document.documentElement.dataset.theme; };
    const fill = () => {
      const text = host?.takeDraft();
      if (text) setRequest(current => [current, text].filter(Boolean).join(" ").slice(0, 2000));
    };
    sync();
    fill();
    const theme = new MutationObserver(sync);
    theme.observe(parent.document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    window.addEventListener("speedcut-assistant-draft", fill);
    return () => { theme.disconnect(); window.removeEventListener("speedcut-assistant-draft", fill); };
  }, []);

  useEffect(() => {
    if (!pending) return;
    let alive = true;
    let timer;
    const check = async () => {
      timer = null;
      try {
        const job = await api(`/api/jobs/${pending.job}`);
        if (!alive) return;
        if (job.status === "running") {
          timer = setTimeout(check, 900);
          return;
        }
        if (job.exit_code !== 0) throw new Error(job.log.findLast(line => /[가-힣]/.test(line)) || "OpenFilm 편집을 완료하지 못했습니다.");
        const result = await api(`${endpoint}/${pending.proposal}`);
        if (alive) setTurns(rows => rows.map(row => row.id === pending.job ? { ...row, token: pending.proposal, ...result } : row));
      } catch (reason) {
        if (alive) setError(reason.message);
      } finally {
        if (alive && !timer) setPending(null);
      }
    };
    void check();
    return () => { alive = false; clearTimeout(timer); };
  }, [pending]);

  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [turns, pending, error]);

  const submit = async (event) => {
    event.preventDefault();
    const text = request.trim();
    if (text.length < 2 || starting || pending || undoing) return;
    setError("");
    setStarting(true);
    try {
      const result = await api(endpoint, { agent, request: text, selection: host?.selection() || [] });
      setTurns(rows => [...rows, { id: result.job, request: text, agent }]);
      setPending(result);
      setRequest("");
    } catch (reason) { setError(reason.message); }
    finally { setStarting(false); }
  };

  const undo = async (turn) => {
    setError("");
    setUndoing(true);
    try {
      await api(`${endpoint}/${turn.token}/undo`, {});
      setTurns(rows => rows.map(row => row.id === turn.id ? { ...row, saved: false, undone: true } : row));
    } catch (reason) { setError(reason.message); }
    finally { setUndoing(false); }
  };

  const busy = Boolean(pending || starting || undoing);
  const latestEdit = turns.findLast(turn => turn.saved)?.id;
  return <main className="assistant">
    <header><h1>AI 편집</h1><button type="button" className="button soft" aria-label="AI 편집 닫기" onClick={() => host?.close()}>×</button></header>
    <div className="assistant-turns" ref={scroll} aria-live="polite">
      {!turns.length && <p className="muted">자르기, 자막 수정, 음량 조절을 말로 요청할 수 있습니다.</p>}
      {turns.map(turn => <article key={turn.id}>
        <p className="assistant-request">{turn.request}</p>
        {turn.summary && <div className="assistant-reply">
          <strong>{turn.agent === "codex" ? "Codex" : "Claude"}</strong>
          <p>{turn.summary}</p>
          {turn.tools?.length > 0 && <small>MCP · {turn.tools.map(tool => ({
            timeline_read: "타임라인 읽기", film_look: "영상 확인", timeline_edit: "타임라인 편집", cut_add: "클립 추가",
          })[tool]).filter(Boolean).join(" · ")}</small>}
          {turn.saved && <p>타임라인에 저장했습니다.{" "}
            {turn.id === latestEdit && <button type="button" className="button soft" disabled={busy} onClick={() => undo(turn)}>되돌리기</button>}</p>}
          {turn.undone && <p>이 편집을 되돌렸습니다.</p>}
        </div>}
      </article>)}
      {(starting || pending) && <p role="status">{agent === "codex" ? "Codex" : "Claude"}가 OpenFilm MCP로 작업 중입니다.</p>}
      {error && <p role="alert" className="error-inline">{error}</p>}
    </div>
    <form onSubmit={submit}>
      <fieldset disabled={busy}>
        <RequestBox value={request} setValue={setRequest} rows={3} autoFocus={false}
          placeholder="예: 3초부터 5초까지 자르고, 배경 음악을 20%로 줄여 줘." />
        <div className="assistant-actions">
          <select aria-label="작업 모델" value={agent} onChange={event => {
            setAgent(event.target.value);
            localStorage.setItem(lastAgent, event.target.value);
          }}><option value="claude">Claude</option><option value="codex">Codex</option></select>
          <button type="submit" className="button primary" disabled={request.trim().length < 2}>MCP로 요청</button>
        </div>
      </fieldset>
    </form>
  </main>;
}

createRoot(document.getElementById("root")).render(<Assistant />);
