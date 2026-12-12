"""PC 렌더 워커: 서버 큐에서 렌더·음성 작업을 받아 이 PC의 Claude·Codex(렌더)와 Voice Studio(음성)로 만들고 결과를 서버에 올립니다.

  speedcut worker login --server https://speedcut.example.com   (토큰은 입력받아 Windows 자격 증명 관리자에 저장)
  speedcut worker run                                          (계속 돌면서 작업을 기다림)

토큰은 파일이 아니라 운영체제 자격 증명 저장소(keyring)에 둡니다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
from tempfile import TemporaryDirectory
import threading
import time
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from speedcut import reasoning, renderq
from speedcut.project import ProjectError, speedcut_home

SERVICE = "speedcut-worker"


# ---- 설정(서버 주소는 일반 설정, 토큰은 자격 증명 저장소) -----------------------------------

def _config_file() -> Path:
    return speedcut_home() / "worker.json"


def server() -> str | None:
    if os.environ.get("SPEEDCUT_WORKER_SERVER"):
        return os.environ["SPEEDCUT_WORKER_SERVER"].rstrip("/")
    try:
        return json.loads(_config_file().read_text(encoding="utf-8")).get("server")
    except (OSError, ValueError):
        return None


def token(url: str) -> str | None:
    import keyring

    return keyring.get_password(SERVICE, url)


def login(url: str, value: str) -> None:
    import keyring

    url = url.rstrip("/")
    if not url.startswith(("https://", "http://")):
        raise ProjectError("서버 주소는 https:// 로 시작해야 합니다.")
    if not value.startswith("scw_"):
        raise ProjectError("워커 토큰 형식이 아닙니다(scw_로 시작).")
    keyring.set_password(SERVICE, url, value)
    _config_file().parent.mkdir(parents=True, exist_ok=True)
    _config_file().write_text(json.dumps({"server": url, "name": socket.gethostname()}), encoding="utf-8")


# ---- HTTP -------------------------------------------------------------------------

class Client:
    def __init__(self, url: str, secret: str):
        self.url, self.secret = url.rstrip("/"), secret

    def _request(self, method: str, path: str, *, body=None, data=None, headers=None, timeout=60):
        head = {"Authorization": f"Bearer {self.secret}", **(headers or {})}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            head["Content-Type"] = "application/json"
        return urlopen(Request(self.url + path, data=data, method=method, headers=head), timeout=timeout)

    def json(self, method: str, path: str, body=None, timeout=60):
        with self._request(method, path, body=body, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else None

    def download(self, path: str, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._request("GET", path, timeout=600) as response, open(target, "wb") as handle:
            shutil.copyfileobj(response, handle, 1024 * 1024)

    def upload(self, path: str, source: Path) -> None:
        with open(source, "rb") as handle:
            with self._request("PUT", path, data=handle, timeout=1800, headers={
                    "Content-Type": "application/octet-stream", "Content-Length": str(source.stat().st_size)}) as response:
                response.read()


class LogSender:
    """렌더 로그를 모아 3초마다 서버로 보냅니다. 서버가 작업을 취소하면 cancelled가 켜집니다."""

    def __init__(self, client: Client, job_id: str):
        self.client, self.job_id, self.lines, self.cancelled = client, job_id, [], False
        self.lock, self.stop = threading.Lock(), threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def __call__(self, line) -> None:
        print(line, flush=True)
        with self.lock:
            self.lines.append(str(line)[:500])

    def flush(self) -> None:
        with self.lock:
            lines, self.lines = self.lines, []
        try:
            reply = self.client.json("POST", f"/api/worker/jobs/{self.job_id}/log", {"lines": lines}, timeout=30)
            self.cancelled = bool(reply and reply.get("cancelled"))
        except (HTTPError, URLError, OSError):
            with self.lock:   # 잠깐 끊겨도 다음에 다시 보냅니다
                self.lines = (lines + self.lines)[-500:]

    def _loop(self) -> None:
        while not self.stop.wait(3):
            self.flush()

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=5)
        self.flush()


# ---- 작업 실행 ------------------------------------------------------------------------

def _workdir(job: dict) -> Path:
    name = "".join(c for c in job["project"] if c.isalnum() or c in "-_.")[:80] or "project"
    return speedcut_home() / "worker" / name / "film"


def _concat_job(client: Client, job: dict, log: LogSender, mode: Literal["window", "headless"]) -> None:
    from speedcut.film import concat_edit

    exe = concat_edit.executable()
    if not exe:
        raise ProjectError("이 PC에서 Concat을 찾을 수 없습니다. Concat을 설치하고 워커를 다시 켜 주세요.")
    root = speedcut_home() / "Concat"
    endpoint = f"/api/worker/jobs/{job['id']}"
    if job["kind"] == "concat-open":
        log.flush()
        concat_edit.open_on_pc(exe, root, job["project"], job.get("request") or "", cancelled=lambda: log.cancelled)
        log("Concat 창에서 편집 프로젝트를 열었습니다.")
        log.close()
        client.json("POST", f"{endpoint}/opened", {})
        return
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="speedcut-concat-", dir=root) as temp:
        scratch = Path(temp)
        inbox = scratch / "input.tar.gz"
        client.download(f"{endpoint}/input", inbox)
        renderq.unpack(inbox, scratch / "input")
        log.flush()
        log("열어 둔 Concat 앱을 통해 편집합니다." if mode == "window" else "Concat 화면 없이 편집합니다.")
        if job["kind"] == "concat-native":
            from speedcut.film import concat_native, concat_sync

            concat_sync.hydrate(scratch / "input", root / ".sync")

            output = scratch / "output"
            concat_native.render_job(exe, root, job["project"], scratch / "input", output, mode,
                                     log=log, cancelled=lambda: log.cancelled)
            result = scratch / "result.tar.gz"
            renderq.pack(output, result)
            log.close()
            client.upload(f"{endpoint}/result", result)
            return
        result = concat_edit.save_on_pc(exe, root, job["project"], job["id"], scratch / "input" / "source.mp4",
                                       job["lead"], job.get("request") or "", log=log, cancelled=lambda: log.cancelled,
                                       mode=mode)
        log(f"Concat 프로젝트를 저장했습니다 · {result['duration']:.2f}초")
        log.close()
        client.json("POST", f"{endpoint}/concat-result", result)


def handle(client: Client, job: dict, *, concat_mode: Literal["window", "headless"] = "window") -> None:
    voice_job = job["kind"] == "voice"
    music_job = job["kind"] == "music"
    folder = _workdir(job).parent / ("voice" if voice_job else "music" if music_job else "film")
    inbox = folder.parent / f"input-{job['id']}.tar.gz"
    send = LogSender(client, job["id"])
    try:
        send(f"PC({socket.gethostname()})에서 받았습니다 · {job['kind']} · {job['project']}")
        if job["kind"] in {"concat", "concat-native", "concat-open"}:
            _concat_job(client, job, send, concat_mode)
            return
        from speedcut.film import direct, voicestudio

        client.download(f"/api/worker/jobs/{job['id']}/input", inbox)
        # 서버 폴더가 기준입니다. 렌더는 이 PC에 남은 out/(중간 산출물)을, 음성은 .cache(만든 문장)를 이어하기에 씁니다.
        keep = ".cache" if voice_job else "out"
        if folder.exists():
            for child in folder.iterdir():
                if child.name != keep:
                    shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
        renderq.unpack(inbox, folder)
        inbox.unlink(missing_ok=True)
        lead = job.get("lead") or "claude"
        cancelled = lambda: send.cancelled
        if music_job:
            from speedcut.film import music

            music.generate_here(json.loads((folder / "request.json").read_text(encoding="utf-8")), folder, log=send)
        elif voice_job:
            asked = json.loads((folder / "request.json").read_text(encoding="utf-8"))
            made = voicestudio.synthesize_here(asked["script"], folder, asked["voice"], float(asked.get("speed") or 1), log=send)
            (folder / "result.json").write_text(json.dumps(made, ensure_ascii=False), encoding="utf-8")
        else:
            with reasoning.use(lead, job.get("effort")):
                if reasoning.current(lead):
                    send(f"{lead} · 추론 모드 {reasoning.current(lead)}")
                if job["kind"] == "revise":
                    direct.revise(folder, job.get("request") or "", log=send, lead=lead, cancelled=cancelled)
                else:
                    direct.render(folder, (folder / "BRIEF.md").read_text(encoding="utf-8"), log=send, lead=lead,
                                  cancelled=cancelled, concat_visual=(job.get("request") or "").startswith("concat:"))
        if send.cancelled:
            raise ProjectError("서버가 작업을 취소했습니다.")
        result = folder.parent / f"result-{job['id']}.tar.gz"
        size = renderq.pack(folder, result)
        send(f"결과를 서버로 올립니다({size / 1024 / 1024:.0f}MB).")
        send.close()
        client.upload(f"/api/worker/jobs/{job['id']}/result", result)
        result.unlink(missing_ok=True)
        print("완료:", job["project"], flush=True)
    except BaseException as exc:
        send(f"PC 작업 실패: {exc}")
        send.close()
        if job["kind"] in {"concat", "concat-native", "concat-open"} and (isinstance(exc, (URLError, TimeoutError))
                                        and (not isinstance(exc, HTTPError) or exc.code >= 500)):
            # 저장 직후 연결이 끊겨도 같은 작업 ID로 다시 받아 저장 결과만 보고합니다.
            time.sleep(5)
            return
        try:
            client.json("POST", f"/api/worker/jobs/{job['id']}/fail", {"error": str(exc)[:1500] or type(exc).__name__})
        except (HTTPError, URLError, OSError):
            pass
        if isinstance(exc, KeyboardInterrupt):
            raise


VOICE_REPORT_EVERY = 300   # 5분마다 이 PC의 Voice Studio 목소리 목록을 서버에 알립니다
_voice_note = {"last": None}


def report_voices(client: Client) -> None:
    """Voice Studio 목소리 목록을 서버에 올리고, 서버가 달라는 목소리는 미리 듣기 샘플도 만들어 올립니다."""
    from speedcut.film import voicestudio

    try:
        rows = voicestudio.local_profiles()
        need = (client.json("POST", "/api/worker/voices", {"voices": rows}, timeout=30) or {}).get("need_samples") or []
        versions = {row["profile"]: row["version"] for row in rows}
        for profile in need:
            if profile not in versions:
                continue
            sample = speedcut_home() / "worker" / "voice-samples" / f"{profile}.wav"
            voicestudio.speak(profile, voicestudio.SAMPLE_TEXT, sample)
            client.upload(f"/api/worker/voices/{profile}/sample?version={versions[profile]}", sample)
        note = f"Voice Studio 목소리 {len(rows)}개를 서버에 알렸습니다" + (f"(샘플 {len(need)}개 새로 올림)" if need else "")
    except (ProjectError, HTTPError, URLError, OSError, ValueError) as exc:
        note = f"Voice Studio 목소리 목록을 올리지 못했습니다: {exc}"
    if note != _voice_note["last"]:   # 같은 내용은 한 번만 찍습니다
        print(note, flush=True)
        _voice_note["last"] = note


ALREADY_RUNNING = 3   # worker.cmd가 이 종료 코드를 보면 다시 띄우지 않고 끝냅니다
_lock_handle = None


def single_instance(*, concat_only: bool = False) -> bool:
    """이 PC에서 워커가 하나만 돌게 합니다(시작 프로그램·작업 스케줄러가 둘 다 띄워도 하나만 남음)."""
    global _lock_handle
    path = speedcut_home() / ("concat-worker.lock" if concat_only else "worker.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _lock_handle = handle   # 프로세스가 끝날 때까지 쥐고 있습니다
    return True


def run(url: str | None = None, *, once: bool = False, concat_only: bool = False,
        concat_mode: Literal["window", "headless"] = "window", should_stop=None) -> None:
    if not single_instance(concat_only=concat_only):
        raise SystemExit(ALREADY_RUNNING)
    url = (url or server() or "").rstrip("/")
    secret = token(url) if url else None
    if not url or not secret:
        raise ProjectError("먼저 `speedcut worker login --server <주소>`로 워커 토큰을 넣어 주세요.")
    client = Client(url, secret)
    from speedcut.film import concat_edit

    if not concat_only:
        from speedcut.film import lemo

        check = lemo.check()
        if not check["ok"]:
            raise ProjectError("이 PC의 애니메이션 제작 준비가 덜 됐습니다: " + "; ".join(check["problems"]))
    kind = "Concat" if concat_only else "렌더"
    print(f"SpeedCut {kind} 워커 · {url} · 작업을 기다립니다 (멈추려면 Ctrl+C)", flush=True)
    backoff, next_report, next_concat_check = 5, 0.0, 0.0
    concat_version = None
    while should_stop is None or not should_stop():
        try:
            if concat_only and time.monotonic() >= next_concat_check:
                exe = concat_edit.executable()
                checked = concat_edit.version(exe, mode=concat_mode) if exe else None
                if checked != concat_version or next_concat_check == 0:
                    if checked:
                        print(f"Concat MCP {checked} · {concat_mode}", flush=True)
                    else:
                        hint = concat_edit.WINDOW_HELP if exe and concat_mode == "window" else "Concat 0.2.8 이상을 설치해 주세요."
                        print(f"Concat MCP 연결 대기 · {hint}", flush=True)
                concat_version = checked
                next_concat_check = time.monotonic() + 30
            endpoint = "/api/worker/next?wait=25&effort_supported=1" + (f"&concat_only=1&concat_mode={concat_mode}&concat_native=1&concat_scenes=1&concat_sync=1"
                                                    if concat_only else "")
            if concat_only and concat_mode == "window":
                endpoint += "&concat_open=1"
            if concat_version:
                endpoint += f"&concat_version={concat_version}"
            job = client.json("GET", endpoint, timeout=60)
            backoff = 5
        except HTTPError as exc:
            if exc.code == 401:
                raise ProjectError("워커 토큰이 거절됐습니다. 서버에서 새 토큰을 받아 다시 login 해 주세요.") from exc
            print(f"서버 응답 오류 {exc.code}, {backoff}초 뒤 다시 시도합니다.", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 120)
            continue
        except (URLError, OSError) as exc:
            print(f"서버에 연결하지 못했습니다({exc}), {backoff}초 뒤 다시 시도합니다.", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 120)
            continue
        if not concat_only:
            from speedcut.film import music

            music.ENGINE.idle()   # 30분 동안 BGM 요청이 없으면 ACE-Step 모델을 내려 GPU를 비웁니다
            if time.monotonic() >= next_report:
                report_voices(client)
                next_report = time.monotonic() + VOICE_REPORT_EVERY
        if job:
            if concat_only and job["kind"] == "concat-sync":
                from speedcut.film import concat_sync
                try:
                    concat_sync.receive(client, job, speedcut_home() / "Concat" / ".sync")
                    print(f"편집본 동기화 완료 · {job['project']}", flush=True)
                except Exception as exc:
                    print(f"편집본 동기화 재시도 대기 · {exc}", flush=True)
            else:
                handle(client, job, concat_mode=concat_mode)
            if once:
                return
