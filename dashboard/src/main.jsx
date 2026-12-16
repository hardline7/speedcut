import { DubWorkspace } from "./dub";
import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, clock, DRAFT_APPROVED, EDIT_STEPS, FILM_REVIEW, FILM_STEPS, FINISHES_ON_DONE, GEN_STEPS, link, mergeReplay, MODES, num, projectLabel, seconds, studioName } from "./model";
import { Cuts, Deliverables, Flow, Icon, Log, Modal, Review, Status, Timeline, Wave } from "./widgets";
import { Crew, ProcessBoard, StageBoard } from "./control";
import { AgentQuotas } from "./agent-quotas";
import { RenderPcStatus } from "./render-pc-status";
import { TimelineWorkspace } from "./openfilm-studio";
import { ConcatEditor } from "./concat-editor";
import { FilmStages } from "./filmstages";
import { FilmWorkspace } from "./filmwork";
import { ProductionTabs } from "./prodtabs";
import { FilmRedo, FilmRevise, Learning, Feedback, Presets, Preview, StepDetail, Voices } from "./dialogs";
import { ProjectsPage, projectModes } from "./projects";
import { CreatePage } from "./create";
import { GenStudio, TemplateGallery } from "./gen-studio";
import { PlanPage } from "./plan";
import { UploadPage } from "./upload";
import { AnalyticsPage } from "./analytics";
import "./studio.css";

const NotesPage = lazy(() => import("./notes"));

// 화면 테마는 그리기 전에 정합니다(기본 밝게).
try { document.documentElement.dataset.theme = localStorage.getItem("speedcut-theme") === "dark" ? "dark" : "light"; }
catch { document.documentElement.dataset.theme = "light"; }

const stageFromURL = () => {
  const match = /^\/projects\/[^/]+\/steps\/([a-z_]+)$/.exec(location.pathname);
  return match && Object.hasOwn(FILM_REVIEW, match[1]) ? match[1] : "";
};

// 작업 흐름: 기획(첫 화면) → 제작(/projects/<id>) → 업로드(3차)
const pageFromURL = () => stageFromURL() ? "film-stage" : location.pathname === "/new" ? "create" : /^\/projects\/?$/.test(location.pathname) ? "projects" :
  /^\/projects\/[^/]+\/timeline$/.test(location.pathname) ? "timeline" :
  location.pathname.startsWith("/projects/") ? "studio" : location.pathname.startsWith("/upload") ? "upload" : location.pathname.startsWith("/analytics") ? "analytics" : "plan";
const projectFilterFromURL = () => {
  const query = new URLSearchParams(location.search);
  if (query.get("tab") === "trash") return "trash";
  const mode = query.get("mode");
  return projectModes.includes(mode) ? mode : "";
};
const createPath = (mode, workflow, reference) => {
  const query = new URLSearchParams();
  if (mode && mode !== "film") query.set("mode", mode);
  if (mode === "shorts" && ["footage", "ranking"].includes(workflow)) query.set("workflow", workflow);
  if (reference) query.set("reference", reference);
  return query.size ? `/new?${query}` : "/new";
};
const createModeFromURL = () => {
  const mode = new URLSearchParams(location.search).get("mode");
  return Object.hasOwn(MODES, mode) ? mode : "film";
};
const projectFromURL = () => {
  const match = location.pathname.match(/^\/projects\/([A-Za-z0-9_-]+)(?:\/timeline|\/steps\/[a-z_]+)?$/);
  return match?.[1] || "";
};
const uploadTargetFromURL = () => new URLSearchParams(location.search).get("project") || "";
const LIVE = ["snapshot", "step_progress", "counter_update", "live_log", "qa_alert"];
const EDIT_METRICS = [["filler", "습관어 컷"], ["silence", "무음 압축"], ["zoom", "자동 줌"], ["motion", "모션 그래픽"]];
const elapsed = (state) => Object.values(state?.steps || {}).reduce((sum, step) => sum + (step.elapsed_sec || 0), 0);

// 애니메이션 프로젝트의 입력: 참고 링크(새 탭), 주제, 스타일·목소리·화면·길이
function FilmBrief({ brief, live }) {
  if (!brief) return null;
  const style = brief.style === "auto" ? (live?.styles?.[0] ? `${live.styles[0]} (AI 추천)` : "AI 추천") : brief.style;
  return <div className="film-brief">
    <div><small className="micro">참고 링크</small>
      {brief.link ? <a className="film-link" href={brief.link} target="_blank" rel="noreferrer noopener" title={brief.link}>
        <Icon name="film" size={14} /><span>{brief.link.replace(/^https?:\/\/(www\.)?/, "")}</span></a> : <span className="muted">없음</span>}</div>
    <div><small className="micro">주제</small><p>{brief.topic}</p></div>
    <dl>
      <dt>스타일</dt><dd>{style}</dd>
      <dt>목소리</dt><dd>{live?.voice_label || brief.voice}</dd>
      <dt>화면</dt><dd>{brief.aspect === "9:16" ? "세로 9:16" : "가로 16:9"} · {brief.seconds}초</dd>
      {brief.format === "news" && <><dt>형식</dt><dd>토막 뉴스</dd></>}
    </dl>
  </div>;
}


// 애니메이션 프로젝트의 머리 버튼: 단계별 확인(결과 보기·다시 만들기·확인) 또는 완성 후 말로 수정
function FilmActions({ project, busy, openStep, openRevise, openRedo, openTimeline }) {
  const waiting = project.status === "WAITING_HUMAN_REVIEW" && FILM_REVIEW[project.step];
  const rendered = project.manifest.steps?.film_render?.status === "DONE";
  const chooseClips = project.presentation === "footage" && project.step === "film_research";
  const brief = project.manifest.film_brief || {};
  const supportsTimeline = project.presentation === "footage" && (project.manifest.film_script_clips?.length || brief.duration_mode === "source" ||
    project.manifest.film_clips?.some((clip) => clip.linked_source));
  const timelineReady = supportsTimeline && !waiting && project.manifest.steps?.film_voice?.status === "DONE";
  const native = brief.concat_editable && rendered;
  const editButton = !project.deliverables?.some(item => item.key === "final") && (timelineReady || native) && project.status !== "RUNNING" &&
    <button className={`button ${project.status === "WAITING_HUMAN_REVIEW" ? "primary" : "soft"}`}
      disabled={busy} onClick={openTimeline}><Icon name="film" size={16} />{native || (!brief.ranking && !brief.concat_editable) ? "OpenFilm 편집" : brief.ranking ? "순위 편집" : "수동 편집"}</button>;
  if (waiting) return <>
    <button className="button soft" disabled={busy} onClick={openRedo}><Icon name="note" size={16} />다시 만들기</button>
    <button className="button primary" disabled={busy} onClick={() => openStep([project.step, FILM_REVIEW[project.step]])}>
      <Icon name="check" size={16} />{chooseClips ? "클립 선택" : `${FILM_REVIEW[project.step]} 확인하기`}</button>
  </>;
  return <>{editButton}{!brief.ranking && (rendered || (project.presentation === "footage" && project.status === "BLOCKED")) &&
    project.status !== "RUNNING" && <button className="button soft" onClick={openRevise}><Icon name="note" size={16} />말로 수정</button>}</>;
}

function App() {
  const [id, setId] = useState(projectFromURL);
  const [page, setPage] = useState(pageFromURL);
  const [uploadTarget, setUploadTarget] = useState(uploadTargetFromURL);
  const inProjectList = page === "projects";
  const pageRef = useRef(page);
  const [projects, setProjects] = useState([]);
  const [project, setProject] = useState(null);
  const [assets, setAssets] = useState(null);
  const [connected, setConnected] = useState(false);
  const [projectFilter, setProjectFilter] = useState(projectFilterFromURL);
  const [projectListError, setProjectListError] = useState("");
  const [dialog, setDialog] = useState(() => new URLSearchParams(location.search).get("settings") === "telegram" ? "telegram" : "");
  const [stage, setStage] = useState(stageFromURL);
  const [stepView, setStepView] = useState(null);   // 결과를 볼 작업 진행 단계 [key, 이름]
  const [artifact, setArtifact] = useState(null);
  const [job, setJob] = useState(null);
  const [stopping, setStopping] = useState("");
  const [toast, setToast] = useState("");
  const [fatal, setFatal] = useState("");
  const [eventTab, setEventTab] = useState("live");
  const [mem, setMem] = useState(null);
  const [replay, setReplay] = useState(null);
  const [playerKey, setPlayerKey] = useState(null);
  const [playhead, setPlayhead] = useState(0);
  const [now, setNow] = useState(Date.now());
  const [flowMessage, setFlowMessage] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const video = useRef(null);
  const seekNext = useRef(null);
  const noticeTimer = useRef(null);
  const chosen = useRef(id);
  const selectionVersion = useRef(0);
  const showRec = useRef(new Set());
  const pendingRec = useRef(new Set());

  const say = useCallback((message) => {
    clearTimeout(noticeTimer.current);
    setToast(message);
    noticeTimer.current = setTimeout(() => setToast(""), 6200);
  }, []);
  const choose = useCallback((next) => {
    if (next === chosen.current) return;
    chosen.current = next;
    if (next && pageRef.current === "studio") window.history.replaceState({}, "", `/projects/${encodeURIComponent(next)}`);
    setProject(null); setFatal(""); setAssets(null); setId(next); setReplay(null); setPlayerKey(null); setPlayhead(0); setEventTab("live");
  }, []);
  const list = useCallback(() => api("/api/projects").then((items) => {
    setProjects(items);
    setProjectListError("");
    if (!chosen.current && items.length) choose(items[0].id);
    setLoaded(true);
  }).catch((err) => { setProjectListError(err.message); setLoaded(true); }), [choose]);
  const refresh = useCallback((id_) => api(link(id_)).then((item) => {
    if (chosen.current === id_) { setFatal(""); setProject(item); }
    return item;
  }), []);

  useEffect(() => { list(); }, [list, inProjectList]);
  const go = useCallback((next, project, { step } = {}) => {   // 기획 ↔ 제작 화면 이동(브라우저 뒤로 가기 지원)
    selectionVersion.current += 1;
    pageRef.current = next; setPage(next);
    if (next === "plan") { window.history.pushState({}, "", "/"); return; }
    if (next === "upload") {
      setUploadTarget(project || "");
      window.history.pushState({}, "", project ? `/upload?${new URLSearchParams({ project })}` : "/upload");
      window.scrollTo(0, 0);
      return;
    }
    if (next === "analytics") { window.history.pushState({}, "", "/analytics"); return; }
    if (next === "projects") {
      const mode = project === "trash" || projectModes.includes(project) ? project : "";
      const path = mode === "trash" ? "/projects?tab=trash" : mode ? `/projects?mode=${mode}` : "/projects";
      setProjectFilter(mode);
      if (path !== location.pathname + location.search) {
        window.history.pushState({}, "", path);
        window.scrollTo(0, 0);
      }
      return;
    }
    if (next === "create") {
      window.history.pushState({ fromApp: true }, "", createPath(project));
      window.scrollTo(0, 0);
      return;
    }
    const target = project || chosen.current;
    const suffix = next === "timeline" ? "/timeline" : next === "film-stage" ? `/steps/${step}` : "";
    if (target) window.history.pushState({}, "", `/projects/${encodeURIComponent(target)}${suffix}`);
    if (next === "film-stage") { setStage(step); window.scrollTo(0, 0); }
    if (project) choose(project);
  }, [choose]);
  useEffect(() => {
    const back = () => {
      selectionVersion.current += 1;
      setDialog(""); setStepView(null); setArtifact(null);
      const next = pageFromURL();
      pageRef.current = next; setPage(next);
      if (next === "upload") setUploadTarget(uploadTargetFromURL());
      if (next === "projects") setProjectFilter(projectFilterFromURL());
      setStage(stageFromURL());
      if (next === "studio" || next === "timeline" || next === "film-stage") choose(projectFromURL());
    };
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, [choose]);
  useEffect(() => {
    if (!id || inProjectList) return;
    let alive = true;
    let pending;
    let stream;
    void refresh(id).then(() => {
      if (!alive) return;
      stream = new EventSource(`${link(id)}/events`);
      stream.onopen = () => setConnected(true);
      stream.onerror = () => setConnected(false);
      for (const name of LIVE) stream.addEventListener(name, () => {
        if (!pending) pending = setTimeout(() => {
          pending = null;
          refresh(id).catch(() => {});
        }, 110);
      });
    }).catch((err) => { if (alive) setFatal(err.message); });
    return () => { alive = false; clearTimeout(pending); stream?.close(); setConnected(false); };
  }, [id, inProjectList, refresh]);
  useEffect(() => {
    if (!project || inProjectList) return;
    let alive = true;
    api(`${link(project.id)}/timeline-assets`).then((item) => { if (alive) setAssets(item); })
      .catch(() => { if (alive) setAssets(null); });
    return () => { alive = false; };
  }, [project?.id, inProjectList, project?.timeline?.version, project?.manifest?.steps?.["01_sync"]?.status, project?.status === "DONE"]);
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);

  useEffect(() => {
    if (!job) return;
    let alive = true, timer;
    let autoSelect = job.selectVersion !== undefined;
    const canSelect = () => autoSelect && job.selectVersion === selectionVersion.current && pageRef.current === (job.openCreated ? "create" : "studio");
    async function update() {
      try {
        const result = await api(`/api/jobs/${job.id}`);
        if (!alive) return;
        if (canSelect()) {
          try {
            if (chosen.current !== result.project) await api(link(result.project));
            if (alive && canSelect()) {
              autoSelect = false;
              if (job.openCreated) {
                go("studio", result.project);
                window.scrollTo(0, 0);
              } else choose(result.project);
            }
          } catch {}
        }
        if (result.status === "running") { timer = setTimeout(update, 350); return; }
        setJob(null); list();
        if (chosen.current === result.project) refresh(result.project).catch(() => {});
        if (result.status === "blocked") say(result.log?.at(-1) || "작업이 중단됐습니다.");
        else if (job.message) say(job.message);
      } catch (err) { if (alive) { setJob(null); say(err.message); } }
    }
    update();
    return () => { alive = false; clearTimeout(timer); };
  }, [job?.id, choose, go, refresh, list, say]);

  useEffect(() => {
    if (!project || !pendingRec.current.has(project.id) || showRec.current.has(project.id)) return;
    if (project.style_recommendations?.length && project.status !== "RUNNING") {
      pendingRec.current.delete(project.id); showRec.current.add(project.id); setDialog("recommend");
    }
  }, [project?.id, project?.step, project?.status, project?.style_recommendations?.length]);

  useEffect(() => {
    if (!replay || !replay.play || replay.cursor >= replay.rows.length) return;
    const timer = setTimeout(() => setReplay((value) => value ? { ...value, cursor: value.cursor + 1 } : null), 210);
    return () => clearTimeout(timer);
  }, [replay]);
  useEffect(() => {
    if (eventTab === "learning") api("/api/memory").then(setMem).catch((err) => say(err.message));
  }, [eventTab, say]);

  const begin = async (path, body, options = {}) => {
    const selectVersion = options.select ? ++selectionVersion.current : undefined;
    const launch = await api(path, body);
    setJob({ ...launch, ...options, selectVersion });
    return launch;
  };
  const action = async (path, body = {}, options = {}) => {
    try { await begin(path, body, options); } catch (err) { say(err.message); }
  };
  const stopWork = async () => {
    const target = id;
    setStopping(target);
    try {
      await api(`${link(target)}/stop`, {});
      say("작업 중단을 요청했습니다.");
      await refresh(target).catch(() => {});
      list();
    } catch (err) {
      say(err.message);
    } finally {
      setStopping((current) => current === target ? "" : current);
    }
  };
  const flow = () => { setFlowMessage(true); say("Flow / Veo · 비활성 · 준비 중"); };
  const close = () => {
    if (dialog === "telegram") {
      const url = new URL(location.href);
      url.searchParams.delete("settings");
      history.replaceState(history.state, "", url);
    }
    setDialog(""); setArtifact(null);
  };
  const startSelftest = async (full = false) => {
    try { await begin("/api/system/self-test", { full }, { select: true }); close(); }
    catch (err) { say(err.message); }
  };
  const create = async (form) => {
    const started = await begin("/api/projects", form, { select: true, openCreated: true });
    if (!form.dub && !["gen", "film"].includes(form.mode) && !(form.mode === "shorts" && ["footage", "ranking"].includes(form.shorts_workflow))) {
      pendingRec.current.add(started.project);
    }
  };

  async function playReplay() {
    if (replay) { setReplay(null); return; }
    try {
      const rows = await api(`${link(id)}/replay`);
      if (!rows.length) { say("재생할 이벤트가 아직 없습니다."); return; }
      setReplay({ rows, cursor: 1, play: true });
    } catch (err) { say(err.message); }
  }

  const view = project && replay ? mergeReplay(project, replay.rows.slice(0, replay.cursor)) : project;
  const steps = project?.mode === "gen" ? GEN_STEPS : project?.mode === "film" ? FILM_STEPS : EDIT_STEPS;
  const activeAt = steps.findIndex(([key]) => key === view?.step);
  const activeName = steps[activeAt]?.[1] || "작업 준비";
  const busy = !!(job?.project === id || (project?.status === "RUNNING" && connected));
  const resumeLabel = project?.mode === "gen" ? "렌더" :
    project?.mode === "film" && project.status === "READY" && !project.step ? "자료 조사 시작" : "작업 재개";
  const running = view?.status === "RUNNING";
  const waiting = ["WAITING_HUMAN_REVIEW", "WAITING_CLAUDE"].includes(view?.status);
  const approved = !!view?.approved;
  const completed = !!view?.report_done || (FINISHES_ON_DONE.includes(view?.mode) && view.status === "DONE");
  const pipelineSize = ["gen", "film"].includes(project?.mode) ? steps.length : 12;
  const done = steps.slice(0, pipelineSize).filter(([key]) => ["DONE", "WAITING_REVIEW"].includes(view?.manifest.steps[key]?.status)).length;
  const progress = Math.min(100, Math.round(100 * done / pipelineSize));
  const started = (view?.events || []).findLast((row) => row.status === "RUNNING" && row.step === view?.step)?.at;
  const countSeconds = elapsed(view?.manifest) + (running && started ? Math.max(0, (now - new Date(started).getTime()) / 1000) : 0);
  const controls = project?.deliverables?.filter((item) => item.kind === "video") || [];
  const hasFinal = controls.some(item => item.key === "final");
  const editorButtons = <>
    <button type="button" className="button soft" onClick={() => setDialog("concat")}>
      <Icon name="film" size={16} />Concat 편집
    </button>
    {hasFinal && <button type="button" className="button soft" disabled={busy || !!replay || project.status === "RUNNING"}
      onClick={() => go("timeline")}><Icon name="film" size={16} />OpenFilm 편집</button>}
  </>;
  const preferred = controls.find((item) => item.key === "final") || controls.find((item) => item.key === "rough");
  const raw = project?.source ? { key: "source", url: `${link(id)}/media/source`, label: "원본" } : null;
  const media = playerKey === "source" ? raw : controls.find((item) => item.key === playerKey) || preferred || null;
  function seek(time) {
    const source = raw || preferred;
    if (!source) return;
    seekNext.current = time;
    if (media?.key === source.key && video.current?.readyState) {
      video.current.currentTime = Math.min(time, video.current.duration || time);
      setPlayhead(time); seekNext.current = null;
    } else { setPlayerKey(source.key); setPlayhead(time); }
  }
  const showEvidence = (file) => setArtifact({ kind: "image", label: "검수 프레임", url: `${link(id)}/evidence?path=${encodeURIComponent(file)}` });
  const generating = project?.mode === "gen";
  const studio = studioName(project);
  const mediaMode = project?.studio_mode === "shorts" ? "shorts" : "longform";
  const genMetrics = project?.gen_metrics;
  const maximumStill = replay && view?.status !== "DONE" ? null : genMetrics?.maximum_still_sec;
  const metrics = generating ? [
    ["scenes", "씬 수", genMetrics?.scenes],
    ["beats", "비트 수", genMetrics?.beats],
    ["tts", "TTS 완료/전체", `${genMetrics?.tts_ready ?? 0}/${genMetrics?.tts_total ?? 0}`],
    ["maximum-still", "최대 정지 시간", maximumStill != null ? seconds(maximumStill) : "—"],
  ] : EDIT_METRICS.map(([key, label]) => [key, label, view?.counters?.[key]]);
  const ribbon = completed ? (generating ? "생성 완료" : "편집 완료") : approved ? DRAFT_APPROVED :
    waiting ? (view.step === "03_take_selection" ? "테이크 선택 대기" :
      view.status === "WAITING_CLAUDE" ? "Claude 작성 대기" : "가편집 검토 대기") : activeName;

  const openFilmStep = (entry) => {
    if (Object.hasOwn(FILM_REVIEW, entry[0])) go("film-stage", id, { step: entry[0] });
    else setStepView(entry);
  };
  const stageReview = page === "film-stage" && project?.status === "WAITING_HUMAN_REVIEW" && project.step === stage;
  const approveStage = async (body) => {
    await begin(`${link(id)}/film/approve`, body, { message: "확인했습니다. 다음 단계를 진행합니다." });
    go("studio");
  };

  const openProjects = (filter = "") => { close(); setStepView(null); go("projects", filter); };
  const removeProject = async (item) => {
    await api(link(item.id), {}, { method: "DELETE" });
    setProjects(rows => rows.filter(project => project.id !== item.id));
    if (chosen.current === item.id) choose("");
    await list();
    say("프로젝트를 목록에서 삭제했습니다.");
  };
  const restoreProject = async (item) => {
    await api(`/api/project-trash/${encodeURIComponent(item.archive)}/restore`, {});
    await list();
    say("프로젝트를 복구했습니다.");
  };
  const newProject = () => {
    close(); setStepView(null);
    go("create", "film");
  };
  const leaveCreate = () => {
    if (window.history.state?.fromApp) {
      selectionVersion.current += 1;
      window.history.back();
    } else go("plan");
  };
  const file = project?.manifest.inputs?.screen?.path || project?.manifest.inputs?.facecam?.path
    || project?.manifest.inputs?.external_audio?.path || project?.manifest.inputs?.storyboard?.path;
  const sample = project?.transcript?.trim().split("\n").slice(-3).map((line) => line.split("\t").at(-1));

  return <div className="studio">
    {page !== "timeline" && <header className="topbar">
      <button className="brand" onClick={() => openProjects()} aria-label="프로젝트 목록">
        <span className="ai-mark">AI<i /></span>
        <span className="brand-stack"><span className="brand-name">SPEEDCUT <b>{studio}</b> <small>System</small></span>
          {project && page === "studio" && <span className="brand-meta">{project.id} · {projectLabel(project)}{file && ` · ${file.split("/").at(-1)}`}</span>}</span>
      </button>
      <div className="top-health">
        <nav className="pipeline-nav" aria-label="작업 흐름">
          <button aria-current={page === "plan" ? "page" : undefined} onClick={() => go("plan")}><span>1</span>기획</button>
          <Icon name="chevron" size={12} />
          <button aria-current={page === "studio" || page === "timeline" ? "page" : undefined} disabled={!projects.length} onClick={() => go("studio")}><span>2</span>제작</button>
          <Icon name="chevron" size={12} />
          <button aria-current={page === "upload" ? "page" : undefined} onClick={() => go("upload")}><span>3</span>업로드</button>
          <Icon name="chevron" size={12} />
          <button aria-current={page === "analytics" ? "page" : undefined} onClick={() => go("analytics")}><span>4</span>분석</button>
        </nav>
        <RenderPcStatus />
        <AgentQuotas />
      </div>
      <div className="top-actions">
        {view && page === "studio" && <div className="headline-status"><Status project={view} /><div className="elapsed"><small className="micro">ELAPSED</small><span>{clock(countSeconds, true)}</span></div></div>}
        <button className="button soft top-notes" type="button" onClick={() => setDialog("notes")} aria-label="메모장">
          <Icon name="note" size={15} /><span>메모장</span>
        </button>
        <button className="icon-button settings-button" aria-label="스튜디오 설정" onClick={() => setDialog("settings")}><Icon name="settings" /></button>
        {page !== "create" && <button className={`button soft ${view && page === "studio" && project?.mode !== "film" ? "compact-new" : ""}`} onClick={newProject}><Icon name="plus" size={16} />새로 만들기</button>}
      </div>
    </header>}

    {page === "studio" && <ProductionTabs current={id} now={now} onChoose={(next) => go("studio", next)} />}
    {inProjectList ? <ProjectsPage projects={projects} mode={projectFilter} loaded={loaded} loadError={projectListError}
      onFilter={openProjects} onOpen={(next) => go("studio", next)} onDelete={removeProject} onRestore={restoreProject} /> :
     page === "create" ? <CreatePage initialMode={createModeFromURL()} onBack={leaveCreate} onCreate={create} explain={flow}
      initialWorkflow={new URLSearchParams(location.search).get("workflow") || "edit"}
      initialReference={new URLSearchParams(location.search).get("reference")}
      onModeChange={(mode, workflow) => window.history.replaceState(window.history.state, "",
        createPath(mode, workflow, new URLSearchParams(location.search).get("reference")))}
      pending={job?.openCreated && job.selectVersion === selectionVersion.current} /> :
     page === "analytics" ? <AnalyticsPage notify={say} /> :
     page === "timeline" && id ? <TimelineWorkspace key={id} projectId={id} back={() => go("studio")}
        openConcat={() => setDialog("concat")}
       preferDraft={Boolean(!hasFinal && project?.manifest?.film_brief?.concat_editable && project?.manifest?.steps?.film_render?.status !== "DONE")}
       startRender={async (path, body) => { await begin(path, body, { message: "타임라인의 최종 렌더를 시작했습니다." }); go("studio"); }} /> :
     page === "upload" ? <UploadPage key={uploadTarget} initialProject={uploadTarget} onOpen={(next) => go("studio", next)} notify={say} /> :
     page === "plan" ? <PlanPage projects={projects} refreshProjects={list} onOpen={(next) => go("studio", next)}
      onGenerated={() => { void list(); }} /> :
     page === "film-stage" && project?.mode === "film" ? <StepDetail key={`${id}:${stage}`} page projectId={id} step={stage}
       name={FILM_REVIEW[stage]} onClose={() => go("studio")}
       version={`${project.status}:${project.manifest.steps?.[stage]?.status}:${JSON.stringify(project.manifest.steps?.[stage]?.artifacts)}`}
       onApprove={stageReview && (stage === "film_voice" || stage === "film_research" && project.presentation !== "footage")
         ? () => approveStage({}) : undefined}
       onApproveScript={stageReview && stage === "film_script" ? (revision) => approveStage({ script_revision: revision }) : undefined}
       onApproveClips={stageReview && stage === "film_research" && project.presentation === "footage"
         ? (clips) => approveStage({ clip_ids: clips }) : undefined} /> :
     project?.manifest?.dub ? <DubWorkspace key={project.id + (project.manifest.dub.revision || "")}
       editorButtons={hasFinal && editorButtons} project={project} busy={busy} stop={stopWork} retry={() => action(link(id) + "/resume")}
       submit={body => begin(link(id) + "/dub/render", body)} upload={() => go("upload", id)} /> :
     project && view ? <>
      <div className="project-head">
        <div className="project-title"><div className="project-path">프로젝트 <Icon name="chevron" size={12} /><span>{projectLabel(project)}</span></div><h1>{project.title}</h1></div>
        <div className="project-actions">
          {editorButtons}
          {(project.status === "RUNNING" || job?.project === id) && <button type="button"
            className="button soft stop-work" disabled={stopping === id} onClick={stopWork}>
            {stopping === id ? "중단 요청 중…" : "작업 중단"}
          </button>}
          {project.mode === "film" ? <FilmActions project={project} busy={busy || !!replay} openStep={openFilmStep}
              openRevise={() => setDialog("film-revise")} openRedo={() => setDialog("film-redo")}
              openTimeline={() => go("timeline")} /> : project.mode === "gen" ? <button className="button soft" disabled={!!replay} onClick={() => setDialog("voices")}><Icon name="mic" size={16} />목소리</button> :
            <button className="button soft" onClick={() => setDialog("feedback")}><Icon name="note" size={16} />말로 수정</button>}
          {project.mode === "film" && project.status === "WAITING_HUMAN_REVIEW" ? null :
            project.status === "WAITING_HUMAN_REVIEW" && project.step === "07_rough_render" ?
            <button className="button primary" disabled={busy || !!replay} onClick={() => action(`${link(id)}/approve-roughcut`, {}, { message: "가편집을 승인했습니다." })}><Icon name="check" size={16} />가편집 승인</button> :
            project.status === "WAITING_CLAUDE" && project.mode !== "gen" ?
              <button className="button primary" disabled={busy || !!replay} onClick={() => action(`${link(id)}/write-editorial`, {}, { message: "연결한 AI가 번역과 제목·설명·썸네일 문구를 작성합니다." })}><Icon name="note" size={16} />AI로 작성</button> :
            project.status === "WAITING_HUMAN_REVIEW" && project.step === "03_take_selection" ?
              <button className="button primary" disabled={busy || !!replay} onClick={() => setDialog("takes")}>테이크 확인</button> :
              <button className="button primary" disabled={busy || project.queued || !!replay} onClick={() => project.mode === "gen" ? setDialog("render-gen") : action(`${link(id)}/resume`)}><Icon name="play" size={15} />{busy ? "작업 중" : project.queued ? "제작 대기" : resumeLabel}</button>}
        </div>
      </div>
      {project.mode === "film" ? <FilmWorkspace project={project} view={view} assets={assets} now={now} openStep={openFilmStep}
        open={setArtifact} goUpload={() => go("upload", id)} folder={async () => {
          try { const result = await api(`${link(id)}/open-output`, {}); say(result.path); } catch (err) { say(err.message); }
        }} /> :
      <main className="workspace">
        <aside className="left-rail">
          <div className="panel modes-panel">
            <button className="button primary sidebar-new" onClick={newProject}><Icon name="plus" size={16} />새로 만들기</button>
            <div className="mode-tabs" role="tablist" aria-label="제작 보기">
              {["longform", "shorts"].map((mode) => <button key={mode} role="tab" aria-selected={mediaMode === mode && dialog !== "thumbnails"}
                onClick={() => openProjects(mode)}>{MODES[mode]}</button>)}
              <button role="tab" aria-selected={dialog === "thumbnails"} onClick={() => setDialog("thumbnails")}>썸네일</button>
            </div>
          </div>
          {project.report_done && <button className="button soft sidebar-new" disabled={!!replay} onClick={() => setDialog("edit-shorts")}>
            <Icon name="scissors" size={16} />세로 쇼츠 만들기
          </button>}
          <div className="panel steps-panel"><div className="section-head"><h2>작업 진행 단계</h2><span className="micro">{steps.length} STEPS</span></div>
            <ol className="steps">{steps.map(([key, name], index) => {
              const state = view.manifest.steps[key];
              const current = view.step === key;
              const finished = state?.status === "DONE";
              const later = !FINISHES_ON_DONE.includes(project.mode) && index > 6 && !state;
              const classes = [current ? "current" : "", finished ? "finished" : "", later ? "later" : "", state?.status === "BLOCKED" ? "step-blocked" : ""].join(" ");
              const openable = !!state && state.status !== "PENDING";
              return <React.Fragment key={key}><li className={`${classes} ${openable ? "openable" : ""}`} aria-current={current ? "step" : undefined}
                role={openable ? "button" : undefined} tabIndex={openable ? 0 : undefined} title={openable ? "눌러서 이 단계 결과 보기" : undefined}
                onClick={openable ? () => setStepView([key, name]) : undefined}
                onKeyDown={openable ? (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setStepView([key, name]); } } : undefined}>
                <span className="step-number">{num(index + 1)}</span><span className="step-name">{name}<small>{current && waiting ? "검토 필요" : current && running ? "진행 중" : state?.status === "BLOCKED" ? "중단" : later ? "후속 단계" : finished ? `${(state.elapsed_sec || 0).toFixed(1)}초` : "대기"}</small></span>
                {finished ? <Icon name="check" size={14} /> : current && <i className="step-dot" />}
              </li>{key === "film_render" && project.mode === "film" && state && state.status !== "PENDING" && <FilmStages events={view.events} now={now} />}</React.Fragment>;
            })}</ol>
          </div>
          <div className="panel input-panel"><div className="section-head"><h2>입력</h2></div>
            {Object.entries(project.manifest.inputs || {}).filter(([role, value]) => value && !role.startsWith("raw:")).slice(0, 6).map(([role, item]) =>
              <p key={role} title={item.path}><Icon name={role.includes("audio") ? "mic" : "file"} size={14} /><span>{item.path.split("/").at(-1)}</span></p>)}
            {project.mode === "film" ? <FilmBrief brief={project.manifest.film_brief} live={project.film_live} /> :
              <><Flow onExplain={flow} />{flowMessage && <small className="muted">코드 모션그래픽이 사용 가능합니다.</small>}</>}
          </div>
        </aside>

        <div className="center">
          <div className="stage-rig">
            <StageBoard project={view} assets={assets} step={activeAt} name={ribbon} done={completed} seek={seek} now={now} />
            <div className="stage-board program-board">
            <section className="panel monitor">
            <div className="section-head monitor-head"><h2 className="micro pgm-label"><i />{studio} · PGM</h2><span className="monitor-mode">{replay ? "REPLAY" : media?.label || "미리보기"}</span>
              <div className="monitor-switch push">{(raw || controls.length > 0) && <select value={media?.key || ""} aria-label="재생할 영상" onChange={(event) => { setPlayerKey(event.target.value); setPlayhead(0); }}>
                {!media && <option value="">영상 선택</option>}{raw && <option value="source">원본</option>}{controls.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
              </select>}</div>
            </div>
            <div className={`picture ${media ? "has-video" : ""}`}>
              {media ? <video ref={video} key={media.url} src={media.url} poster={assets?.poster || undefined} controls preload="metadata" playsInline
                onLoadedMetadata={() => { if (seekNext.current !== null) { video.current.currentTime = Math.min(seekNext.current, video.current.duration); seekNext.current = null; } }}
                onTimeUpdate={(event) => setPlayhead(event.currentTarget.currentTime)} /> :
                view?.mode === "film" && view.film_live?.preview ? <figure className="film-preview">
                  <img src={view.film_live.preview.url} alt="Claude가 렌더한 최신 확인 화면" />
                  <figcaption><span className="micro pgm-kicker">LIVE · CLAUDE 확인 화면</span>
                    {new Date(view.film_live.preview.at).toLocaleTimeString("en-GB", { hour12: false })} 갱신 · {view.film_live.preview.name.split("/").pop()}</figcaption>
                </figure> :
                <div className="standby">
                  {assets?.poster && <img src={assets.poster} className="standby-poster" alt="" />}
                  <div className={`standby-copy pgm-phase-${activeAt}`}>
                    <span className="micro pgm-kicker">{running ? (activeAt === 4 ? "SCRIPT" : activeAt === 5 ? "VISUAL" : activeAt < 2 ? "SIGNAL" : "SOURCE SCAN") : "PGM STANDBY"}</span>
                    <p>{running ? activeName : "미리보기 준비 중"}</p>
                    {running && activeAt < 2 && <Wave peaks={assets?.peaks} bars={65} />}
                    {running && activeAt >= 1 && activeAt <= 4 && sample?.length > 0 &&
                      <div className="standby-script">{sample.map((line, i) => <span key={i}>{line}</span>)}</div>}
                    {running && activeAt === 5 && <span className="visual-brackets" aria-hidden="true" />}
                  </div>
                </div>}
              {completed && (!media || playhead === 0) && <div className="pgm-wrap"><Icon name="check" size={29} /><span>{project.mode === "gen" ? "생성 완료" : "편집 완료"}</span></div>}
            </div>
            <div className="monitor-foot"><span className={view.status === "BLOCKED" ? "block-message" : ""}><i className={running ? "signal-live" : ""} />{view.manifest.last_error || ribbon}</span><span className="mono">{clock(playhead, true)}</span></div>
            </section>
            </div>
            <ProcessBoard progress={progress} done={completed} events={view.events} />
          </div>
          <Crew running={running} waiting={waiting} mode={project.mode} studio={studio} step={activeAt} done={completed} approved={approved} />
          <Timeline project={view} assets={assets} playhead={playhead} seek={seek} />
          {project.gen && <GenStudio key={project.id} project={project} busy={busy} seek={seek}
            onUpdate={setProject} notify={say} onGallery={() => setDialog("gallery")}
            onTts={() => action(`${link(id)}/gen/tts`, {}, { message: "AI Studio TTS 요청을 완료했습니다." })} />}
          {project.mode === "gen" && <section className="panel scene-voices">
            <div className="section-head"><h2><Icon name="mic" />씬별 음성</h2><button className="text-link push" onClick={() => setDialog("voices")}>목소리 관리</button></div>
            {project.tts_error && <p className="error-inline">{project.tts_error}</p>}
            <div className="scene-rows">{project.tts.map((row) => <div key={row.id}><span className="mono">{row.id}</span><p>{row.narration}<small>{row.file}</small></p><b>{row.voice}</b>
              <span className={`flag ${row.needs_regeneration ? "stale" : ""}`}>{row.needs_regeneration ? "재생성 필요" : row.exists ? "준비됨" : "음성 대기"}</span></div>)}</div>
          </section>}
        </div>

        <aside className="right-rail">
          <section className="panel telemetry">
            <div className="section-head"><h2 className="micro live-mode"><i />{replay ? "PLAYBACK" : "LIVE"}</h2><button className="text-link micro push" onClick={playReplay}><Icon name={replay ? "close" : "replay"} size={15} />{replay ? "재생 종료" : "REPLAY"}</button></div>
            {replay && <div className="replay-controls"><button className="icon-button" aria-label={replay.play ? "일시정지" : "재생"} onClick={() => setReplay((item) => ({ ...item, play: !item.play }))}><Icon name={replay.play ? "pause" : "play"} size={14} /></button><input type="range" min="1" max={replay.rows.length} value={replay.cursor} onChange={(event) => setReplay((item) => ({ ...item, cursor: Number(event.target.value) }))} aria-label="이벤트 재생 위치" /></div>}
            <div className="reading"><strong className="saved">{generating
              ? genMetrics?.duration_sec != null ? clock(genMetrics.duration_sec) : "—"
              : `−${clock(view.manifest.saved_seconds)}`}</strong><small>{generating ? "영상 길이" : "줄인 시간"}</small></div>
            <div className={`metrics${generating ? " gen-metrics" : ""}`}>{metrics.map(([key, label, value]) =>
              <div key={key}><b data-counter={key}>{value ?? 0}</b><span>{label}</span></div>)}</div>
          </section>
          <section className="panel inspect">
            <div className="section-head"><h2>작업 기록</h2>{view.qa_report?.total > 0 && <span className="count green">{view.qa_report.passed}/{view.qa_report.total}</span>}</div>
            <div className="tabs inspector-tabs" role="tablist">{[["live", `${studio} LOG`], ["review", "확인"], ["learning", "학습"]].map(([key, label]) =>
              <button role="tab" className={key === "live" ? "micro" : ""} aria-selected={eventTab === key} key={key} onClick={() => setEventTab(key)}>{label}</button>)}</div>
            <div className="inspection-content">
              {eventTab === "live" && <Log events={view.events} compact all />}
              {eventTab === "review" && <><Review project={view} view="review" onSeek={seek} onEvidence={showEvidence} />
                {!!view.qa_report?.total && <details className="qa-disclosure"><summary>품질 검사 상세</summary><Review project={view} view="qa" onSeek={seek} onEvidence={showEvidence} /></details>}</>}
              {eventTab === "learning" && <Learning data={mem} onRefresh={() => api("/api/memory").then(setMem).catch((err) => say(err.message))}
                onDecide={async (id_, decision, condition) => {
                  try { setMem(await api(`/api/memory/candidates/${encodeURIComponent(id_)}/decide`, { action: decision, condition })); }
                  catch (err) { say(err.message); }
                }} />}
            </div>
          </section>
          {project.mode !== "gen" && <Cuts project={view} busy={busy || !!replay} seek={seek} toggle={(cut) => action(`${link(id)}/cuts/${cut}/toggle`, {}, { message: `컷 #${num(cut)} 상태를 반영했습니다.` })} />}
        </aside>
        <div className="footer-shelf"><Deliverables items={project.deliverables} open={setArtifact} folder={async () => {
          try { const result = await api(`${link(id)}/open-output`, {}); say(result.path); } catch (err) { say(err.message); }
        }} /></div>
      </main>}
    </> : <main className="launch">
      <div className="launch-symbol"><Icon name={fatal ? "film" : "folder"} size={35} /></div>
      <h1>{fatal ? "프로젝트를 열 수 없습니다" : loaded ? "편집 프로젝트" : "작업실을 불러오는 중"}</h1>
      {fatal && <p role="alert">{fatal}</p>}
      <div className="launch-actions"><button className="button primary" onClick={newProject}><Icon name="plus" />새로 만들기</button><button className="button soft" onClick={startSelftest}><Icon name="play" />합성 픽스처 실행</button></div>
      {projects.length > 0 && <button className="text-link" onClick={() => openProjects()}>프로젝트 목록</button>}
    </main>}

    {toast && <div className="toast" role="status"><span>{toast}</span><button className="icon-button" aria-label="알림 닫기" onClick={() => setToast("")}><Icon name="close" size={16} /></button></div>}
    {dialog === "concat" && id && <ConcatEditor key={id} projectId={id} onClose={close} />}
    {dialog === "film-revise" && project && <FilmRevise project={project} onClose={close}
      onSubmit={async (settings) => { await begin(`${link(id)}/film/revise`, settings, { message: "수정 요청을 반영했습니다." }); close(); }} />}
    {dialog === "film-redo" && project && <FilmRedo project={project} onClose={close}
      onSubmit={async (request) => { await begin(`${link(id)}/film/redo`, { step: project.step, request }, { message: "요청을 반영해 다시 만듭니다." }); close(); }} />}
    {stepView && project && <StepDetail key={`${id}:${stepView[0]}`} projectId={id} step={stepView[0]} name={stepView[1]}
      onClose={() => setStepView(null)} />}
    {dialog === "thumbnails" && project && <Modal title="썸네일" onClose={close}>
      {project.deliverables.some((item) => item.key.startsWith("thumb-")) ? <div className="thumbnail-grid">{project.deliverables.filter((item) => item.key.startsWith("thumb-")).map((item) => <button key={item.key}
        onClick={() => { close(); setArtifact(item); }}><img src={item.url} alt={item.label} /><span>{item.label}</span></button>)}</div> :
        <p className="empty-small">이 프로젝트에서 생성된 썸네일이 없습니다.</p>}
    </Modal>}
    {dialog === "edit-shorts" && project && <Modal title="EDIT 세로 쇼츠" onClose={close}>
      <div className="takes">
        <button className="button primary" disabled={busy} onClick={() => action(`${link(id)}/shorts/plan`, {}, { message: "하이라이트를 추천했습니다." })}>
          {project.shorts_plan?.recommendations?.length ? "추천 갱신" : "하이라이트 추천"}
        </button>
        {(project.shorts_plan?.recommendations || []).map((row) => <article key={row.id}>
          <h3>{row.opening_text}</h3>
          <div><span>{clock(row.source_start)}–{clock(row.source_end)} · 편집 후 {row.target_duration_sec.toFixed(1)}초</span>
            <button className="button soft tiny" disabled={busy} onClick={() => action(`${link(id)}/shorts/render`, { candidate: row.id }, { message: "세로 쇼츠를 완성했습니다." })}>
              9:16 렌더
            </button>
          </div></article>)}
        {project.deliverables.some((item) => item.key === "shorts-edit") && <button className="button soft" onClick={() => {
          close(); setPlayerKey("shorts-edit"); setPlayhead(0);
        }}>완성 쇼츠 재생</button>}
      </div>
    </Modal>}
    {dialog === "gallery" && <TemplateGallery onClose={close} busy={job?.project === "gen-gallery"}
      onBuild={() => action("/api/gen/gallery", {}, { message: "템플릿 미리보기를 생성했습니다." })} />}
    {dialog === "voices" && project && <Voices project={project} onClose={close} onUpdate={setProject} />}
    {dialog === "feedback" && project && <Feedback project={project} onClose={close} notify={say} position={playhead} source={media?.key || null} />}
    {dialog === "notes" && <Suspense fallback={<Modal title="메모장" large onClose={close}>
      <p className="muted notes-loading" role="status">메모장을 불러오는 중입니다.</p>
    </Modal>}><NotesPage onClose={close} /></Suspense>}
    {["settings", "recommend", "telegram"].includes(dialog) && <Presets initialTab={dialog === "telegram" ? "telegram" : "ai"} project={project} recommendations={dialog === "recommend"} onClose={close} notify={say} selftest={startSelftest}
      systemBusy={!!job} onSystemJob={(path, body, restart) => begin(path, body, { message: restart
        ? "엔진 파일을 교체했습니다. 대시보드를 다시 시작해 주세요." : "이전 완성본을 복원했습니다." })} />}
    {dialog === "takes" && project && <Modal title="대본 테이크 확인" onClose={close}>
      <div className="takes">{(project.takes?.script_lines || []).map((row) => <article key={row.line_no}><h3>{row.line_no} · {row.script_text}</h3>
        {row.candidates.map((candidate) => <div key={candidate.take_id}><button className="text-link" onClick={() => { seek(candidate.start); close(); }}>{clock(candidate.start)}–{clock(candidate.end)}</button><span>{Math.round(candidate.similarity * 100)}%</span>
          <button className="button soft tiny" disabled={busy || row.selected_take_id === candidate.take_id} onClick={() => action(`${link(id)}/takes/${row.line_no}`, { choice: candidate.take_id })}>{row.selected_take_id === candidate.take_id ? "선택됨" : "선택"}</button></div>)}
        <button className="text-link" disabled={busy} onClick={() => action(`${link(id)}/takes/${row.line_no}`, { choice: "KEEP" })}>모두 유지</button></article>)}
        <button className="button primary" disabled={busy || (project.takes?.script_lines || []).some((row) => !row.confirmed)} onClick={() => { close(); action(`${link(id)}/resume`); }}>작업 재개</button></div>
    </Modal>}
    {dialog === "render-gen" && project && <Modal title="GEN 렌더" onClose={close}>
      <div className="systems"><button className="button primary" onClick={() => { close(); action(`${link(id)}/resume`, project.gen ? { profile: project.gen.profile } : {}); }}>설정한 프로필로 렌더</button>
      <button className="button soft" onClick={() => { close(); action(`${link(id)}/resume`, { fake_tts: true, model: "small", profile: project.gen?.profile || null }); }}>Yuna 시험 렌더</button>
      <Flow onExplain={flow} /></div>
    </Modal>}
    {artifact && <Preview item={artifact} onClose={close} />}
  </div>;
}

createRoot(document.getElementById("root")).render(location.pathname === "/notes"
  ? <Suspense fallback={<p className="muted">메모장을 불러오는 중입니다.</p>}><NotesPage /></Suspense> : <App />);
