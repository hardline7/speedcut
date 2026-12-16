"""Read-only projections of engine data and derived preview assets."""

from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
import json
import re
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import quote

from fastapi import HTTPException
import numpy as np

from speedcut import filelock
from speedcut.core import claude_status
from speedcut.core.state_manager import ProjectState, StateManager
from speedcut.gen.voices import tts_rows
from speedcut.media import ffmpeg
from speedcut.project import Project, ProjectError, atomic_text, data_hash, json_text

PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")
FILM_QUEUE_MARKER = ".idea-queued"
VOICE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
MEDIA = {
    "shorts-edit": ("output/shorts_edit.mp4", "세로 쇼츠", "video/mp4"),
    "shorts-srt": ("output/shorts_edit.srt", "쇼츠 자막 · KO", "text/plain; charset=utf-8"),
    "shorts-cover": ("output/shorts_edit_cover.png", "쇼츠 썸네일", "image/png"),
    "shorts-qa": ("output/shorts_edit_qa.json", "쇼츠 QA", "application/json"),
    "rough": ("work/rough_cut.mp4", "가편집", "video/mp4"),
    "final": ("output/final.mp4", "완성 영상", "video/mp4"),
    "cuts": ("output/cut_review_clip.mp4", "잘린 조각", "video/mp4"),
    "srt": ("output/final.srt", "자막 · KO", "text/plain; charset=utf-8"),
    "draft-srt": ("work/06_subtitles.srt", "가편 자막 · KO", "text/plain; charset=utf-8"),
    "en": ("output/final_en.srt", "자막 · EN", "text/plain; charset=utf-8"),
    "ja": ("output/final_ja.srt", "자막 · JA", "text/plain; charset=utf-8"),
    "metadata": ("output/metadata.md", "제목 · 설명 · 목차", "text/plain; charset=utf-8"),
    "edit-report": ("output/edit_report.md", "마무리 보고", "text/plain; charset=utf-8"),
    "upload": ("output/upload_checklist.md", "업로드 안내", "text/plain; charset=utf-8"),
    "qa-sheet": ("work/09_contact_sheet.jpg", "중간 검증 프레임", "image/jpeg"),
    "review": ("output/review_list.md", "검토 목록", "text/plain; charset=utf-8"),
    "qa": ("work/09_qa_report.json", "QA 리포트", "application/json"),
    "research": ("output/research.md", "자료 조사", "text/plain; charset=utf-8"),
    "credits": ("output/credits.txt", "출처·라이선스", "text/plain; charset=utf-8"),
    **{f"thumb-{n}": (f"output/thumbnails/thumb_0{n}.png", f"썸네일 {n}", "image/png")
       for n in range(1, 4)},
}
CACHE_LOCK = Lock()
EVENT_NAMES = frozenset({"step_progress", "live_log", "counter_update", "qa_alert"})


def project_at(home: Path, id_: str, *, must_exist: bool = True) -> Project:
    if not PROJECT_ID.fullmatch(id_):
        raise HTTPException(404, "프로젝트 이름을 확인해 주세요.")
    projects = home / "projects"
    candidate = projects / id_
    if candidate.is_symlink() or projects.is_symlink():
        raise HTTPException(404, "프로젝트를 찾을 수 없습니다.")
    project = Project(candidate)
    if must_exist and inside_file(project.root, project.root / "project.json") is None:
        raise HTTPException(404, "프로젝트를 찾을 수 없습니다.")
    return project


def inside_file(root: Path, path: Path) -> Path | None:
    try:
        real = path.resolve(strict=True)
        real.relative_to(root.resolve())
        return real if real.is_file() and not path.is_symlink() else None
    except (OSError, RuntimeError, ValueError):
        return None


def json_file(root: Path, path: Path, default=None):
    source = inside_file(root, path)
    if source is None:
        return default
    try:
        return json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def text_file(root: Path, path: Path) -> str:
    file = inside_file(root, path)
    if file is None:
        return ""
    try:
        return file.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def event_file(project: Project) -> Path | None:
    return inside_file(project.root, project.work / "events.jsonl")


def events_from(file: Path, offset: int = 0) -> Iterable[tuple[int, dict]]:
    with file.open("rb") as reader:
        reader.seek(offset)
        while line := reader.readline():
            if not line.endswith(b"\n"):
                break
            try:
                item = json.loads(line)
                if not isinstance(item, dict) or item.get("type") not in EVENT_NAMES:
                    item = {}
            except (ValueError, UnicodeError):
                item = {}
            yield reader.tell(), item


def recent(project: Project, limit: int = 2000) -> list[dict]:
    """작업 기록 탭이 처음부터 보이도록 넉넉히 돌려줍니다(최근 4MB 안에서 최대 2000개)."""
    file = event_file(project)
    if not file:
        return []
    offset = max(0, file.stat().st_size - 4_000_000)
    return [row for _, row in events_from(file, offset) if row][-limit:]


def source_path(project: Project, manifest: dict, *, audio: bool = False) -> Path | None:
    order = ("external_audio", "screen", "facecam") if audio else ("screen", "facecam")
    for role in order:
        item = manifest.get("inputs", {}).get(role)
        if item and (path := inside_file(project.original, project.root / item["path"])):
            return path
    return None


def deliverables(project: Project) -> list[dict]:
    prefix = f"/api/projects/{quote(project.root.name)}/media/"
    items = []
    for key, (relative, label, content_type) in MEDIA.items():
        path = inside_file(project.root, project.root / relative)
        if path:
            items.append({"key": key, "label": label, "name": path.name,
                          "kind": content_type.split("/")[0],
                          "url": f"{prefix}{key}?v={path.stat().st_mtime_ns}"})
    return items


def is_running(project: Project) -> bool:
    path = inside_file(project.root, project.work / ".render.lock")
    if not path:
        return False
    try:
        with path.open("rb") as lock:
            filelock.lock(lock, wait=False)
            filelock.unlock(lock)
    except BlockingIOError:
        return True
    except OSError:
        # A transient read error should not change a reported running state.
        return True
    return False


def load_state(project: Project) -> ProjectState:
    try:
        return StateManager(project).load()
    except (OSError, ValueError) as exc:
        raise HTTPException(422, "project.json을 읽을 수 없습니다.") from exc


def _studio_mode(project: Project, state: ProjectState) -> str:
    if state.mode == "film":
        from speedcut.film.script import is_longform

        brief = state.model_extra.get("film_brief") or {}
        if is_longform(brief):
            return "longform"
        return "shorts" if brief.get("presentation") == "footage" else "film"
    if state.mode != "gen":
        return "shorts" if state.mode == "shorts" else "edit"
    profile = getattr(state, "render_profile", None)
    if profile is None:
        source = json_file(project.root, project.original / "storyboard.json", {})
        profile = source.get("profile") if isinstance(source, dict) else None
    return "shorts" if profile in ("shorts", "reels") else "gen"


def _gen_metrics(gen: dict | None, tts: list[dict], qa_report: dict) -> dict | None:
    if gen is None:
        return None
    timeline = gen["timeline"]
    motion = next((row.get("value") for row in qa_report.get("checks", [])
                   if row.get("id") == "QG-39b"), None)
    return {"scenes": len(gen["scenes"]), "beats": len(timeline.get("beats", [])),
            "tts_ready": sum(row["exists"] and not row["needs_regeneration"] for row in tts),
            "tts_total": len(gen["scenes"]), "duration_sec": timeline.get("duration_sec"),
            "maximum_still_sec": motion.get("maximum_still_sec") if isinstance(motion, dict) else None}


def summary(project: Project, state: ProjectState | None = None) -> dict:
    path = project.root / "project.json"
    state = state if state is not None else load_state(project)
    interrupted = state.status == "RUNNING" and not is_running(project)
    report = state.steps.get("12_report")
    return {"id": project.root.name, "title": state.title_hint or project.root.name,
            "mode": state.mode, "studio_mode": _studio_mode(project, state), "status": "BLOCKED" if interrupted else state.status,
            "queued": state.mode == "film" and state.status == "READY" and (project.work / FILM_QUEUE_MARKER).is_file(),
            "presentation": (state.model_extra.get("film_brief") or {}).get("presentation"),
            "interrupted": interrupted,
            "step": "film_voice" if state.current_step == "film_broll" else state.current_step,
            "approved": bool(state.rough_approval) and state.status == "READY",
            "report_done": state.mode != "gen" and bool(report and report.status == "DONE")
                           and (state.status in ("READY", "DONE") or (state.status == "RUNNING"
                                and state.current_step in ("12_report", "13_upload"))),
            "idea": ({"category": idea.get("category"), "title": idea.get("title"), "category_label": idea.get("category_label")}
                     if isinstance(idea := getattr(state, "film_idea", None), dict) else None),
            "updated_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()}


def detail(project: Project, home: Path | None = None) -> dict:
    state = load_state(project)
    basic = summary(project, state)
    manifest = state.model_dump(mode="json")
    # Limit this projection to metadata consumed by the dashboard.
    manifest.pop("run_options", None)
    manifest.pop("film_broll_enabled", None)
    manifest["steps"].pop("film_broll", None)
    manifest["current_step"] = basic["step"]
    if basic["interrupted"]:
        manifest["last_error"] = "이전 실행이 중단되었습니다. 체크포인트에서 재개할 수 있습니다."
    if script := manifest["steps"].get("film_script"):
        script["revision"] = script["artifacts"].get("work/film_script.json")
    for step in manifest["steps"].values():
        step.pop("artifacts", None)
        step.pop("checks", None)
    tts = []
    error = ""
    profile = {}
    gen = None
    if basic["mode"] == "gen":
        try:
            storyboard = project.load_storyboard()
            profile = (storyboard.voice_profile.model_dump(mode="json") if storyboard.voice_profile
                       else {"voice_name": storyboard.voice} if storyboard.voice else {})
            tts = tts_rows(project, home=project.root.parent.parent)
            gen = {
                "profile": storyboard.profile or "longform", "caption_style": storyboard.caption_style,
                "bgm": storyboard.bgm.model_dump() if storyboard.bgm else None,
                "sfx": storyboard.sfx if isinstance(storyboard.sfx, str) else "custom",
                "scenes": [{"id": row.id, "template": row.template, "narration": row.narration,
                            "caption": row.caption, "media": row.media.model_dump() if row.media else None,
                            "beats": [beat.model_dump() for beat in row.beats]} for row in storyboard.scenes],
                "timeline": json_file(project.root, project.work / "gen_beats.json", {}),
            }
        except (ProjectError, OSError, ValueError) as exc:
            error = str(exc)
    rows = recent(project)
    plan = json_file(project.root, project.work / "04_05_cut_plan.json", {})
    clean = json_file(project.root, project.work / "04_clean_cut.json", {}).get("plan", {}).get("cuts", [])
    planned = plan.get("cuts", [])
    counters = {kind: sum(row.get("category") == kind and row.get("action") == "CUT" for row in planned)
                for kind in ("filler", "silence")}
    for row in rows:
        if row.get("type") == "counter_update":
            counters.update(row.get("counters", {}))
    agent = claude_status.read(project, home)
    qa_report = json_file(project.root, project.work / "09_qa_report.json", {})
    return {
        **basic, "manifest": manifest, "tts": tts, "tts_error": error, "voice_profile": profile, "gen": gen,
        "cut_plan": plan, "clean_cuts": clean, "claude": agent,
        "timeline": json_file(project.root, project.work / "06_edit_timeline.json", {}),
        "shorts_plan": json_file(project.root, project.work / "shorts_plan.json", {}),
        "takes": json_file(project.root, project.work / "03_take_selection.json", {}),
        "qa_report": qa_report, "gen_metrics": _gen_metrics(gen, tts, qa_report),
        "review": text_file(project.root, project.output / "review_list.md"),
        "transcript": text_file(project.root, project.work / "02_transcript_compact.txt")[-9000:],
        "events": rows, "counters": counters, "deliverables": deliverables(project),
        "style_recommendations": json_file(project.root, project.work / "02_style_recommendations.json", {}).get("recommended", []),
        "source": bool(source_path(project, manifest)),
        "film_live": film_live(project, f"/api/projects/{project.root.name}") if basic["mode"] == "film" else None,
    }


def _timeline_image(project: Project, state: dict) -> Path | None:
    if state["mode"] in ("gen", "film"):
        return inside_file(project.root, project.output / "final.mp4")
    return source_path(project, state)


def _source_duration(state: dict) -> float:
    return next((item["duration_sec"] for role in ("screen", "facecam", "external_audio")
                 if (item := state["inputs"].get(role)) and item["duration_sec"]), 0)


def project_poster(project: Project, state: ProjectState) -> str | None:
    manifest = state.model_dump(include={"mode", "inputs"}, mode="json")
    if _timeline_image(project, manifest) and (state.mode in ("gen", "film") or _source_duration(manifest)):
        return f"/api/projects/{quote(project.root.name)}/media/poster"
    return None


def timeline_assets(project: Project) -> dict:
    state = StateManager(project).load().model_dump(mode="json")
    image_source = _timeline_image(project, state)
    sound = (image_source if state["mode"] in ("gen", "film") else
             inside_file(project.root, project.work / "01_aligned_voice.wav") or source_path(project, state, audio=True))
    duration = _source_duration(state)
    if state["mode"] in ("gen", "film") and image_source:
        from speedcut.media import probe
        duration = float(probe(image_source)["format"]["duration"])
    if not duration or not (image_source or sound):
        return {"duration": duration, "peaks": [], "filmstrip": None, "poster": None}
    identity = data_hash([duration, *[(str(item), item.stat().st_mtime_ns, item.stat().st_size)
                                       for item in (image_source, sound) if item]])
    cache = project.work / "dashboard"
    if project.work.is_symlink() or cache.is_symlink():
        raise HTTPException(404, "미리보기 경로를 확인해 주세요.")
    with CACHE_LOCK:
        project.mkdir(cache)
        stored = cache / "timeline.json"
        saved = json_file(project.root, stored, {})
        if saved.get("hash") == identity and (not image_source or all(
            inside_file(project.root, cache / path) for path in ("poster.jpg", "filmstrip.jpg")
        )):
            return saved
        with TemporaryDirectory(dir=cache) as directory:
            temp = Path(directory)
            if image_source:
                ffmpeg("-ss", f"{duration * 0.37:.6f}", "-i", image_source, "-an",
                       "-vf", "scale=640:-2", "-frames:v", 1, "-q:v", 3, temp / "poster.jpg")
                width = f"fps=12/{max(0.01, duration):.8f}:round=up,scale=114:66"
                ffmpeg("-i", image_source, "-an", "-vf", width + ",tile=12x1:padding=2:color=0x111319",
                       "-frames:v", 1, "-q:v", 3, temp / "filmstrip.jpg")
                (temp / "poster.jpg").replace(cache / "poster.jpg")
                (temp / "filmstrip.jpg").replace(cache / "filmstrip.jpg")
            peaks = _peaks(sound) if sound else []
        url = f"/api/projects/{quote(project.root.name)}/media"
        data = {"hash": identity, "duration": duration, "peaks": peaks,
                "filmstrip": f"{url}/filmstrip?v={identity[:12]}" if image_source else None,
                "poster": f"{url}/poster?v={identity[:12]}" if image_source else None}
        atomic_text(stored, json_text(data))
        return data


def _peaks(path: Path) -> list[float]:
    try:
        out = ffmpeg("-i", path, "-map", "0:a:0", "-ac", 1, "-ar", 4000, "-f", "s16le", "pipe:1")
    except ProjectError:
        return []
    signal = np.frombuffer(out.stdout, dtype="<i2").astype(np.int32)
    if not len(signal):
        return []
    peaks = [int(np.max(abs(part))) if len(part) else 0 for part in np.array_split(signal, 180)]
    level = max(1024, max(peaks))
    return [round(value / level, 3) for value in peaks]


# ---- 작업 진행 단계 상세(단계를 누르면 보이는 모달) ----
STEP_KINDS = {".mp4": ("video", "video/mp4"), ".mov": ("video", "video/quicktime"), ".wav": ("audio", "audio/wav"),
              ".mp3": ("audio", "audio/mpeg"), ".m4a": ("audio", "audio/mp4"), ".jpg": ("image", "image/jpeg"),
              ".jpeg": ("image", "image/jpeg"), ".png": ("image", "image/png"), ".md": ("text", "text/plain; charset=utf-8"),
              ".txt": ("text", "text/plain; charset=utf-8"), ".srt": ("text", "text/plain; charset=utf-8"),
              ".json": ("json", "application/json"), ".ass": ("text", "text/plain; charset=utf-8")}
TEXT_LIMIT = 40_000


def _step_extras(step: str) -> list[str]:
    """단계 기록(artifacts)에 없지만 그 단계 결과로 보여 줄 파일."""
    return {"film_render": ["film/TREATMENT.md", "film/BRIEF.md"], "film_publish": ["output/research.md"]}.get(step, [])


def step_files(project: Project, step: str) -> list[str] | None:
    state = StateManager(project).load()
    row = state.steps.get(step)
    if row is None:
        return None
    names = list(row.artifacts) + _step_extras(step)
    if step == "film_voice":
        folder = project.root / "film" / "voice"
        names += sorted((f"film/voice/{path.name}" for path in folder.glob("*.wav")),
                        key=lambda name: int(re.sub(r"\D", "", Path(name).stem) or 0)) if folder.is_dir() else []
    return list(dict.fromkeys(names))


def step_file(project: Project, step: str, name: str) -> tuple[Path, str] | None:
    names = step_files(project, step) or []
    if name not in names:
        return None
    path = inside_file(project.root, project.root / name)
    if path is None:
        return None
    return path, STEP_KINDS.get(path.suffix.lower(), ("file", "application/octet-stream"))[1]


def step_detail(project: Project, step: str, link_base: str) -> dict | None:
    from urllib.parse import quote

    state = StateManager(project).load()
    row = state.steps.get(step)
    if row is None:
        return None
    files = []
    for name in step_files(project, step) or []:
        path = inside_file(project.root, project.root / name)
        if path is None:
            continue
        kind = STEP_KINDS.get(path.suffix.lower(), ("file", ""))[0]
        entry = {"name": name, "kind": kind, "size": path.stat().st_size,
                 "url": f"{link_base}/steps/{quote(step)}/file?name={quote(name)}"}
        if kind in ("text", "json") and entry["size"] <= 2_000_000:
            text = path.read_text(encoding="utf-8", errors="replace")
            if kind == "json":
                try:
                    text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
                except ValueError:
                    pass
            entry["text"] = text[:TEXT_LIMIT] + ("\n…(이하 생략)" if len(text) > TEXT_LIMIT else "")
        files.append(entry)
    detail = {"step": step, "status": row.status, "elapsed_sec": row.elapsed_sec, "error": row.error,
              "checks": [{key: check.get(key) for key in ("number", "name", "verdict", "message")} for check in row.checks],
              "files": files}
    if step == "film_script":
        from speedcut.film.pipeline import MAX_EDIT_LINES, SCRIPT_FILE, script_editable, script_needs_staging, script_pending_path

        script = json_file(project.root, project.work / "film_script.json", {})
        detail["script"] = script if isinstance(script, dict) else None
        revision = row.artifacts.get(SCRIPT_FILE)
        pending = json_file(project.root, script_pending_path(project), {}) or {}
        if pending and revision in (pending.get("source"), pending.get("applied")):
            detail["script"] = pending["script"]
            revision = pending["revision"]
        research = json_file(project.root, project.work / "film_research.json", {}) or {}
        if detail["script"] and revision and script_editable(state):
            brief = state.model_extra.get("film_brief", {})
            detail["script_edit"] = {"footage": brief.get("presentation") == "footage", "revision": revision, "max_lines": len(script.get("lines", [])) + MAX_EDIT_LINES,
                                     "can_approve": not pending and state.status == "WAITING_HUMAN_REVIEW" and state.current_step == step,
                                     "staged": bool(pending) or script_needs_staging(state),
                                     "applying": bool(pending.get("applying")),
                                     "pending_error": pending.get("error"),
                                     "agent": brief.get("agent", "claude"),
                                     "narration": brief.get("audio_mode", "narration") == "narration"}
        detail["clipNames"] = {clip["id"]: clip["name"] for clip in research.get("clips", [])}
        detail["sources"] = research.get("sources", [])
    if step == "film_research":
        research = json_file(project.root, project.work / "film_research.json", {}) or {}
        detail["sources"] = research.get("sources", [])
        detail["edit_reference"] = research.get("edit_reference")
        detail["presentation"] = (state.model_extra.get("film_brief") or {}).get("presentation")
        detail["clips"] = [{**clip, "preview": f"{link_base}/film/clips/{clip['id']}" if clip["kind"] == "upload" else None}
                           for clip in research.get("clips", [])]
    if step == "film_voice":
        script = json_file(project.root, project.work / "film_script.json", {})
        voice = json_file(project.root, project.work / "film_voice.json", {})
        audio = {Path(item["name"]).stem: f"{item['url']}&v={quote(row.input_hash or '')}"
                 for item in files if item["kind"] == "audio"}
        durations = (voice or {}).get("durations", {})
        detail["voice"] = {"name": (voice or {}).get("voice"), "total_sec": (voice or {}).get("total_sec"), "lines": [
            {"id": line["id"], "narration": line["narration"], "caption": line["caption"],
             "seconds": durations.get(str(line["id"])), "url": audio.get(str(line["id"]))}
            for line in (script or {}).get("lines", [])]}
    return detail


# ---- 애니메이션 진행 화면: Claude가 렌더한 최신 확인 화면과 마지막 활동 시각 ----
PREVIEW_SUFFIXES = (".jpg", ".jpeg", ".png")


def film_live(project: Project, link_base: str) -> dict:
    from urllib.parse import quote

    folder = project.root / "film"
    newest = None
    if folder.is_dir():
        for path in folder.rglob("*"):
            if any(part.startswith("assembly-") for part in path.relative_to(folder).parts):
                continue
            if path.suffix.lower() in PREVIEW_SUFFIXES and path.is_file() and ".venv" not in path.parts                     and "fonts" not in path.parts and "node_modules" not in path.parts:
                try:
                    stamp = path.stat().st_mtime
                except OSError:
                    continue
                if newest is None or stamp > newest[0]:
                    newest = (stamp, path)
    preview = None
    if newest:
        name = newest[1].relative_to(project.root).as_posix()
        preview = {"name": name, "at": datetime.fromtimestamp(newest[0], timezone.utc).isoformat(),
                   "url": f"{link_base}/film/preview?name={quote(name)}&v={int(newest[0])}"}
    file = event_file(project)
    last = datetime.fromtimestamp(file.stat().st_mtime, timezone.utc).isoformat() if file else None
    from speedcut.film.voice import label

    script = json_file(project.root, project.work / "film_script.json", {}) or {}
    brief = StateManager(project).load().model_extra.get("film_brief") or {}
    from speedcut.film.style_names import NAMES

    return {"preview": preview, "last_event_at": last, "styles": [NAMES.get(slug, slug) for slug in script.get("styles") or []],
            "voice_label": label(brief["voice"]) if brief.get("voice") else None}


def film_preview(project: Project, name: str) -> Path | None:
    if not name.startswith("film/") or Path(name).suffix.lower() not in PREVIEW_SUFFIXES:
        return None
    return inside_file(project.root, project.root / name)


def film_cover(project: Project) -> Path | None:
    """업로드 카드 썸네일: AI가 만든 첫 화면 포스터(film/poster.jpg), 없으면 완성 영상 0.5초 지점을 뽑아 씁니다."""
    poster = inside_file(project.root, project.root / "film" / "poster.jpg")
    if poster:
        return poster
    video = inside_file(project.root, project.output / "final.mp4")
    if video is None:
        return None
    cache = project.work / "dashboard" / "cover.jpg"
    if not cache.is_file() or cache.stat().st_mtime < video.stat().st_mtime:
        cache.parent.mkdir(parents=True, exist_ok=True)
        try:
            ffmpeg("-ss", "0.5", "-i", video, "-an", "-vf", "scale=540:-2", "-frames:v", 1, "-q:v", 4, cache)
        except Exception:
            return None
    return cache if cache.is_file() else None


AGENT_NAMES = {"claude": "Claude", "codex": "Codex", "grok": "Grok", "gemini": "Antigravity"}


def _claude_model(project: Project) -> str | None:
    """Claude Code가 이 영상 폴더에서 일한 기록(~/.claude/projects/<폴더>/*.jsonl)에서 실제 모델 이름을 찾습니다."""
    folder = str(project.root / "film")
    name = re.sub(r"[:\\/._ ]", "-", folder)
    root = Path.home() / ".claude" / "projects" / name
    # 보조 호출(요약·도구)에 다른 모델이 섞일 수 있어, 가장 많이 쓴 모델을 고릅니다.
    counts: dict[str, int] = {}
    for log in root.glob("*.jsonl"):
        try:
            with log.open(encoding="utf-8", errors="replace") as handle:
                for number, line in enumerate(handle):
                    if '"model"' in line:
                        for found in re.findall(r'"model":\s*"(claude-[a-z0-9.-]+)"', line):
                            counts[found] = counts.get(found, 0) + 1
                    if number > 5000:
                        break
        except OSError:
            continue
    return max(counts, key=counts.get) if counts else None


def _pretty_model(model: str) -> str:
    match = re.match(r"claude-([a-z]+)-(\d+)-(\d+)", model)
    return f"Claude {match.group(1).title()} {match.group(2)}.{match.group(3)}" if match else model


def film_model(project: Project, brief: dict) -> str:
    """애니메이션을 실제로 만든 모델. 작업 기록에서 어느 AI가 일했는지 보고, 이어받았으면 '→'로 잇습니다."""
    from speedcut import agents

    workers, rendering = [], False
    for row in recent(project, 2000):
        message = row.get("message") or ""
        if re.search(r"애니메이션을 만듭니다|끊긴 애니메이션 작업을 이어서|수정 요청을 반영해 다시 렌더", message):
            rendering = True   # 대본 정리 AI는 빼고, 애니메이션 단계에서 일한 AI만 셉니다
            continue
        if not rendering:
            continue
        head = message.split(" · ", 1)[0]
        for key, label in AGENT_NAMES.items():
            if head == agents.AGENTS[key]["label"].split(" ")[0] and key not in workers:
                workers.append(key)
    workers = workers or [brief.get("agent") or "claude"]
    names = []
    for key in workers:
        if key == "claude":
            model = _claude_model(project)
            names.append(_pretty_model(model) if model else "Claude")
        elif key == "codex":
            names.append("Codex")
        else:
            names.append(AGENT_NAMES.get(key, key))
    return " → ".join(names)
