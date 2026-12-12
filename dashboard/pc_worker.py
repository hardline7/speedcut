"""Standalone SpeedCut personal AI worker. Only the Python standard library is required."""
import ctypes
import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

SERVER = ""
NAMES = ("claude", "codex", "grok")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def send(route, secret, payload):
    req = Request(SERVER + "/api/ai-pc/worker/" + route, json.dumps(payload).encode(),
                  {"Authorization": "Bearer " + secret, "Content-Type": "application/json"})
    with build_opener(NoRedirect).open(req, timeout=12) as response:
        return json.load(response)


def protect(data, decrypt=False):
    if os.name != "nt":
        return data

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.c_void_p)]

    source = ctypes.create_string_buffer(data)
    value, out = Blob(len(data), ctypes.addressof(source)), Blob()
    api = ctypes.windll.crypt32
    transform = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not transform(ctypes.byref(value), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Windows 사용자 인증 정보를 열 수 없습니다.")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def installed():
    return [name for name in NAMES if shutil.which(name)]


def execute(job):
    name = job["agent"]
    if name not in NAMES:
        raise ValueError("지원하지 않는 요청")
    exe = shutil.which(name)
    if not exe:
        raise ValueError("CLI 미설치")
    env = {k: v for k, v in os.environ.items() if k not in (
        "CLAUDECODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY",
        "OPENAI_BASE_URL", "CODEX_API_KEY", "GROK_API_KEY", "XAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")}
    with tempfile.TemporaryDirectory(prefix="speedcut-ai-") as folder:
        prompt = job["prompt"]
        if name == "claude":
            args = [exe, "-p", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                    "--no-session-persistence", "--output-format", "text"]
        elif name == "codex":
            args = [exe, "exec", "--ignore-user-config", "--skip-git-repo-check", "--sandbox", "read-only",
                    "--disable", "shell_tool", "--disable", "plugins", "--disable", "hooks",
                    "-c", 'web_search="disabled"', "--ephemeral", "-o", "answer.txt", "-"]
        else:
            Path(folder, "prompt.txt").write_text(prompt, encoding="utf-8")
            args = [exe, "--prompt-file", "prompt.txt", "--permission-mode", "dontAsk", "--no-plan",
                    "--tools", "web_search,web_fetch,XSearch", "--allow", "WebSearch", "--allow", "WebFetch(https://**)",
                    "--deny", "MCPTool", "--no-subagents", "--no-memory", "--output-format", "plain"]
            if not job["search"]:
                args.append("--disable-web-search")
            prompt = ""
        effort = job.get("effort")
        if effort:
            if name not in ("claude", "codex") or effort not in ("low", "medium", "high", "xhigh", "max", "ultra"):
                raise ValueError("지원하지 않는 추론 모드입니다.")
            if name == "codex":
                args[2:2] = ["-c", f"model_reasoning_effort={effort}"]
            elif effort != "ultra":
                args.extend(["--effort", effort])
            else:
                raise ValueError("Claude에서 지원하지 않는 추론 모드입니다.")
        if job["search"] and name == "claude":
            args[args.index("--tools") + 1] = "WebSearch,WebFetch"
            args.extend(["--allowedTools", "WebSearch", "WebFetch"])
        elif job["search"] and name == "codex":
            args[args.index('web_search="disabled"')] = 'web_search="live"'
        completed = subprocess.run(args, cwd=folder, input=prompt, text=True, encoding="utf-8", errors="replace",
                                   env=env, capture_output=True, timeout=min(1200, max(1, job["timeout"])))
        if completed.returncode:
            print(name, "실행 실패", completed.stderr[-400:])
            raise ValueError("로그인과 CLI 버전을 확인해 주세요.")
        answer = Path(folder, "answer.txt").read_text(encoding="utf-8") if name == "codex" else completed.stdout
        if not answer.strip() or len(answer) > 500_000:
            raise ValueError("응답 길이를 확인해 주세요.")
        return answer.strip()


def run_job(secret, job):
    print(job["agent"], "요청 처리 중…", flush=True)
    done = threading.Event()

    def heartbeat():
        while not done.wait(10):
            try:
                send("poll?busy=true", secret, {"installed": installed()})
            except OSError:
                pass

    threading.Thread(target=heartbeat, daemon=True).start()
    try:
        try:
            result = {"answer": execute(job)}
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print("AI 오류", exc)
            result = {"error": True}
        for attempt in range(3):
            try:
                send("result/" + job["id"], secret, result)
                print("결과 전송 완료", flush=True)
                break
            except HTTPError as exc:
                if exc.code == 409:
                    break
                raise
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2)
    finally:
        done.set()


def main():
    if not SERVER.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
        sys.exit("SpeedCut 설정에서 워커를 내려받으세요.")
    root = Path.home() / ".speedcut-ai"
    root.mkdir(exist_ok=True, mode=0o700)
    key = root / hashlib.sha256(SERVER.encode()).hexdigest()
    print("SpeedCut 개인 AI 워커", SERVER, "\n설치된 AI", ", ".join(installed()) or "없음", flush=True)
    if key.exists() and "--pair" not in sys.argv:
        secret = protect(key.read_bytes(), decrypt=True).decode()
    else:
        code = getpass.getpass("설정 → AI 연결에서 발급한 일회용 코드 입력 (화면에 표시되지 않음) > ").strip()
        try:
            secret = send("pair", code, {"device": socket.gethostname()[:80], "installed": installed()})["token"]
        except HTTPError:
            sys.exit("코드를 확인하거나 새로 발급해 주세요.")
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
            temp.write(protect(secret.encode()))
        os.replace(temp.name, key)
    print("설정 → AI 연결에서 원하는 AI를 테스트하고 사용하세요. 종료하려면 Ctrl+C를 누르세요.", flush=True)
    while True:
        try:
            job = send("poll", secret, {"installed": installed()})["job"]
            if job:
                run_job(secret, job)
            else:
                time.sleep(3)
        except HTTPError as exc:
            if exc.code == 401:
                key.unlink(missing_ok=True)
                sys.exit("연결이 해제됐습니다. 다시 실행해 새 코드를 입력하세요.")
            time.sleep(8)
        except (OSError, ValueError):
            print("서버 연결 재시도…", flush=True)
            time.sleep(8)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
