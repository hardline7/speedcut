"""Exercise the packaged synthetic footage with optional end-to-end publishing."""

from datetime import datetime
import json
from uuid import uuid4

from speedcut.core.state_manager import StateManager
from speedcut.edit import editorial, workflow
from speedcut.project import ENGINE, Project, ProjectError, atomic_text, json_text, speedcut_home


def run(name: str | None = None, *, full: bool = False) -> None:
    from speedcut.system import engine_use, register_baseline

    if (speedcut_home() / "engine/version.json").is_file():
        register_baseline()
    project = Project.from_argument(name or f"selftest-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:4]}")
    if (project.root / "project.json").exists():
        raise ProjectError("이름이 비어 있는 새 시험 프로젝트를 지정해 주세요.")
    with engine_use():
        workflow.selftest(project, flags={"fillers": [], "no_period": False, "hint": ""} if full else None)
        if full:
            _complete(project)


def _complete(project: Project) -> None:
    workflow.approve(project)
    state = StateManager(project).load()
    if state.status != "WAITING_CLAUDE" or state.current_step != "11_package":
        raise ProjectError("시험 본편에서 11단계 작성 대기를 확인하지 못했습니다.")
    document = editorial.read(project.work / editorial.TIMELINE)
    rows = editorial.cue_rows(document)
    fixture = json.loads((ENGINE / "assets/test_fixture/editorial.json").read_text(encoding="utf-8"))
    vocabulary = {editorial.normalized(key): value for key, value in fixture.items()}
    for lang, index in (("en", 0), ("ja", 1)):
        translated = []
        for row in rows:
            accepted = vocabulary.get(editorial.normalized(row["text"]))
            if accepted is None:
                raise ProjectError("시험 받아쓰기가 고정 번역 원문과 다릅니다. 02단계 시험 결과를 확인해 주세요.")
            translated.append({**{key: row[key] for key in ("id", "start", "end")}, "text": accepted[index]})
        atomic_text(project.work / f"cues_{lang}.json", json_text(
            {"source_language": "ko", "language": lang, "source_hash": editorial.cue_hash(rows), "cues": translated}))
    chapters = [{"id": row["id"], "title": title} for row, title in zip(editorial.chapter_rows(document),
                ("편집 흐름", "원본 준비", "싱크와 승인", "마무리", "추가 확인"))]
    labels = ("편집 과정", "가편집 확인", "원본 준비", "자막 만들기", "결과 비교", "소리 싱크", "컷 검사", "영상 저장",
              "편집 승인", "작업 마무리")
    atomic_text(project.work / editorial.PACKAGE_INPUT, json_text({
        "source_hash": editorial.package_hash(document),
        "titles": ["촬영본 편집 과정", "가편집 확인과 승인", "싱크와 자막 만들기"],
        "description": "스피드컷 내부 자가 검사에 쓰는 합성 촬영본입니다.",
        "chapters": chapters,
        "thumbnails": [{"lead": label, "accent": "편집 검사", "score": 100 - i} for i, label in enumerate(labels)],
        "hashtags": ["#스피드컷", "#자가검사"],
    }))
    workflow.resume(project, strict_editorial=True)
    state = StateManager(project).load()
    if state.status != "DONE" or state.current_step != "13_upload":
        raise ProjectError("시험 프로젝트가 13단계까지 완료되지 않았습니다.")
    print(f"13단계 자가 검사 통과 · {project.root}")
