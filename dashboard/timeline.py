"""Authenticated project routes for the Shorts timeline editor."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from dashboard import data, timeline_media
from speedcut.film import footage, ranking, timeline
from speedcut.project import ProjectError


class Version(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class Change(Version):
    edit: timeline.Edit


class MusicUpload(Version):
    token: str = Field(pattern=r"^upload:[a-f0-9]{32}$")
    filename: str = Field(min_length=1, max_length=160)


class RequestEdit(Version):
    agent: Literal["claude", "codex"]
    request: str = Field(min_length=2, max_length=2000)
    selected: timeline.Key | None = None
    position: int = Field(default=0, ge=0, le=timeline.LIMIT)


def install(app, project, jobs, source_arg, home, *, studio_project):
    prefix = "/api/projects/{id}/film/timeline"

    def active(id: str, *, allow_job=False, studio=False):
        item = studio_project(id) if studio else project(id)
        state = data.load_state(item)
        finished = studio and data.inside_file(item.root, item.output / "final.mp4") is not None
        if not timeline.eligible(state) and not finished and not (studio and (item.work / "concat" / "current.json").is_file()):
            raise HTTPException(409, "원본 구간을 기준으로 하는 실사 쇼츠에서 타임라인을 열 수 있습니다.")
        if not allow_job and (state.status == "RUNNING" or id in jobs.active):
            raise HTTPException(409, "현재 작업이 끝난 뒤 타임라인을 편집해 주세요.")
        if state.status == "WAITING_HUMAN_REVIEW" and state.current_step != "film_render":
            raise HTTPException(409, "자료·대본·음성 확인을 마친 뒤 타임라인을 열어 주세요.")
        return item, state

    from dashboard import openfilm_studio
    studio = openfilm_studio.install(app, studio_project, home, lambda id: active(id, studio=True), jobs)

    def view(item, state, draft):
        clips = timeline.assets(state)
        route = f"/api/projects/{item.root.name}/film"
        plan = timeline.read(item.work / "film_script.json")
        voice = timeline.read(item.work / "film_voice.json")
        found = timeline.read(item.work / "film_research.json")
        layout = ((found.get("edit_reference") or {}).get("analysis") or {}).get("layout") or {}
        brief = state.model_extra["film_brief"]
        mode = brief.get("audio_mode", "narration")
        edit = timeline.Edit.model_validate(draft["edit"])
        length = sum(frames for _, frames in footage.source_timeline(list(clips.values())))
        def preview(name, kind):
            path = sound_path(item, state, kind, str(name))
            return f"{route}/timeline/wave/{kind}/{name}?v={timeline_media.version(path)}" if path else None

        def picture(clip):
            path = video_path(item, clip)
            if not path:
                return None
            version = timeline_media.version(path)
            count = timeline_media.THUMB_COUNT
            return {"url": f"{route}/timeline/strip/{clip['id']}?v={version}", "cols": count, "rows": 1,
                    "w": timeline_media.THUMB_W, "h": timeline_media.THUMB_H,
                    "times": [round(i * clip["duration"] * 1000 / count) for i in range(count)]}

        rank_voice = {}
        if edit.ranking and mode == "narration":
            version, ready = ranking.prepared_voice(item, edit.ranking, brief["voice"])
            if ready:
                rank_voice = {key: {"url": f"{route}/timeline/ranking-audio/{version}/{index}",
                                    "frames": round(float(ready["durations"][str(index)]) * timeline.FPS),
                                    "text": edit.ranking.items[key].reason}
                              for key, index in ranking.voice_ids(edit.ranking).items()}
        return {"revision": timeline.revision(draft), "edit": edit.model_dump(), "fps": timeline.FPS,
                "title": state.title_hint, "hook": plan["hook_title"], "channel": brief.get("channel_label") or "",
                "window": footage.frame_window(layout, plan["hook_title"]),
                "framing": brief.get("framing", "center"),
                "accent": footage.REFERENCE_ACCENTS.get(layout.get("accent"), footage.REFERENCE_ACCENTS["amber"]),
                "agent": brief.get("agent", "claude"), "audioMode": mode, "rankVoice": rank_voice,
                "rankLayout": ranking.OVERLAY if edit.ranking else None,
                "rendered": state.model_extra.get("film_timeline_rendered"),
                "assets": {key: {"name": clip["name"], "frames": round(clip["duration"] * timeline.FPS),
                                 "url": f"{route}/clips/{key}",
                                 "strip": picture(clip),
                                 "sound": f"{route}/timeline/sound/source/{key}" if mode == "source" and clip.get("audio_file") else None,
                                 "motion": clip.get("kind") == "motion",
                                 "crop": {prop: clip.get(prop, 0) for prop in ("top", "right", "bottom", "left")}}
                           for key, clip in clips.items()},
                "bed": ({"name": draft["bed_label"], "url": f"{route}/timeline/sound/music/{draft['bed']}",
                         "wave": preview(draft["bed"], "music")}
                        if timeline.bed_path(item, draft["bed"]) else None),
                "voice": [{"id": row["id"], "start": row["start_frame"], "end": row["end_frame"],
                           "url": f"{route}/timeline/sound/voice/{row['id']}", "wave": preview(row["id"], "voice")}
                          for row in timeline.narrator_cues(voice, plan, length)] if mode == "narration" and not edit.ranking else []}

    @app.get(prefix)
    def open_timeline(id: str):
        item, state = active(id)
        with item.locked():
            state = data.load_state(item)
            draft = timeline.prepare(item, state)
            return view(item, state, draft)

    @app.put(prefix)
    def save_timeline(id: str, body: Change):
        item, _ = active(id)
        with item.locked():
            state = data.load_state(item)
            draft = timeline.prepare(item, state)
            timeline.require_revision(draft, body.revision)
            return view(item, state, timeline.save(item, state, draft, body.edit))

    @app.post(prefix + "/music")
    def upload_music(id: str, body: MusicUpload):
        item, _ = active(id)
        _, upload = source_arg(body.token)
        if upload.stat().st_size > 50 * 1024 * 1024:
            raise HTTPException(422, "BGM 파일은 50MB 이하여야 합니다.")
        with item.locked():
            state = data.load_state(item)
            draft = timeline.prepare(item, state)
            timeline.require_revision(draft, body.revision)
            updated = timeline.save(item, state, draft, timeline.Edit.model_validate(draft["edit"]),
                                    audio_upload=upload, audio_label=Path(body.filename).name)
        upload.unlink()
        upload.parent.rmdir()
        return view(item, state, updated)

    def video_path(item, row):
        folder = item.root / "film" / "clips"
        return data.inside_file(folder, folder / row["file"]) if row else None

    def sound_path(item, state, kind, name):
        film = item.root / "film"
        path = None
        if kind == "music":
            path = timeline.bed_path(item, name)
        elif kind == "voice" and name.isascii() and name.isdecimal() and len(name) <= 4:
            folder = film / "voice"
            path = data.inside_file(folder, folder / f"{name}.wav")
        elif kind == "source":
            row = timeline.assets(state).get(name) or {}
            if file := row.get("audio_file"):
                folder = film / "clips"
                path = data.inside_file(folder, folder / file)
        return path

    @app.get(prefix + "/sound/{kind}/{name}")
    def sound(id: str, kind: Literal["music", "voice", "source"], name: str):
        item, state = active(id, allow_job=True)
        path = sound_path(item, state, kind, name)
        if path is None:
            raise HTTPException(404, "타임라인 음원을 찾을 수 없습니다.")
        return FileResponse(path, headers={"Cache-Control": "private, no-cache"})

    @app.get(prefix + "/ranking-audio/{version}/{name}")
    def rank_voice_file(id: str, version: str, name: int):
        item, state = active(id, allow_job=True)
        if (not timeline.brief_ranking(state) or len(version) != 24
                or any(char not in "0123456789abcdef" for char in version) or not 1 <= name <= ranking.MAX_ITEMS):
            raise HTTPException(404)
        folder = ranking.voice_folder(item, version)
        path = data.inside_file(item.root / "film", folder / f"{name}.wav")
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type="audio/wav")

    @app.get(prefix + "/wave/{kind}/{name}")
    def audio_wave(id: str, kind: Literal["music", "voice", "source"], name: str):
        item, state = active(id, allow_job=True)
        path = sound_path(item, state, kind, name)
        if path is None:
            raise HTTPException(404, "타임라인 음원을 찾을 수 없습니다.")
        return JSONResponse(timeline_media.wave(path, timeline_media.version(path)),
                            headers={"Cache-Control": "private, max-age=86400"})

    @app.get(prefix + "/strip/{key}")
    def video_strip(id: str, key: str):
        item, state = active(id, allow_job=True)
        row = timeline.assets(state).get(key)
        path = video_path(item, row)
        if path is None:
            raise HTTPException(404, "원본 영상을 찾을 수 없습니다.")
        folder = timeline.directory(item)
        item.mkdir(folder)
        result = timeline_media.strip(folder, path, row["duration"])
        return FileResponse(result, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.post(prefix + "/render", status_code=202)
    def render_timeline(id: str, body: Version):
        item, _ = active(id)
        with item.locked():
            state = data.load_state(item)
            draft = timeline.prepare(item, state)
            timeline.require_revision(draft, body.revision)
            result = jobs.start(id, ["film", "timeline-render", str(item.root), body.revision])
        return result

    @app.post(prefix + "/suggest", status_code=202)
    def request_edit(id: str, body: RequestEdit):
        item, state = active(id)
        if timeline.brief_ranking(state):
            raise HTTPException(409, "순위 쇼츠는 순위와 재생 순서를 직접 조정할 수 있습니다.")
        request = body.request.strip()
        if len(request) < 2:
            raise ProjectError("편집 요청을 두 글자 이상 적어 주세요.")
        with item.locked():
            state = data.load_state(item)
            draft = timeline.prepare(item, state)
            timeline.require_revision(draft, body.revision)
            token = uuid4().hex
            job = jobs.start(f"timeline-ai:{id}", ["film", "timeline-suggest", str(item.root), body.revision,
                             body.agent, token, f"--request={request}", f"--selected={body.selected or ''}",
                             f"--position={body.position}"])
        return {**job, "suggestion": token}

    @app.get(prefix + "/suggest/{token}")
    def edit_suggestion(id: str, token: str):
        item, _ = active(id)
        if len(token) != 32 or any(char not in "0123456789abcdef" for char in token):
            raise HTTPException(404, "수정안을 찾을 수 없습니다.")
        folder = timeline.directory(item)
        path = data.inside_file(folder, folder / f"ai-{token}.json")
        if path is None:
            raise HTTPException(404, "수정안을 찾을 수 없습니다.")
        return timeline.read(path)

    @app.get(prefix + "/openfilm")
    def openfilm(id: str, revision: str):
        item, state = active(id)
        if timeline.brief_ranking(state):
            raise HTTPException(409, "순위 공개 효과는 SpeedCut 타임라인에서 최종 렌더해 주세요.")
        temp = TemporaryDirectory(prefix="speedcut-openfilm-")
        target = Path(temp.name) / f"{id}-openfilm.zip"
        try:
            with item.locked():
                state = data.load_state(item)
                draft = timeline.prepare(item, state)
                timeline.require_revision(draft, revision)
                timeline.export_openfilm(item, state, draft, target)
        except BaseException:
            temp.cleanup()
            raise
        return FileResponse(target, media_type="application/zip", filename=target.name,
                            background=BackgroundTask(temp.cleanup))

    return studio
