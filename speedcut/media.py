"""Local FFmpeg and FFprobe process helpers."""

from collections.abc import Iterable
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryFile

from speedcut.core.profile import measured, span
from speedcut.project import ProjectError

VIDEO_CODEC = (
    "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
    "-pix_fmt", "yuv420p", "-threads:v", "4",
)


def run(*args, cwd: Path | None = None) -> subprocess.CompletedProcess:
    command = [str(arg) for arg in args]
    try:
        with span("process", Path(command[0]).name):
            return subprocess.run(command, cwd=cwd, check=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        raise ProjectError(f"{command[0]} 실패\n{detail[-5000:]}") from exc
    except FileNotFoundError as exc:
        raise ProjectError(f"{command[0]} 실행 파일을 찾을 수 없습니다.") from exc


def ffmpeg(*args, cwd: Path | None = None, log: str = "error"):
    return run("ffmpeg", "-hide_banner", "-nostdin", "-loglevel", log, "-y", *args, cwd=cwd)


def probe(path: Path) -> dict:
    return json.loads(run(
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path
    ).stdout)


@measured("process", "ffmpeg:frame-pipe")
def send_frames(args: list, frames: Iterable[bytes]) -> None:
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-filter_complex_threads",
               "2", *map(str, args)]
    with TemporaryFile() as error:
        try:
            with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=error) as process:
                try:
                    assert process.stdin is not None
                    with process.stdin:
                        for frame in frames:
                            process.stdin.write(frame)
                except BrokenPipeError:
                    pass
                except BaseException:
                    process.kill()
                    raise
                if process.wait() == 0:
                    return
        except FileNotFoundError as exc:
            raise ProjectError("ffmpeg 실행 파일을 찾을 수 없습니다.") from exc
        error.seek(0)
        raise ProjectError(f"ffmpeg 프레임 인코딩 실패\n{error.read().decode(errors='replace')}")
