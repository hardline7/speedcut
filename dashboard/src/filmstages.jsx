import React from "react";
import { Icon } from "./widgets";

// 애니메이션 단계(film_render)를 사람이 따라갈 수 있는 세부 단계로 나눕니다.
// 작업 AI가 "▶ 단계: <이름>"으로 알리면 그걸 따르고, 없으면 도구 사용 기록으로 짐작합니다.
const NEW = [
  ["read", "지침·브리프 읽기"], ["treatment", "연출안 쓰기"], ["assets", "자료·소스 준비"], ["scenes", "장면 만들기"],
  ["check", "화면 확인"], ["sound", "사운드 믹스"], ["render", "렌더"], ["final", "최종 점검"], ["wrap", "마무리"],
];
const REVISE = [
  ["read", "요청 분석"], ["scenes", "수정하기"], ["check", "화면 확인"], ["sound", "사운드 믹스"],
  ["render", "렌더"], ["final", "최종 점검"], ["wrap", "마무리"],
];
const AGENT = /^(Claude|Codex|Grok|Gemini|Antigravity) · /;
const START = /애니메이션을 만듭니다|끊긴 애니메이션 작업을 이어서|수정 요청을 반영해 다시 렌더/;

const MARKS = [
  ["wrap", /마무리|기록|납품/], ["final", /최종 점검|최종 확인|검수/], ["render", /렌더|빌드/], ["sound", /사운드|믹스|음악|효과음/],
  ["check", /화면 확인|정지 화면|스틸/], ["scenes", /장면|수정하기|코드/], ["assets", /자료|소스|에셋|데이터/],
  ["treatment", /연출안|트리트먼트|TREATMENT/i], ["read", /지침|브리프|요청 분석|읽기/],
];

function guess(text) {
  const [tool, ...rest] = text.split(" ");
  const detail = rest.join(" ");
  const writes = /^(Write|Edit|MultiEdit)$/.test(tool);
  if (tool === "끝") return "wrap";
  if (writes && /HANDOFF\.md|REVISIONS\.md|CREDITS/.test(detail)) return "wrap";
  if (/final_check|asrcheck|asr_check|loudnorm|ebur128|blackdetect|ffprobe[^;]*final|final\.mp4/.test(detail) && !/build\.sh/.test(detail)) return "final";
  if (/build\.sh|render\/video|video\.mjs|mux\.sh/.test(detail)) return "render";
  if (/mix\.py|mix\.wav|INSTRUMENTS|instruments|sfx\.py|music/.test(detail)) return "sound";
  if (/still\.mjs|readcheck|stills([\\/]|$)/.test(detail) || (tool === "Read" && /\.(jpe?g|png)$/i.test(detail))) return "check";
  if (writes && /TREATMENT\.md/.test(detail)) return "treatment";
  if (writes && /index\.html|main\.js|\.mjs$|\.css$|timeline\.json|cues|srt|fonts|scene/.test(detail)) return "scenes";
  if (/fetch|prep\.py|bake|Invoke-WebRequest|curl|raw([\\/]|$)|assets([\\/]|$)/.test(detail)) return "assets";
  if (writes && /tools([\\/]|$)/.test(detail)) return "assets";
  if (tool === "Skill" || /setup\.sh (check|demo)/.test(detail) ||
      (tool === "Read" && /SKILL|STYLE|DIRECTOR|TECHNIQUE|AGENTS|BRIEF|REVISION_REQUEST|HANDOFF|README|DEMO|TREATMENT/.test(detail))) return "read";
  return null;
}

export function filmStages(events, now = Date.now()) {
  const rows = events || [];
  let begin = -1;
  rows.forEach((row, index) => { if (START.test(row.message || "")) begin = index; });
  if (begin < 0) return null;
  const revise = /수정 요청/.test(rows[begin].message);
  const list = revise ? REVISE : NEW;
  const order = list.map(([key]) => key);
  const index = (key) => order.indexOf(key);
  const spent = {}, entered = {};
  let current = order[0], reached = 0, finished = false, clock = Date.parse(rows[begin].at), end = now;
  entered[current] = clock;
  // 한 행동이 기록되기까지 걸린 시간은 그 행동의 단계로 칩니다(무엇을 할지 생각하고 쓰는 시간).
  const tick = (key, at) => { spent[key] = (spent[key] || 0) + Math.max(0, at - clock); clock = at; };
  const move = (key, at) => {
    tick(key, at);
    if (key !== current) { current = key; entered[key] = at; }
    reached = Math.max(reached, index(key));
  };
  for (const row of rows.slice(begin + 1)) {
    const message = row.message || "";
    const at = Date.parse(row.at);
    if (/^완성: |^수정 \d+ 완료/.test(message)) { move(order.at(-1), at); finished = true; end = at; break; }
    if (!AGENT.test(message)) continue;
    const text = message.replace(AGENT, "");
    const marked = text.match(/^▶\s*단계[:：]\s*(.+)/);
    let key = marked ? MARKS.find(([, pattern]) => pattern.test(marked[1]))?.[0] : guess(text);
    if (revise && (key === "treatment" || key === "assets")) key = "scenes";
    if (key && !marked) {
      // 도구 기록만으로 짐작할 때의 순서 규칙: 렌더는 장면 뒤, 점검·마무리는 렌더 뒤, 읽기·연출안으로는 장면 뒤에 돌아가지 않음
      const loop = ["assets", "scenes", "check", "sound"].includes(key);
      if (["check", "sound", "render"].includes(key) && reached < index("scenes")) key = null;
      else if (["final", "wrap"].includes(key) && reached < index("render")) key = null;
      else if (key === "assets" && reached >= index("scenes")) key = "scenes";
      else if (index(key) < index(current) && !loop && !(key === "treatment" && reached < index("scenes"))) key = null;
      if (key === "wrap" && reached < index("final")) key = "final";
    }
    if (!key || index(key) < 0) tick(current, at);
    else move(key, at);
  }
  spent[current] = (spent[current] || 0) + Math.max(0, end - clock);
  const at = index(current);
  const minutes = (ms) => Math.floor((ms || 0) / 60000);
  const stages = list.map(([key, label], i) => ({
    key, label, minutes: spent[key] === undefined ? null : minutes(spent[key]),
    state: !finished && key === current ? "now" : i <= reached ? "done" : "todo",
  }));
  const total = minutes(end - Date.parse(rows[begin].at));
  return { revise, stages, total, finished,
    current: finished ? null : { index: at, count: list.length, label: list[at][1], minutes: minutes(now - entered[current]) } };
}

export function FilmStages({ events, now }) {
  const info = filmStages(events, now);
  if (!info) return null;
  return <li className="film-substeps" aria-label="애니메이션 세부 단계">
    <div className="film-substeps-head">{info.revise ? "수정 작업" : "애니메이션 제작"} · {info.finished ? `${info.total}분 걸림` : `${info.total}분째`}</div>
    <ol>{info.stages.map((row, index) => <li key={row.key} className={`sub-${row.state}`}>
      <span className="sub-mark">{row.state === "done" ? <Icon name="check" size={10} /> : row.state === "now" ? <i className="plan-spinner small" /> : index + 1}</span>
      <span className="sub-label">{row.label}</span>
      {row.minutes !== null && row.state !== "todo" && <small>{row.state === "now" ? `${info.current.minutes}분째` : row.minutes ? `${row.minutes}분` : "1분 안"}</small>}
    </li>)}</ol>
  </li>;
}
