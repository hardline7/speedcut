import React, { useEffect, useState } from "react";
import { api, date, MODES, projectLabel } from "./model";
import { Icon, Status } from "./widgets";

export const projectModes = ["film", "longform", "shorts", "gen"];

function modeOf(project) {
  if (["shorts", "longform"].includes(project.studio_mode)) return project.studio_mode;
  return project.mode;
}

function ProjectTrash({ onRestore }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState("");
  const [restoring, setRestoring] = useState("");

  useEffect(() => {
    const abort = new AbortController();
    api("/api/project-trash", undefined, { signal: abort.signal, cache: "no-store" }).then(items => {
      if (!abort.signal.aborted) setRows(items);
    }).catch(reason => {
      if (!abort.signal.aborted) setError(reason.message);
    });
    return () => abort.abort();
  }, []);

  async function restore(item) {
    setRestoring(item.archive);
    setError("");
    try {
      await onRestore(item);
      setRows(current => current.filter(project => project.archive !== item.archive));
    } catch (reason) {
      setError(reason.message);
    } finally {
      setRestoring("");
    }
  }

  return <>
    {error && <p role="alert" className="error-inline">{error}</p>}
    {!rows && !error && <p role="status" className="projects-empty muted">휴지통을 불러오는 중입니다.</p>}
    {rows?.length === 0 && <p className="projects-empty muted">휴지통이 비어 있습니다.</p>}
    {rows?.length > 0 && <div className="project-gallery">
      {rows.map(item => <article className="project-card" key={item.archive}>
        <div className="project-trash-summary">
          <b>{item.title}</b>
          <small>{projectLabel(item)} · {date(item.updated_at)}</small>
          <small>{item.id}</small>
        </div>
        <footer>
          <button type="button" className="button soft tiny" aria-label={`${item.title} 복구`}
            disabled={!!restoring} onClick={() => void restore(item)}>
            {restoring === item.archive ? "복구 중…" : "복구"}
          </button>
        </footer>
      </article>)}
    </div>}
  </>;
}

export function ProjectsPage({ projects, mode, loaded, loadError, onFilter, onOpen, onDelete, onRestore }) {
  const [confirming, setConfirming] = useState("");
  const [deleting, setDeleting] = useState("");
  const [error, setError] = useState("");
  const rows = mode ? projects.filter(item => modeOf(item) === mode) : projects;

  async function remove(item) {
    setDeleting(item.id);
    setError("");
    try {
      await onDelete(item);
      setConfirming("");
    } catch (reason) {
      setError(reason.message);
    } finally {
      setDeleting("");
    }
  }

  return <main className="projects-page">
    <div className="projects-heading">
      <h1>프로젝트 목록</h1>
      <div className="projects-filters" aria-label="프로젝트 유형">
        {["", ...projectModes, "trash"].map(type => <button key={type} type="button"
          className={`button ${mode === type ? "primary" : "soft"}`} aria-pressed={mode === type} onClick={() => {
            setConfirming("");
            setError("");
            onFilter(type);
          }}>{type === "trash" ? "휴지통" : type ? MODES[type] : "전체"}</button>)}
      </div>
    </div>
    {mode === "trash" ? <ProjectTrash onRestore={onRestore} /> : <>
    {loadError && <p role="alert" className="error-inline">{loadError}</p>}
    {loaded && !loadError && !rows.length && <p className="projects-empty muted">표시할 프로젝트가 없습니다.</p>}
    {!loaded && !loadError && <p role="status" className="projects-empty muted">프로젝트를 불러오는 중입니다.</p>}
    <div className="project-gallery">
      {rows.map(item => <article className="project-card" key={item.id}>
        <a href={`/projects/${encodeURIComponent(item.id)}`} className="project-card-link" onClick={event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          onOpen(item.id);
        }}>
          <div className="project-poster">
            <Icon name="film" size={24} />
            {item.poster && <img src={item.poster} alt="" loading="lazy" onError={event => { event.currentTarget.hidden = true; }} />}
          </div>
          <b>{item.title}</b>
          <small>{projectLabel(item)} · {date(item.updated_at)}</small>
        </a>
        <footer>
          <Status project={item} />
          <button type="button" className="button soft tiny project-delete"
            aria-label={`${item.title} 삭제`} disabled={item.status === "RUNNING" || !!deleting}
            title={item.status === "RUNNING" ? "작업을 중단한 뒤 삭제할 수 있습니다." : undefined}
            onClick={() => { setConfirming(item.id); setError(""); }}>삭제</button>
        </footer>
        {confirming === item.id && <div className="project-delete-confirm">
          <p>이 프로젝트를 휴지통으로 옮길까요?</p>
          {error && <p role="alert" className="error-inline">{error}</p>}
          <div>
            <button type="button" className="button soft tiny" disabled={!!deleting} onClick={() => setConfirming("")}>취소</button>
            <button type="button" className="button soft tiny project-delete" disabled={!!deleting}
              onClick={() => void remove(item)}>{deleting ? "삭제 중…" : "삭제하기"}</button>
          </div>
        </div>}
      </article>)}
    </div>
    </>}
  </main>;
}
