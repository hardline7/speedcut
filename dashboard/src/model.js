export const EDIT_STEPS = [
  ["01_sync", "싱크 맞추기"], ["02_transcribe", "받아쓰기"],
  ["03_take_selection", "버벅임 찾기"], ["04_clean_cut", "습관어·무음 컷"],
  ["05_content_cut", "내용 컷"], ["06_visual_fx", "줌·PIP·블러"],
  ["07_rough_render", "가편 렌더"], ["08_reedit", "구성 재편집"],
  ["09_verify", "중간 검증"], ["10_final_render", "본편"],
  ["11_package", "제목·설명·목차"], ["12_report", "마무리 보고"], ["13_upload", "업로드"],
];
export const GEN_STEPS = [
  ["gen_prepare", "스토리보드·음성"], ["gen_motion", "모션그래픽"],
  ["gen_captions", "자막 정렬"], ["gen_audio", "오디오 마스터"],
  ["gen_compose", "영상 조립"], ["gen_publish", "품질 검사·완성"],
];
export const FILM_STEPS = [
  ["film_research", "자료 조사"], ["film_script", "대본"], ["film_voice", "음성(TTS)"],
  ["film_render", "애니메이션"], ["film_publish", "완성"],
];
export const FILM_REVIEW = Object.fromEntries(FILM_STEPS.slice(0, 3));
export const FILM_SOURCE = { official: "공식 자료", news: "뉴스 기사", community: "커뮤니티 반응", reference: "참고 영상", plan: "기획 메모", web: "기타 웹 자료" };
export const MODES = { film: "애니메이션", longform: "롱폼", shorts: "쇼츠", gen: "만들기" };   // 새로 만들기 탭 순서
export const FINISHES_ON_DONE = ["gen", "film"];   // 단계가 아니라 전체 DONE으로 끝나는 모드
const EDIT_LABEL = "EDIT";
export const studioName = (project) => ({ edit: EDIT_LABEL, gen: "GEN", shorts: "SHORTS", longform: "LONGFORM", film: "FILM" }[project?.studio_mode] || EDIT_LABEL);
export const projectLabel = (project) => MODES[project?.studio_mode] || MODES[project?.mode];
export const DRAFT_APPROVED = "가편 승인 · 본편 대기";
export const STATUSES = {
  RUNNING: ["ON EDIT", "running"], WAITING_HUMAN_REVIEW: ["REVIEW WAIT", "review"],
  WAITING_CLAUDE: ["Claude 작성 대기", "review"],
  BLOCKED: ["BLOCKED", "blocked"], READY: ["READY", "ready"],
};
export const num = (n) => (Number(n) || 0).toString().padStart(2, "0");
export const link = (id) => `/api/projects/${encodeURIComponent(id)}`;
export const seconds = (n) => `${(Number(n) || 0).toFixed(2)}s`;
export function clock(value = 0, hours = false) {
  const t = Math.floor(Math.max(0, value || 0));
  return `${hours ? num(Math.floor(t / 3600)) + ":" : ""}${num(Math.floor(t / 60) % (hours ? 60 : Infinity))}:${num(t % 60)}`;
}
export function date(iso) {
  if (!iso) return "—";
  return new Intl.DateTimeFormat("ko", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
}
export function status(project) {
  if (!project) return STATUSES.READY;
  const name = studioName(project);
  if (project.report_done || (FINISHES_ON_DONE.includes(project.mode) && project.status === "DONE")) return [`${name} DONE`, "done"];
  if (project.status === "RUNNING") return [`ON ${name}`, "running"];
  if (project.status === "READY" && project.approved) return [DRAFT_APPROVED, "approved"];
  return STATUSES[project.status] || STATUSES.READY;
}

export function mergeReplay(base, events) {
  const counters = {}, steps = {};
  let status = "READY", step = null, saved = 0, approved = false;
  for (const row of events) {
    if (row.type === "step_progress") {
      if (row.step) step = row.step;
      if (["RUNNING", "WAITING_HUMAN_REVIEW", "WAITING_CLAUDE", "READY"].includes(row.status)) status = row.status;
      if (row.status === "DONE" && (!row.step || row.progress === 1) && FINISHES_ON_DONE.includes(base.mode)) status = "DONE";
      if (row.status === "READY") approved = row.rough_approved ?? approved;
      if (row.status === "WAITING_HUMAN_REVIEW" && row.step === "07_rough_render") approved = false;
      if (row.step && ["RUNNING", "DONE", "BLOCKED"].includes(row.status)) steps[row.step] = { status: row.status, elapsed_sec: row.elapsed_sec };
      if (row.step === "07_rough_render" && approved) steps[row.step] = { ...steps[row.step], status: "DONE" };
    }
    if (row.status === "BLOCKED") status = "BLOCKED";
    if (row.type === "counter_update") {
      Object.assign(counters, row.counters || {});
      saved = row.saved_seconds ?? saved;
    }
  }
  return { ...base, status, step, events, counters, approved, report_done: status !== "WAITING_CLAUDE" && steps["12_report"]?.status === "DONE",
    manifest: { ...base.manifest, steps, saved_seconds: saved } };
}
export async function api(path, body, init) {
  const options = body === undefined ? init : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), ...init,
  };
  const response = await fetch(path, options);
  if (response.status === 401) { window.location.reload(); throw new Error("로그인이 필요합니다."); }   // 서버 로그인이 풀리면 로그인 화면으로
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    const detail = result.detail;
    const error = new Error(typeof detail === "string" ? detail : `요청을 완료할 수 없습니다 (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}
