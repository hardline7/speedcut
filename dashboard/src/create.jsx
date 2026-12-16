import { DubFields, emptyDub, uploadDub } from "./dub";
import React, { useEffect, useRef, useState } from "react";
import { FilmOptions, filmPayload, useFilmOptions } from "./film-options";
import { CLIP_ACCEPT, ClipInputs, ClipRights, FootageAudioSelect, isYouTubeLink, RankClipSlot } from "./footage";
import { api, MODES } from "./model";
import { DEFAULT_RANK_FRAME, RankCreatePreview, RankFrameSettings, RankingWorkspace } from "./ranking-frame";
import { Flow, Icon } from "./widgets";

// 애니메이션 프로젝트의 ID: 프로젝트명의 영문·숫자 부분 + 날짜·시간 (한글만 있으면 film-날짜·시간)
function filmId(title, now = new Date()) {
  let ascii = (title || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase()
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40).replace(/-+$/, "");
  if (!/[a-z]/.test(ascii)) ascii = "film";
  const pad = (n) => String(n).padStart(2, "0");
  const stamp = `${String(now.getFullYear()).slice(2)}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `${ascii}-${stamp}`;
}

function FilmFields({ form, assign, footage = false, film, sourceDuration, audioMode, children }) {
  const agent = film.options?.agent || "claude";
  const linkedSource = footage && form.sourceMethod === "url";
  const scripted = footage && !!form.narration_text?.trim();
  const hasSource = footage && (linkedSource || form.clips.length > 0);
  return <div className="create-layout">
    <section className="panel create-panel film-fields" aria-labelledby="create-input-title">
      <h2 id="create-input-title">콘텐츠 입력</h2>
      {footage && children}
      {footage && <label>내 대본 <small className="muted">(선택 · 한 줄에 한 문장)</small>
        <textarea rows={6} maxLength={16000} placeholder="읽을 대본을 여기에 붙여 넣으세요. 비워 두면 AI가 작성합니다."
          value={form.narration_text || ""} onChange={(event) => assign("narration_text", event.target.value)} />
        <small className="muted">{scripted && `${form.narration_text.split("\n").filter((line) => line.trim()).length}줄 · `}
          입력한 대본 그대로 읽습니다. 내레이션 길이에 맞춰 클립을 자르고 부족한 구간은 애니메이션으로 채웁니다. 최대 180초입니다.</small>
      </label>}
      <label>{linkedSource ? "편집 참고 영상 (YouTube · 선택)" : "참고 링크 (YouTube · 릴스 · 틱톡)"}
        <input type="url" placeholder="https://www.youtube.com/watch?v=…" value={form.link || ""} onChange={(e) => assign("link", e.target.value)} />
        <small className="muted">{linkedSource ? "별도의 영상에서 화면 구성과 자막, 이야기 전개 방식을 참고합니다." : "링크만 넣어도 됩니다. 영상을 분석해서 주제와 제목을 AI가 정합니다."}</small></label>
      <label>주제 <small className="muted">{hasSource || scripted ? "(선택)" : "(선택 · 링크가 없으면 필수)"}</small>
        <textarea rows={2} maxLength={500} placeholder={scripted ? "비워 두면 대본 첫 줄을 사용합니다" : hasSource ? "비워 두면 원본 영상에서 정합니다" : "비워 두면 참고 영상 내용으로 정합니다"} value={form.topic || ""} onChange={(e) => assign("topic", e.target.value)} /></label>
      <label>프로젝트명 <small className="muted">(선택)</small>
        <input maxLength={150} placeholder={linkedSource ? "비워 두면 원본 영상 제목으로 정합니다" : "비워 두면 참고 영상 제목으로 정합니다"} value={form.title || ""} onChange={(e) => assign("title", e.target.value)} /></label>
    </section>
    <section className="panel create-panel" aria-labelledby="create-options-title">
      <h2 id="create-options-title">제작 옵션</h2>
      <FilmOptions film={film} footage={footage} scripted={scripted} sourceDuration={sourceDuration} narration={audioMode === "narration"}>
        {hasSource && !scripted && !linkedSource && <label>길이 기준<select value={sourceDuration ? "source" : "edited"}
          onChange={(event) => assign("duration_mode", event.target.value)}>
          <option value="source">선택한 원본 구간</option><option value="edited">편집 분량에 맞춤</option>
        </select></label>}
        {scripted && <small className="wide">내 대본 사용 중 · 새 내레이션 길이에 맞춤</small>}
        {sourceDuration && !scripted && <>
          <FootageAudioSelect value={audioMode} onChange={(value) => assign("audio_mode", value)} />
          <small className="muted wide">{audioMode === "narration" ? "처음에는 원본 길이에 맞춰 대본을 씁니다. 내레이션을 수정하면 그 길이에 맞춰 화면을 재구성합니다." : "선택한 원본 구간을 처음부터 끝까지 원래 속도로 재생합니다. 최대 180초까지 만들 수 있습니다."}</small>
        </>}
        {sourceDuration && <>
          <label className="footage-checkbox wide"><input type="checkbox" checked={!!form.manual_edit}
            onChange={(event) => assign("manual_edit", event.target.checked)} /> 렌더 전에 타임라인 열기</label>
        </>}
      </FilmOptions>
      <small className="muted">{footage ? (audioMode === "narration" ? "자료·클립 조사 → 대본 → 내레이션 → 클립·자막 합성 → 완성" :
        "자료·클립 조사 → 화면 제목 → 클립·오디오 합성 → 완성") :
        `자료 조사 → 대본 → 음성 → ${agent === "codex" ? "Codex" : "Claude"}가 애니메이션 제작 → 완성. 애니메이션 단계는 30분 이상 걸릴 수 있습니다.`}</small>
    </section>
  </div>;
}

function RankCreateFields({ form, assign, film, audioMode, rankCount, sourceClips, onCountChange, onUpload, onChange, onRemove, waiting }) {
  const [selected, setSelected] = useState(null);
  const [errors, setErrors] = useState({});
  const { rankHeadline, rankFrame, rankClips, rankLabels } = form;
  const activeRank = selected && selected <= rankCount ? selected : sourceClips[0]?.assigned_rank;
  const clip = rankClips[activeRank];
  const counts = film.rankCounts
    ? Array.from({ length: film.rankCounts.max - film.rankCounts.min + 1 }, (_, index) => film.rankCounts.min + index)
    : [rankCount];
  async function upload(rank, file) {
    setErrors((old) => ({ ...old, [rank]: "" }));
    try {
      await onUpload(rank, file);
      setSelected(rank);
    } catch (error) {
      setErrors((old) => ({ ...old, [rank]: error.message }));
    }
  }
  return <RankingWorkspace
    settings={<RankFrameSettings headline={rankHeadline} frame={rankFrame} draft disabled={waiting === "create"}
      countControl={<label className="rank-count-control">영상 개수
        <select value={rankCount} disabled={!film.rankCounts || !!waiting} onChange={(event) => onCountChange(Number(event.target.value))}>
          {counts.map((count) => <option key={count} value={count}>{count}개</option>)}
        </select></label>}
      onHeadline={(value) => assign("rankHeadline", value)} onFrame={(value) => assign("rankFrame", value)} />}
    preview={<RankCreatePreview headline={rankHeadline} frame={rankFrame} clip={clip} activeRank={activeRank} label={rankLabels[activeRank]}
      rankCount={rankCount} rankLayout={film.rankLayout} />}>
    <section className="panel create-panel film-fields" aria-labelledby="rank-clips-title">
      <h2 id="rank-clips-title">순위 기준과 클립</h2>
      <label>순위 기준<input required minLength={2} maxLength={100} placeholder="예: 같은 코스를 완주한 시간이 짧은 순"
        value={form.criterion || ""} onChange={(event) => assign("criterion", event.target.value)} /></label>
      <fieldset className="footage-inputs rank-clip-slots" disabled={waiting === "create"}>
        <legend>순위별 영상</legend>
        <small className="muted">영상 {sourceClips.length} / {rankCount}개 업로드</small>
        <small className="muted">순위 문구는 12자까지 입력할 수 있습니다. 비워 두면 자동으로 작성합니다.</small>
        {Array.from({ length: rankCount }, (_, index) => {
          const rank = index + 1;
          return <RankClipSlot key={rank} rank={rank} clip={rankClips[rank]}
            label={rankLabels[rank] || ""} selected={activeRank === rank} waiting={waiting} error={errors[rank]}
            onLabel={(value) => { assign("rankLabels", { ...rankLabels, [rank]: value }); setSelected(rank); }}
            onUpload={(file) => upload(rank, file)} onChange={(fields) => onChange(rank, fields)}
            onRemove={() => { onRemove(rank); setErrors((old) => ({ ...old, [rank]: "" })); }}
            onPreview={() => setSelected(rank)} />;
        })}
        {sourceClips.length > 0 && <ClipRights checked={form.rankRightsConfirmed} disabled={!!waiting}
          onChange={(value) => assign("rankRightsConfirmed", value)} />}
      </fieldset>
      <div className="form-two">
        <label>주제 <small className="muted">(선택)</small>
          <input maxLength={500} value={form.topic || ""} onChange={(event) => assign("topic", event.target.value)} /></label>
        <label>프로젝트명 <small className="muted">(선택)</small>
          <input maxLength={150} value={form.title} onChange={(event) => assign("title", event.target.value)} /></label>
      </div>
    </section>
    <section className="panel create-panel" aria-labelledby="create-options-title">
      <h2 id="create-options-title">제작 옵션</h2>
      <FilmOptions film={film} footage sourceDuration narration={audioMode === "narration"} ranking>
        <FootageAudioSelect value={audioMode} onChange={(value) => assign("audio_mode", value)} />
      </FilmOptions>
    </section>
  </RankingWorkspace>;
}

export function CreatePage({ initialMode, initialWorkflow, initialReference, onModeChange, onBack, onCreate, pending, explain }) {
  const [form, setForm] = useState({ id: "", title: "", mode: initialMode, model: "large-v3",
    link: isYouTubeLink(initialReference) ? initialReference.trim() : "",
    shorts_workflow: ["footage", "ranking"].includes(initialWorkflow) ? initialWorkflow : "edit",
    clips: [], find_clips: true, sourceMethod: "file", rankHeadline: ["", ""], rankFrame: DEFAULT_RANK_FRAME,
    rankClips: {}, rankLabels: {}, rankRightsConfirmed: false });
  const [uploads, setUploads] = useState({});
  const [waiting, setWaiting] = useState("");
  const [error, setError] = useState("");
  const [importNote, setImportNote] = useState("");
  const heading = useRef(null);
  const importing = useRef(null);
  const input = useRef();
  const activeUpload = useRef("src");
  const fields = [["src", "화면 영상"], ["face", "얼굴 카메라"], ["audio", "외장 음성"], ["script", "대본"]];
  const assign = (key, value) => setForm((old) => ({
    ...old, [key]: value, ...(key === "source_url" && old.source_url?.trim() !== value.trim() ? { link_rights: false, link_clip: null } : {}),
  }));
  const ranking = form.mode === "shorts" && form.shorts_workflow === "ranking";
  const rightsConfirmed = ranking ? form.rankRightsConfirmed : form.rights_confirmed;
  const footage = ranking || (form.mode === "shorts" && form.shorts_workflow === "footage");
  const [editExisting, setEditExisting] = useState(initialWorkflow === "dub");
  const [folderEdit, setFolderEdit] = useState(initialWorkflow === "dub");
  const [dubDraft, setDubDraft] = useState(emptyDub);
  const tokens = useRef(new WeakMap());
  const dubbed = form.mode === "longform" && editExisting && folderEdit;
  const [minutes, setMinutes] = useState("10");
  const longform = form.mode === "longform" && !editExisting;
  const film = form.mode === "film" || footage || longform;
  const fromUrl = footage && !ranking && form.sourceMethod === "url";
  const linked = fromUrl && form.link_clip?.requestUrl === form.source_url?.trim() ? form.link_clip : null;
  const scripted = footage && !ranking && !!form.narration_text?.trim();
  const sourceDuration = ranking || (scripted && form.clips.length > 0) || fromUrl || (footage && form.clips.length > 0 && form.duration_mode !== "edited");
  const audioMode = scripted ? "narration" : sourceDuration ? form.audio_mode || "source" : "narration";
  const shared = useFilmOptions(film || dubbed);
  // 롱폼 기본값이 기획이나 쇼츠의 마지막 설정을 덮어쓰지 않게 합니다.
  const filmOptions = { ...shared, longform, minutes, setMinutes };
  if (shared.options && longform) {
    filmOptions.options = { ...shared.options, aspect: "16:9", seconds: Number(minutes) * 60 };
  } else if (shared.options && footage && shared.options.seconds > 180) {
    filmOptions.options = { ...shared.options, seconds: "auto" };
  }
  const rankCount = form.rankCount ?? filmOptions.rankCounts?.default ?? 5;
  const sourceClips = ranking ? Object.values(form.rankClips).filter((clip) => clip.assigned_rank <= rankCount) : form.clips;
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    return () => importing.current?.abort();
  }, []);
  const sendUpload = (file) => api(`/api/uploads?filename=${encodeURIComponent(file.name)}`, undefined, {
    method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
  });
  async function sendClip(file) {
    const extension = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    if (file.size > 180 * 1024 * 1024 || !CLIP_ACCEPT.split(",").includes(extension)) {
      throw new Error(`지원하는 영상 파일을 180MB 이하로 선택해 주세요. ${file.name}`);
    }
    const result = await sendUpload(file);
    return { token: result.token, name: result.filename.slice(0, 180), start: 0, end: null, top: 0, bottom: 0 };
  }
  async function upload(file, key) {
    if (!file) return;
    setWaiting(key); setError("");
    try {
      const result = await sendUpload(file);
      setUploads((old) => ({ ...old, [key]: result.filename }));
      assign(key, result.token);
    } catch (err) { setError(err.message); }
    finally { setWaiting(""); }
  }
  async function uploadClips(files) {
    const limit = 4;
    const available = limit - form.clips.length;
    if (!files.length || available <= 0) return;
    setWaiting("clips");
    setError(files.length > available ? `클립은 최대 ${limit}개까지 넣을 수 있습니다.` : "");
    try {
      for (const file of [...files].slice(0, available)) {
        const clip = await sendClip(file);
        setForm((old) => ({ ...old, rights_confirmed: false,
          clips: [...old.clips, clip] }));
      }
    } catch (err) { setError(err.message); }
    finally { setWaiting(""); }
  }
  async function uploadRankClip(rank, file) {
    setWaiting(`rank:${rank}`);
    setError("");
    try {
      const clip = await sendClip(file);
      setForm((old) => ({ ...old, rankRightsConfirmed: false,
        rankClips: { ...old.rankClips, [rank]: { ...clip, assigned_rank: rank } } }));
    } finally { setWaiting(""); }
  }
  function removeRankClip(rank) {
    setForm((old) => {
      const rankClips = { ...old.rankClips };
      delete rankClips[rank];
      return { ...old, rankClips, rankRightsConfirmed: false };
    });
  }
  function changeRankClip(rank, fields) {
    setForm((old) => ({ ...old, rankClips: { ...old.rankClips, [rank]: { ...old.rankClips[rank], ...fields } } }));
  }
  async function importClip() {
    const requestUrl = form.source_url.trim();
    const controller = new AbortController();
    const { signal } = controller;
    importing.current = controller;
    setWaiting("youtube-clip");
    setImportNote("YouTube에서 편집용 화면을 요청하고 있습니다.");
    setError("");
    try {
      const job = await api("/api/film/youtube-preview", { url: requestUrl, rights_confirmed: form.link_rights }, { signal });
      for (let attempt = 0; attempt < 180 && !signal.aborted; attempt++) {
        const status = await api(`/api/jobs/${encodeURIComponent(job.id)}`, undefined, { signal });
        if (status.status === "blocked") throw new Error(status.log?.at(-1) || "영상을 불러오지 못했습니다.");
        if (status.status === "done") {
          const info = await api(`/api/uploads/${encodeURIComponent(job.token)}/youtube`, undefined, { signal });
          assign("link_clip", { ...info, requestUrl, start: 0, end: info.duration,
            top: 0, bottom: 0, left: 0, right: 0 });
          return;
        }
        if (status.log?.length) setImportNote(status.log.at(-1));
        await new Promise((resolve) => setTimeout(resolve, 1200));
      }
      throw new Error("영상 준비 시간이 길어졌습니다. 원본 파일을 직접 추가할 수 있습니다.");
    } catch (err) { if (!signal.aborted) setError(err.message); }
    finally { if (!signal.aborted) setWaiting(""); importing.current = null; }
  }
  const busy = Boolean(waiting || pending);
  const changeWorkflow = (workflow) => {
    assign("shorts_workflow", workflow);
    onModeChange("shorts", workflow);
  };
  return <main className="create-page" aria-labelledby="create-title">
    <header className="create-page-head">
      <h1 id="create-title" ref={heading} tabIndex={-1}>새로 만들기</h1>
      <button type="button" className="button soft" onClick={onBack}>이전 화면</button>
    </header>
    <form className="new-form" onSubmit={async (event) => {
      event.preventDefault();
      if (busy) return;
      setWaiting("create"); setError("");
      if (dubbed) {
        try {
          const payload = await uploadDub(dubDraft, sendUpload, setWaiting, tokens.current);
          setWaiting("create");
          await onCreate({...payload, title: form.title, id: filmId(form.title)});
        } catch (err) { setError(err.message); }
        finally { setWaiting(""); }
        return;
      }
      if (ranking && sourceClips.length !== rankCount) {
        setError(`1위부터 ${rankCount}위까지 영상을 모두 추가해 주세요.`);
        setWaiting(""); return;
      }
      if (ranking && sourceClips.some((clip) => !clip.credit?.trim())) {
        setError("각 영상의 출처를 적어 주세요.");
        setWaiting(""); return;
      }
      if (footage && !ranking && form.clips.length > 4) {
        setError("실사 클립을 4개 이하로 줄여 주세요."); setWaiting(""); return;
      }
      if (fromUrl && (!isYouTubeLink(form.source_url) || !linked || !form.link_rights)) {
        setError("가운데 넣을 YouTube 영상의 주소와 권한을 확인한 뒤, 미리보기에서 화면과 구간을 골라 주세요.");
        setWaiting(""); return;
      }
      if (film && !scripted && !fromUrl && !(footage && sourceClips.length) && !(form.link || "").trim() && !(form.topic || "").trim()) { setError("참고 링크나 주제 중 하나는 넣어 주세요."); setWaiting(""); return; }
      if (linked && linked.end - linked.start < 2) {
        setError("원본에서 2초 이상의 구간을 골라 주세요."); setWaiting(""); return;
      }
      if (!scripted && linked && Math.round((linked.end - linked.start) * 30) > 180 * 30) {
        setError("쇼츠에 쓸 원본 구간을 180초 이하로 골라 주세요."); setWaiting(""); return;
      }
      if (footage && !linked && ((!sourceClips.length && !form.find_clips) || (sourceClips.length && !rightsConfirmed))) {
        setError(sourceClips.length ? "클립의 편집·게시 권한을 확인해 주세요." : "파일을 추가하거나 관련 클립 검색을 켜 주세요.");
        setWaiting(""); return;
      }
      if (film && !filmOptions.options) { setError("제작 옵션을 불러오는 중입니다. 잠시 뒤 다시 눌러 주세요."); setWaiting(""); return; }
      const { narration_text, framing, clips, find_clips, rights_confirmed, link_clip, link_rights, sourceMethod, source_url, audio_mode, duration_mode, manual_edit,
        criterion, rankCount: chosenCount, rankHeadline, rankFrame, rankClips, rankLabels, rankRightsConfirmed, ...base } = form;
      const headlines = rankHeadline.map((line) => line.trim());
      const clipRows = linked ? [{
        token: linked.token, name: linked.name, start: linked.start, end: linked.end,
        left: linked.left, right: linked.right, top: linked.top, bottom: linked.bottom,
      }] : ranking ? sourceClips.map((clip) => ({ ...clip, assigned_label: rankLabels[clip.assigned_rank] || "" })) : sourceClips;
      try {
        await onCreate(film ? { ...base, ...(longform ? { mode: "film" } : {}), id: filmId(form.title), ...filmPayload(filmOptions.options, footage),
          ...(ranking ? { ranking: { criterion: criterion.trim(), frame: rankFrame,
            headline: headlines.some(Boolean) ? headlines : null }, link: undefined, autopilot: true } : {}),
          ...(scripted ? { narration_text } : {}),
          ...(footage && !ranking ? { framing: framing || "center" } : {}),
          ...(footage ? { clips: clipRows, linked_dub: !!linked, find_clips: !sourceDuration && find_clips,
            duration_mode: sourceDuration ? "source" : "edited", audio_mode: audioMode, manual_edit: ranking || (sourceDuration && !!manual_edit),
            ...(linked ? { source_url: linked.requestUrl } : {}),
            rights_confirmed: linked ? link_rights : rightsConfirmed, aspect: "9:16" } : {}) } : base);
      } catch (err) { setError(err.message); }
      finally { setWaiting(""); }
    }}>
      <section className="panel create-panel" aria-labelledby="create-mode-title">
        <h2 id="create-mode-title">제작 유형</h2>
        <div className="form-modes" role="group" aria-labelledby="create-mode-title">{Object.entries(MODES).map(([key, label]) => <button type="button" key={key} aria-pressed={form.mode === key}
          className={form.mode === key ? "selected" : ""} disabled={busy} onClick={() => { assign("mode", key); onModeChange(key, form.shorts_workflow); }}>{label}</button>)}</div>
        {form.mode === "longform" && <div className="film-modes" role="group" aria-label="롱폼 제작 방식">
          <button type="button" aria-pressed={!editExisting} disabled={busy} className={!editExisting ? "selected" : ""}
            onClick={() => setEditExisting(false)}>
            <b>AI로 만들기</b><small>주제나 링크를 넣으면 장별로 대본을 쓰고 한 편의 가로 영상을 만듭니다.</small></button>
          <button type="button" aria-pressed={editExisting} disabled={busy} className={editExisting ? "selected" : ""}
            onClick={() => setEditExisting(true)}>
            <b>기존 영상 편집</b><small>영상 한 개를 편집하거나 폴더 속 영상을 더빙에 맞춰 연결합니다.</small></button>
        </div>}
        {form.mode === "shorts" && <div className="film-modes shorts-workflows" role="group" aria-label="쇼츠 제작 방식">
          <button type="button" aria-pressed={!footage} disabled={busy} className={!footage ? "selected" : ""} onClick={() => changeWorkflow("edit")}>
            <b>기존 영상 편집</b><small>촬영한 영상과 음성을 편집해 쇼츠를 만듭니다.</small></button>
          <button type="button" aria-pressed={footage && !ranking} disabled={busy} className={footage && !ranking ? "selected" : ""} onClick={() => changeWorkflow("footage")}>
            <b>실사 클립으로 만들기</b><small>원본 화면에 채널 제목 띠를 넣고 쓸 오디오를 고릅니다.</small></button>
          <button type="button" aria-pressed={ranking} disabled={busy} className={ranking ? "selected" : ""} onClick={() => changeWorkflow("ranking")}>
            <b>순위 쇼츠</b><small>클립을 비교하고 순위와 재생 순서를 정합니다.</small></button>
        </div>}
      </section>
      {ranking && <RankCreateFields form={form} assign={assign} film={filmOptions} audioMode={audioMode} rankCount={rankCount} sourceClips={sourceClips}
        onCountChange={(value) => { assign("rankCount", value); setError(""); }}
        onUpload={uploadRankClip} onChange={changeRankClip} onRemove={removeRankClip}
        waiting={waiting || (pending ? "create" : "")} />}
      {film && !ranking && <FilmFields key={footage ? "footage" : "animation"} form={form} assign={assign} footage={footage} film={filmOptions}
        sourceDuration={sourceDuration} audioMode={audioMode}>
        {footage && <ClipInputs form={form} linked={linked} assign={assign} onUpload={uploadClips} onImport={importClip}
          waiting={waiting || (pending ? "create" : "")} importNote={importNote} />}
      </FilmFields>}
      {form.mode === "longform" && editExisting && <div className="film-modes" role="group" aria-label="영상 편집 방식">
        <button type="button" disabled={busy} aria-pressed={!folderEdit} className={!folderEdit ? "selected" : ""}
          onClick={() => { setFolderEdit(false); setError(""); }}><b>녹화 영상 한 개</b><small>화면과 얼굴 카메라, 녹음한 음성을 동기화합니다.</small></button>
        <button type="button" disabled={busy} aria-pressed={folderEdit} className={folderEdit ? "selected" : ""}
          onClick={() => { setFolderEdit(true); setError(""); }}><b>폴더 영상 + 더빙</b><small>여러 영상을 더빙과 대본에 맞춰 한 편으로 편집합니다.</small></button>
      </div>}
      {dubbed && <DubFields catalog={shared.catalog} draft={dubDraft} update={setDubDraft} busy={busy} title={form.title} setTitle={v => assign("title", v)} error={setError} />}
      {!film && !dubbed && <section className="panel create-panel" aria-labelledby="create-media-title">
        <h2 id="create-media-title">콘텐츠 입력</h2>
        <div className="form-two"><label>프로젝트 ID<input required placeholder="my-edit" value={form.id} pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,95}" onChange={(event) => assign("id", event.target.value)} /></label>
          <label>제목<input placeholder="작품 이름" value={form.title} onChange={(event) => assign("title", event.target.value)} /></label></div>
        {form.mode !== "gen" && <><input type="file" hidden ref={input} onChange={(event) => { upload(event.target.files?.[0], activeUpload.current); event.target.value = ""; }} />
        {fields.map(([key, label]) => <div className="file-drop" key={key} onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); upload(event.dataTransfer.files[0], key); }}>
          <Icon name={key === "audio" ? "mic" : key === "script" ? "file" : "film"} />
          <label>{label}<input aria-label={`${label} 경로`} value={uploads[key] || form[key] || ""} placeholder="파일 또는 절대 경로" onChange={(event) => { setUploads((old) => ({ ...old, [key]: "" })); assign(key, event.target.value); }} /></label>
          <button type="button" className="button soft tiny" disabled={busy} onClick={() => { activeUpload.current = key; input.current.click(); }}><Icon name="upload" size={14} />{waiting === key ? "업로드 중" : "선택"}</button>
        </div>)}
        <div className="form-two"><label>고유명사 힌트<input placeholder="쉼표로 구분" onChange={(event) => assign("hint", event.target.value)} /></label>
          <label>받아쓰기 모델<select value={form.model} onChange={(event) => assign("model", event.target.value)}><option value="large-v3">large-v3</option><option value="small">small</option></select></label></div>
        </>}
        <Flow onExplain={explain} />
      </section>}
      <footer className="panel create-actions">
        {error && <div className="error-inline" role="alert">{error}</div>}
        {dubbed && waiting && waiting !== "create" && <span role="status">{waiting}</span>}
        {(waiting === "create" || pending) && <span className="muted" role="status">프로젝트를 준비하고 있습니다.</span>}
        <div className="form-actions">
          <button type="button" className="button soft" onClick={onBack}>취소</button>
          <button className="button primary" disabled={busy}>{waiting === "create" || pending ? "프로젝트 생성 중" : "프로젝트 생성"}</button>
        </div>
      </footer>
    </form>
  </main>;
}

