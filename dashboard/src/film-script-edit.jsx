import { usePersonalAI } from "./ai-connections";
import React, { useEffect, useId, useRef, useState } from "react";
import { api, link } from "./model";
import { RequestBox } from "./request-box";
import { StepFrame } from "./step-frame";

function draftFrom(script) {
  return {
    title: script.title || "",
    hook_title: [script.hook_title?.[0] || "", script.hook_title?.[1] || ""],
    logline: script.logline || "",
    lines: script.lines.map(({ id, narration, tts, caption, visual, source_ids }) => ({
      id, narration, caption, visual: visual || "",
      ...(typeof tts === "string" && tts !== narration && { tts }),
      ...(source_ids?.length && { source_ids }),
    })),
  };
}

export function FilmScriptEdit({ projectId, detail, sources, page, onClose, onApprove }) {
  const personal = usePersonalAI();
  const formId = useId();
  const nextId = useRef(-1);
  const [saved, setSaved] = useState(() => draftFrom(detail.script));
  const [draft, setDraft] = useState(saved);
  const [edit, setEdit] = useState(detail.script_edit);
  const [busy, setBusy] = useState(false);
  const [request, setRequest] = useState("");
  const [agent, setAgent] = useState(detail.script_edit.agent || "claude");
  const [proposal, setProposal] = useState(null);
  const [proposing, setProposing] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState(detail.script_edit.pending_error || "");
  const dirty = JSON.stringify(saved) !== JSON.stringify(draft);
  const locked = busy || proposing || edit.applying;
  const firstScreen = draft.hook_title.map((line) => line.trim()).filter(Boolean);
  const officialSources = Object.values(sources).filter((source) => ["official", "news"].includes(source.source));
  const ready = Boolean(draft.title.trim() && firstScreen.length && (!edit.narration || draft.lines.length) &&
    draft.lines.every((line) => line.narration.trim() && line.caption.trim()));

  useEffect(() => {
    if (dirty || busy || proposing) return;
    const value = draftFrom(detail.script);
    setSaved(value);
    setDraft(value);
    setEdit(detail.script_edit);
    if (detail.script_edit.pending_error) setError(detail.script_edit.pending_error);
  }, [detail]);

  function payload() {
    return { ...draft, lines: draft.lines.map((line) => line.id < 0 ? { ...line, id: null } : line),
      hook_title: firstScreen, revision: edit.revision, edit_ending: true };
  }

  async function propose() {
    if (locked || !ready || request.trim().length < 2) return;
    setProposing(true);
    setError("");
    setMessage("");
    try {
      const result = await api(`${link(projectId)}/film/script/proposal`, { request: request.trim(), agent, draft: payload() });
      const next = draftFrom({ ...result.draft, lines: result.draft.lines.map((row) => ({ ...row, id: row.id ?? nextId.current-- })) });
      if (JSON.stringify(next) === JSON.stringify(draft)) {
        setMessage("AI 수정안에 바뀐 내용이 없습니다.");
        return;
      }
      setProposal({ before: draft, summary: result.summary });
      setDraft(next);
    } catch (reason) { setError(reason.message); }
    finally { setProposing(false); }
  }

  function change(fields) {
    setDraft((current) => ({ ...current, ...fields }));
    setMessage("");
  }

  function changeLine(index, key, value) {
    setDraft((current) => ({ ...current, lines: current.lines.map((line, i) => i === index
      ? { ...line, ...(key === "narration" ? { tts: undefined } : {}), [key]: value } : line) }));
    setMessage("");
  }

  function addLine(index) {
    const row = {
      id: nextId.current--, narration: "", caption: "", visual: "",
    };
    change({ lines: [...draft.lines.slice(0, index), row, ...draft.lines.slice(index)] });
  }

  async function submit(event) {
    event.preventDefault();
    if (locked || !ready) return;
    const advance = event.nativeEvent.submitter?.value === "advance";
    if (!dirty && !advance && !edit.pending_error) return;
    setBusy(true);
    setError("");
    try {
      let revision = edit.revision;
      if (dirty || edit.pending_error) {
        const next = await api(`${link(projectId)}/film/script`, payload());
        const value = draftFrom(next.script);
        setSaved(value);
        setDraft(value);
        setProposal(null);
        setRequest("");
        revision = next.script_edit.revision;
        setEdit(next.script_edit);
        setMessage(next.script_edit.staged ? "수정안을 저장했습니다. 진행 중인 작업이 있으면 끝난 뒤 변경분을 반영합니다." : edit.narration
          ? "대본을 저장했습니다. 다음 단계에서 바뀌거나 추가된 내레이션만 생성합니다."
          : "대본을 저장했습니다.");
      }
      if (advance) await onApprove(revision);
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy(false);
    }
  }

  const before = new Map((proposal?.before.lines || saved.lines).map((row) => [row.id, row]));
  const currentIds = new Set(draft.lines.map((row) => row.id));
  const deleted = [...before.values()].filter((row) => !currentIds.has(row.id));
  return <StepFrame title="대본 편집" page={page} onClose={() => {
    if (!busy && (!dirty || window.confirm("저장하지 않은 대본 수정이 있습니다. 제작 화면으로 돌아갈까요?"))) onClose();
  }} headerActions={<>
    {!(edit.can_approve && onApprove) && <button className="button primary" type="submit" form={formId} disabled={(!dirty && !edit.pending_error) || !ready || locked}>
      {edit.pending_error ? "다시 적용" : edit.staged ? "확인하고 변경분 반영" : "저장"}</button>}
    {edit.can_approve && onApprove && <button className="button primary" type="submit" form={formId}
      value="advance" disabled={!ready || locked}>확인하고 음성 만들기</button>}
  </>}>
    <form className="step-detail film-script-edit" id={formId} onSubmit={submit} aria-busy={busy}>
      <div className="film-script-document">
        <fieldset disabled={locked}>
          <label>영상 제목<input value={draft.title} maxLength={150} required onChange={(event) => change({ title: event.target.value })} /></label>
          <div className="script-opening-fields">
            {draft.hook_title.map((line, index) => <label key={index}>첫 화면 제목 {index + 1}줄
              <input value={line} maxLength={60} onChange={(event) => change({ hook_title: draft.hook_title.map((text, i) => i === index ? event.target.value : text) })} />
            </label>)}
          </div>
          <label>한 줄 설명<textarea rows={2} value={draft.logline} maxLength={300} onChange={(event) => change({ logline: event.target.value })} /></label>
        </fieldset>
        {edit.narration && <fieldset disabled={locked} className="script-lines">
          {edit.footage && <small className="muted">내레이션을 추가·수정·삭제하면 영상 길이도 바뀝니다. 촬영분이 부족한 구간은 대본에 맞는 애니메이션으로 채웁니다.</small>}
          <div className="script-lines-toolbar">
            <b>대본 {draft.lines.length}줄</b>
            <button className="button soft" type="button" disabled={draft.lines.length >= (edit.max_lines ?? 25)}
              onClick={() => addLine(draft.lines.length)}>맨 끝에 줄 추가</button>
          </div>
          <div className="script-editor-column-heads" aria-hidden="true"><span /><span>내레이션</span><span>자막</span><span>장면</span><span /></div>
          {draft.lines.map((line, index) => <div className="script-edit-row" key={line.id}>
            <b className="script-row-number" title={before.has(line.id) ? "" : "추가된 줄"}>{index + 1}
              {proposal && JSON.stringify(before.get(line.id)) !== JSON.stringify(line) && <small>{before.has(line.id) ? "수정" : "추가"}</small>}</b>
            <div><label><span>내레이션</span><textarea rows={3} aria-label={`${index + 1}번 내레이션`} value={line.narration}
              required maxLength={220} onChange={(event) => changeLine(index, "narration", event.target.value)} /></label>
              <details><summary>TTS 발음 수정</summary><label>읽을 문구<input aria-label={`${index + 1}번 읽을 문구`}
                value={line.tts ?? ""} placeholder={line.narration} maxLength={300}
                onChange={(event) => changeLine(index, "tts", event.target.value)} /></label></details></div>
            <label><span>자막</span><textarea rows={3} aria-label={`${index + 1}번 자막`} value={line.caption}
              required maxLength={80} onChange={(event) => changeLine(index, "caption", event.target.value)} /></label>
            <div className="script-visual-cell">
              <label><span>장면</span><textarea rows={3} aria-label={`${index + 1}번 장면`} value={line.visual}
                maxLength={240} onChange={(event) => changeLine(index, "visual", event.target.value)} /></label>
              {line.id < 0 && officialSources.length > 0 && <label>기사·공식 출처 (선택)
                <select aria-label={`${index + 1}번 출처`} value={line.source_ids?.[0] || ""}
                  onChange={(event) => changeLine(index, "source_ids", event.target.value ? [event.target.value] : [])}>
                  <option value="">출처 없음</option>
                  {officialSources.map((source) => <option key={source.id} value={source.id}>{source.title}</option>)}
                </select>
              </label>}
              <div className="step-evidence-links">{line.source_ids?.filter((id) => sources[id]).map((id) =>
                <a className="text-link" key={id} href={sources[id].url} title={sources[id].title} target="_blank" rel="noreferrer">{id}</a>)}</div>
            </div>
            <div className="script-row-actions">
              <button type="button" className="button soft" aria-label={`${index + 1}번 아래에 줄 추가`}
                disabled={draft.lines.length >= (edit.max_lines ?? 25)} onClick={() => addLine(index + 1)}>추가</button>
              <button type="button" className="button soft" aria-label={`${index + 1}번 줄 삭제`}
                disabled={draft.lines.length <= 1} onClick={() => change({ lines: draft.lines.filter((item) => item.id !== line.id) })}>삭제</button>
            </div>
          </div>)}
        </fieldset>}
      </div>
      <aside className="film-script-sidebar" aria-labelledby={`${formId}-assistant`}>
        <fieldset className="script-assistant" disabled={locked}>
          <div className="script-assistant-head"><h2 id={`${formId}-assistant`}>말로 대본 수정</h2><label>작업 모델
            <select value={agent} onChange={(event) => setAgent(event.target.value)}><option value="claude">Claude{personal("claude")}</option><option value="codex">Codex{personal("codex")}</option></select>
          </label></div>
          <RequestBox value={request} setValue={setRequest} rows={3} autoFocus={false}
            label="대본 수정 요청" placeholder="예: 중간에 배경 설명이 반복돼. 새로운 사실이나 대비가 나오는 전환점을 넣어 줘." />
          {error && <p className="error-inline" role="alert">{error}</p>}
          {message && <p role="status">{message}</p>}
          {edit.applying && <p role="status">확인한 대본의 변경분을 반영하고 있습니다.</p>}
          <div className="script-assistant-actions"><button className="button soft" type="button" onClick={propose}
            disabled={!ready || request.trim().length < 2}>{proposing ? "수정안 만드는 중…" : "수정안 만들기"}</button></div>
          {proposal && <div className="script-proposal" role="status"><div><b>수정안</b><p>{proposal.summary}</p>
            {deleted.length > 0 && <details><summary>삭제 제안 {deleted.length}줄</summary><ul>{deleted.map((line) => <li key={line.id}>{line.narration}</li>)}</ul></details>}
          </div><button className="button soft tiny" type="button" onClick={() => { setDraft(proposal.before); setProposal(null); }}>수정안 취소</button></div>}
        </fieldset>
      </aside>
    </form>
  </StepFrame>;
}
