"""기획: 주제마다 선택한 AI가 웹을 검색해 영상 아이템 10개를 찾아옵니다.

아이템마다 제목, 핵심 내용 5줄, 이슈/꾸준 구분, 출처, (확인된) YouTube 참고 영상을 남깁니다.
고른 아이템은 애니메이션 프로젝트로 만들어 한 번에 하나씩 순서대로 제작합니다.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import os
import re
import subprocess
import sys

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

from speedcut import agents
from speedcut.film import idea_prompt, site_search
from speedcut.film import research
from speedcut.project import ProjectError, atomic_text, json_text, speedcut_home

CATEGORIES = {"it": "IT", "finance": "금융", "life": "생활"}
COUNT = 10


def folder() -> Path:
    return speedcut_home() / "ideas"


SearchModel = Literal["grok", "claude", "codex", "gemini"]
CATEGORY_KEY = r"^(?:it|finance|life|topic-[0-9a-f]{12})$"


class Topic(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: str | None = Field(default=None, pattern=CATEGORY_KEY)
    label: str = Field(min_length=1, max_length=40, pattern=r"^[^\x00-\x1f]+$")
    scope: str = Field(default="", max_length=300)
    model: SearchModel | None = None
    sites: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("sites")
    @classmethod
    def normalize_sites(cls, sites):
        return list(dict.fromkeys(site_search.domain(s) for s in sites))


class Catalog(BaseModel):
    model: SearchModel = "grok"
    topics: list[Topic]

    def labels(self):
        return {topic.id: topic.label for topic in self.topics}


def catalog(home=None):
    path = (home or speedcut_home()) / "ideas/topics.json"
    if not path.exists():
        return Catalog(topics=[Topic(id=k, label=v) for k, v in CATEGORIES.items()])
    return Catalog.model_validate_json(path.read_bytes())


def categories(home=None):
    return catalog(home).labels()


# IT는 last30days 스킬(Reddit·HN·X·YouTube·GitHub 등 최근 30일 화제)로 찾습니다.
SKILL_REPO = "mvanhorn/last30days-skill"


def last30days_skill() -> Path | None:
    """SpeedCut 전용 스킬 또는 기존 Grok 설치본."""
    if site_search.installed():
        return site_search.SKILL
    found = sorted((Path.home() / ".grok" / "installed-plugins").glob("*/skills/last30days/SKILL.md"))
    return found[-1].parent if found else None


def install_last30days(log=print) -> Path | None:
    """없으면 Grok 플러그인으로 설치합니다. 실패하면 None(일반 웹 검색으로 찾습니다)."""
    if (skill := last30days_skill()) is not None:
        return skill
    exe = agents.executable("grok")
    if not exe:
        return None
    log("Grok에 last30days 스킬을 설치합니다.")
    try:
        subprocess.run([exe, "plugin", "install", SKILL_REPO, "--trust"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300, env=agents._environment())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return last30days_skill()


def skill_env() -> dict:
    """last30days 실행 환경: 브라우저 쿠키는 읽지 않고, X는 로그인한 Grok CLI로, YouTube는 엔진의 yt-dlp로."""
    scripts = str(Path(sys.executable).parent)
    return {"FROM_BROWSER": "off", "BROWSER_CONSENT": "false", "LAST30DAYS_X_BACKEND": "grok",
            "LAST30DAYS_X_BUDGET_SECONDS": "200", "LAST30DAYS_PYTHON": sys.executable,
            "PATH": scripts + os.pathsep + os.environ.get("PATH", "")}


IT_DOMAINS = {"AI": "AI", "smartphones": "스마트폰", "semiconductors": "반도체", "apps": "앱",
              "cybersecurity": "보안", "gadgets": "기기"}


def _nominate(skill: Path, domain: str, folder: Path) -> list[dict]:
    """last30days의 트렌드 찾기 1단계(후보 수집)를 한 분야에 대해 돌리고 후보를 읽습니다."""
    folder.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([sys.executable, "-I", str(skill / "scripts" / "last30days.py"), "--discover", domain,
                        "--nominate-only", f"--save-dir={folder}"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=420, cwd=folder, env={**agents._environment(), **skill_env()})
        bundle = json.loads((folder / "discover-nominations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    rows = []
    for row in bundle.get("nominations") or []:
        if row.get("heuristic_junk"):
            continue
        found = (row.get("nomination") or {})
        items = found.get("items") or []
        rows.append({"topic": IT_DOMAINS[domain], "title": (found.get("name") or row.get("heuristic_name") or "")[:160],
                     "sources": row.get("sources") or [], "engagement": row.get("engagement_by_source") or {},
                     "score": found.get("seed_score") or 0,
                     "date": next((item.get("published_at") for item in items if item.get("published_at")), None),
                     "snippet": (items[0].get("snippet") or "")[:240] if items else "",
                     "links": [item["url"] for item in items if isinstance(item.get("url"), str)][:2]})
    rows.sort(key=lambda row: row["score"], reverse=True)
    return rows[:12]


def collect_trends(skill: Path, *, progress=lambda message: None, log=print) -> list[dict]:
    """여러 IT 분야의 후보를 동시에 모읍니다(분야 하나에 1~3분). 브라우저 쿠키는 읽지 않습니다."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from tempfile import TemporaryDirectory

    progress(f"last30days · 지난 30일 화제 후보 수집 중 ({', '.join(IT_DOMAINS.values())})")
    rows, done = [], []
    with TemporaryDirectory(prefix="speedcut-trends-") as base, ThreadPoolExecutor(len(IT_DOMAINS)) as pool:
        jobs = {pool.submit(_nominate, skill, domain, Path(base) / domain): domain for domain in IT_DOMAINS}
        for job in as_completed(jobs):
            found = job.result()
            rows += found
            done.append(f"{IT_DOMAINS[jobs[job]]} {len(found)}")
            progress(f"last30days · 후보 수집 {len(done)}/{len(IT_DOMAINS)} 분야 ({', '.join(done)})")
    log("last30days 후보: " + ", ".join(done))
    seen, unique = set(), []
    for row in sorted(rows, key=lambda row: row["score"], reverse=True):
        if row["title"].casefold() not in seen:
            seen.add(row["title"].casefold())
            unique.append(row)
    return unique[:60]


def _reference(url) -> dict | None:
    """Grok이 준 YouTube 주소가 실제로 있는 영상인지 확인합니다. 없거나 열 수 없으면 버립니다."""
    if not isinstance(url, str) or "youtu" not in url:
        return None
    try:
        url = research.check_link(url)
        with research._ydl(socket_timeout=8, retries=0, extractor_retries=0) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception:  # 확인 못한 링크는 쓰지 않습니다.
        return None
    if not info.get("id"):
        return None
    return {"url": info.get("webpage_url") or url, "title": (info.get("title") or "")[:120],
            "duration": info.get("duration")}


def _seconds(value) -> int | None:
    try:
        return min(120, max(20, int(value)))
    except (TypeError, ValueError):
        return None


def _clean(raw: dict, log, category: str = "it") -> dict | None:
    title = " ".join(str(raw.get("title") or "").split())[:80]
    summary_rows = raw.get("summary")
    if not isinstance(summary_rows, list):
        return None
    summary = [" ".join(line.split())[:160] for line in summary_rows if isinstance(line, str) and line.strip()]
    if not title or len(summary) < 3:
        return None
    sources = [url for url in (raw.get("sources") or []) if isinstance(url, str) and re.match(r"^https?://", url)][:3]
    reference = _reference(raw.get("reference"))
    if raw.get("reference") and reference is None:
        log(f"참고 영상을 확인하지 못해 뺍니다: {title[:40]}")
    return {"id": hashlib.sha1(title.encode("utf-8")).hexdigest()[:10], "title": title, "summary": summary[:5],
            "kind": "이슈" if raw.get("kind") == "이슈" else "꾸준", "reference": reference, "sources": sources,
            # 금융·생활에서 AI가 보도성이라고 본 아이템은 토막 뉴스로 만듭니다(IT는 늘 설명형).
            "format": "news" if category != "it" and raw.get("format") in ("뉴스", "news") else "explainer",
            "seconds": _seconds(raw.get("seconds"))}


ITEM = re.compile(r"^[\s`*>-]*ITEM\s*:?\s*(\{.*\})\s*`*$")
STALE = 2400   # 이보다 오래된 '찾는 중' 기록은 끊긴 검색으로 봅니다(초).
KEEP = 60      # 카테고리마다 쌓아 두는 아이템 수(새로 찾은 것이 위, 넘치면 오래된 것부터 뺌)


def _same(title: str) -> str:
    """제목 비교용: 공백·기호를 빼고 소문자로."""
    return re.sub(r"[^0-9a-z가-힣]", "", str(title or "").lower())


def _fresh(items: list[dict], used: list[str]) -> list[dict]:
    """이미 영상으로 만든 아이템과 겹치는 제목을 뺍니다."""
    gone = {_same(title) for title in used}
    seen, rows = set(), []
    for item in items:
        key = _same(item.get("title"))
        if key and key not in gone and key not in seen:
            seen.add(key)
            rows.append(item)
    return rows


def _alive(pid) -> bool:
    """그 검색을 돌리던 프로세스가 아직 살아 있는지(대시보드 재시작 등으로 끊겼는지) 봅니다."""
    if not isinstance(pid, int) or pid <= 0:
        return True   # 예전 기록은 시간(STALE)으로만 판단합니다.
    if os.name == "nt":
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        try:
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _save(category: str, data: dict, *, home=None) -> None:
    directory = folder() if home is None else home / "ideas"
    directory.mkdir(parents=True, exist_ok=True)
    atomic_text(directory / f"{category}.json", json_text(data))


def load(category: str, *, home: Path | None = None) -> dict:
    directory = folder() if home is None else home / "ideas"
    try:
        data = json.loads((directory / f"{category}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"category": category, "items": []}
    draft = data.get("draft")
    if draft and (not _alive(draft.get("pid")) or
                  (datetime.now(timezone.utc) - datetime.fromisoformat(draft["started"])).total_seconds() > STALE):
        data.pop("draft")   # 끊긴 검색이 남긴 기록은 보여 주지 않습니다.
    data["items"] = _fresh(data.get("items", []), data.get("used", []))   # 이미 만든 아이템은 목록에서 뺍니다
    return data


def load_all(home=None) -> dict:
    return {key: load(key, home=home) for key in categories(home)}


def _project_items(directory: Path, labels):
    if not directory.is_dir() or directory.is_symlink():
        return
    for path in directory.glob("*/project.json"):
        if path.parent.name.startswith(".") or path.parent.is_symlink() or path.is_symlink():
            continue
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            stamp = path.parent.stat().st_ctime
        except (OSError, ValueError):
            continue
        if not isinstance(state, dict):
            continue
        idea = state.get("film_idea")
        if state.get("mode") == "film" and isinstance(idea, dict) and idea.get("category") in labels and _same(idea.get("title")):
            yield stamp, idea


def available(home: Path, labels=None) -> dict:
    """Read the source catalog together with the current project and trash folders."""
    labels = categories(home) if labels is None else labels
    projects = home / "projects"
    active_ids = {category: set() for category in labels}
    active_titles = {category: set() for category in labels}
    for _, idea in _project_items(projects, labels):
        category = idea["category"]
        if isinstance(idea.get("id"), str):
            active_ids[category].add(idea["id"])
        active_titles[category].add(_same(idea["title"]))
    archived = {category: [] for category in labels}
    for _, idea in sorted(_project_items(projects / ".trash", labels), key=lambda pair: pair[0], reverse=True):
        if (re.fullmatch(r"[0-9a-f]{10}", str(idea.get("id") or "")) and isinstance(idea.get("summary"), list)
                and isinstance(idea.get("sources"), list)):
            archived[idea["category"]].append({key: value for key, value in idea.items() if key != "category"})
    available_lists = {}
    for category in labels:
        data = load(category, home=home)
        restored = archived[category]
        returned_titles = {_same(item["title"]) for item in restored}
        used = [title for title in data.get("used", []) if _same(title) not in returned_titles]
        used.extend(active_titles[category])
        data["items"] = _fresh([row for row in [*restored, *data.get("items", [])]
                                if row.get("id") not in active_ids[category]], used)
        if draft := data.get("draft"):
            draft["items"] = _fresh([row for row in draft.get("items", [])
                                      if row.get("id") not in active_ids[category]], used)
        available_lists[category] = data
    return available_lists


def searching(home=None) -> list[str]:
    """지금 찾는 중인 카테고리(대시보드 밖 CLI에서 시작한 검색도 포함)."""
    return [key for key, data in load_all(home).items() if data.get("draft")]


def discover(category: str, *, log=print) -> dict:
    config = catalog()
    topic = next((row for row in config.topics if row.id == category), None)
    if topic is None:
        raise ProjectError("저장된 기획 주제를 선택해 주세요.")
    model = topic.model or config.model
    label = agents.AGENTS[model]["label"]
    original = CATEGORIES.get(category) == topic.label and not topic.scope


    previous = load(category)
    previous.pop("draft", None)
    avoid = ([row["title"] for row in previous.get("items", [])] + previous.get("used", []))[-120:]
    known = {_same(title) for title in avoid}   # 이미 목록에 있거나 만든 것과 같은 제목은 다시 넣지 않습니다
    draft = {"started": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(), "items": [], "searches": 0,
             "model": model, "activity": f"{label} 검색 중"}
    _save(category, {**previous, "draft": draft})
    log(f"{label} 웹 검색 · '{topic.label}' 아이템 {COUNT}개를 찾습니다. 찾는 대로 하나씩 보여 드립니다.")

    def found(line: str) -> None:
        match = ITEM.match(line)
        if not match or len(draft["items"]) >= COUNT:
            return
        try:
            raw = json.loads(match.group(1))
        except ValueError:
            return
        item = _clean(raw, log, category if original else "custom") if isinstance(raw, dict) else None
        if item and _same(item["title"]) in known:
            log(f"이미 있는 아이템이라 건너뜁니다: {item['title']}")
            return
        if item and item["id"] not in {row["id"] for row in draft["items"]}:
            item["found_at"] = datetime.now(timezone.utc).isoformat()
            known.add(_same(item["title"]))
            draft["items"].append(item)
            draft["activity"] = f"찾음: {item['title']}"
            _save(category, {**previous, "draft": draft})
            log(f"{len(draft['items'])}/{COUNT} {item['title']}")

    def searched(query: str, sources: int) -> None:
        draft["searches"] += 1
        draft["activity"] = f"검색: {query[:80]}"
        _save(category, {**previous, "draft": draft})

    def collecting(message: str) -> None:
        draft["activity"] = message
        _save(category, {**previous, "draft": draft})

    candidates = []
    if topic.sites:
        def partial(results):
            draft["site_results"] = results

        draft["site_results"] = site_search.collect(topic.sites, topic.scope or topic.label, model, collecting,
                                                     on_partial=partial)
        for result in draft["site_results"]:
            for post in result["posts"]:
                candidates.append({"title": post["title"], "links": [post["url"]], "sources": [result["site"]]})
        collecting(f"추가 사이트 후보 {len(candidates)}개 · {label} 사실 확인 중")
    if model == "grok" and original and category == "it" and (skill := install_last30days(log)):
        log("IT는 last30days 스킬로 지난 30일 화제 후보를 모읍니다(브라우저 쿠키는 읽지 않습니다).")
        candidates.extend(collect_trends(skill, progress=collecting, log=log))
        draft["candidates"] = len(candidates)
        if candidates:
            collecting(f"last30days 후보 {len(candidates)}개 중에서 Grok이 고릅니다")
        else:
            log("last30days가 후보를 찾지 못해 일반 웹 검색으로 찾습니다.")
    elif category == "it" and original and model == "grok":
        log("last30days 스킬을 쓸 수 없어 일반 웹 검색으로 찾습니다.")
    prompt = idea_prompt.build(category, avoid, candidates, label=topic.label,
                                scope=None if original else topic.scope or topic.label, sites=topic.sites)
    stopped = False
    try:
        if model == "grok":
            text = agents.grok_stream(prompt, timeout=480, on_line=found, on_search=searched,
                                      model=os.getenv("SPEEDCUT_GROK_MODEL") or None,
                                      effort=os.getenv("SPEEDCUT_GROK_EFFORT") or None,
                                      max_turns=36, search_only=True)
        else:
            text = agents.ask(model, prompt, timeout=480, web=True)
            for line in text.splitlines():
                found(line)
        if not draft["items"]:   # 한 줄씩이 아니라 JSON 하나로 답한 경우도 읽습니다.
            try:
                for raw in agents.parse_json(text).get("items") or []:
                    found("ITEM " + json.dumps(raw, ensure_ascii=False))
            except ProjectError:
                pass
    except ProjectError as exc:
        stopped = True
        log(f"{label} 검색을 끝내지 못했습니다. 확인한 {len(draft['items'])}개를 남깁니다. ({str(exc)[:120]})")
    latest = load(category)   # 찾는 사이 만든 아이템(used)도 반영합니다
    latest.pop("draft", None)
    latest["site_results"] = draft.get("site_results", [])
    if not draft["items"]:
        message = f"{label} 검색이 중단됐습니다." if stopped else "이번 검색에서 추가할 새 소재를 찾지 못했습니다."
        _save(category, {**latest, "search_notice": message})
        raise ProjectError(message)
    used = latest.get("used", [])[-200:]
    # 리셋하지 않고 쌓습니다: 새로 찾은 것을 위에, 기존 목록을 아래에 두고 만든 것·겹치는 것은 뺍니다.
    items = _fresh(draft["items"] + latest.get("items", []), used)[:KEEP]
    data = {"category": category, "model": model, "at": datetime.now(timezone.utc).isoformat(), "items": items,
            "site_results": latest["site_results"], "searches": draft["searches"], "used": used, "new": [row["id"] for row in draft["items"]]}
    if stopped:
        data["search_notice"] = f"검색이 중단돼 확인한 소재 {len(draft['items'])}개를 표시합니다."
    _save(category, data)
    log(f"'{topic.label}' 새 아이템 {len(draft['items'])}개를 더했습니다(전체 {len(items)}개, 검색 {draft['searches']}번, "
        f"참고 영상 확인 {sum(1 for row in draft['items'] if row['reference'])}개).")
    return {**data, "items": draft["items"], "total": len(items)}


def mark_used(category: str, titles: list[str], *, home=None) -> None:
    """만들기로 고른 아이템은 다음 찾기에서 겹치지 않도록 기록해 둡니다."""
    data = load(category, home=home)
    data["used"] = list(dict.fromkeys([*data.get("used", []), *titles]))[-200:]
    data["items"] = _fresh(data.get("items", []), data["used"])   # 만든 아이템은 목록에서 뺍니다
    _save(category, data, home=home)


def format_of(category: str, item: dict) -> str:
    """토막 뉴스로 만들지. AI 판단(format)이 없던 예전 아이템은 금융·생활의 '이슈'를 뉴스로 봅니다."""
    if item.get("format") in ("news", "explainer"):
        return item["format"]
    return "news" if category != "it" and item.get("kind") == "이슈" else "explainer"


def seconds_of(category: str, item: dict) -> int:
    """AI가 고른 길이. 없으면 토막 뉴스 40초, 설명 60초."""
    return item.get("seconds") or (40 if format_of(category, item) == "news" else 60)


def topic_of(item: dict) -> str:
    text = item["title"] + " — " + " / ".join(item["summary"])
    return text[:500]
