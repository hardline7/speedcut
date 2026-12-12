"""Command line entry point."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from pydantic import ValidationError

from speedcut.core import profile
from speedcut.core.state_manager import StateManager
from speedcut.edit import workflow as edit
from speedcut.gen.render import render
from speedcut.gen.voices import tts_rows
from speedcut.project import Project, ProjectError, Storyboard, json_text
from speedcut.qa import Blocked

DEMO = Storyboard.model_validate({
    "topic": "스피드컷으로 만드는 모션그래픽",
    "voice_profile": {"provider": "google_ai_studio", "voice_name": "Kore"},
    "style": "A",
    "scenes": [
        {"scene_id": "s01", "assets": {"tts": "work/gen_assets/tts_s01.wav"},
         "template": "title",
         "data": {"headline": "대본에서 영상까지", "sub": "스피드컷 모션그래픽"},
         "narration_ko": "대본을 영상으로 바꾸는 과정을 보여 드립니다.",
         "caption": "대본을 영상으로 바꾸는 과정을 보여 드립니다."},
        {"scene_id": "s02", "assets": {"tts": "work/gen_assets/tts_s02.wav"},
         "template": "bullets",
         "data": {"heading": "제작 흐름", "items": ["장면을 구성합니다", "음성을 준비합니다", "영상으로 조립합니다"]},
         "narration_ko": "장면을 구성하고 음성을 준비합니다. 그 다음 영상으로 조립합니다.",
         "caption": "장면을 구성하고 음성을 준비합니다. 그 다음 영상으로 조립합니다."},
        {"scene_id": "s03", "assets": {"tts": "work/gen_assets/tts_s03.wav"},
         "template": "number",
         "data": {"value": "5분 15초", "label": "절감 시간"},
         "narration_ko": "반복 작업에서 오 분 십오 초를 줄였습니다.",
         "caption": "반복 작업에서 5분 15초를 줄였습니다."},
        {"scene_id": "s04", "assets": {"tts": "work/gen_assets/tts_s04.wav"},
         "template": "quote",
         "data": {"text": "한 장면에는 하나의 메시지만 담습니다", "by": "스피드컷 제작 원칙"},
         "narration_ko": "한 장면에는 하나의 메시지만 담습니다.",
         "caption": "한 장면에는 하나의 메시지만 담습니다."},
    ],
})


def parser() -> ArgumentParser:
    root = ArgumentParser(prog="speedcut", description="스피드컷 로컬 영상 엔진")
    workflows = root.add_subparsers(dest="workflow", required=True)
    dash = workflows.add_parser("dash", help="로컬 편집 대시보드")
    dash.add_argument("--port", type=int, default=8430)
    dash.add_argument("--no-open", action="store_true")
    admin = workflows.add_parser("admin", help="서버 관리: 로그인 사용자·세션·비밀값·감사 기록(DB)")
    admin_commands = admin.add_subparsers(dest="command", required=True)
    admin_commands.add_parser("user-add", help="사용자 만들기(비밀번호는 입력받음)").add_argument("name")
    admin_commands.add_parser("passwd", help="비밀번호 바꾸기(그 사용자의 로그인은 모두 풀림)").add_argument("name")
    admin_commands.add_parser("user-disable", help="사용자 막기").add_argument("name")
    admin_commands.add_parser("user-enable", help="사용자 다시 허용").add_argument("name")
    admin_commands.add_parser("users", help="사용자 목록")
    revoke = admin_commands.add_parser("logout-all", help="세션 강제 종료(이름을 주면 그 사용자만)")
    revoke.add_argument("name", nargs="?")
    admin_commands.add_parser("secrets", help="DB에 있는 비밀값 이름(값은 보이지 않음)")
    secret_set = admin_commands.add_parser("secret-set", help="비밀값 하나 넣기(값은 입력받음)")
    secret_set.add_argument("name")
    secret_import = admin_commands.add_parser("secrets-import", help=".env와 YouTube JSON 파일을 DB로 옮기기")
    secret_import.add_argument("--delete-files", action="store_true", help="옮긴 뒤 DB 값을 확인하고 원본 파일을 지움")
    admin_commands.add_parser("worker-add", help="PC 렌더 워커 토큰 만들기(한 번만 보여 줌)").add_argument("name")
    admin_commands.add_parser("worker-revoke", help="PC 렌더 워커 토큰 끊기").add_argument("name")
    admin_commands.add_parser("workers", help="PC 렌더 워커 목록")
    admin_commands.add_parser("render-jobs", help="최근 PC 렌더 작업")
    audit_log = admin_commands.add_parser("audit", help="최근 감사 기록")
    audit_log.add_argument("--limit", type=int, default=50)
    worker = workflows.add_parser("worker", help="PC 렌더 워커: 서버의 렌더 작업을 이 PC에서 처리")
    worker_commands = worker.add_subparsers(dest="command", required=True)
    worker_login = worker_commands.add_parser("login", help="서버 주소와 워커 토큰 저장(토큰은 자격 증명 관리자에)")
    worker_login.add_argument("--server", required=True)
    worker_run = worker_commands.add_parser("run", help="작업을 기다렸다가 렌더")
    worker_run.add_argument("--server")
    worker_run.add_argument("--once", action="store_true", help="작업 하나만 하고 끝내기")
    worker_run.add_argument("--concat-only", action="store_true", help="Concat MCP 편집만 맡기")
    worker_run.add_argument("--concat-mode", choices=("window", "headless"), default="window", help="Concat 연결 모드")
    resume = workflows.add_parser("resume", help="입력 해시로 중단된 단계부터 재개")
    resume.add_argument("project")
    memory = workflows.add_parser("memory", help="피드백 기록과 승인된 규칙")
    operations = memory.add_subparsers(dest="command", required=True)
    operations.add_parser("export", help="Claude 분류용 피드백 내보내기").add_argument("project")
    log = operations.add_parser("log", help="Claude가 분류한 피드백 적용")
    log.add_argument("project")
    log.add_argument("--file", type=Path, required=True)
    operations.add_parser("list", help="학습 후보와 승인 규칙 보기")
    decision = operations.add_parser("decide", help="사용자 결정 기록")
    decision.add_argument("id")
    decision.add_argument("action", choices=("accept", "replace", "exception", "reject"))
    decision.add_argument("--condition")
    heartbeat = workflows.add_parser("claude-status", help="대시보드 Claude 연결 시각 갱신")
    heartbeat.add_argument("status", choices=("idle", "working", "offline"))
    heartbeat.add_argument("project", nargs="?")
    service = workflows.add_parser("system", help="엔진·완성본 유지보수")
    actions = service.add_subparsers(dest="command", required=True)
    actions.add_parser("baseline", help="현재 엔진 배포본을 공장 초기화 기준으로 기록")
    actions.add_parser("backups", help="엔진 백업 목록")
    rollback = actions.add_parser("rollback", help="직전 완성본 또는 엔진 백업 복구")
    rollback.add_argument("project", nargs="?")
    rollback.add_argument("--revision", type=int)
    rollback.add_argument("--engine-backup")
    rollback.add_argument("--apply", action="store_true")
    update = actions.add_parser("update", help="새로 제공된 로컬 배포본으로 엔진 업데이트")
    update.add_argument("--source", type=Path, required=True)
    reset = actions.add_parser("factory-reset", help="처음 기록한 배포본으로 엔진 초기화")
    reset.add_argument("--snapshot-memory", action="store_true", help="보존되는 메모리의 별도 사본도 백업")
    for command in (update, reset):
        command.add_argument("--apply", action="store_true", help="계획을 확인한 후 실제 교체 실행")
    diag = actions.add_parser("diagnose", help="민감 정보를 가린 로컬 진단 ZIP 생성")
    diag.add_argument("project", nargs="?")
    test = workflows.add_parser("self-test", help="내장 촬영본으로 EDIT 품질 검사")
    test.add_argument("project", nargs="?", default=None)
    test.add_argument("--full", action="store_true", help="내장 시험 영상만 고정 검수 입력으로 13단계까지 검사")
    gen = workflows.add_parser("gen", help="스토리보드 렌더")
    commands = gen.add_subparsers(dest="command", required=True)
    start = commands.add_parser("init", help="프로젝트와 스토리보드 생성")
    start.add_argument("project")
    start.add_argument("--title")
    start.add_argument("--storyboard", type=Path, help="가져올 스토리보드 JSON")
    export_story = commands.add_parser("export-storyboard", help="작성용 GEN 스토리보드 예시 또는 기존 문서 내보내기")
    export_story.add_argument("project", nargs="?")
    export_story.add_argument("--output", type=Path)
    validate_story = commands.add_parser("validate-storyboard", help="작성한 GEN 스토리보드 검증")
    validate_story.add_argument("file", type=Path)
    gallery = commands.add_parser("gallery", help="19개 템플릿의 PNG와 2초 클립 생성")
    gallery.add_argument("--output", type=Path)
    gallery.add_argument("--profile", choices=("shorts", "longform", "both"), default="both")
    listing = commands.add_parser("tts-list", help="씬별 음성 파일 목록")
    listing.add_argument("project")
    listing.add_argument("--json", action="store_true")
    tts = commands.add_parser("tts", help="Ego의 AI Studio에서 누락된 씬 TTS 생성")
    tts.add_argument("project")
    tts.add_argument("--scene", action="append", default=[])
    tts.add_argument("--voice")
    tts.add_argument("--space", type=int, help="사용자가 확인한 Ego 공간에서 재개")
    renderer = commands.add_parser("render", help="씬 렌더 및 품질 검사")
    renderer.add_argument("project")
    renderer.add_argument("--scene", help="지정 씬만 새로 캡처")
    renderer.add_argument("--profile", choices=("shorts", "reels", "longform"))
    renderer.add_argument("--fake-tts", action="store_true", help="macOS Yuna 음성으로 검증")
    _stt_flags(renderer)
    _media_flags(renderer)

    films = workflows.add_parser("film", help="주제·참고 링크로 자료 조사부터 애니메이션 완성까지")
    film_commands = films.add_subparsers(dest="command", required=True)
    film_init = film_commands.add_parser("init", help="애니메이션 프로젝트 생성")
    film_init.add_argument("project")
    film_init.add_argument("--title", required=True)
    film_init.add_argument("--topic", required=True)
    film_init.add_argument("--link")
    film_init.add_argument("--style", default="auto", help="lemo-opuscar 스타일 slug 또는 auto")
    film_init.add_argument("--aspect", default="9:16", choices=("9:16", "16:9"))
    film_init.add_argument("--seconds", type=int, default=60)
    film_init.add_argument("--voice", default="ko-KR-SunHiNeural")
    film_init.add_argument("--no-run", action="store_true", help="만들기만 하고 실행하지 않음")
    film_run = film_commands.add_parser("run", help="애니메이션 프로젝트를 이어서 실행")
    film_run.add_argument("project")
    film_run.add_argument("--rerender", action="store_true", help="애니메이션을 다시 만듦")
    film_commands.add_parser("apply-script", help="저장한 대본 변경을 영상에 반영").add_argument("project")
    film_commands.add_parser("styles", help="고를 수 있는 lemo-opuscar 스타일 목록")
    film_import = film_commands.add_parser("import-youtube", help="쇼츠에 사용할 YouTube 화면 준비")
    film_import.add_argument("url")
    film_import.add_argument("location", type=Path)
    film_commands.add_parser("publish", help="영상은 그대로 두고 자막·설명·출처만 다시 만들기").add_argument("project")
    film_ideas = film_commands.add_parser("ideas", help="설정한 AI로 주제별 영상 아이템 찾기")
    film_ideas.add_argument("category")
    film_batch = film_commands.add_parser("batch", help="여러 애니메이션 프로젝트를 순서대로 만들기")
    film_batch.add_argument("projects", nargs="+")
    film_commands.add_parser("install-skills", help="공통 스킬(speedcut-film, lemo-opuscar)을 Claude·Codex·Grok·Antigravity에 설치")
    film_approve = film_commands.add_parser("approve", help="단계별 확인 모드: 지금 단계를 확인하고 다음 단계로")
    film_approve.add_argument("project")
    film_approve.add_argument("--clips", help="실사 쇼츠에서 쓸 후보 ID 목록(쉼표 구분)")
    film_approve.add_argument("--script-revision", help="확인한 대본 버전")
    film_redo = film_commands.add_parser("redo", help="자료 조사·대본·음성 중 한 단계 다시 만들기")
    film_redo.add_argument("project")
    film_redo.add_argument("--step", required=True, choices=("film_research", "film_script", "film_voice"))
    film_redo.add_argument("--request")
    film_redo.add_argument("--voice")
    film_redo.add_argument("--audio-mode", choices=("source", "music", "narration"))
    film_redo.add_argument("--source-range", choices=("selected", "full"))
    film_revise = film_commands.add_parser("revise", help="완성 영상을 말(글)로 수정")
    film_revise.add_argument("project")
    film_revise.add_argument("--request", required=True)
    timeline_render = film_commands.add_parser("timeline-render")
    timeline_render.add_argument("project")
    timeline_render.add_argument("revision")
    concat_render = film_commands.add_parser("concat-render")
    concat_render.add_argument("project")
    concat_render.add_argument("revision")
    concat_render.add_argument("worker")
    concat_render.add_argument("--source-version")
    concat_render.add_argument("--editor")
    concat_render.add_argument("--local-revision")
    concat_render.add_argument("--cached", action="store_true")
    openfilm_render = film_commands.add_parser("openfilm-render")
    openfilm_render.add_argument("project")
    openfilm_render.add_argument("revision")
    openfilm_suggest = film_commands.add_parser("openfilm-suggest")
    openfilm_suggest.add_argument("project")
    openfilm_suggest.add_argument("token")
    timeline_suggest = film_commands.add_parser("timeline-suggest")
    timeline_suggest.add_argument("project")
    timeline_suggest.add_argument("revision")
    timeline_suggest.add_argument("agent", choices=("claude", "codex"))
    timeline_suggest.add_argument("token")
    timeline_suggest.add_argument("--request", required=True)
    timeline_suggest.add_argument("--selected", default="")
    timeline_suggest.add_argument("--position", type=int, default=0)
    film_init.add_argument("--confirm", action="store_true", help="자료 조사·대본·음성마다 확인받고 진행")
    film_upload = film_commands.add_parser("upload", help="완성 영상을 YouTube에 올리기(업로드 페이지에서 고친 제목·설명·공개 범위로)")
    film_upload.add_argument("project")
    film_upload.add_argument("--revision", help="새 영상으로 올릴 수정본의 파일 해시")
    film_commands.add_parser("analytics", help="채널 분석: 수치·댓글을 모으고 AI 보고서를 써서 텔레그램으로 요약")
    film_commands.add_parser("go-public", help="텔레그램 승인: YouTube에 공개로 올리거나 공개로 바꾸고 결과를 텔레그램으로 알림").add_argument("project")
    editor = workflows.add_parser("edit", help="원본 영상 컷 편집")
    edits = editor.add_subparsers(dest="command", required=True)
    start = edits.add_parser("init", help="편집 프로젝트와 원본 복사본 생성")
    start.add_argument("project")
    start.add_argument("--src", type=Path, help="기준 영상")
    start.add_argument("--face", type=Path, help="얼굴 카메라 영상")
    start.add_argument("--audio", type=Path, help="외장 음성 또는 음성 전용 입력")
    start.add_argument("--script", type=Path)
    start.add_argument("--title")
    start.add_argument("--vertical", action="store_true")
    start.add_argument("--no-run", action="store_true", help="원본과 프로젝트만 등록")
    _stt_flags(start)
    sync = edits.add_parser("sync", help="앞·끝 오디오 싱크 및 수동 박수 보정")
    sync.add_argument("project")
    sync.add_argument("--clap", action="append", help="TRACK=기준시작,트랙시작,기준끝,트랙끝")
    transcribe = edits.add_parser("transcribe", help="원본 음성 받아쓰기")
    transcribe.add_argument("project")
    _stt_flags(transcribe)
    planner = edits.add_parser("plan", help="습관어·무음 컷 제안")
    planner.add_argument("project")
    renderer = edits.add_parser("render", help="가편집 또는 본편 렌더")
    renderer.add_argument("project")
    renderer.add_argument("--final", action="store_true", help="가편집 승인 및 본편 제작")
    approve = edits.add_parser("approve-roughcut", help="가편집 승인을 기록")
    approve.add_argument("project")
    take = edits.add_parser("take", help="대본 행의 테이크 확정")
    take.add_argument("project")
    take.add_argument("line", type=int)
    take.add_argument("choice", help="후보 ID 또는 KEEP")
    _stt_flags(renderer)
    _media_flags(renderer)
    restore = edits.add_parser("restore", help="컷 번호 복원 후 재렌더")
    restore.add_argument("project")
    restore.add_argument("ids", nargs="+", type=int)
    toggle = edits.add_parser("toggle", help="컷 한 건 복원 또는 재삭제")
    toggle.add_argument("project")
    toggle.add_argument("id", type=int)
    cut = edits.add_parser("cut", help="원본 시각 기준 수동 컷")
    cut.add_argument("project")
    cut.add_argument("window", help="예: 10:27-10:31")
    cut.add_argument("--reason", required=True)
    revise = edits.add_parser("revise", help="승인 후 구성·영상 효과·자막·믹스 수정")
    revise.add_argument("project")
    revise.add_argument("--file", required=True, type=Path)
    asset = edits.add_parser("import", help="삽입 영상·효과음·배경음 등록")
    asset.add_argument("project")
    asset.add_argument("path", type=Path)
    asset.add_argument("--kind", required=True, choices=("insert", "sfx", "bgm"))
    for name, help_text in (
        ("export-cues", "Claude 번역용 한국어 큐와 앞뒤 문맥 내보내기"),
        ("export-package-context", "Claude 패키지 작성용 본편 문맥 내보내기"),
        ("apply-translation", "Claude 번역 검증 및 SRT 적용"),
        ("package", "Claude 작성 입력으로 11단계 패키징 재개"),
    ):
        edits.add_parser(name, help=help_text).add_argument("project")
    writer = edits.add_parser("write-editorial", help="연결한 AI CLI로 11단계 번역·패키지 입력 작성 후 재개")
    writer.add_argument("project")
    writer.add_argument("--agent", choices=("claude", "codex", "gemini", "grok"), help="기본값은 대시보드에서 고른 AI")
    install = edits.add_parser("install-translation", help="선택 사항인 로컬 영어 번역 모델 설치")
    install.add_argument("--archives", type=Path, help="이미 내려받은 Argos 보관 파일 폴더")
    ocr = edits.add_parser("install-ocr", help="한국어 RapidOCR 모델 설치")
    ocr.add_argument("--assets", type=Path, help="이미 내려받은 한국어 모델 폴더")
    edits.add_parser("shorts-plan", help="EDIT 본편에서 쇼츠 하이라이트 추천").add_argument("project")
    shorts_render = edits.add_parser("shorts-render", help="선택한 하이라이트를 트래킹하는 세로 쇼츠로 제작")
    shorts_render.add_argument("project")
    shorts_render.add_argument("--candidate", type=int, default=1)
    selftest = edits.add_parser("selftest", help="소개 영상 음성과 합성 화면으로 전 과정 검증")
    selftest.add_argument("project", nargs="?", default="edit-selftest")
    return root


def _stt_flags(command: ArgumentParser) -> None:
    command.add_argument("--model", help="로컬 Whisper 모델 이름 또는 경로")
    command.add_argument("--hint", help="STT 고유명사 힌트")


def _media_flags(command: ArgumentParser) -> None:
    command.add_argument("--vertical", action="store_true", default=None)
    periods = command.add_mutually_exclusive_group()
    periods.add_argument("--no-period", action="store_true", default=None)
    periods.add_argument("--keep-period", action="store_false", dest="no_period")


def _flags(args) -> dict:
    return {key: getattr(args, key, None) for key in ("vertical", "model", "hint", "no_period", "profile")}


def _edit_command(args, project: Project) -> None:
    match args.command:
        case "init":
            edit.initialize(project, args.src, face=args.face, audio=args.audio, script=args.script,
                            title=args.title, vertical=args.vertical, flags=_flags(args),
                            run=not args.no_run)
        case "sync":
            edit.execute(project, edit.SYNC, flags={"clap": args.clap})
        case "transcribe":
            edit.execute(project, edit.TRANSCRIBE, flags=_flags(args))
        case "plan":
            edit.execute(project, edit.CONTENT)
        case "render":
            if args.final:
                edit.approve(project, flags=_flags(args))
            else:
                edit.execute(project, flags=_flags(args))
        case "approve-roughcut":
            edit.approve(project)
        case "export-cues" | "export-package-context":
            from speedcut.edit import editorial

            print(editorial.export(project, package=args.command == "export-package-context"))
        case "apply-translation" | "package":
            edit.resume(project, strict_editorial=args.command == "apply-translation")
        case "write-editorial":
            from speedcut.edit import writer

            writer.write(project, args.agent)
        case "import":
            print(edit.import_asset(project, args.path, args.kind))
        case "revise":
            edit.revise(project, json.loads(args.file.read_text(encoding="utf-8")))
        case "take":
            edit.choose_take(project, args.line, args.choice)
        case "restore":
            edit.restore(project, args.ids)
        case "toggle":
            edit.restore(project, [args.id], toggle=True)
        case "cut":
            edit.cut(project, args.window, args.reason)
        case "shorts-plan" | "shorts-render":
            from speedcut.edit import shorts

            print(shorts.recommend(project) if args.command == "shorts-plan" else shorts.render(project, args.candidate))
        case "selftest":
            edit.selftest(project)


def tts_list(project: Project, as_json: bool) -> None:
    rows = tts_rows(project)
    if as_json:
        print(json_text(rows), end="")
    else:
        for row in rows:
            marker = "✓" if row["exists"] else "□"
            if row["needs_regeneration"]:
                marker = "✗ 재생성 필요"
            print(f"{marker} {row['file']} · {row['voice']} · {row['narration']}")


def resume(project: Project) -> None:
    if not (project.root / "project.json").is_file():
        raise ProjectError(f"프로젝트를 찾을 수 없습니다. {project.root}")
    state = StateManager(project).load()
    if state.mode == "gen":
        render(project, resume=True)
    elif state.mode == "film":
        from speedcut.film import pipeline

        pipeline.resume(project)
    else:
        edit.resume(project)


def _memory_command(args) -> None:
    from speedcut import memory

    if args.command == "list":
        print(json_text(memory.view()), end="")
    elif args.command == "decide":
        print(json_text(memory.decide(args.id, args.action, condition=args.condition)), end="")
    else:
        project = Project.from_argument(args.project)
        if args.command == "export":
            print(memory.export(project))
        else:
            entry = memory.Entry.model_validate_json(args.file.read_text(encoding="utf-8"))
            print(json_text(memory.log(project, entry)), end="")


def _system_command(args) -> None:
    from speedcut import system

    match args.command:
        case "diagnose":
            print(system.diagnose(Project.from_argument(args.project) if args.project else None))
        case "baseline":
            print(system.register_baseline())
        case "backups":
            print(json_text(system.archives()), end="")
        case "rollback" if args.project and not args.engine_backup:
            with system.engine_use():
                print(json_text(system.rollback_output(Project.from_argument(args.project), args.revision)), end="")
        case _:
            if args.command == "rollback" and (args.project or args.revision):
                raise ProjectError("완성본 프로젝트 또는 엔진 백업 하나를 지정해 주세요.")
            result = system.engine_change(args.command, source=getattr(args, "source", None),
                                          backup=getattr(args, "engine_backup", None), apply=args.apply,
                                          snapshot_memory=getattr(args, "snapshot_memory", False))
            print(json_text(result), end="")


def _film_command(args) -> None:
    from speedcut.film import lemo, pipeline

    if args.command == "ideas":
        from speedcut.film import ideas

        from speedcut import notify

        try:
            data = ideas.discover(args.category)
        except Exception as exc:
            notify.ideas_failed(ideas.categories().get(args.category, args.category), str(exc))
            raise
        notify.ideas_found(ideas.categories().get(args.category, args.category), data)
        return
    if args.command == "batch":
        pipeline.run_batch([Project.from_argument(name) for name in args.projects])
        return
    if args.command == "analytics":
        from speedcut.film import analytics

        analytics.run(log=lambda message: print(message, flush=True))
        return
    if args.command == "install-skills":
        from speedcut.film import skills

        for agent, state in skills.install(log=lambda message: None).items():
            print(f"{agent}: {state}")
        return
    if args.command == "styles":
        print(json_text(lemo.styles()), end="")
        return
    if args.command == "import-youtube":
        from speedcut.film.footage import import_youtube

        import_youtube(args.url, args.location, log=lambda message: print(message, flush=True))
        return
    project = Project.from_argument(args.project)
    if args.command == "init":
        pipeline.initialize(project, pipeline.Brief(title=args.title, topic=args.topic, link=args.link or None,
                                                     style=args.style, aspect=args.aspect, seconds=args.seconds,
                                                     voice=args.voice, autopilot=not args.confirm))
        print(f"프로젝트 · {project.root}", flush=True)
        if not args.no_run:
            pipeline.run(project)
    elif args.command == "approve":
        pipeline.approve(project, clip_ids=args.clips.split(",") if args.clips else ([] if args.clips == "" else None),
                         script_revision=args.script_revision)
    elif args.command == "apply-script":
        pipeline.apply_staged_script(project)
    elif args.command == "redo":
        pipeline.redo(project, args.step, args.request, args.voice, audio_mode=args.audio_mode, source_range=args.source_range)
    elif args.command == "revise":
        pipeline.revise(project, args.request)
    elif args.command == "timeline-render":
        pipeline.render_timeline(project, args.revision)
    elif args.command == "concat-render":
        pipeline.render_concat(project, args.revision, args.worker, source=args.source_version,
                               editor=args.editor, local_revision=args.local_revision, cached=args.cached)
    elif args.command == "openfilm-render":
        pipeline.render_openfilm(project, args.revision)
    elif args.command == "openfilm-suggest":
        from speedcut.film import openfilm_mcp

        openfilm_mcp.run(project, args.token)
    elif args.command == "timeline-suggest":
        from speedcut.film import timeline
        from speedcut.project import atomic_text

        if len(args.token) != 32 or any(char not in "0123456789abcdef" for char in args.token):
            raise ProjectError("수정 요청의 ID가 올바르지 않습니다.")
        with project.locked():
            state = StateManager(project).load()
            draft = timeline.prepare(project, state)
            timeline.require_revision(draft, args.revision)
        answer = timeline.suggest(project, state, draft, args.agent, args.request, args.selected or None, args.position)
        atomic_text(timeline.directory(project) / f"ai-{args.token}.json", json_text(answer))
    elif args.command == "go-public":
        from speedcut import notify
        from speedcut.film import youtube

        title = youtube.draft(project)["title"]
        try:
            result = youtube.make_public(project, log=lambda message: print(message, flush=True))
        except Exception as exc:
            notify.send(f"❌ YouTube 공개 처리 실패 · {title}\n{str(exc)[:400]}")
            raise
        if result.get("actual_privacy") == "public":
            notify.send(f"🌐 YouTube에 공개했습니다 · {title}\n{result['url']}")
        else:
            notify.send(f"⚠️ 올렸지만 YouTube가 '{result.get('actual_privacy')}' 상태로 두었습니다 · {title}\n{result['url']}\n"
                        "심사받지 않은 Google Cloud 프로젝트로 올린 영상은 비공개로 묶일 수 있습니다. YouTube 스튜디오에서 확인해 주세요.")
        print(f"YouTube · {result['url']} · {result.get('actual_privacy')}", flush=True)
    elif args.command == "upload":
        from speedcut import notify
        from speedcut.film import youtube

        try:
            result = youtube.upload(project, log=lambda message: print(message, flush=True), revision=args.revision)
        except Exception as exc:
            title = youtube.draft(project).get("title") or project.root.name
            notify.send(f"❌ YouTube 업로드 실패 · {title}\n{str(exc)[:400]}")
            raise
        print(f"YouTube · {result['url']}", flush=True)
    elif args.command == "publish":
        pipeline.republish(project)
        print(f"완성 단계를 다시 만들었습니다 · {project.output}", flush=True)
    else:
        pipeline.run(project, force_render=args.rerender)


def _run_project(args) -> None:
    if args.workflow == "film":
        _film_command(args)
        return
    project = Project.from_argument(args.project)
    if args.workflow == "resume":
        resume(project)
    elif args.workflow == "edit":
        _edit_command(args, project)
    elif args.command == "init":
        if args.storyboard:
            from speedcut.gen.assets import initialize_from

            initialize_from(project, args.storyboard, args.title)
        else:
            theme = {"topic": args.title or DEMO.topic, "style": None, "voice_profile": None}
            project.initialize(DEMO.model_copy(update=theme))
        print(f"프로젝트 · {project.root}")
    elif args.command == "tts-list":
        tts_list(project, args.json)
    elif args.command == "tts":
        from speedcut.gen.aistudio import generate

        generate(project, args.scene, args.voice, args.space)
    else:
        render(project, flags=_flags(args), target=args.scene, fake_tts=args.fake_tts)


@profile.command
def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.workflow == "dash":
            from dashboard.server import serve

            serve(args.port, open_browser=not args.no_open)
            return 0
        if args.workflow == "worker":
            from speedcut.film import worker
            from speedcut.admin import _secret

            if args.command == "login":
                worker.login(args.server, _secret("워커 토큰: ").strip())
                print("저장했습니다. 이제 `speedcut worker run`으로 시작하세요.")
            else:
                worker.run(args.server, once=args.once, concat_only=args.concat_only, concat_mode=args.concat_mode)
            return 0
        if args.workflow == "admin":
            from speedcut import admin

            admin.run(args)
            return 0
        if args.workflow == "memory":
            _memory_command(args)
            return 0
        if args.workflow == "system":
            _system_command(args)
            return 0
        if args.workflow == "claude-status":
            from speedcut.core import claude_status

            print(claude_status.write(args.status, Project.from_argument(args.project) if args.project else None))
            return 0
        if args.workflow == "self-test":
            from speedcut import selftest

            selftest.run(args.project, full=args.full)
            return 0
        if args.workflow == "gen" and args.command in {"export-storyboard", "validate-storyboard"}:
            if args.command == "validate-storyboard":
                story = Storyboard.model_validate_json(args.file.read_text(encoding="utf-8"))
                print(f"스토리보드 유효 · {len(story.scenes)}씬")
            else:
                story = Project.from_argument(args.project).load_storyboard() if args.project else DEMO
                document = json_text(story.model_dump(exclude_none=True))
                if args.output:
                    from speedcut.project import atomic_text

                    atomic_text(args.output, document)
                    print(args.output)
                else:
                    print(document, end="")
            return 0
        if args.workflow == "gen" and args.command == "gallery":
            from speedcut.gen.gallery import GALLERY, generate
            modes = ["shorts", "longform"] if args.profile == "both" else [args.profile]
            generate((args.output or GALLERY).resolve(), modes)
            return 0
        if args.workflow == "edit" and args.command == "install-translation":
            from speedcut.edit import translation
            translation.install(args.archives)
            print(f"로컬 번역 모델 · {translation.model_root()}")
            return 0
        if args.workflow == "edit" and args.command == "install-ocr":
            from speedcut.edit import visual
            visual.install_korean(args.assets)
            print("한국어 RapidOCR 모델을 설치했습니다.")
            return 0
        from speedcut.system import engine_use

        with engine_use():
            _run_project(args)
    except (Blocked, ProjectError, ValidationError, OSError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
