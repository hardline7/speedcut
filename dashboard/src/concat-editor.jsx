import React, { useCallback, useEffect, useState } from "react";
import { api, link } from "./model";
import { Modal } from "./widgets";
import { RequestBox } from "./request-box";

const stateLabels = { queued: "PC 대기 중", claimed: "PC에서 편집 중", done: "저장 완료", failed: "작업 실패", cancelled: "취소됨" };
const modeLabels = { window: "앱 연결", headless: "헤드리스" };

export function ConcatEditor({ projectId, onClose }) {
  const endpoint = `${link(projectId)}/concat`;
  const [data, setData] = useState(null);
  const [worker, setWorker] = useState("");
  const [agent, setAgent] = useState("codex");
  const [request, setRequest] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [renderJob, setRenderJob] = useState("");
  const [launch, setLaunch] = useState(null);
  const [local, setLocal] = useState(true);
  const [drafts, setDrafts] = useState({});
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    const refresh = async () => {
      try {
        const next = await api(endpoint, undefined, { signal: controller.signal, cache: "no-store" });
        setData(next);
        if (next.current) setDrafts(await api(`${endpoint}/local`, undefined, { signal: controller.signal, cache: "no-store" }));
        const connectedSaved = next.jobs.find(row => row.status === "done" && row.result &&
          next.workers.some(machine => machine.name === row.worker && machine.open));
        setWorker(name => name || connectedSaved?.worker || (next.workers.length === 1 ? next.workers[0].name : ""));
      } catch (reason) {
        if (!controller.signal.aborted) setError(reason.message);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, 3000);
      }
    };
    refresh();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [endpoint]);

  useEffect(() => {
    if (!renderJob) return;
    const controller = new AbortController();
    let timer;
    const check = async () => {
      try {
        const row = await api(`/api/jobs/${renderJob}`, undefined, { signal: controller.signal });
        if (row.status === "running") timer = window.setTimeout(check, 2000);
        else {
          if (row.status !== "done") setError(row.log?.at(-1) || "Concat 렌더에 실패했습니다.");
          else {
            setData(await api(endpoint, undefined, { signal: controller.signal }));
            setLaunch(null);
            setNotice("새 버전으로 렌더했습니다. 저장된 버전에서 영상을 확인하세요.");
          }
          setRenderJob("");
        }
      } catch (reason) {
        if (!controller.signal.aborted) { setError(reason.message); setRenderJob(""); }
      }
    };
    check();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [endpoint, renderJob]);

  const latest = data?.jobs[0];
  const active = latest && ["queued", "claimed"].includes(latest.status);
  const connected = data?.workers.find(row => row.name === worker);
  const showSetup = data && (!data.workers.length || connected?.mode === "headless");
  const saved = data?.jobs.find(row => row.status === "done" && row.worker === worker)?.result ||
    (!worker ? data?.jobs.find(row => row.status === "done")?.result : null);
  const current = data?.current;
  const machine = data?.workers.find(row => row.name === current?.worker && row.layered);
  const launchMachine = current ? machine : saved ? connected : null;
  const opening = ["sending", "queued", "claimed", "starting", "downloading"].includes(launch?.status);
  const ready = Boolean(data?.available && connected?.version && !active && !sending && !opening);
  const openWindow = useCallback(async (name, version = null) => {

    setError("");
    setLaunch({ status: "sending", name, version });
    try {
      if (local && version) {
        const { id, code } = await api(`${endpoint}/local`, { version });
        if (!/^[a-zA-Z0-9_-]{43}$/.test(code)) throw new Error("연결 요청을 확인하지 못했습니다.");
        setLaunch({ status: "waiting", id, name, version, local: true });
        window.location.assign(`speedcut-concat://open/${code}?origin=${encodeURIComponent(window.location.origin)}`);
        return;
      }
      const result = await api(`${endpoint}/open`, { worker: name, version });
      setLaunch({ ...result, name, version });
    } catch (reason) {
      setLaunch({ status: "failed", error: reason.message, name, version });
    }
  }, [endpoint, local]);

  const launchId = launch?.id;
  const localLaunch = launch?.local;
  useEffect(() => {
    if (!launchId) return;
    const controller = new AbortController();
    let timer;
    const poll = async () => {
      try {
        const result = await api(`${endpoint}/${localLaunch ? "local" : "open"}/${launchId}`, undefined, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (["queued", "claimed", "waiting", "starting", "downloading"].includes(result.status)) {
          setLaunch(prev => ({ ...prev, ...result }));
          timer = window.setTimeout(poll, 1300);
        }
        else setLaunch(prev => ({ ...prev, ...result, id: null }));
      } catch (reason) {
        if (!controller.signal.aborted) setLaunch(prev => ({ ...prev, id: null, status: "failed", error: reason.message }));
      }
    };
    poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [endpoint, launchId, localLaunch]);

  const openControls = <section className="concat-job">
    {launchMachine?.open ? <>
      <p aria-live="polite" role={launch?.error ? "alert" : undefined} className={launch?.error ? "error-inline" : "muted"}>
        {launch?.error || (opening ? `${launchMachine.name}에서 Concat 프로젝트를 여는 중입니다.` :
          launch?.status === "done" ? `${launchMachine.name}의 Concat에서 프로젝트를 열었습니다.` : "PC의 Concat에서 바로 엽니다.")}
      </p>
      {launch?.status !== "done" && <button type="button" className="button soft tiny"
        disabled={opening || Boolean(renderJob) || Boolean(active)} onClick={() => openWindow(launchMachine.name)}>
        {launch?.status === "failed" ? "다시 열기" : "Concat에서 열기"}
      </button>}
    </> : launchMachine ? <small className="muted">한 번 설치하면 Windows 로그인 때 워커가 자동으로 시작합니다. <a href="/api/concat-worker/windows">Windows Concat 워커 설치</a></small>
      : <small className="muted">프로젝트가 저장된 PC의 Concat 연결을 확인해 주세요. <a href="/api/concat-worker/windows">Windows 자동 시작 설정</a></small>}
  </section>;
  const send = async (text) => {
    setSending(true);
    setError("");
    try {
      const job = await api(endpoint, { worker, agent, request: text });
      setData(old => ({ ...old, jobs: [{ ...job, request: text }, ...old.jobs] }));
      setRequest("");
    } catch (reason) {
      setError(reason.message);
    } finally {
      setSending(false);
    }
  };

  const cancel = async () => {
    setSending(true);
    setError("");
    try {
      await api(`${endpoint}/${latest.id}/cancel`, {});
      setData(old => ({ ...old, jobs: old.jobs.map(row => row.id === latest.id ? { ...row, status: "cancelled" } : row) }));
    } catch (reason) {
      setError(reason.message);
    } finally {
      setSending(false);
    }
  };

  if (data?.layered || data?.current) {
    const selected = launch?.version ? data.versions.find(row => row.version === launch.version) : current;
    const selectedPC = data.workers.find(row => row.name === selected?.worker);
    const number = data.versions.length - data.versions.findIndex(row => row.version === selected?.version);
    const opened = ["opened", "background"].includes(launch?.status);
    const localHint = {
      sending: "이 PC에서 열기 요청을 준비합니다.",
      waiting: "브라우저에서 앱 열기를 허용하세요. 창이 뜨지 않으면 연결 앱 설치 후 다시 눌러 주세요.",
      starting: "이 PC에서 Concat을 확인하고 있습니다.",
      downloading: `버전 ${number}의 영상과 편집 파일을 이 PC에 가져오고 있습니다.`,
      opened: `이 PC에서 버전 ${number}의 Concat 창을 확인했습니다.`,
      background: `버전 ${number}이 열렸습니다. 작업 표시줄에서 Concat 창을 선택하세요.`,
      missing: "이 PC에 Concat을 먼저 설치하세요.",
      failed: "이 PC에서 프로젝트 창을 확인하지 못했습니다. 연결 앱의 안내를 확인하세요.",
      cancelled: "열기 요청을 취소했습니다.",
    }[launch?.status];
    const render = async (row, revision) => {
      setNotice("");
      setError("");
      setSending(true);
      try {
        const job = await api(`${endpoint}/render`, {
          worker: row.worker, version: row.version, current_version: current.version, local_revision: revision,
        });
        setRenderJob(job.id);
      } catch (reason) {
        setError(reason.message);
      } finally {
        setSending(false);
      }
    };
    return <Modal title="Concat 편집 프로젝트" onClose={onClose} large>
      <div className="new-form concat-form">
        {!current ? <p>첫 편집 프로젝트를 준비하고 있습니다.</p> : <>
          <div className="concat-destination" role="group" aria-label="Concat 실행 위치">
            {[true, false].map(here => <button type="button" key={String(here)} aria-pressed={local === here}
              className="button soft" disabled={opening || sending || !!renderJob}
              onClick={() => { setLocal(here); setLaunch(null); setError(""); }}>
              {here ? "이 PC · Windows" : `렌더 PC · ${current.worker}`}
            </button>)}
          </div>
          <div className="concat-connection" aria-live="polite">
            {local ? <>
              <div className="concat-setup"><strong>이 PC에서 저장하면 자동 동기화</strong>
                <a className="button soft" href="/api/concat-local/windows" download>Windows 연결 앱 받기</a></div>
              <p>연결 앱을 한 번 설치하거나 업데이트하세요. 이 PC에서 열고 저장하면 아래에 저장 시각이 표시됩니다.</p>
              <small>원본 파일을 사용한 컷, 자막, 음량 등 타임라인 변경을 전송합니다. 새 외부 파일은 지원하지 않습니다.</small>
              {opened && !launch.sync && <strong role="alert">이전 연결 앱입니다. 위에서 새 앱을 받아 실행한 뒤 다시 열어 주세요.</strong>}
              {(launch?.error || localHint) && <strong role="status">{launch?.error || localHint}</strong>}
            </> : <>
              <strong>{selected?.worker} · {selectedPC?.version ? modeLabels[selectedPC.mode] :
                selectedPC?.open ? "워커 연결됨" : "워커 연결 대기"}</strong>
              <p>{launch?.error || (opening ? `렌더 PC에서 버전 ${number}을 여는 중입니다…`
                : launch?.status === "done" ? `${selected.worker}에서 열기 요청을 처리했습니다. 렌더 PC의 화면을 확인하세요.`
                : "이 브라우저가 아닌 렌더 PC에서 Concat을 엽니다.")}</p>
              {!selectedPC?.open && <a href="/api/concat-worker/windows">Windows Concat 워커 설치 파일 받기 (ZIP)</a>}
            </>}
          </div>
          {notice && <strong role="status">{notice}</strong>}
          <section className="concat-versions">
            <strong>저장된 버전</strong>
            {data.versions.map((row, index) => {
              const n = data.versions.length - index;
              const draft = drafts[row.version];
              const renderable = data.workers.some(pc => pc.name === row.worker && pc.layered && pc.version);
              const chosen = row.version === selected?.version;
              const online = data.workers.some(pc => pc.name === row.worker && pc.open);
              const disabled = (!local && (!online || row.superseded)) || opening || active || sending || !!renderJob;
              return <div key={row.version} className="concat-version" data-selected={chosen}>
                <div>
                  <strong>버전 {n}{row.version === current.version && " · 최신"}</strong>
                  {chosen && opened && <b>열기 완료</b>}
                  <p>{row.duration.toFixed(2)}초 · 자막 {row.captions.length}개 · 내레이션 {row.narration_muted ? "꺼짐" : "켜짐"} · BGM {row.has_music ? "있음" : "없음"}</p>
                  {!local && (row.superseded ? <small>PC에 더 새 편집본이 있어 이 버전은 ZIP 백업만 제공합니다.</small>
                    : !online && <small>{row.worker} 연결 대기</small>)}
                </div>
                <div className="concat-actions">
                  <a href={`${endpoint}/versions/${row.version}/final.mp4`} target="_blank" rel="noreferrer">영상 보기</a>
                  <a href={`${endpoint}/versions/${row.version}/edit.zip`} download>ZIP 백업</a>
                  <button type="button" className={`button ${chosen ? "primary" : "soft"}`}
                    aria-label={`버전 ${n} ${local ? "이 PC" : "렌더 PC"}에서 열기`} disabled={disabled} onClick={() => openWindow(row.worker, row.version)}>
                    {chosen && opening ? "여는 중…" : local ? chosen && opened ? "이 PC에서 다시 열기" : "이 PC에서 열기" : "렌더 PC에서 열기"}
                  </button>
                </div>
                {local && (draft?.error || draft?.revision) && <div className="concat-sync" aria-live="polite">
                  {draft.error ? <span role="alert" className="error-inline">{draft.error}</span> : <>
                    <div>
                      <strong>이 PC 저장본 · {new Date(draft.saved).toLocaleString("ko-KR")}</strong>
                      <p>{draft.received ? `${row.worker} 동기화 완료` : draft.supported ? `${row.worker} 전송 중` :
                        "스피드컷 저장 완료 · 렌더할 때 PC로 자동 전송"}
                        {!renderable && ` · ${row.worker} 연결 대기`}</p>
                      {!draft.supported && !draft.received && <a href="/api/concat-worker/windows">저장 즉시 전송하려면 렌더 PC 워커 업데이트</a>}
                    </div>
                    <button type="button" className="button primary" disabled={!renderable || disabled}
                      onClick={() => render(row, draft.revision)}>
                      {renderJob ? "렌더 중…" : "이 저장본을 새 버전으로 렌더"}
                    </button>
                  </>}
                </div>}
              </div>;
            })}
          </section>
          {!local && <div className="form-actions">
            <small className="muted">렌더 PC에서 편집 내용을 저장하고 해당 프로젝트 창을 닫은 뒤 렌더하세요.</small>
            <button className="button primary" disabled={!selectedPC?.layered || !selectedPC.version || selected?.superseded ||
              sending || opening || Boolean(renderJob) || launch?.status === "failed"} onClick={() => render(selected)}>
              {renderJob ? "Concat에서 렌더 중…" : `버전 ${number} 편집본을 새 버전으로 렌더`}
            </button>
          </div>}
        </>}
        {error && <div className="error-inline" role="alert">{error}</div>}
      </div>
    </Modal>;
  }

  return <Modal title="렌더 PC의 Concat에서 편집" onClose={onClose} large>
    <form className="new-form concat-form" onSubmit={event => { event.preventDefault(); if (ready && request.trim()) send(request.trim()); }}>
      <p className="muted">완성 영상을 PC의 Concat 프로젝트로 가져옵니다. 이후 요청은 같은 로컬 타임라인에 저장됩니다.</p>
      <div className="concat-connection">
        <strong>{data ? data.workers.length ? "Concat MCP 연결됨" : "Concat MCP 연결 대기" : "PC 연결 확인 중"}</strong>
        {connected && <small className="muted">{connected.name} · {modeLabels[connected.mode]}</small>}
        {data && <details open={showSetup || undefined}>
          <summary>Windows PC 연결 방법</summary>
          <ol>
            <li>PC에서 Concat을 엽니다.</li>
            <li>Concat의 설정 → Automation에서 <b>Scripts and apps</b>를 켭니다.</li>
            <li><a href="/api/concat-worker/windows">새 Concat 워커</a>를 내려받아 압축을 풉니다.</li>
            <li>기존 Concat 워커 창을 닫습니다.</li>
            <li>새 <code>Start-Concat.cmd</code>를 한 번 실행하면 Windows 로그인 때 워커가 자동으로 시작합니다.</li>
          </ol>
        </details>}
      </div>
      {data && !data.available && <p className="muted">스피드컷에서 영상을 완성하면 Concat으로 보낼 수 있습니다.</p>}
      <div className="form-two">
        <label>저장할 PC
          <select value={worker} disabled={!data?.workers.length || Boolean(active) || sending || opening} onChange={event => { setWorker(event.target.value); setLaunch(null); }}>
            <option value="">{data?.workers.length ? "저장할 PC 선택" : "연결된 PC 없음"}</option>
            {worker && !connected && <option value={worker}>{worker} · 연결 끊김</option>}
            {data?.workers.map(row => <option key={row.name} value={row.name}>{row.name} · Concat {row.version} · {modeLabels[row.mode]}</option>)}
          </select>
        </label>
        <label>작업 모델
          <select value={agent} disabled={Boolean(active) || sending} onChange={event => setAgent(event.target.value)}>
            <option value="codex">Codex</option><option value="claude">Claude</option>
          </select>
        </label>
      </div>
      <RequestBox value={request} setValue={setRequest} autoFocus={false} rows={3}
        voiceHint="스피드컷이 녹음을 받아씁니다. 받아쓴 내용을 확인한 뒤 PC로 보낼 수 있습니다."
        placeholder="예: 3초부터 5초까지 잘라내고 전체 소리를 꺼줘" />
      <p className="muted">구간 자르기, 분할, 전체 볼륨 조절, 화면 문구 추가를 지원합니다. 완성 영상의 내레이션과 BGM은 하나의 음원으로 들어옵니다.</p>
      <p className="muted">앱 연결 모드에서는 Concat을 켜 두세요. 편집할 프로젝트는 요청 전에 닫고, 저장 후 Concat에서 열어 확인할 수 있습니다.</p>
      {latest && <section className="concat-job" aria-live="polite">
        <strong>{stateLabels[latest.status]} · {latest.worker}</strong>
        {latest.request && <p>{latest.request}</p>}
        {latest.status === "failed" && <p className="error-inline">{latest.error}</p>}
        {latest.result?.summary && <p>{latest.result.summary} · {latest.result.duration.toFixed(2)}초</p>}
        {latest.status === "queued" && <button type="button" className="button soft tiny" disabled={sending} onClick={cancel}>대기 취소</button>}
      </section>}
      {saved && openControls}
      {error && <div className="error-inline" role="alert">{error}</div>}
      <div className="form-actions">
        <button type="button" disabled={!ready} className="button soft" onClick={() => send("")}>프로젝트만 저장</button>
        <button disabled={!ready || !request.trim()} className="button primary">{sending ? "PC로 보내는 중…" : "편집해서 PC에 저장"}</button>
      </div>
    </form>
  </Modal>;
}
