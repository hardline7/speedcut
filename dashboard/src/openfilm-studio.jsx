import React, { useEffect, useRef, useState } from "react";
import { api, link } from "./model";
import { TimelinePage } from "./timeline";
import { RenderPcStatus } from "./render-pc-status";

export function TimelineWorkspace({ projectId, back, startRender, openConcat, preferDraft }) {
  const [legacy, setLegacy] = useState(false);
  const [ranking, setRanking] = useState(false);
  const [studio, setStudio] = useState({});
  const { source, url } = studio;
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [rendering, setRendering] = useState(false);
  const editor = useRef(null);
  const endpoint = `${link(projectId)}/film/timeline/openfilm-studio`;

  useEffect(() => {
    if (legacy || preferDraft) return;
    let active = true;
    setError("");
    api(endpoint, {}).then(result => {
      if (active) {
        if (result.editor === "ranking") setRanking(true);
        else setStudio(result);
      }
    }).catch(reason => {
      if (active) setError(reason.message);
    });
    return () => { active = false; };
  }, [endpoint, attempt, legacy, preferDraft]);

  const render = async () => {
    setRendering(true);
    setError("");
    try {
      await api(`${endpoint}/render`, {});
      back();
    } catch (reason) {
      setError(reason.message);
      setRendering(false);
    }
  };

  if (ranking || preferDraft) return <TimelinePage projectId={projectId} back={back} startRender={startRender} />;
  if (legacy) return <>
    <div className="openfilm-switch"><button className="button soft" onClick={() => setLegacy(false)}>OpenFilm Studio</button></div>
    <TimelinePage projectId={projectId} back={back} startRender={startRender} />
  </>;

  return <main className="openfilm-workspace">
    <header className="openfilm-header">
      <button className="button soft" onClick={back}>프로젝트로</button>
      <strong>OpenFilm Studio</strong>
      <RenderPcStatus />
      <button className="button soft" onClick={openConcat}>Concat 편집</button>
      {source === "concat" && <small>저장된 Concat 버전의 별도 편집본</small>}
      {source === "movie" && <small title="영상에 합쳐진 자막과 한 트랙으로 섞인 내레이션·배경음악은 개별 수정할 수 없습니다.">완성본 편집 · 영상과 원본 소리</small>}
      {(source === "timeline" || studio.ranking) && <button className="button soft openfilm-switch" onClick={() => setLegacy(true)}>{studio.ranking ? "순위 편집" : "스피드컷 편집기"}</button>}
      <button className="button soft" disabled={!url} onClick={() => {
        const panel = editor.current?.contentWindow?.openfilmHost?.panel;
        panel?.setOpen(!panel.open);
      }}>AI 편집</button>
      <button className="button primary" onClick={render} disabled={!url || rendering}>
        {rendering ? "렌더 요청 중" : "최종 렌더"}
      </button>
    </header>
    {url && error && <div className="openfilm-error" role="alert">{error}</div>}
    {url ? <iframe ref={editor} title="OpenFilm Studio" src={url} allow="autoplay; fullscreen; microphone" /> :
      <section className="openfilm-status" role="status">
        {error || "OpenFilm Studio에서 프로젝트를 여는 중입니다."}
        {error && <button className="button soft" onClick={() => setAttempt(n => n + 1)}>다시 열기</button>}
      </section>}
  </main>;
}
