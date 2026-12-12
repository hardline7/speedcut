"""Generate missing AI Studio narration using the authorized local Ego session."""

from pathlib import Path
import json
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory
import wave

from speedcut.core.state_manager import StateManager
from speedcut.gen.voices import tts_rows
from speedcut.project import Project, ProjectError, atomic_text, json_text

DRIVER = Path(__file__).resolve().parents[1] / "browser_auto" / "aistudio.mjs"


def _validate_wav(path: Path) -> None:
    try:
        with wave.open(str(path), "rb") as pcm:
            if (pcm.getnchannels(), pcm.getsampwidth(), pcm.getframerate()) != (1, 2, 24000):
                raise ProjectError("AI Studio TTS는 24 kHz, PCM s16le mono여야 합니다.")
            count = pcm.getnframes()
            if not count or len(pcm.readframes(count)) != count * 2:
                raise ProjectError("AI Studio WAV가 비었거나 잘렸습니다.")
    except (EOFError, wave.Error) as exc:
        raise ProjectError("AI Studio가 유효한 WAV를 반환하지 않았습니다.") from exc


def generate(project: Project, scenes: list[str], voice: str | None, space: int | None) -> None:
    if not (project.original / "storyboard.json").is_file():
        raise ProjectError("GEN 프로젝트와 스토리보드가 필요합니다.")
    if not (command := shutil.which("ego-browser")):
        raise ProjectError("로컬 ego-browser CLI를 먼저 설정해 주세요.")
    if voice and not voice.replace("-", "").replace("_", "").isalnum():
        raise ProjectError("AI Studio 목소리 이름을 확인해 주세요.")
    manager = StateManager(project)
    with project.locked(), TemporaryDirectory(prefix="aistudio-", dir=project.work) as scratch:
        rows = tts_rows(project)
        if absent := set(scenes) - {row["id"] for row in rows}:
            raise ProjectError("스토리보드에 없는 씬: " + ", ".join(sorted(absent)))
        pending = {}
        for row in rows:
            if scenes and row["id"] not in scenes:
                continue
            target = project.asset(row["file"])
            selected = voice or row["voice"]
            try:
                metadata = json.loads(target.with_suffix(".meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                metadata = {}
            if row["exists"] and not row["needs_regeneration"] and (not voice or metadata.get("voice") == selected):
                continue
            if target.suffix.lower() != ".wav" or target.is_relative_to(project.original):
                raise ProjectError(f"{row['id']}의 자동 TTS는 work/ 아래 WAV 경로가 필요합니다.")
            if not target.is_relative_to(project.work):
                raise ProjectError(f"TTS 쓰기 위치는 work/ 아래여야 합니다. {target}")
            project.mkdir(target.parent)
            pending[row["id"]] = {
                **row, "voice": selected, "destination": str(Path(scratch) / f"{row['id']}.wav"),
            }
        if not pending:
            print("생성할 TTS가 없습니다.")
            return
        request = json.dumps({"space": space, "rows": list(pending.values())}, ensure_ascii=False)
        invocation = "const request = " + request + ";\n" + DRIVER.read_text(encoding="utf-8")
        script = Path(scratch) / "driver.mjs"
        script.write_text(invocation, encoding="utf-8")
        _run(command, script, project, manager, pending)


def _run(command: str, script: Path, project: Project, manager: StateManager, pending: dict) -> None:
    completed = set()
    handoff = None
    space = None
    with script.open("rb") as code, subprocess.Popen(
        [command, "nodejs"], stdin=code, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", bufsize=1,
    ) as process:
        assert process.stdout is not None
        for line in process.stdout:
            try:
                row = json.loads(line)
                kind = row["type"]
            except (ValueError, KeyError, TypeError):
                print(line.rstrip(), flush=True)
                continue
            if kind == "space":
                space = row["id"]
            elif kind == "running":
                message = f"AI Studio TTS · {row['scene']} 생성 중"
            elif kind == "retry":
                message = f"AI Studio TTS · {row['scene']} 한 번 재시도 · {row['message']}"
            elif kind == "saved":
                item = pending[row["scene"]]
                source = Path(item["destination"])
                _validate_wav(source)
                target = project.asset(item["file"])
                os.replace(source, target)
                atomic_text(target.with_suffix(".meta.json"), json_text({
                    "voice": item["voice"], "text_hash": item["text_hash"], "source": "google_ai_studio",
                }))
                completed.add(row["scene"])
                message = f"AI Studio TTS · {row['scene']} 저장 · {item['voice']} · {len(completed)}/{len(pending)}"
            elif kind == "handoff":
                handoff = f"AI Studio {row['scene']} 확인 필요 · Ego 공간 {row['id']} · {row['message']}"
                manager.event("qa_alert", step="gen_tts", message=handoff, status="ESCALATE")
            else:
                continue
            if kind in {"running", "retry", "saved"}:
                print(message, flush=True)
                manager.event("live_log", step="gen_tts", message=message)
        code = process.wait()
    if handoff:
        raise ProjectError(handoff)
    if code or completed != pending.keys():
        raise ProjectError(f"AI Studio 실행이 중단됐습니다. Ego 공간: {space}")
    finish = f"const task = await taskSpace({int(space)}); await task.finish({{keep:[]}});"
    subprocess.run([command, "nodejs"], input=finish, text=True, check=False)
