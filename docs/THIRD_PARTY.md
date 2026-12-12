# 스피드컷에서 사용하는 외부 프로그램과 자료

[README로 돌아가기](../README.md) · [Python 목록](#python) · [웹 목록](#web) · [미리보기 원작](#style-credits)

스피드컷 자체 코드와 문서에는 [MIT 라이선스](../LICENSE)를 적용합니다. 아래 목록은 2026년 12월 12일 배포 저장소 기준입니다. 패키지 이름을 누르면 해당 버전의 배포 페이지가 열립니다. 표의 `OR`는 두 조건 중 하나를 선택할 수 있다는 뜻입니다. `AND`는 함께 적용되는 조건을 나타냅니다.

설치 환경에 따라 받는 파일이 달라집니다. 아래 목록은 설치할 수 있는 버전을 모두 포함합니다. 설치 파일을 다시 배포할 때는 그 파일에 포함된 저작권 고지, 라이선스 원문, 소스 제공 조건도 확인하세요. 별도로 설치하는 도구의 내부 패키지와 모델은 각 배포처에서 확인하세요.

## 설치 도구와 실행 환경

| 용도 | 프로젝트 | 라이선스와 확인할 내용 |
| --- | --- | --- |
| 소스 받기 | [Git](https://github.com/git/git/blob/master/COPYING) | GPL-2.0, 일부 파일 별도 |
| 서버 실행 | [Python](https://docs.python.org/3/license.html) | PSF-2.0 및 포함된 구성요소별 고지 |
| Python 설치와 빌드 | [uv](https://github.com/astral-sh/uv), [Hatchling](https://pypi.org/project/hatchling/) | uv는 MIT 또는 Apache-2.0, Hatchling은 MIT |
| 웹 화면 빌드 | [Node.js](https://github.com/nodejs/node/blob/main/LICENSE), [npm CLI](https://github.com/npm/cli/blob/latest/LICENSE) | Node.js는 MIT, npm CLI는 Artistic-2.0. 두 도구에 포함된 패키지는 각 고지 참조 |
| 브라우저 자동화 | [Chromium](https://chromium.googlesource.com/chromium/src/+/main/LICENSE) | BSD-3-Clause 및 브라우저의 chrome://credits 고지 |
| 로그인 정보 저장 | [PostgreSQL](https://www.postgresql.org/about/licence/) | PostgreSQL License |
| Windows 연결 앱 빌드 | [Go](https://go.dev/LICENSE), [golang.org/x/sys v0.30.0](https://pkg.go.dev/golang.org/x/sys@v0.30.0?tab=licenses) | BSD-3-Clause. [AI 연결](../scripts/ai-connector/go.mod)과 [Concat 연결](../scripts/concat-launcher/go.mod)이 같은 모듈을 사용합니다. [connectororigin](../scripts/connectororigin/go.mod)은 저장소 내부 코드입니다. |
| 영상 인코딩 | [FFmpeg·ffprobe](https://www.ffmpeg.org/legal.html), [x264](https://www.videolan.org/developers/x264.html) | FFmpeg 기본 LGPL-2.1-or-later. 스피드컷은 libx264를 사용합니다. 이를 포함한 FFmpeg는 GPL이 적용됩니다. 설치본의 `ffmpeg -L`로 확인하세요. |

## 편집 앱과 AI 도구

| 용도 | 프로그램과 자료 | 라이선스와 확인할 내용 |
| --- | --- | --- |
| 브라우저 편집 | [OpenFilm 0.5.3](../dashboard/public/licenses/OpenFilm.txt) | MIT. 한글화한 편집 화면에서 쓰는 아이콘, 글꼴, 모델, 자바스크립트 모듈은 [원본 패키지의 제3자 고지](../dashboard/public/licenses/OpenFilm-third-party.md)를 참조하세요. |
| 음성 합성과 PC 편집 | [VoiceStudio 0.6.0](https://github.com/debpalash/VoiceStudio/blob/v0.6.0/LICENSE), [Concat 0.2.14](https://github.com/jub0t/Concat/blob/v0.2.14/LICENSE) | 두 앱 모두 GNU AGPL v3. [설치 도우미](../scripts/desktop_apps.py)가 별도 설치 파일을 받습니다. 음성 엔진, 모델과 목소리 사용 권한은 별도로 확인하세요. |
| 음성 대체 수단 | [edge-tts](https://github.com/rany2/edge-tts/blob/master/LICENSE) | LGPL v3, srt.py는 MIT. Microsoft 음성 서비스 약관은 별도입니다. |
| 받아쓰기 | Systran의 [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120), [large-v3](https://huggingface.co/Systran/faster-whisper-large-v3/tree/edaa852ec7e145841d8ffdb056a99866b5f0a478) | 두 모델의 배포 페이지에 MIT로 표시됩니다. [버전 지정 파일](../scripts/download_speech.py) |
| 글자 인식과 번역 | [RapidOCR](https://github.com/RapidAI/RapidOCR), [Argos Translate](https://github.com/argosopentech/argos-translate) | 코드 기준 Apache-2.0, MIT 순입니다. 별도로 받는 [한국어 PP-OCRv4](../speedcut/edit/visual.py)와 [Argos 번역 모델](../speedcut/edit/translation.py)은 모델별 조건을 확인하세요. |
| 배경음악 | [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5/blob/main/LICENSE) | 코드 MIT. 사용하는 모델의 배포 조건을 확인하세요. |
| 웹 소재 검색 | [last30days](https://github.com/mvanhorn/last30days-skill/blob/f9dadcaf1797cf5ed38f2c1eb50841f37c2d46c7/LICENSE) | MIT. [검색 설치 코드](../speedcut/film/site_search.py)에서 지정한 버전입니다. 검색 결과에 담긴 원문과 사진에는 원저작자의 조건이 적용됩니다. |
| AI 작업 | [Codex CLI](https://github.com/openai/codex/blob/main/LICENSE) | Apache-2.0. 모델 및 계정 이용에는 서비스 약관이 적용됩니다. |

Claude Code, Grok, Antigravity, ego-browser, ElevenLabs, Google AI Studio, YouTube 등은 실제로 선택한 제품과 서비스의 이용 조건을 확인하세요. 다운로드 도구인 [yt-dlp](https://github.com/yt-dlp/yt-dlp#license)의 소스에는 Unlicense가 적용됩니다. 실행 파일에는 다른 구성요소가 포함될 수 있습니다. 원본 영상을 다시 사용할 권한은 별도로 확인하세요.

## 시험용 영상과 음성

[시험 파일 생성기](../speedcut/edit/fixture.py)는 FFmpeg의 테스트 패턴과 [스피드컷 소개 영상](media/speedcut.mp4)의 소리를 조합합니다. 시험 영상과 음성 파일은 각 PC에서 만듭니다. 소개 영상의 목소리는 VoiceStudio로, 배경음악은 ACE-Step으로 만들었습니다. 이 자료는 코드에 적용하는 MIT 라이선스의 대상에서 제외됩니다.

## 글꼴과 효과음

- [프리텐다드, 나눔바른고딕, 검은고딕, 주아](../speedcut/assets/fonts/README.md)와 [JetBrains Mono](../dashboard/public/licenses/JetBrainsMono-OFL.txt)는 SIL Open Font License 1.1을 사용합니다.
- [내장 효과음 4개](../speedcut/assets/sfx)에는 별도의 외부 라이선스 표기가 없습니다. 이 문서에서는 해당 파일에 이용 조건을 임의로 부여하지 않았습니다.

<a id="python"></a>

## Python 패키지

[직접 지정한 패키지](../pyproject.toml)와 [버전 고정 파일](../uv.lock)을 대조했습니다. PyPI에 등록된 69개 패키지의 버전 70건입니다. NumPy는 환경에 따라 두 버전 중 하나를 설치합니다. 표는 버전별 PyPI 라이선스 정보와 패키지 고지를 기준으로 작성했습니다.

영상 라이브러리 PyAV의 FFmpeg 구성요소, OpenCV의 외부 라이브러리, NumPy의 수치 연산 라이브러리 등에는 별도 고지가 있을 수 있습니다. opencv-python의 패키징 코드는 MIT입니다. OpenCV 본체는 Apache-2.0입니다.

| 패키지 | 버전 | 설치 구분 | 라이선스 |
| --- | --- | --- | --- |
| [annotated-doc](https://pypi.org/project/annotated-doc/0.0.7/) | 0.0.7 | 함께 설치 | MIT |
| [annotated-types](https://pypi.org/project/annotated-types/0.8.0/) | 0.8.0 | 함께 설치 | MIT |
| [anyio](https://pypi.org/project/anyio/4.16.0/) | 4.16.0 | 함께 설치 | MIT |
| [argon2-cffi](https://pypi.org/project/argon2-cffi/25.1.0/) | 25.1.0 | 직접 | MIT |
| [argon2-cffi-bindings](https://pypi.org/project/argon2-cffi-bindings/26.2.0/) | 26.2.0 | 함께 설치 | MIT |
| [av](https://pypi.org/project/av/18.1.1/) | 18.1.1 | 직접 | BSD-3-Clause |
| [backports-tarfile](https://pypi.org/project/backports-tarfile/1.2.0/) | 1.2.0 | 함께 설치 | MIT |
| [cffi](https://pypi.org/project/cffi/2.1.1/) | 2.1.1 | 함께 설치 | MIT-0 |
| [click](https://pypi.org/project/click/8.5.1/) | 8.5.1 | 함께 설치 | BSD-3-Clause |
| [colorama](https://pypi.org/project/colorama/0.4.6/) | 0.4.6 | 함께 설치 | BSD-3-Clause |
| [cryptography](https://pypi.org/project/cryptography/50.0.2/) | 50.0.2 | 직접 | Apache-2.0 OR BSD-3-Clause |
| [ctranslate2](https://pypi.org/project/ctranslate2/4.9.1/) | 4.9.1 | 함께 설치 | MIT |
| [fastapi](https://pypi.org/project/fastapi/0.165.0/) | 0.165.0 | 직접 | MIT |
| [faster-whisper](https://pypi.org/project/faster-whisper/1.2.1/) | 1.2.1 | 직접 | MIT |
| [filelock](https://pypi.org/project/filelock/4.3.2/) | 4.3.2 | 함께 설치 | MIT |
| [flatbuffers](https://pypi.org/project/flatbuffers/25.12.19/) | 25.12.19 | 함께 설치 | Apache-2.0 |
| [fsspec](https://pypi.org/project/fsspec/2026.9.0/) | 2026.9.0 | 함께 설치 | BSD-3-Clause |
| [greenlet](https://pypi.org/project/greenlet/3.5.6/) | 3.5.6 | 함께 설치 | MIT AND PSF-2.0 |
| [h11](https://pypi.org/project/h11/0.16.0/) | 0.16.0 | 함께 설치 | MIT |
| [hf-xet](https://pypi.org/project/hf-xet/1.8.0/) | 1.8.0 | 함께 설치 | Apache-2.0 |
| [httpcore2](https://pypi.org/project/httpcore2/2.17.0/) | 2.17.0 | 함께 설치 | BSD-3-Clause |
| [httpx2](https://pypi.org/project/httpx2/2.17.0/) | 2.17.0 | 테스트 | BSD-3-Clause |
| [httpx2-jsfetch](https://pypi.org/project/httpx2-jsfetch/1.0/) | 1.0 | 함께 설치 | BSD-3-Clause |
| [huggingface-hub](https://pypi.org/project/huggingface-hub/2.5.0/) | 2.5.0 | 함께 설치 | Apache-2.0 |
| [idna](https://pypi.org/project/idna/3.20/) | 3.20 | 함께 설치 | BSD-3-Clause |
| [importlib-metadata](https://pypi.org/project/importlib-metadata/10.2.0/) | 10.2.0 | 함께 설치 | Apache-2.0 |
| [iniconfig](https://pypi.org/project/iniconfig/2.3.1/) | 2.3.1 | 함께 설치 | MIT |
| [jaraco-classes](https://pypi.org/project/jaraco-classes/3.4.0/) | 3.4.0 | 함께 설치 | MIT |
| [jaraco-context](https://pypi.org/project/jaraco-context/6.1.2/) | 6.1.2 | 함께 설치 | MIT |
| [jaraco-functools](https://pypi.org/project/jaraco-functools/4.6.0/) | 4.6.0 | 함께 설치 | MIT |
| [jeepney](https://pypi.org/project/jeepney/0.9.0/) | 0.9.0 | 함께 설치 | MIT |
| [keyring](https://pypi.org/project/keyring/25.7.0/) | 25.7.0 | 직접 | MIT |
| [lazy-importer](https://pypi.org/project/lazy-importer/0.1.0/) | 0.1.0 | 함께 설치 | Apache-2.0 |
| [more-itertools](https://pypi.org/project/more-itertools/11.2.1/) | 11.2.1 | 함께 설치 | MIT |
| [numpy](https://pypi.org/project/numpy/2.4.6/) | 2.4.6 | 직접 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| [numpy](https://pypi.org/project/numpy/2.5.5/) | 2.5.5 | 직접 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| [onnxruntime](https://pypi.org/project/onnxruntime/1.32.0/) | 1.32.0 | 함께 설치 | MIT |
| [opencv-python](https://pypi.org/project/opencv-python/4.14.0.94/) | 4.14.0.94 | 직접 | MIT (패키징), Apache-2.0 (OpenCV) |
| [opentelemetry-api](https://pypi.org/project/opentelemetry-api/1.45.3/) | 1.45.3 | 함께 설치 | Apache-2.0 |
| [packaging](https://pypi.org/project/packaging/26.4/) | 26.4 | 함께 설치 | Apache-2.0 OR BSD-2-Clause |
| [pillow](https://pypi.org/project/pillow/13.0.0/) | 13.0.0 | 직접 | MIT-CMU |
| [playwright](https://pypi.org/project/playwright/1.65.3/) | 1.65.3 | 직접 | Apache-2.0 |
| [pluggy](https://pypi.org/project/pluggy/1.7.0/) | 1.7.0 | 함께 설치 | MIT |
| [protobuf](https://pypi.org/project/protobuf/7.36.2/) | 7.36.2 | 함께 설치 | BSD-3-Clause |
| [psycopg](https://pypi.org/project/psycopg/3.3.9/) | 3.3.9 | 직접 | LGPL-3.0-only |
| [psycopg-binary](https://pypi.org/project/psycopg-binary/3.3.9/) | 3.3.9 | 함께 설치 | LGPL-3.0-only |
| [pyclipper](https://pypi.org/project/pyclipper/1.4.0/) | 1.4.0 | 함께 설치 | MIT |
| [pycparser](https://pypi.org/project/pycparser/3.12/) | 3.12 | 함께 설치 | BSD-3-Clause |
| [pydantic](https://pypi.org/project/pydantic/2.14.4/) | 2.14.4 | 직접 | MIT |
| [pydantic-core](https://pypi.org/project/pydantic-core/2.50.5/) | 2.50.5 | 함께 설치 | MIT |
| [pygments](https://pypi.org/project/pygments/2.21.0/) | 2.21.0 | 함께 설치 | BSD-2-Clause |
| [pytest](https://pypi.org/project/pytest/9.2.0/) | 9.2.0 | 테스트 | MIT |
| [pywin32-ctypes](https://pypi.org/project/pywin32-ctypes/0.2.3/) | 0.2.3 | 함께 설치 | BSD-3-Clause |
| [pyyaml](https://pypi.org/project/pyyaml/6.0.4/) | 6.0.4 | 직접 | MIT |
| [rapidocr-onnxruntime](https://pypi.org/project/rapidocr-onnxruntime/1.4.4/) | 1.4.4 | 직접 | Apache-2.0 |
| [secretstorage](https://pypi.org/project/secretstorage/3.5.0/) | 3.5.0 | 함께 설치 | BSD-3-Clause |
| [sentencepiece](https://pypi.org/project/sentencepiece/0.2.3/) | 0.2.3 | 직접 | Apache-2.0 |
| [shapely](https://pypi.org/project/shapely/2.2.0/) | 2.2.0 | 함께 설치 | BSD-3-Clause |
| [six](https://pypi.org/project/six/1.17.0/) | 1.17.0 | 함께 설치 | MIT |
| [starlette](https://pypi.org/project/starlette/1.10.0/) | 1.10.0 | 함께 설치 | BSD-3-Clause |
| [tokenizers](https://pypi.org/project/tokenizers/0.23.3/) | 0.23.3 | 함께 설치 | Apache-2.0 |
| [tqdm](https://pypi.org/project/tqdm/4.70.1/) | 4.70.1 | 함께 설치 | MPL-2.0 AND MIT |
| [truststore](https://pypi.org/project/truststore/0.10.5/) | 0.10.5 | 함께 설치 | MIT |
| [typing-extensions](https://pypi.org/project/typing-extensions/4.16.0/) | 4.16.0 | 함께 설치 | PSF-2.0 |
| [typing-inspection](https://pypi.org/project/typing-inspection/0.4.5/) | 0.4.5 | 함께 설치 | MIT |
| [tzdata](https://pypi.org/project/tzdata/2026.6/) | 2026.6 | 함께 설치 | Apache-2.0 |
| [uvicorn](https://pypi.org/project/uvicorn/0.55.0/) | 0.55.0 | 직접 | BSD-3-Clause |
| [watchfiles](https://pypi.org/project/watchfiles/1.3.0/) | 1.3.0 | 직접 | MIT |
| [yt-dlp](https://pypi.org/project/yt-dlp/2026.11.23/) | 2026.11.23 | 직접 | Unlicense |
| [zipp](https://pypi.org/project/zipp/4.1.2/) | 4.1.2 | 함께 설치 | MIT |

<a id="web"></a>

## 웹 패키지

[대시보드 설정](../dashboard/package.json)과 [버전 고정 파일](../dashboard/package-lock.json)의 라이선스 항목을 대조했습니다. 운영체제별 선택 패키지와 빌드 도구를 포함해 92건입니다. OpenFilm 자체에 들어 있는 라이브러리는 [별도 고지](../dashboard/public/licenses/OpenFilm-third-party.md)에서 확인하세요.

| 패키지 | 버전 | 설치 구분 | 라이선스 |
| --- | --- | --- | --- |
| [@esbuild/aix-ppc64](https://www.npmjs.com/package/@esbuild/aix-ppc64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/android-arm](https://www.npmjs.com/package/@esbuild/android-arm/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/android-arm64](https://www.npmjs.com/package/@esbuild/android-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/android-x64](https://www.npmjs.com/package/@esbuild/android-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/darwin-arm64](https://www.npmjs.com/package/@esbuild/darwin-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/darwin-x64](https://www.npmjs.com/package/@esbuild/darwin-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/freebsd-arm64](https://www.npmjs.com/package/@esbuild/freebsd-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/freebsd-x64](https://www.npmjs.com/package/@esbuild/freebsd-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-arm](https://www.npmjs.com/package/@esbuild/linux-arm/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-arm64](https://www.npmjs.com/package/@esbuild/linux-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-ia32](https://www.npmjs.com/package/@esbuild/linux-ia32/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-loong64](https://www.npmjs.com/package/@esbuild/linux-loong64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-mips64el](https://www.npmjs.com/package/@esbuild/linux-mips64el/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-ppc64](https://www.npmjs.com/package/@esbuild/linux-ppc64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-riscv64](https://www.npmjs.com/package/@esbuild/linux-riscv64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-s390x](https://www.npmjs.com/package/@esbuild/linux-s390x/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/linux-x64](https://www.npmjs.com/package/@esbuild/linux-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/netbsd-arm64](https://www.npmjs.com/package/@esbuild/netbsd-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/netbsd-x64](https://www.npmjs.com/package/@esbuild/netbsd-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/openbsd-arm64](https://www.npmjs.com/package/@esbuild/openbsd-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/openbsd-x64](https://www.npmjs.com/package/@esbuild/openbsd-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/openharmony-arm64](https://www.npmjs.com/package/@esbuild/openharmony-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/sunos-x64](https://www.npmjs.com/package/@esbuild/sunos-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/win32-arm64](https://www.npmjs.com/package/@esbuild/win32-arm64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/win32-ia32](https://www.npmjs.com/package/@esbuild/win32-ia32/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@esbuild/win32-x64](https://www.npmjs.com/package/@esbuild/win32-x64/v/0.28.2) | 0.28.2 | 빌드용 · 선택 | MIT |
| [@fontsource-variable/jetbrains-mono](https://www.npmjs.com/package/@fontsource-variable/jetbrains-mono/v/5.3.0) | 5.3.0 | 직접 | OFL-1.1 |
| [@mediapipe/tasks-vision](https://www.npmjs.com/package/@mediapipe/tasks-vision/v/1.2.2) | 1.2.2 | 함께 설치 | Apache-2.0 |
| [@protobufjs/aspromise](https://www.npmjs.com/package/@protobufjs/aspromise/v/1.1.2) | 1.1.2 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/base64](https://www.npmjs.com/package/@protobufjs/base64/v/1.1.2) | 1.1.2 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/codegen](https://www.npmjs.com/package/@protobufjs/codegen/v/2.0.5) | 2.0.5 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/eventemitter](https://www.npmjs.com/package/@protobufjs/eventemitter/v/1.1.1) | 1.1.1 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/fetch](https://www.npmjs.com/package/@protobufjs/fetch/v/1.1.1) | 1.1.1 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/float](https://www.npmjs.com/package/@protobufjs/float/v/1.0.2) | 1.0.2 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/path](https://www.npmjs.com/package/@protobufjs/path/v/1.1.2) | 1.1.2 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/pool](https://www.npmjs.com/package/@protobufjs/pool/v/1.1.0) | 1.1.0 | 함께 설치 | BSD-3-Clause |
| [@protobufjs/utf8](https://www.npmjs.com/package/@protobufjs/utf8/v/1.1.2) | 1.1.2 | 함께 설치 | BSD-3-Clause |
| [@rollup/rollup-android-arm-eabi](https://www.npmjs.com/package/@rollup/rollup-android-arm-eabi/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-android-arm64](https://www.npmjs.com/package/@rollup/rollup-android-arm64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-android-x64](https://www.npmjs.com/package/@rollup/rollup-android-x64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-darwin-arm64](https://www.npmjs.com/package/@rollup/rollup-darwin-arm64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-darwin-x64](https://www.npmjs.com/package/@rollup/rollup-darwin-x64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-freebsd-arm64](https://www.npmjs.com/package/@rollup/rollup-freebsd-arm64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-freebsd-x64](https://www.npmjs.com/package/@rollup/rollup-freebsd-x64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-arm-gnueabihf](https://www.npmjs.com/package/@rollup/rollup-linux-arm-gnueabihf/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-arm-musleabihf](https://www.npmjs.com/package/@rollup/rollup-linux-arm-musleabihf/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-arm64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-arm64-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-arm64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-arm64-musl/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-loong64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-loong64-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-loong64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-loong64-musl/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-ppc64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-ppc64-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-ppc64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-ppc64-musl/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-riscv64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-riscv64-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-riscv64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-riscv64-musl/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-s390x-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-s390x-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-x64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-x64-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-linux-x64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-x64-musl/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-openbsd-x64](https://www.npmjs.com/package/@rollup/rollup-openbsd-x64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-openharmony-arm64](https://www.npmjs.com/package/@rollup/rollup-openharmony-arm64/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-win32-arm64-msvc](https://www.npmjs.com/package/@rollup/rollup-win32-arm64-msvc/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-win32-ia32-msvc](https://www.npmjs.com/package/@rollup/rollup-win32-ia32-msvc/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-win32-x64-gnu](https://www.npmjs.com/package/@rollup/rollup-win32-x64-gnu/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@rollup/rollup-win32-x64-msvc](https://www.npmjs.com/package/@rollup/rollup-win32-x64-msvc/v/4.69.3) | 4.69.3 | 빌드용 · 선택 | MIT |
| [@types/estree](https://www.npmjs.com/package/@types/estree/v/1.0.11) | 1.0.11 | 빌드용 | MIT |
| [@types/node](https://www.npmjs.com/package/@types/node/v/26.6.11) | 26.6.11 | 함께 설치 | MIT |
| [@types/trusted-types](https://www.npmjs.com/package/@types/trusted-types/v/2.0.7) | 2.0.7 | 함께 설치 · 선택 | MIT |
| [acorn](https://www.npmjs.com/package/acorn/v/8.15.0) | 8.15.0 | 빌드 도구 | MIT |
| [dompurify](https://www.npmjs.com/package/dompurify/v/3.5.1) | 3.5.1 | 직접 | (MPL-2.0 OR Apache-2.0) |
| [esbuild](https://www.npmjs.com/package/esbuild/v/0.28.2) | 0.28.2 | 빌드용 | MIT |
| [fdir](https://www.npmjs.com/package/fdir/v/6.5.0) | 6.5.0 | 빌드용 | MIT |
| [flatbuffers](https://www.npmjs.com/package/flatbuffers/v/25.9.23) | 25.9.23 | 함께 설치 | Apache-2.0 |
| [fsevents](https://www.npmjs.com/package/fsevents/v/2.3.3) | 2.3.3 | 빌드용 · 선택 | MIT |
| [guid-typescript](https://www.npmjs.com/package/guid-typescript/v/1.0.9) | 1.0.9 | 함께 설치 | ISC |
| [long](https://www.npmjs.com/package/long/v/5.3.2) | 5.3.2 | 함께 설치 | Apache-2.0 |
| [nanoid](https://www.npmjs.com/package/nanoid/v/3.3.20) | 3.3.20 | 빌드용 | MIT |
| [onnxruntime-common](https://www.npmjs.com/package/onnxruntime-common/v/1.31.1) | 1.31.1 | 함께 설치 | MIT |
| [onnxruntime-web](https://www.npmjs.com/package/onnxruntime-web/v/1.31.1) | 1.31.1 | 함께 설치 | MIT |
| [openfilm](https://www.npmjs.com/package/openfilm/v/0.5.3) | 0.5.3 | 직접 | MIT |
| [picocolors](https://www.npmjs.com/package/picocolors/v/1.1.1) | 1.1.1 | 빌드용 | ISC |
| [picomatch](https://www.npmjs.com/package/picomatch/v/4.0.7) | 4.0.7 | 빌드용 | MIT |
| [platform](https://www.npmjs.com/package/platform/v/1.3.6) | 1.3.6 | 함께 설치 | MIT |
| [playwright-core](https://www.npmjs.com/package/playwright-core/v/1.64.1) | 1.64.1 | 함께 설치 | Apache-2.0 |
| [postcss](https://www.npmjs.com/package/postcss/v/8.5.34) | 8.5.34 | 빌드용 | MIT |
| [protobufjs](https://www.npmjs.com/package/protobufjs/v/7.6.6) | 7.6.6 | 함께 설치 | BSD-3-Clause |
| [react](https://www.npmjs.com/package/react/v/19.3.1) | 19.3.1 | 직접 | MIT |
| [react-dom](https://www.npmjs.com/package/react-dom/v/19.3.1) | 19.3.1 | 직접 | MIT |
| [rollup](https://www.npmjs.com/package/rollup/v/4.69.3) | 4.69.3 | 빌드용 | MIT |
| [scheduler](https://www.npmjs.com/package/scheduler/v/0.28.0) | 0.28.0 | 함께 설치 | MIT |
| [source-map-js](https://www.npmjs.com/package/source-map-js/v/1.3.0) | 1.3.0 | 빌드용 | BSD-3-Clause |
| [tinyglobby](https://www.npmjs.com/package/tinyglobby/v/0.2.17) | 0.2.17 | 빌드용 | MIT |
| [undici-types](https://www.npmjs.com/package/undici-types/v/8.9.0) | 8.9.0 | 함께 설치 | MIT |
| [vite](https://www.npmjs.com/package/vite/v/7.3.8) | 7.3.8 | 빌드 도구 | MIT |

<a id="style-credits"></a>

## 스타일 미리보기의 원작과 출처

배포본에는 스피드컷에서 만든 [living-screencast](../dashboard/public/style-samples/living-screencast.mp4) 한 편만 들어 있습니다. 이 영상은 [제작 스크립트](../dashboard/tools/render_mascot_sample.py)로 만듭니다.

아래 95종은 Lemo-Opuscar의 외부 갤러리입니다. 사용자가 재생을 선택하면 브라우저가 원작자의 서버에 직접 연결합니다. 영상과 문서를 배포본으로 복사하지 않습니다. Memphis Diorama는 EianLu, Crayon World 3D는 2nd1st의 기여작입니다.

[Lemo-Opuscar 라이선스](https://github.com/lemomo-ai/lemo-opuscar/blob/main/LICENSE)와 [작품별 고지](https://github.com/lemomo-ai/lemo-opuscar/blob/main/REUSE.toml)를 확인하세요. 원저작자가 권리를 보유한 코드에는 MIT, 문서에는 CC BY-NC 4.0, 영상에는 CC BY 4.0을 적용합니다. 제3자 자료의 사용 조건은 원작별 크레딧에서 확인하세요.

| 스타일 ID | 원작 갤러리 |
| --- | --- |
| archive-lighttable | [Archive Light Table](https://lemomo-ai.github.io/lemo-opuscar/styles/archive-lighttable/) |
| art-deco | [Art Deco](https://lemomo-ai.github.io/lemo-opuscar/styles/art-deco/) |
| ascii-crt | [CRT ASCII Terminal](https://lemomo-ai.github.io/lemo-opuscar/styles/ascii-crt/) |
| assembly-line-diagram | [Assembly-Line Diagram](https://lemomo-ai.github.io/lemo-opuscar/styles/assembly-line-diagram/) |
| backrooms | [Liminal Found Footage](https://lemomo-ai.github.io/lemo-opuscar/styles/backrooms/) |
| bauhaus-shapes | [Bauhaus Shapes](https://lemomo-ai.github.io/lemo-opuscar/styles/bauhaus-shapes/) |
| blueprint | [Blueprint](https://lemomo-ai.github.io/lemo-opuscar/styles/blueprint/) |
| brick-toy | [Brick Toy](https://lemomo-ai.github.io/lemo-opuscar/styles/brick-toy/) |
| briefing-board | [Engineering Briefing Board](https://lemomo-ai.github.io/lemo-opuscar/styles/briefing-board/) |
| caption-news | [Caption News](https://lemomo-ai.github.io/lemo-opuscar/styles/caption-news/) |
| cel-anime-80s | [80s Cel Anime](https://lemomo-ai.github.io/lemo-opuscar/styles/cel-anime-80s/) |
| chalkboard | [Chalkboard](https://lemomo-ai.github.io/lemo-opuscar/styles/chalkboard/) |
| circuit-board | [Circuit Board](https://lemomo-ai.github.io/lemo-opuscar/styles/circuit-board/) |
| city-symphony | [City Symphony](https://lemomo-ai.github.io/lemo-opuscar/styles/city-symphony/) |
| colored-pencil | [Colored-Pencil Science Illustration](https://lemomo-ai.github.io/lemo-opuscar/styles/colored-pencil/) |
| countdown | [Live Countdown Split-screen](https://lemomo-ai.github.io/lemo-opuscar/styles/countdown/) |
| crayon-book | [Crayon Picture Book](https://lemomo-ai.github.io/lemo-opuscar/styles/crayon-book/) |
| crayon-world | [Crayon World 3D](https://lemomo-ai.github.io/lemo-opuscar/styles/crayon-world/) |
| dark-documentary | [Radar Sweep Documentary](https://lemomo-ai.github.io/lemo-opuscar/styles/dark-documentary/) |
| dark-keynote | [Dark Tech Keynote](https://lemomo-ai.github.io/lemo-opuscar/styles/dark-keynote/) |
| data-physical | [Data Physicalization](https://lemomo-ai.github.io/lemo-opuscar/styles/data-physical/) |
| dataviz | [Data Storytelling](https://lemomo-ai.github.io/lemo-opuscar/styles/dataviz/) |
| desktop-flythrough | [Tabletop App Flythrough](https://lemomo-ai.github.io/lemo-opuscar/styles/desktop-flythrough/) |
| double-exposure | [Double Exposure](https://lemomo-ai.github.io/lemo-opuscar/styles/double-exposure/) |
| engraving | [Copperplate Engraving](https://lemomo-ai.github.io/lemo-opuscar/styles/engraving/) |
| firefly-pointillism | [Firefly Pointillism](https://lemomo-ai.github.io/lemo-opuscar/styles/firefly-pointillism/) |
| flat-space-explainer | [Scale Zoom Explainer](https://lemomo-ai.github.io/lemo-opuscar/styles/flat-space-explainer/) |
| flow-field | [Flow-field Wind Lines](https://lemomo-ai.github.io/lemo-opuscar/styles/flow-field/) |
| game-show | [Rhythm Game Show](https://lemomo-ai.github.io/lemo-opuscar/styles/game-show/) |
| gilded-illumination | [Gilded Illumination](https://lemomo-ai.github.io/lemo-opuscar/styles/gilded-illumination/) |
| glass-product | [Glass Product Render](https://lemomo-ai.github.io/lemo-opuscar/styles/glass-product/) |
| halftone-dossier | [Halftone Dossier](https://lemomo-ai.github.io/lemo-opuscar/styles/halftone-dossier/) |
| hardcore-info | [Line-Art Cutaway](https://lemomo-ai.github.io/lemo-opuscar/styles/hardcore-info/) |
| hd-2d | [2.5D Pixel Art](https://lemomo-ai.github.io/lemo-opuscar/styles/hd-2d/) |
| hologram-hud | [Sci-fi Hologram HUD](https://lemomo-ai.github.io/lemo-opuscar/styles/hologram-hud/) |
| impasto | [Impasto Oil Painting](https://lemomo-ai.github.io/lemo-opuscar/styles/impasto/) |
| ink-wash | [Chinese Ink Wash](https://lemomo-ai.github.io/lemo-opuscar/styles/ink-wash/) |
| instruction-manual | [Instruction Manual Art](https://lemomo-ai.github.io/lemo-opuscar/styles/instruction-manual/) |
| ipad-sketch | [Tablet Sketch Explainer](https://lemomo-ai.github.io/lemo-opuscar/styles/ipad-sketch/) |
| iso-infographic | [Isometric Infographic](https://lemomo-ai.github.io/lemo-opuscar/styles/iso-infographic/) |
| isometric-picture-book | [Isometric People Scene](https://lemomo-ai.github.io/lemo-opuscar/styles/isometric-picture-book/) |
| kino-montage | [Constructivist Montage](https://lemomo-ai.github.io/lemo-opuscar/styles/kino-montage/) |
| lidar-survey | [LiDAR Survey](https://lemomo-ai.github.io/lemo-opuscar/styles/lidar-survey/) |
| lowpoly-island | [Low-poly Isometric Island](https://lemomo-ai.github.io/lemo-opuscar/styles/lowpoly-island/) |
| map-explainer | [3D Map Explainer](https://lemomo-ai.github.io/lemo-opuscar/styles/map-explainer/) |
| marker-paper | [Marker on Paper](https://lemomo-ai.github.io/lemo-opuscar/styles/marker-paper/) |
| memphis-diorama | [Memphis Diorama](https://lemomo-ai.github.io/lemo-opuscar/styles/memphis-diorama/) |
| microgame | [Microgame Frenzy](https://lemomo-ai.github.io/lemo-opuscar/styles/microgame/) |
| microscope | [Under the Microscope](https://lemomo-ai.github.io/lemo-opuscar/styles/microscope/) |
| midcentury-toon | [Mid-century Cartoon](https://lemomo-ai.github.io/lemo-opuscar/styles/midcentury-toon/) |
| neon-tubes | [Neon Tubes](https://lemomo-ai.github.io/lemo-opuscar/styles/neon-tubes/) |
| news-package | [Broadcast News Package](https://lemomo-ai.github.io/lemo-opuscar/styles/news-package/) |
| newsreel | [1920s Newsreel](https://lemomo-ai.github.io/lemo-opuscar/styles/newsreel/) |
| one-bit-dither | [1-bit Dither](https://lemomo-ai.github.io/lemo-opuscar/styles/one-bit-dither/) |
| one-line | [One-line Drawing](https://lemomo-ai.github.io/lemo-opuscar/styles/one-line/) |
| oscilloscope-math | [Oscilloscope Math](https://lemomo-ai.github.io/lemo-opuscar/styles/oscilloscope-math/) |
| paper-lantern | [Paper-cut Lightbox](https://lemomo-ai.github.io/lemo-opuscar/styles/paper-lantern/) |
| paper-popup | [Paper Pop-up Book](https://lemomo-ai.github.io/lemo-opuscar/styles/paper-popup/) |
| papercut-red | [Red Paper-cut](https://lemomo-ai.github.io/lemo-opuscar/styles/papercut-red/) |
| pen-plotter | [Pen Plotter](https://lemomo-ai.github.io/lemo-opuscar/styles/pen-plotter/) |
| pictogram-motion | [Pictogram Motion](https://lemomo-ai.github.io/lemo-opuscar/styles/pictogram-motion/) |
| pip-simulation | [Blob Simulation](https://lemomo-ai.github.io/lemo-opuscar/styles/pip-simulation/) |
| pixel-rpg | [16-bit Pixel RPG](https://lemomo-ai.github.io/lemo-opuscar/styles/pixel-rpg/) |
| pop-art | [Pop Art](https://lemomo-ai.github.io/lemo-opuscar/styles/pop-art/) |
| precise-mechanism | [Color-Coded Mechanism](https://lemomo-ai.github.io/lemo-opuscar/styles/precise-mechanism/) |
| printed-long-take | [Scratchboard Long Take](https://lemomo-ai.github.io/lemo-opuscar/styles/printed-long-take/) |
| risograph | [Risograph Print](https://lemomo-ai.github.io/lemo-opuscar/styles/risograph/) |
| rubber-hose | [1930s Rubber Hose Cartoon](https://lemomo-ai.github.io/lemo-opuscar/styles/rubber-hose/) |
| satellite-briefing | [Satellite Briefing](https://lemomo-ai.github.io/lemo-opuscar/styles/satellite-briefing/) |
| scifi-toon | [Sci-Fi Sitcom Toon](https://lemomo-ai.github.io/lemo-opuscar/styles/scifi-toon/) |
| scratch-film | [Scratch Film](https://lemomo-ai.github.io/lemo-opuscar/styles/scratch-film/) |
| security-xray | [Security X-ray](https://lemomo-ai.github.io/lemo-opuscar/styles/security-xray/) |
| shadow-puppet | [Shadow Puppetry](https://lemomo-ai.github.io/lemo-opuscar/styles/shadow-puppet/) |
| silent-film | [1920s Silent Film](https://lemomo-ai.github.io/lemo-opuscar/styles/silent-film/) |
| silhouette-rhythm | [Silhouette Rhythm](https://lemomo-ai.github.io/lemo-opuscar/styles/silhouette-rhythm/) |
| silkscreen-poster | [Silkscreen Travel Poster](https://lemomo-ai.github.io/lemo-opuscar/styles/silkscreen-poster/) |
| sketchnote | [Sketchnote](https://lemomo-ai.github.io/lemo-opuscar/styles/sketchnote/) |
| spreadsheet | [Spreadsheet Film](https://lemomo-ai.github.io/lemo-opuscar/styles/spreadsheet/) |
| spy-titles | [60s Spy Title Sequence](https://lemomo-ai.github.io/lemo-opuscar/styles/spy-titles/) |
| stained-glass | [Stained Glass](https://lemomo-ai.github.io/lemo-opuscar/styles/stained-glass/) |
| stick-explainer | [Stick-figure Explainer](https://lemomo-ai.github.io/lemo-opuscar/styles/stick-explainer/) |
| swiss-motion | [Swiss Motion Graphics](https://lemomo-ai.github.io/lemo-opuscar/styles/swiss-motion/) |
| teardown | [Exploded Teardown](https://lemomo-ai.github.io/lemo-opuscar/styles/teardown/) |
| telestrator | [Sports Telestrator](https://lemomo-ai.github.io/lemo-opuscar/styles/telestrator/) |
| thermal-camera | [Thermal Camera](https://lemomo-ai.github.io/lemo-opuscar/styles/thermal-camera/) |
| tilt-shift | [Tilt-Shift Miniature](https://lemomo-ai.github.io/lemo-opuscar/styles/tilt-shift/) |
| transit-map | [Transit Map](https://lemomo-ai.github.io/lemo-opuscar/styles/transit-map/) |
| ukiyoe | [Ukiyo-e](https://lemomo-ai.github.io/lemo-opuscar/styles/ukiyoe/) |
| urban-sketch | [Urban Sketch · Pen & Wash](https://lemomo-ai.github.io/lemo-opuscar/styles/urban-sketch/) |
| vintage-collage | [Vintage Engraving Collage](https://lemomo-ai.github.io/lemo-opuscar/styles/vintage-collage/) |
| visual-investigation | [Visual Investigation](https://lemomo-ai.github.io/lemo-opuscar/styles/visual-investigation/) |
| watercolor | [Watercolor Brush](https://lemomo-ai.github.io/lemo-opuscar/styles/watercolor/) |
| white-model | [Projection-Mapped Model](https://lemomo-ai.github.io/lemo-opuscar/styles/white-model/) |
| whiteboard | [Whiteboard Explainer](https://lemomo-ai.github.io/lemo-opuscar/styles/whiteboard/) |
| woodcut | [Woodcut Print](https://lemomo-ai.github.io/lemo-opuscar/styles/woodcut/) |
