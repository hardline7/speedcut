# Codex와 Claude Code의 PC 설치 절차

**연결 문제만 요청받았다면 VoiceStudio·Concat은 [5번](#connect-apps), ACE-Step 배경음악은 [6번](#ace-step)으로 이동한다.** 전체 설치를 반복하지 않는다.

설치 요청을 받은 PC에서 직접 진행한다. 사용자의 운영체제를 확인한다. 설치에 필요한 로그인과 운영체제 승인만 사용자에게 요청한다. 앱 설치 파일을 열었을 때와 실제 연결을 확인했을 때를 구분한다.

## 1. 위치와 권한

- 저장소가 이미 열렸다면 현재 폴더를 사용한다. 처음 설치할 때는 `git clone https://github.com/hardline7/speedcut.git ~/SPEEDCUT/engine`을 사용한다. Windows에서는 사용자 홈을 절대 경로로 풀어 쓴다.
- 기존 폴더가 있으면 변경사항과 실행 중인 작업을 먼저 확인한다. 덮어쓰기, 초기화, 프로젝트 이동, 운영 DB 접속은 하지 않는다. 데이터가 다른 위치에 있으면 기존 데이터 폴더를 `SPEEDCUT_HOME`으로 지정한다.
- 저장소 인증은 사용자 PC의 Git 자격 증명 관리자를 이용한다. 채팅, 주소, 로그에 비밀값을 넣지 않는다. 저장소 권한이 없으면 필요한 초대나 로그인만 안내한다.

## 2. 준비 프로그램

기존 설치부터 확인한다. [설치 명세](../INSTALL.md)를 보고 빠진 항목만 설치한다. 설치 후 현재 터미널의 PATH를 갱신하고 버전을 확인한다.

- Windows 11 x64에서는 `winget install --exact --id <패키지> --source winget`을 사용한다. 패키지 이름은 `Git.Git`, `astral-sh.uv`, `OpenJS.NodeJS.LTS`, `GoLang.Go`, `Gyan.FFmpeg`다. 앱 설치 관리자가 없으면 Microsoft Store에서 설치하도록 안내한다.
- macOS에서는 Homebrew가 있으면 필요한 항목에 한해 `brew install git uv node go ffmpeg`을 사용한다. Apple Silicon과 Intel용 설치 파일을 구분한다.
- Ubuntu에서는 git, curl, ca-certificates, ffmpeg, libgl1, libglib2.0-0, libgomp1, 한글 글꼴을 준비한다. 배포판 저장소의 Node.js와 Go 버전이 부족하면 공식 배포본을 사용한다. uv가 없으면 공식 설치 절차를 이용한다. Chromium 시스템 라이브러리가 부족하면 설치된 가상 환경의 `python -m playwright install-deps chromium`을 승인 후 실행한다.
- 계정이 있는 AI의 명령줄 앱을 확인한다. Claude Code, Codex, Grok, Antigravity 중 사용자에게 필요한 것만 설치한다. 로그인은 본인이 한다. 기본 검색 AI가 설치되지 않았으면 **기획 → 설정**에서 사용할 수 있는 모델을 선택하도록 안내한다.

## 3. 설치

저장소 루트에서 실행한다. Python 3.12는 uv가 준비한다. `--full`은 추가 앱 설치를 요청받았을 때 사용한다. 기본 설치만 원하면 이 옵션을 빼고 실행한다.

```sh
uv run --no-project --python 3.12 python scripts/setup.py --full
```

- 사용자가 ElevenLabs만 쓰기로 했다면 위 명령에서 `--full`을 `--models`로 바꾼다. Concat은 `uv run --no-project --python 3.12 python scripts/desktop_apps.py concat`으로 따로 준비한다. ElevenLabs 연결은 사용자가 직접 키를 설정하도록 안내한다. 채팅으로 키를 요청하지 않는다.
- 앱 설치 화면이 열리면 사용자가 마법사에서 승인하도록 한다. 보안 경고를 우회하지 않는다. 앱이 이미 있으면 그대로 사용한다. 선택 기능 실패로 종료 코드 2가 나와도 기본 실행을 점검한다. 실패한 기능만 다시 시도한다.
- [애니메이션](../INSTALL.md#animation)을 사용하려면 기존 Claude 및 lemo-opuscar 설치를 확인한다. 준비가 필요하면 설치 명세의 절차를 진행한다. 사용자 홈의 기존 스킬을 수정하기 전 차이를 확인한다. 구독 결제나 API 키 발급은 설치와 별개다.
- 사용자가 배경음악 생성을 요청했다면 [6번](#ace-step)을 진행한다. `--full`로 설치해도 ACE-Step과 모델은 별도로 준비해야 한다. 사용자가 직접 준비한 음원만 사용한다면 건너뛴다.
- 준비가 끝나면 `uv run --no-project --python 3.12 python scripts/setup.py --check`로 설치 상태를 확인한다. 무료 내레이션을 선택했다면 **새로 만들기 → 애니메이션 → 음성 엔진**에서 Voice Studio와 저장한 한국어 목소리가 보이는지 확인한다. 목록이 비면 연결 대기로 보고한다. ElevenLabs로 대체하거나 유료 음성을 생성하지 않는다. Concat의 자동화 허용은 사용자가 직접 한다. 외부 앱이 없으면 [추가 앱](../INSTALL.md#apps) 절차를 따른다.

## 4. 브라우저 확인

1. 8430 포트가 다른 앱에서 사용 중이면 빈 포트를 선택한다. 운영 서비스는 중단하지 않는다.
2. 저장소의 `.venv/Scripts/speedcut.exe dash`(Windows) 또는 `.venv/bin/speedcut dash`(macOS·Linux)를 별도 프로세스로 실행한다. 필요하면 `--port 8431`을 붙인다. 사용자에게 창을 보여 주고 작업 종료 후에도 실행 상태를 유지한다.
3. 같은 PC의 `http://127.0.0.1:8430/`에서 기획 화면을 확인한다. 실제 포트를 사용한다. 브라우저 도구가 없으면 설치한 Playwright로 확인한다. **새로 만들기 → 쇼츠 → 순위 쇼츠**의 미리보기와 영상 개수 선택을 확인한다. 제작이나 공개는 시작하지 않는다.
4. 실제로 확인한 앱, 연결 대기 중인 앱, 화면 주소, 다음에 누를 파일만 짧게 보고한다. 로그에 계정이나 토큰을 출력하지 않는다.

<a id="connect-apps"></a>

## 5. 설치한 VoiceStudio와 Concat 연결 및 복구

[README의 연결 요청문](../README.md#connect-apps)을 받으면 아래 순서로 진행한다. 한 앱이 막혀도 다른 앱까지 확인한다.

### 먼저 확인할 것

1. 설치된 스피드컷 폴더를 찾는다. 기본 위치는 사용자 홈의 `SPEEDCUT/engine`이다. 기존 대시보드가 어느 폴더에서 실행 중인지 확인한다.
2. 컴퓨터 사용 도구가 있으면 화면에서 두 앱을 확인한다. 닫혀 있는 앱만 실행한다. 다른 프로젝트를 닫거나 저장하지 않는다. 도구가 없으면 명령으로 가능한 검사를 먼저 한다. 사용자의 승인이 필요한 화면은 정확한 버튼 이름을 하나씩 안내한다.
3. 기존 설치 폴더에서 `uv run --no-project --python 3.12 python scripts/setup.py --check`를 실행한다. 각 앱의 결과를 읽는다. 명령이 정상 종료해도 연결 대기 중일 수 있다. 전체 검사 중 다른 항목에서 멈추면 아래 개별 검사를 계속한다.
4. 원격 렌더링을 쓰는 경우 실제로 음성과 편집을 처리하는 PC를 확인한다. 접근할 수 있는 PC에서만 검사한다. 다른 PC의 연결이나 서버 주소를 임의로 바꾸지 않는다.

### VoiceStudio에서 한국어 내레이션 확인

1. VoiceStudio 앱이 준비될 때까지 기다린다. 스피드컷의 `SPEEDCUT_VOICESTUDIO_URL` 기본값은 `http://127.0.0.1:3900`이다. 같은 PC에서 실행하는 경우 실제 로컬 주소와 비교한다. 외부 주소로 테스트 음성을 보내지 않는다.
2. 음성 목록을 제공하는 API인 `GET /profiles`의 응답을 확인한다. 목록 전체나 녹음 경로를 채팅에 출력하지 않는다. 목록이 비었거나 데모 목소리만 있으면 한국어 음성 모델 준비 상태를 확인한다. 사용자가 선택한 목소리를 직접 저장하도록 안내한다. 임의로 녹음하거나 목소리를 복제하지 않는다.
3. 스피드컷의 가상 환경에서 아래 코드를 실행한다. Windows에서는 `.venv/Scripts/python.exe`, macOS와 Linux에서는 `.venv/bin/python`을 쓴다. 사용자 지정 목소리가 있으면 해당 프로필을 사용한다. 이 검사는 로컬 VoiceStudio의 `POST /generate`를 호출한다. 이전에 만든 미리듣기 파일을 재사용하지 않는다.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import av
from speedcut.film import voicestudio as vs

url = urlsplit(vs.url())
if url.hostname not in {"127.0.0.1", "localhost", "::1"}:
    raise SystemExit("VoiceStudio가 실행 중인 PC에서 점검하세요.")
profiles = vs.local_profiles()
wanted = vs.default_name()
profile = next((p for p in profiles if not wanted or p["name"].casefold() == wanted), None)
if not profile:
    raise SystemExit("사용할 한국어 목소리를 저장하거나 선택하세요.")
with TemporaryDirectory() as folder:
    audio = vs.speak(profile["profile"], "스피드컷 음성 연결을 확인합니다.", Path(folder) / "check.wav")
    with av.open(str(audio)) as clip:
        if not any(frame.to_ndarray().any() for frame in clip.decode(audio=0)):
            raise SystemExit("테스트 음성에 소리가 없습니다.")
    print("새 테스트 음성 생성 및 오디오 확인 완료")
```

4. 대시보드를 새로고침한다. **새로 만들기 → 애니메이션 → 제작 옵션 → 음성 엔진**에서 **Voice Studio**를 선택한다. 저장한 목소리로 **▶ 듣기**를 누른다. 재생을 직접 확인할 수 없다면 소리가 들리는지 사용자에게 확인한다. ElevenLabs나 다른 엔진으로 전환하지 않는다.

### Concat 앱 연결 확인

1. Concat에서 **Settings → Automation → Scripts and apps**를 확인한다. 꺼져 있으면 스피드컷이 앱을 제어할 수 있도록 사용자가 허용할 항목을 안내한다. 앱을 열어 둔다.
2. 스피드컷이 실행 파일을 찾지 못하면 실제 설치 경로를 확인한다. 필요할 때만 `SPEEDCUT_CONCAT_BIN`을 해당 실행 파일의 절대 경로로 지정한다.
3. 앞에서 사용한 가상 환경으로 아래 코드를 실행한다. MCP는 스피드컷이 Concat에 명령을 보내는 연결 방식이다. 이 검사는 화면에 열린 앱에 버전만 요청한다.

```python
from speedcut.film import concat_edit

exe = concat_edit.executable()
if not exe:
    raise SystemExit("Concat 실행 파일을 찾지 못했습니다.")
version = concat_edit.version(exe, mode="window")
if not version:
    raise SystemExit("Concat 앱 연결 대기 중입니다. 자동화 권한과 앱 버전을 확인하세요.")
print("Concat 앱 연결 확인", version)
```

4. 버전이 나오지 않으면 자동화 권한과 설치 버전을 확인한다. 스피드컷은 Concat 0.2.8 이상을 확인한다. 화면 없이 실행하는 모드의 결과로 성공 처리하지 않는다. 버전 요청이 성공해도 프로젝트 열기, 저장, 동기화, 렌더링은 별도 기능이다. [원격 PC 연결 안내](../INSTALL.md#pc-worker)를 참고한다.

### 결과 전달

수정한 설정은 스피드컷이 실제로 실행되는 환경에 반영한다. 실행 중인 영상 제작이나 편집을 중단하지 않는다. 문제가 있던 항목을 다시 검사한다. 두 앱별로 **확인 완료**, **사용자 확인 필요**, **연결 실패** 중 하나를 표시한다. 실제로 확인한 결과를 한 줄씩 적는다. 추가 조작이 필요하면 지금 할 일 한 가지만 안내한다.


<a id="ace-step"></a>
## 6. ACE-Step 배경음악 설치와 복구

[README의 음악 요청문](../README.md#ace-step)을 받으면 [ACE-Step 설치 명세](../INSTALL.md#ace-step)를 따른다. 음악만 요청받은 경우 다른 앱을 재설치하지 않는다.

1. 대시보드의 로컬 실행인지 원격 렌더링인지 확인한다. 원격이면 음악 작업을 받는 워커 PC에서 진행한다. 워커 PC에 접근할 수 없다면 그 PC에서 사용할 [음악 요청문](../README.md#ace-step)을 안내한다.
2. 그 PC에서 실행 계정, GPU 종류, 사용 가능한 메모리, 디스크 공간, 기존 `SPEEDCUT_ACESTEP_DIR`과 설치 폴더를 확인한다. 기존 설치가 있으면 먼저 경로와 모델을 검사한다. 용량이나 장치 문제로 설치할 수 없으면 이유와 직접 준비한 음원을 쓰는 방법을 알려 주고 다른 설치는 계속한다.
3. 신규 설치는 명세 2번의 공식 소스와 전용 Python 환경을 사용한다. 명세 3번에서 기본 묶음과 추가 `acestep-5Hz-lm-0.6B`를 확인한다. 기존 소스와 모델을 삭제하거나 덮어쓰지 않는다. 다른 프로젝트의 Python 환경을 변경하지 않는다.
4. 현재 검사 창과 실제 대시보드 또는 워커 실행 환경에 `SPEEDCUT_ACESTEP_DIR`을 설정한다. 기존 설정과 충돌하면 변경 전 사용자에게 알린다. 실행 중인 제작을 중단하지 않는다. 다시 시작할 수 없다면 반영 대기로 표시한다.
5. 스피드컷 폴더에서 [15초 테스트](../INSTALL.md#ace-test)를 실행한다. 새로 만든 `track.wav`를 FFprobe로 확인한다. FFmpeg로 음량을 확인하고 재생할 수 있으면 파일을 연다. 아래 명령의 파일 경로는 방금 생성한 실제 절대 경로로 바꾼다.

```sh
ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "track.wav"
ffmpeg -hide_banner -i "track.wav" -af volumedetect -f null -
```

6. 길이가 약 15초인지 확인한다. `max_volume`이 `-inf`이거나 사실상 무음이면 성공으로 보고하지 않는다. 생성 실패 시 음악 PC의 `worker/acestep.log`를 확인한다. 개인 경로와 비밀값을 가리고 원인과 다음 조치를 적는다. 기존 프로젝트와 음원 보관함은 수정하지 않는다.
7. 경로 발견, 실제 곡 생성, 길이와 음량, 재실행 설정을 각각 보고한다. 테스트 파일 경로를 알려 준다. 음악을 직접 듣지 못했다면 측정한 값만 보고한다. 이 검사만으로 원격 대기열과 최종 영상 합성까지 확인했다고 말하지 않는다.
