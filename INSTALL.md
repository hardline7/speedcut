# SpeedCut 설치 명세와 기능별 준비물

처음 설치한다면 [README의 요청문](README.md)을 Codex 또는 Claude Code에 보내세요. 이 문서는 설치를 지원하는 사람과 AI가 참고합니다.

## 기본 실행

권장 환경은 Windows 11 x64, macOS Apple Silicon 또는 Ubuntu 24.04 x64입니다. 기본 설치에는 인터넷이 필요합니다. 영상 파일, 모델, 임시 렌더 공간을 포함해 최소 30GB의 여유 공간을 권장합니다. 음성 모델은 별도 공간이 필요합니다. [ACE-Step 배경음악](#ace-step)까지 설치하면 음악을 만드는 PC에 추가로 30GB 이상의 여유 공간을 권장합니다.

| 프로그램 | 용도와 버전 |
| --- | --- |
| [Git](https://git-scm.com/downloads) | GitHub에서 스피드컷을 받습니다. 비공개 저장소라면 접근 권한이 필요합니다. 저장소 주소에 비밀번호나 토큰을 넣지 마세요. |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Python 3.12와 프로젝트별 실행 환경을 준비합니다. 저장소에 버전을 고정했습니다. |
| [Node.js](https://nodejs.org/en/download)와 npm | 22.12 이상을 사용하세요. 24 LTS 권장. 대시보드 빌드와 OpenFilm 실행에 필요합니다. |
| [Go](https://go.dev/dl/) | 1.22.2 이상. Windows x64용 AI 및 Concat 연결 앱 두 개를 빌드합니다. `--skip-windows`로 생략하면 해당 다운로드 기능을 사용할 수 없습니다. |
| [FFmpeg와 FFprobe](https://ffmpeg.org/download.html) | H.264(libx264), AAC, loudnorm, scale, crop, overlay, concat, amix를 지원하는 전체 빌드를 사용하세요. 두 명령이 PATH에서 실행되어야 합니다. |
| 브라우저 | 최신 Chrome 또는 Edge 권장. 마이크는 브라우저 권한이 필요합니다. 렌더용 Chromium은 설치 도구가 별도로 준비합니다. |

Ubuntu에서는 OpenCV 라이브러리와 한글 글꼴이 필요합니다. macOS에서는 Xcode 명령줄 도구가 필요할 수 있습니다. Windows에서는 앱 설치 관리자와 PowerShell을 사용할 수 있어야 합니다. 운영체제별 패키지는 [AI 설치 절차](docs/AI_INSTALL.md)에 정리했습니다.

### 명령으로 설치하기

새 폴더에 설치하세요. 기존 폴더가 있으면 먼저 실행 중인 작업과 수정 파일을 확인하세요. Windows PowerShell에서는 `~`를 사용자 홈 경로로 바꿔 주세요.

```sh
git clone https://github.com/hardline7/speedcut.git ~/SPEEDCUT/engine
cd ~/SPEEDCUT/engine
uv run --no-project --python 3.12 python scripts/setup.py --full --launch
```

| 옵션 | 기능 |
| --- | --- |
| 옵션 없음 | npm 의존성 설치 → OpenFilm 한글화 → 대시보드와 연결 앱 빌드 → Python 환경과 Chromium 설치 → 기본 실행 검사 |
| `--full` | 기본 설치에 `--apps`와 `--models`를 포함합니다. |
| `--apps` | 설치되지 않은 VoiceStudio와 Concat의 공식 설치 파일을 확인하고 엽니다. |
| `--models` | 한국어 화면 인식, 로컬 한영 번역, 받아쓰기 모델 두 개를 준비합니다. |
| `--check` | 재설치 없이 기본 실행과 연결 상태를 확인합니다. |
| `--launch` | 마지막에 대시보드를 실행합니다. |

**배경음악을 직접 생성하려면 [ACE-Step 설치](#ace-step)를 추가로 진행하세요.** `--full`, `--apps`, `--models`에는 ACE-Step과 음악 모델이 포함되지 않습니다.

기본 설치가 실패하면 마지막 오류를 확인하세요. 추가 기능이 실패하면 기본 설치를 유지하며 종료 코드 2를 반환합니다. 실행 중인 대시보드를 닫은 뒤 설치 명령을 다시 실행하세요. 화면이 뜨면 기본 주소는 [내 PC의 스피드컷](http://127.0.0.1:8430/)입니다.

업데이트할 때는 작업을 저장하고 대시보드를 종료하세요. 깨끗한 작업 폴더에서 `git pull --ff-only`를 실행한 뒤 설치 명령을 다시 실행하세요. 코드만 바꾸고 설치본을 갱신하지 않으면 이전 화면이 남을 수 있습니다. Windows에서 수동 재설치는 `Install-SpeedCut.cmd`를 사용하세요.

### 의존성 목록

항상 [pyproject.toml](pyproject.toml)과 [uv.lock](uv.lock)을 함께 사용합니다. npm은 [package.json](dashboard/package.json)과 [package-lock.json](dashboard/package-lock.json)을 함께 사용합니다. 아래는 직접 의존성입니다. 하위 의존성까지 포함한 버전과 무결성 정보는 각 잠금 파일에서 확인하세요.

| 영역 | 패키지 |
| --- | --- |
| 영상·음성 | faster-whisper, av, numpy, opencv-python, pillow, playwright, rapidocr-onnxruntime, sentencepiece, yt-dlp |
| API·파일 | fastapi, uvicorn, watchfiles, pydantic, pyyaml |
| 로그인·저장 | psycopg[binary], argon2-cffi, cryptography, keyring |
| Python 테스트 | httpx2, pytest |
| 웹 | react, react-dom, dompurify, @fontsource-variable/jetbrains-mono, openfilm 0.5.3 |
| 웹 빌드 | vite, acorn |
| Windows 연결 앱 | golang.org/x/sys. [AI 연결 앱](scripts/ai-connector/go.mod)과 [Concat 연결 앱](scripts/concat-launcher/go.mod)의 go.mod 및 go.sum을 사용합니다. |

### 데이터 보호

프로젝트 기본 위치는 `~/SPEEDCUT/projects`입니다. 이전 버전을 쓰고 있었다면 실행 전에 `SPEEDCUT_HOME`을 기존 데이터 폴더로 지정하세요. 그 아래에 `projects`와 `user_memory`가 있어야 합니다. 두 폴더와 로그인 DB, 암호화 키를 별도로 백업하세요. 키와 사용자 데이터를 저장소에 커밋하지 마세요.

- `SPEEDCUT_MODELS`는 받아쓰기 모델 폴더입니다. 기본 위치는 저장소의 `.local/models`입니다. small은 테스트용이고 large-v3는 일반 편집용입니다.
- `PLAYWRIGHT_BROWSERS_PATH`는 Chromium 설치 경로입니다. 기본 위치는 `.local/chromium`입니다.
- 설치 도구는 [small](https://huggingface.co/Systran/faster-whisper-small)과 [large-v3](https://huggingface.co/Systran/faster-whisper-large-v3)의 지정 버전을 받습니다. 사내망에서는 Hugging Face, ModelScope, argos-net.com, GitHub, npm, PyPI, Go 모듈과 Playwright 다운로드 접근이 필요합니다.
- `uv run speedcut edit install-ocr`와 `uv run speedcut edit install-translation`으로 해당 모델만 재설치할 수 있습니다. 받아쓰기는 `uv run python scripts/download_speech.py`를 사용하세요.

## 사용할 기능에 따라 준비하기

### AI 연결과 기획

내 PC에서 실행한 스피드컷은 **스튜디오 설정 → AI 연결**에서 Codex를 설치할 수 있습니다. **설치 후 로그인**은 기존 Codex가 없을 때만 npm으로 [공식 패키지](https://github.com/openai/codex)를 사용자 폴더 `~/.speedcut/tools/codex`에 설치합니다. 이미 설치돼 있으면 **ChatGPT로 로그인**을 누르세요. 브라우저가 열리지 않으면 **기기 코드 로그인**을 선택하세요. 상태를 자동 확인한 뒤 **연결 테스트**를 누르세요.

터미널에서 직접 확인할 때는 `codex login status`를 실행하세요. 스피드컷 전용 폴더에 설치했다면 Windows PowerShell에서는 `& "$HOME/.speedcut/tools/codex/codex.cmd" login status`, macOS와 Linux에서는 `~/.speedcut/tools/codex/bin/codex login status`를 실행하세요. 공유 서버에 접속한 경우에는 기존 PC 연결 앱을 사용합니다.


모델과 추론 강도를 별도로 지정하지 않으면 각 AI 앱의 기본 설정을 사용합니다. AI 구독 계정은 사용자 PC에서 직접 로그인합니다. AI 앱 설치와 로그인은 별개입니다. 스피드컷에서 **기획 → 설정**으로 이동해 사용 가능한 검색 모델을 고르세요. 서버에서 개인 계정을 쓰려면 로그인 DB와 **스튜디오 설정 → AI 연결**의 PC 연결 절차가 필요합니다.

| 서비스 | 준비와 확인 |
| --- | --- |
| Claude | Claude Code 설치 후 `claude auth login`. 모델은 `SPEEDCUT_CLAUDE_MODEL`로 선택합니다. |
| Codex | Codex CLI 설치 후 `codex login`. 모델은 `SPEEDCUT_CODEX_MODEL`, 추론 설정은 `SPEEDCUT_CODEX_EFFORT`입니다. |
| Grok | Grok CLI 설치 후 `grok login`. `SPEEDCUT_GROK_MODEL`, `SPEEDCUT_GROK_EFFORT`로 검색 설정을 바꿉니다. |
| Gemini | Antigravity CLI의 `agy`를 실행하고 로그인합니다. |
| 사이트 검색 | **기획 → 설정 → 검색 스킬**에서 last30days를 설치합니다. 스레드와 인스타그램은 공개 검색을 지원합니다. 외부 직접 검색에는 별도 `SCRAPECREATORS_API_KEY`가 필요하며 서비스 이용료가 발생할 수 있습니다. |

모델을 직접 지정할 때는 계정에서 사용할 수 있는 모델 이름을 입력하세요. 기본 마무리 질문은 `SPEEDCUT_CLOSING_QUESTION`에 원하는 문장을 지정해 바꿀 수 있습니다. 기획과 대본 작성을 시작하면 해당 서비스의 사용량이 차감될 수 있습니다.

<a id="animation"></a>
### 애니메이션

현재 애니메이션 준비 검사는 Claude Code와 lemo-opuscar 플러그인, 스타일 라이브러리, 음성 환경을 확인합니다. Codex로 연출할 때도 이 준비 검사를 거칩니다. Claude Code 플러그인과 셸을 사용할 수 있어야 합니다. Windows에서는 Git Bash에서 실행할 수 있습니다.

```sh
claude plugin marketplace add lemomo-ai/lemo-opuscar
claude plugin install lemo-opuscar@lemolab
uv run python -c "from speedcut.film.lemo import skill_setup; print(skill_setup())"
```

마지막 명령이 표시한 설치 파일 경로로 다음 두 명령을 실행하세요. 이 도구는 외부 라이브러리를 기본적으로 `~/lemo-opuscar`에 설치합니다. 다른 폴더를 쓰려면 `LEMO_OPUSCAR_HOME`을 설정하세요. 이미 설치된 플러그인은 다시 추가하지 마세요.

```sh
sh "표시된 setup.sh 경로"
sh "표시된 setup.sh 경로" deps voice
uv run speedcut film install-skills
```

`install-skills`는 설치된 AI의 사용자 스킬 폴더에 파일을 복사합니다. 기존 스킬을 직접 수정했다면 먼저 백업하세요. AI가 생성한 장면은 공개 전에 검토하세요.

<a id="apps"></a>
### VoiceStudio와 Concat

내 PC에서 음성 생성 요금 없이 내레이션을 만들려면 VoiceStudio를 사용하세요. ElevenLabs만 사용한다면 기본 설치 후 `uv run python scripts/desktop_apps.py concat`으로 Concat만 준비할 수 있습니다. [ElevenLabs 요금제](https://elevenlabs.io/pricing)에 따라 사용량이 차감됩니다.

이미 설치한 앱은 먼저 실행하세요. 새로 받으려면 설치 폴더에서 아래 명령을 실행하세요. 한 개만 설치하려면 마지막의 `voice`와 `concat` 중 필요한 이름만 남기세요.

```sh
uv run python scripts/desktop_apps.py voice concat
```

도우미는 [VoiceStudio 0.6.0](https://github.com/debpalash/VoiceStudio/releases/tag/v0.6.0)과 [Concat 0.2.14](https://github.com/jub0t/Concat/releases/tag/v0.2.14)의 공식 배포 파일을 받습니다. SHA-256은 파일이 원본과 같은지 확인하는 값입니다. 파일이 일치해야 설치 창을 엽니다. 설치 승인은 사용자가 합니다. `--download-only`를 붙이면 파일만 저장합니다. 위치는 `.local/installers`입니다.

- Windows x64와 Apple Silicon은 두 앱을 지원합니다. Ubuntu x64는 두 앱의 deb 파일을 받습니다. Linux 그래픽 화면이 없으면 설치 파일 위치만 표시합니다. 다른 운영체제는 각 앱의 배포 페이지에서 지원 여부를 확인하세요.
- VoiceStudio에서 한국어를 지원하는 엔진과 모델을 설치하세요. 본인이 사용 가능한 목소리 프로필을 저장하세요. [기본 프로필 목록](http://127.0.0.1:3900/profiles)을 열면 연결 상태를 확인할 수 있습니다. 데모 프로필은 제외합니다. `SPEEDCUT_VOICESTUDIO_URL` 기본값은 `http://127.0.0.1:3900`입니다. 첫 번째 프로필을 기본 목소리로 사용합니다. 다른 목소리를 쓰려면 `SPEEDCUT_VOICESTUDIO_VOICE`에 프로필 이름을 지정하세요. 속도는 `SPEEDCUT_VOICE_SPEED`로 설정합니다.
- 대체 음성에는 ElevenLabs의 `ELEVENLABS_API_KEY` 또는 lemo 음성 환경의 edge-tts를 씁니다. 스토리보드의 AI Studio TTS에는 `ego-browser`와 Google 로그인이 필요합니다. [별도 절차](docs/aistudio-tts.md)를 참고하세요.
- Concat에서 **Settings → Automation → Scripts and apps**를 켜고 앱을 열어 두세요. 실행 파일을 못 찾으면 `SPEEDCUT_CONCAT_BIN`을 실행 파일의 절대 경로로 설정하세요. 앱 연결은 자동화 통신을 확인한 상태입니다. 편집본을 저장하고 원격 렌더하는 기능에는 아래 PC 연결도 필요합니다.
- OpenFilm 브라우저 편집기는 스피드컷 설치에 포함됩니다. 별도 앱 설치가 필요 없습니다. `dashboard/node_modules`를 유지하세요. 외부 패키지를 지정하는 경우 `SPEEDCUT_OPENFILM_PACKAGE`를 사용합니다.

<a id="ace-step"></a>
### ACE-Step 1.5로 배경음악 만들기

[복사해서 AI에 맡기기](README.md#ace-step) · [공식 설치 안내](https://github.com/ACE-Music/ACE-Step-1.5/blob/ca1e85fe9430179831e6bc6be790c332190a3866/docs/en/INSTALL.md) · [스피드컷 실행 코드](speedcut/film/acestep_runner.py)

VoiceStudio는 내레이션을 만듭니다. ACE-Step은 대본의 분위기와 길이에 맞는 배경음악을 만듭니다. 스피드컷이 필요할 때 전용 Python을 직접 실행합니다. ACE-Step 웹 화면을 켜거나 API 키와 포트를 설정할 필요가 없습니다.

#### 1. 설치할 PC와 여유 공간 확인

- 혼자 쓰면 스피드컷을 실행하는 PC에 설치하세요. `SPEEDCUT_RENDER=remote`를 쓰면 음악 작업을 받는 **렌더 PC**에 설치하세요. 워커를 실행하는 사용자 계정으로 진행하세요.
- [기본 모델](https://huggingface.co/ACE-Music/Ace-Step1.5/tree/main)과 [추가 0.6B 모델](https://huggingface.co/ACE-Music/acestep-5Hz-lm-0.6B/tree/main)은 합쳐서 약 11.5GB입니다. Python 환경과 다운로드 임시 파일을 고려해 **추가 여유 공간 30GB 이상**을 권장합니다.
- 아래 명령은 NVIDIA 그래픽카드를 쓰는 Windows·Linux x64와 Apple Silicon Mac용입니다. NVIDIA PC에서는 `nvidia-smi`로 그래픽 메모리와 드라이버를 확인하세요. Mac에서는 **이 Mac에 관하여**에서 칩과 메모리를 확인하세요. AMD·Intel GPU는 [공식 설치 안내](https://github.com/ACE-Music/ACE-Step-1.5/blob/ca1e85fe9430179831e6bc6be790c332190a3866/docs/en/INSTALL.md)의 해당 환경을 먼저 확인하세요.
- 스피드컷은 Turbo와 0.6B 언어 모델을 함께 씁니다. 그래픽 메모리에서 모델 일부를 주 메모리로 옮기는 옵션은 꺼져 있습니다. [공식 저사양 설정](https://github.com/ACE-Music/ACE-Step-1.5#-which-model-should-i-choose)과 요구량이 다를 수 있습니다. 그래픽 메모리가 부족하면 아래 5번의 직접 준비한 음원을 사용하세요.

#### 2. 전용 폴더와 Python 환경 준비

Git과 uv가 필요합니다. **처음 설치할 때만** 아래에서 운영체제에 맞는 한 블록을 실행하세요. 오류가 나면 그 단계에서 멈추세요. 다른 버전의 ACE-Step이나 스피드컷의 `.venv`에 덮어쓰지 마세요.

이미 설치했다면 아래 구조와 비교하세요. `SPEEDCUT_ACESTEP_DIR`은 **src와 venv가 함께 들어 있는 상위 폴더의 절대 경로**입니다. 폴더가 맞으면 3번에서 필요한 모델만 받으세요. 기존 환경이 다르면 새 폴더를 사용하세요.

```text
ACE-Step/
├── venv/                 Windows는 Scripts/python.exe, Mac과 Linux는 bin/python
└── src/
    ├── acestep/
    └── checkpoints/
        ├── acestep-v15-turbo/
        ├── vae/
        ├── Qwen3-Embedding-0.6B/
        ├── acestep-5Hz-lm-1.7B/   기본 묶음에 포함
        └── acestep-5Hz-lm-0.6B/   스피드컷이 사용하는 추가 모델
```

**Windows PowerShell**

```powershell
& {
    $ace = Join-Path $HOME "SPEEDCUT\ACE-Step"
    $src = Join-Path $ace "src"
    if (Test-Path $ace) { throw "기존 ACE-Step 폴더를 먼저 확인하세요." }
    git init "$src"
    if ($LASTEXITCODE) { throw "폴더 준비 실패" }
    git -C "$src" fetch --depth 1 https://github.com/ACE-Music/ACE-Step-1.5.git ca1e85fe9430179831e6bc6be790c332190a3866
    if ($LASTEXITCODE) { throw "소스 다운로드 실패" }
    git -C "$src" checkout --detach FETCH_HEAD
    if ($LASTEXITCODE) { throw "소스 준비 실패" }
    $previous = $env:UV_PROJECT_ENVIRONMENT
    try {
        $env:UV_PROJECT_ENVIRONMENT = Join-Path $ace "venv"
        uv sync --directory "$src" --frozen --python 3.12
        if ($LASTEXITCODE) { throw "ACE-Step 전용 환경 설치 실패" }
    } finally {
        $env:UV_PROJECT_ENVIRONMENT = $previous
    }
}
```

**macOS·Linux 터미널**

```sh
(
  set -eu
  ace="$HOME/SPEEDCUT/ACE-Step"
  if [ -e "$ace" ]; then echo "기존 ACE-Step 폴더를 먼저 확인하세요."; exit 1; fi
  git init "$ace/src"
  git -C "$ace/src" fetch --depth 1 https://github.com/ACE-Music/ACE-Step-1.5.git ca1e85fe9430179831e6bc6be790c332190a3866
  git -C "$ace/src" checkout --detach FETCH_HEAD
  UV_PROJECT_ENVIRONMENT="$ace/venv" uv sync --directory "$ace/src" --frozen --python 3.12
)
```

네트워크 문제로 패키지 설치만 중단됐다면 `src/uv.lock`이 있는지 확인하세요. 있으면 위 명령 중 전용 환경을 지정하고 `uv sync`를 실행하는 부분만 다시 실행하세요. Windows에서는 `$ace`와 `$src`를 설정한 후 `$previous`부터 `finally` 블록까지, Mac과 Linux에서는 `ace`를 설정한 후 `UV_PROJECT_ENVIRONMENT`로 시작하는 줄을 실행하세요.

#### 3. 모델을 받고 스피드컷에 위치 알려 주기

기본 묶음에 들어 있는 언어 모델은 1.7B입니다. **추가 0.6B 모델까지 받으세요.** 이름이 비슷한 Qwen3-Embedding-0.6B는 별도의 구성요소입니다. [모델 다운로드 도구](https://github.com/ACE-Music/ACE-Step-1.5/blob/ca1e85fe9430179831e6bc6be790c332190a3866/acestep/model_downloader.py)는 이미 받은 모델을 확인합니다. 기존 설치를 쓰면 첫 줄의 경로를 실제 상위 폴더로 바꾸세요.

**Windows PowerShell**

```powershell
& {
    $ace = Join-Path $HOME "SPEEDCUT\ACE-Step"
    Push-Location "$ace\src" -ErrorAction Stop
    try {
        & "$ace\venv\Scripts\python.exe" -m acestep.model_downloader --model main --dir "$ace\src\checkpoints"
        if ($LASTEXITCODE) { throw "기본 모델 다운로드 실패" }
        & "$ace\venv\Scripts\python.exe" -m acestep.model_downloader --model acestep-5Hz-lm-0.6B --dir "$ace\src\checkpoints"
        if ($LASTEXITCODE) { throw "0.6B 모델 다운로드 실패" }
    } finally {
        Pop-Location
    }
    $env:SPEEDCUT_ACESTEP_DIR = $ace
    [Environment]::SetEnvironmentVariable("SPEEDCUT_ACESTEP_DIR", $ace, "User")
}
```

**macOS·Linux 터미널**

```sh
export SPEEDCUT_ACESTEP_DIR="$HOME/SPEEDCUT/ACE-Step"
(
  set -eu
  ace="$SPEEDCUT_ACESTEP_DIR"
  cd "$ace/src"
  "$ace/venv/bin/python" -m acestep.model_downloader --model main --dir "$ace/src/checkpoints"
  "$ace/venv/bin/python" -m acestep.model_downloader --model acestep-5Hz-lm-0.6B --dir "$ace/src/checkpoints"
)
```

Windows 명령은 현재 창과 사용자 설정에 경로를 저장합니다. Mac과 Linux의 `export`는 현재 창에서만 유지됩니다. 다음 실행에도 쓰려면 위 `export` 한 줄을 사용하는 셸의 시작 파일에 한 번만 추가하세요. 예를 들어 Mac은 `~/.zshrc`, Linux의 Bash는 `~/.bashrc`입니다. 서비스나 자동 시작 워커는 해당 실행 설정에도 같은 절대 경로를 지정하세요. 진행 중인 작업이 끝나면 대시보드 또는 워커를 새 환경에서 다시 시작하세요.

<a id="ace-test"></a>
#### 4. 스피드컷에서 15초 테스트 곡 만들기

경로를 설정한 창에서 **스피드컷 설치 폴더**로 이동하세요. 기본 위치는 사용자 홈의 `SPEEDCUT/engine`입니다. 아래 명령은 PowerShell과 macOS·Linux에서 같습니다.

```sh
uv run --frozen python -c "from speedcut.film import music; print(music.root()); print(music.available())"
```

상위 폴더와 `True`가 나오면 경로를 찾은 것입니다. `scripts/setup.py --check`의 **ACE-Step 발견**도 여기까지만 확인합니다. 다음 명령으로 실제로 음악을 만들어 보세요. 처음에는 모델을 올리는 데 몇 분이 걸릴 수 있습니다.

```sh
uv run --frozen python -c "from pathlib import Path; import tempfile; from speedcut.film import music; d=Path(tempfile.mkdtemp(prefix='speedcut-bgm-')); print(d,flush=True); music.generate_here(music.plan({'mood':'밝음'}, {}, video_seconds=12, instrumental_only=True), d); print(d/'track.wav')"
```

1. **BGM 생성 완료**와 새 임시 폴더의 `track.wav` 경로를 확인하세요. 옆의 `result.json`에 있는 `seconds`는 생성에 걸린 시간입니다.
2. 파일을 재생하세요. 약 15초 동안 연주가 들려야 합니다. 테스트는 기존 프로젝트와 음원 보관함을 변경하지 않습니다.
3. 원격 렌더링을 사용한다면 워커를 다시 시작한 뒤 다음 제작 기록에서 **배경 음악(ACE-Step)을 PC 워커 대기열에 넣었습니다**와 생성 결과를 확인하세요. 위 테스트는 명령을 실행한 PC에서만 곡을 만듭니다.

#### 5. 음악이 안 나올 때

| 증상 | 확인할 내용 |
| --- | --- |
| `False` 또는 **ACE-Step 미발견** | [경로 검사 코드](speedcut/film/music.py)가 `src/acestep`, `src/checkpoints`와 전용 Python을 찾습니다. `src` 자체를 경로로 지정했거나 전용 환경 이름이 `.venv`인지 확인하세요. |
| 기본 모델 또는 LM 오류 | 3번에서 실패한 다운로드를 다시 실행하세요. `ACESTEP_CHECKPOINTS_DIR`을 별도로 사용한다면 실제 모델과 `src/checkpoints`가 같은 위치를 가리키는지 확인하세요. |
| 메모리 부족 또는 실행기 종료 | 다른 GPU 작업이 끝난 뒤 다시 검사하세요. 음악을 만드는 PC의 `~/SPEEDCUT/worker/acestep.log`를 확인하세요. 데이터 폴더를 바꿨다면 `SPEEDCUT_HOME` 아래의 `worker/acestep.log`입니다. |
| 테스트는 성공했는데 영상에서 새 곡을 만들지 않음 | [제작 과정](speedcut/film/pipeline.py)에서 원본 소리를 유지하거나 보관함에 사용 가능한 음원이 한 곡이라도 있으면 자동 작곡을 건너뜁니다. 같은 영상의 기존 렌더 결과를 재사용할 때도 새 곡을 만들지 않습니다. |
| 완성 영상에 음악이 없음 | 생성에 실패해도 영상 제작은 계속될 수 있습니다. 작업 기록의 **배경 음악을 만들지 못했습니다** 또는 **ACE-Step이 없어 BGM을 만들지 않습니다**를 확인하세요. |

직접 준비한 음악을 쓰려면 사용 권한이 있는 MP3, WAV, M4A 등의 파일을 `~/SPEEDCUT/user_memory/library/bgm` 아래의 `긴박`, `테크`, `뉴스`, `밝음`, `미스터리`, `감성` 중 하나에 넣으세요. 데이터 폴더를 바꿨다면 `SPEEDCUT_HOME`을 기준으로 찾으세요. [음원 선택 코드](speedcut/film/bgm.py)에서 지원하는 형식을 확인할 수 있습니다.

### 채널·알림·공유

- 업로드, 경쟁 채널, 분석은 Google Cloud에서 YouTube Data API v3와 YouTube Analytics API를 활성화한 뒤 데스크톱 앱용 OAuth 클라이언트를 등록합니다. **업로드**에서 채널 소유자가 로그인합니다. 설치 검사 중 영상을 게시하지 마세요.
- 텔레그램은 **스튜디오 설정 → 텔레그램**에서 [개인 채팅을 연결](docs/GUIDE.md#telegram)합니다. 이전에 저장한 봇 토큰은 다시 쓸 수 있습니다. 예전 채팅방 번호는 사용하지 않습니다. `SPEEDCUT_NOTIFY=0`이면 사용하지 않습니다. 자동 실행을 선택한 경우 `SPEEDCUT_DAILY_AT`과 `SPEEDCUT_ANALYTICS_AT`으로 자동 검색과 분석 시각을 설정합니다.
- 외부 공유 링크, PC 연결, 외부 음성·음악 API는 인터넷에서 접속 가능한 HTTPS 주소와 서버 설정이 필요합니다. 공개 주소에 인증 없이 대시보드를 열지 마세요.

<a id="pc-worker"></a>
## 로그인과 렌더 PC 연결

혼자 쓸 때는 기본값인 내 PC 전용 모드로 시작하세요. 서버 기능은 별도 준비가 필요합니다. 아래는 PostgreSQL 16을 설치한 Linux에서 현재 사용자에게 빈 전용 DB 생성 권한이 있는 경우입니다. 기존 DB와 키를 덮어쓰지 마세요.

```sh
createdb speedcut_local
export SPEEDCUT_DATABASE_URL=postgresql:///speedcut_local
mkdir -p "$HOME/.config/speedcut"
export SPEEDCUT_MASTER_KEY_FILE="$HOME/.config/speedcut/master.key"
uv run python -c "from pathlib import Path; import os,secrets; p=Path(os.environ['SPEEDCUT_MASTER_KEY_FILE']); fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600); os.write(fd,secrets.token_bytes(32)); os.close(fd)"
uv run speedcut admin user-add editor
uv run speedcut dash --no-open
```

첫 연결 때 테이블을 만듭니다. 이후에도 동일한 DB와 키 파일 경로를 서비스 환경에 지정하세요. 암호화된 설정을 복원하려면 같은 키가 필요합니다. 로그인한 사용자는 설정에서 MCP 연결 키를 만들 수 있습니다. MCP는 AI가 스피드컷의 도구를 호출하는 연결 방식입니다.

### Windows 연결 앱을 내 서버에 연결하기

개인 PC에서만 쓰면 이 단계는 건너뛰세요. 기본 연결 주소는 `http://127.0.0.1:8430`입니다.

서버를 운영한다면 설치 전에 `SPEEDCUT_PUBLIC_URL`에 브라우저로 접속할 HTTPS 주소를 지정하세요. 예를 들어 Linux에서 `export SPEEDCUT_PUBLIC_URL=https://studio.example.org`를 실행하세요. 예시 주소는 내 서버 주소로 바꾸세요. 경로나 비밀번호는 넣지 마세요.

서버에서 설치 명령을 다시 실행하세요. Windows에서 **AI 연결**과 **Concat 편집**의 연결 앱을 각각 새로 받아 설치하세요. 설치 창에 표시된 주소가 내 서버와 같은지 확인하세요. 앱은 설치한 서버에만 연결합니다. 주소나 포트를 바꾸면 이 절차를 반복하세요. 기존 편집 파일은 이전 서버의 폴더에 남습니다.

[PHP 음성·음악 예제](examples/voice-studio-tts.php)를 사용하는 컴퓨터에도 `SPEEDCUT_PUBLIC_URL`과 `SPEEDCUT_TTS_API_KEY`를 설정하세요. PHP 8.1 이상과 cURL 확장이 필요합니다.

### 서버 운영 설정

1. HTTPS 프록시에서 `SPEEDCUT_ALLOWED_HOSTS`에 서비스 도메인을 지정하세요. `SPEEDCUT_TRUSTED_PROXIES`에는 실제 프록시 주소만 둡니다. HTTPS에서 `SPEEDCUT_SECURE_COOKIE=1`을 사용합니다. `SPEEDCUT_HOST`의 기본값은 `127.0.0.1`입니다.
2. 서버에서 `uv run speedcut admin worker-add my-pc`로 전용 연결 토큰을 만듭니다. 토큰은 한 번만 표시됩니다.
3. 렌더 PC에서도 스피드컷을 설치합니다. `uv run speedcut worker login --server https://서비스주소`를 실행한 뒤 토큰을 입력합니다. 운영체제의 자격 증명 저장소가 필요합니다.
4. 렌더 PC에서 `uv run speedcut worker run`을 실행합니다. Windows 자동 시작은 `scripts/windows/install-worker.ps1`을 사용합니다. Concat 창과 같은 Windows 사용자로 실행하세요.
5. 서버의 `uv run speedcut admin workers`에서 PC 연결을 확인합니다. 확인 후에만 서버에 `SPEEDCUT_RENDER=remote`를 적용하고 재시작하세요. 연결이 없으면 제작이 대기할 수 있습니다.
6. 렌더 PC에서 VoiceStudio와 Concat, 필요한 목소리를 준비합니다. 음악을 자동 생성하려면 같은 PC에서 [ACE-Step 설치와 테스트](#ace-step)를 마치세요. 다른 Windows PC에서 편집하려면 프로젝트의 **Concat 편집**에서 이 PC용 연결 앱을 설치하세요. 외부 TTS와 BGM은 **설정 → TTS · BGM API**에서 발급한 키를 사용합니다.

## 설치 점검과 문제 해결

- 배경음악은 [ACE-Step 15초 테스트](#ace-test)로 확인하세요. 기본 설치 검사와 영상 편집 시험은 실제 곡을 만들지 않습니다.
- `uv run python scripts/setup.py --check`로 대시보드, 연결 앱, OpenFilm, 영상과 음성 인코딩, Chromium을 검사합니다. 추가 앱을 켠 뒤 다시 실행하면 VoiceStudio 프로필 수와 Concat 연결 상태도 확인할 수 있습니다.
- `uv run speedcut self-test --full`은 내장 시험 영상을 13단계로 편집합니다. small 모델이 필요합니다. 외부 플랫폼에 영상을 게시하지 않습니다.
- `uv run pytest -q`로 코드 검사를 실행합니다. DB 테스트는 **비어 있는 테스트 전용 DB**에만 `SPEEDCUT_TEST_DATABASE_URL`을 지정하세요. 테스트가 데이터를 지웁니다.
- 대시보드가 열리지 않으면 `uv run speedcut dash --no-open --port 8431`로 실행하고 [8431 주소](http://127.0.0.1:8431/)를 여세요.
- `uv run python -m playwright install-deps chromium`은 Linux의 브라우저 라이브러리를 설치합니다. 관리자 승인 요청을 확인하세요.
- 모델을 받다가 끊기면 `uv run python scripts/setup.py --models`로 다시 시도하세요. 중간에 받은 파일을 완성본으로 사용하지 않습니다.
