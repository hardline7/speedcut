import React, { useEffect, useRef, useState } from "react";
import { api, date } from "./model";
import { RichNoteEditor } from "./notes-editor";
import { Icon, Modal } from "./widgets";
import "./notes.css";

const notePath = (id) => `/api/notes/${encodeURIComponent(id)}`;
const noteTitle = (note) => note.title.trim() || "제목 없는 메모";
const contents = ({ title, html }) => ({ title, html });
const SAVE_MESSAGES = { saved: "저장됨", pending: "저장 대기 중", saving: "저장 중…" };

export default function NotesPage({ onClose } = {}) {
  const [notes, setNotes] = useState([]);
  const [draft, setDraft] = useState(null);
  const [loaded, setLoaded] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [status, setStatus] = useState("saved");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const active = useRef(null);
  const dirty = useRef(false);
  const saving = useRef(null);
  const timer = useRef(null);

  const remember = ({ id, title, updated_at, revision }) => setNotes((old) => [
    { id, title, updated_at, revision },
    ...old.filter((note) => note.id !== id),
  ]);
  const show = (note) => {
    active.current = note;
    dirty.current = false;
    setDraft(note); setStatus("saved"); setError(""); setConflict(false);
    if (!onClose) {
      const search = new URLSearchParams(location.search);
      search.set("note", note.id);
      history.replaceState(null, "", `/notes?${search}`);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    const guard = (event) => {
      if (!dirty.current) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", guard);
    (async () => {
      try {
        const listing = await api("/api/notes", undefined, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setNotes(listing.notes);
        const requested = onClose ? null : new URLSearchParams(location.search).get("note");
        const first = listing.notes.find((note) => note.id === requested) || listing.notes[0];
        if (first) {
          const note = await api(notePath(first.id), undefined, { signal: controller.signal });
          if (!controller.signal.aborted) show(note);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure.message);
      } finally {
        if (!controller.signal.aborted) setLoaded(true);
      }
    })();
    return () => {
      controller.abort(); clearTimeout(timer.current);
      window.removeEventListener("beforeunload", guard);
    };
  }, []);

  function save() {
    clearTimeout(timer.current);
    if (saving.current) return saving.current;
    if (!dirty.current) return Promise.resolve(true);
    saving.current = (async () => {
      setStatus("saving"); setError("");
      try {
        while (dirty.current) {
          const sent = active.current;
          const updated = await api(notePath(sent.id), { ...contents(sent), revision: sent.revision }, { method: "PUT" });
          dirty.current = active.current !== sent;
          active.current = { ...active.current, revision: updated.revision };
          remember(updated);
        }
        setStatus("saved"); setConflict(false);
        return true;
      } catch (failure) {
        setStatus("pending"); setError(failure.message); setConflict(failure.status === 409);
        return false;
      } finally {
        saving.current = null;
      }
    })();
    return saving.current;
  }

  function change(field, value) {
    if (!active.current || active.current[field] === value || switching) return;
    const next = { ...active.current, [field]: value };
    active.current = next;
    dirty.current = true;
    setDraft(next); setStatus("pending");
    if (!conflict) setError("");
    clearTimeout(timer.current);
    if (!conflict) timer.current = setTimeout(save, 650);
  }

  async function openNote(id, copy = false) {
    if (switching || (id && id === active.current?.id)) return;
    setSwitching(true);
    try {
      if (!copy && !(await save())) return;
      const duplicate = copy ? contents(active.current) : {};
      const note = id ? await api(notePath(id)) : await api("/api/notes", duplicate);
      if (!id) remember(note);
      show(note);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSwitching(false);
    }
  }

  async function requestClose() {
    if (switching) return;
    setSwitching(true);
    if (await save()) onClose();
    else setSwitching(false);
  }

  const newNote = <button className="button primary" disabled={switching || !loaded} onClick={() => openNote()}>
    <Icon name="plus" size={15} />새 메모
  </button>;
  const body = <div className={`notes-page${onClose ? " embedded" : ""}`}>
    {!onClose && <header className="notes-header">
      <div><a href="/" className="notes-brand">SPEEDCUT</a><h1>메모장</h1></div>{newNote}
    </header>}
    <div className="notes-workspace">
      <aside className="panel notes-list" aria-label="메모 목록">
        <h2>내 메모</h2>
        <ul>{notes.map((note) => <li key={note.id}>
          <button type="button" aria-current={draft?.id === note.id ? "true" : undefined} disabled={switching}
            onClick={() => openNote(note.id)}>
            <b>{noteTitle(draft?.id === note.id ? draft : note)}</b>
            <time dateTime={note.updated_at}>{date(note.updated_at)}</time>
          </button>
        </li>)}</ul>
        {loaded && !notes.length && <p className="muted">저장된 메모가 없습니다.</p>}
      </aside>
      <section className="panel notes-content" aria-label="메모 편집">
        {draft ? <>
          <div className="notes-controls">
            <input className="notes-title" aria-label="메모 제목" placeholder="제목 없는 메모"
              maxLength={120} value={draft.title} disabled={switching} onChange={(event) => change("title", event.target.value)}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") { event.preventDefault(); save(); }
              }} />
            <span className="notes-save-status muted" role="status">{SAVE_MESSAGES[status]}</span>
            <button className="button soft tiny" disabled={switching || status === "saved" || status === "saving" || conflict}
              onClick={save}>저장</button>
          </div>
          {error && <div role="alert" className="notes-error error-inline">
            {error}{conflict && <button className="button soft tiny" disabled={switching} onClick={() => openNote(undefined, true)}>복사본 저장</button>}
          </div>}
          <RichNoteEditor key={draft.id} html={draft.html} disabled={switching}
            onChange={(html) => change("html", html)} onSave={save} onError={setError} />
        </> : <div className="notes-empty">
          {error ? <p role="alert">{error}</p> : <p>{loaded ? "새 메모를 만들고 아이디어를 붙여넣으세요." : "메모를 불러오는 중입니다."}</p>}
        </div>}
      </section>
    </div>
  </div>;
  return onClose ? <Modal title="메모장" large onClose={requestClose} headerActions={newNote}>{body}</Modal> : <main>{body}</main>;
}
