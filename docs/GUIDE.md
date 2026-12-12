# SpeedCut (스피드컷)

> 한국어 영상 제작을 위한 **AI 영상 제작 엔진**
> **기획 → 제작 → 업로드**: 선택한 AI가 오늘 만들 아이템을 찾고, AI가 자료 조사·대본·내레이션·애니메이션까지 만들고, 버튼 하나로 YouTube에 올린다.
> 촬영본을 넣으면 13단계 자동 편집(EDIT), 스토리보드를 넣으면 코드 모션그래픽(GEN)도 만든다.
> 판단과 글쓰기는 AI CLI(Claude·Codex·Grok·Antigravity)가, 영상·음성 처리는 엔진(CLI)이, 사용자는 대시보드에서 고르고 승인만 한다.

- 버전: 엔진 `0.1.0` / 기준 명세 `v2.1` (`version.json`)
- 실행 환경: Windows 11, macOS (Apple Silicon) · Python 3.12, `uv`
- 영상·음성 처리는 로컬에서 실행한다. 애니메이션(FILM)은 로그인한 AI CLI, VoiceStudio 또는 ElevenLabs(내레이션), YouTube Data API(업로드)를 쓴다. EDIT/GEN은 외부 API 키 없이 돌아간다.

---

## 목차

1. [무엇을 하는가](#1-무엇을-하는가)
2. [구성 한눈에 보기](#2-구성-한눈에-보기)
3. [설치](#3-설치)
4. [빠른 시작](#4-빠른-시작)
5. [SPEEDCUT FILM: 기획 → 애니메이션 → 업로드](#5-speedcut-film-기획--애니메이션--업로드)
6. [SPEEDCUT EDIT: 촬영본 13단계 자동 편집](#6-speedcut-edit-촬영본-13단계-자동-편집)
7. [SPEEDCUT GEN: 스토리보드 → 모션그래픽 영상](#7-speedcut-gen-스토리보드--모션그래픽-영상)
8. [SPEEDCUT SHORTS: 세로 쇼츠·릴스](#8-speedcut-shorts-세로-쇼츠릴스)
9. [Claude와 함께 작업하기](#9-claude와-함께-작업하기)
10. [대시보드](#10-대시보드)
11. [품질 게이트(QG)](#11-품질-게이트qg)
12. [학습·메모리 시스템](#12-학습메모리-시스템)
13. [재개와 부분 재렌더](#13-재개와-부분-재렌더)
14. [디렉터리 구조와 데이터 계약](#14-디렉터리-구조와-데이터-계약)
15. [시스템 관리](#15-시스템-관리)
16. [CLI 명령 전체 목록](#16-cli-명령-전체-목록)
17. [개발](#17-개발)
18. [알려진 한계](#18-알려진-한계)
19. [라이선스와 출처](#19-라이선스와-출처)

---

## 1. 무엇을 하는가

| 모듈 | 페르소나 | 입력 | 산출물 |
| --- | --- | --- | --- |
| **SPEEDCUT FILM** | 오귀스트 | 기획 아이템, 참고 영상 링크 하나, 또는 주제 | 첫 화면 어그로 제목·2초 임팩트·키워드 되새김을 갖춘 애니메이션 쇼츠(lemo-opuscar 스타일), VoiceStudio 또는 ElevenLabs 내레이션, 자막, 시청자용 설명·출처, YouTube 업로드 |
| **SPEEDCUT EDIT** | 루이 | 화면 녹화, 얼굴캠, 외장 마이크, (선택) 대본 | 완성 MP4(16:9), 한·영·일 SRT, 썸네일 3장, 제목 3종·설명·목차, 마무리 보고, 업로드 체크리스트, 잘린 구간 확인 영상 |
| **SPEEDCUT GEN** | 오귀스트 | 주제 또는 스토리보드 JSON | 코드 모션그래픽 + AI Studio TTS + BGM·효과음·자막 완성본, `Made with AI` 고지 |
| **SPEEDCUT SHORTS** | 앙투안 | EDIT 촬영본 또는 GEN 스토리보드 | 1080×1920 세로 쇼츠·릴스(세이프존, 단어 강조 자막, 2초 이내 전환) |

핵심 원칙은 다음과 같다.

- **사람은 고르고 승인만 한다.** FILM은 기획 아이템을 고르면 끝까지 자동으로 만들고(원하면 단계별 확인), 업로드는 버튼을 눌러야만 한다. EDIT는 07 가편집에서 멈추고 사용자의 확인을 기다린다.
- **판단은 AI, 실행은 엔진.** FILM의 애니메이션은 Claude가 만들고, 사용량 한도에 걸리면 Codex → Grok → Antigravity가 폴더의 기록을 보고 이어받는다.
- **판단은 Claude, 실행은 엔진(EDIT/GEN).** 번역, 제목·설명·썸네일 문구, 스토리보드 작성, 피드백 분류는 Claude가 JSON으로 작성한다. 엔진은 그 JSON을 검증해 적용한다(`export → 작성 → apply`).
- **모든 결과는 측정으로 검증한다.** 40여 개의 품질 게이트(QG)가 라우드니스, 싱크, 자막, 글자 크기, 화면 변화량, 개인정보 노출 등을 수치로 검사한다.
- **중단해도 이어서 한다.** 단계별 입력 해시를 저장하므로 `resume`은 바뀐 부분부터 다시 실행하고, 수정 시에는 영향받은 청크만 다시 렌더한다.

---

## 2. 구성 한눈에 보기

```mermaid
flowchart LR
    U[사용자] -->|검토·승인| D[대시보드<br/>FastAPI + React<br/>127.0.0.1:8430]
    C[Claude Code] -->|export → 작성 → apply| E
    D <-->|SSE 이벤트| E[SpeedCut 엔진 CLI<br/>uv run speedcut]
    E --> F[FFmpeg<br/>인코딩·믹스·마스터링]
    E --> S[faster-whisper<br/>STT large-v3]
    E --> O[RapidOCR / macOS Vision<br/>개인정보 블러]
    E --> P[Playwright Chromium<br/>HTML 모션 → 알파 MOV]
    E --> B[ego-browser<br/>Google AI Studio TTS]
    E --> M[(user_memory<br/>학습 규칙·목소리·라이브러리)]
    E --> A[AI CLI<br/>Claude · Codex · Grok · Antigravity]
    A --> L[lemo-opuscar<br/>코드 애니메이션 스타일]
    E --> X[VoiceStudio 또는 ElevenLabs<br/>한국어 내레이션]
    E --> Y[YouTube Data API<br/>업로드·설명 수정]
    E --> J[(projects/id<br/>raw · work · output)]
```

| 계층 | 기술 |
| --- | --- |
| 엔진·CLI | Python 3.12, `uv`, argparse (`speedcut`) |
| 영상·음성 | FFmpeg (H.264, AAC, `-11 LUFS / -1 dBTP` 마스터링) |
| 받아쓰기 | faster-whisper (기본 `large-v3`, 검사용 `small`) |
| OCR | RapidOCR (한국어 인식기 포함), 실패 시 macOS Vision |
| 모션그래픽 | HTML/CSS/JS 템플릿 + Playwright 헤드리스 Chromium, `window.__setTime(ms)`로 결정적 프레임 캡처 |
| 얼굴 회피 | OpenCV 얼굴 검출 |
| 번역 | Claude 작성(기본). 폴백으로 로컬 CTranslate2 모델, 결과는 항상 검수 대상 |
| TTS | Google AI Studio `gemini-3.8-flash-tts` (브라우저 자동화, API 키 불필요) |
| 애니메이션(FILM) | AI CLI 헤드리스 실행(각 PC에 로그인한 AI의 기본 모델 사용) + lemo-opuscar 스타일 라이브러리 + 공용 스킬 `speedcut-film` |
| 기획 | Grok, Claude, Codex, Gemini + last30days |
| 내레이션(FILM) | VoiceStudio로 내 PC에서 음성 생성 요금 없이 제작할 수 있다. ElevenLabs를 선택하면 `eleven_v4`(말투 태그·강조), 실패 시 `eleven_multilingual_v2`, 키가 없으면 edge-tts |
| 참고 영상 분석 | yt-dlp(자막·설명) + Gemini(Antigravity CLI)가 영상을 직접 보고 분석 |
| 업로드 | YouTube Data API v3 (OAuth PKCE, 이어 올리기 업로드) |
| 대시보드 | FastAPI + SSE + React/Vite |

---

## 3. 설치

처음 사용한다면 [시작 안내](../README.md)를 따르세요. 설치에 필요한 프로그램과 부가 기능별 설정은 [설치 명세](../INSTALL.md)에서 확인하세요.

---

## 4. 빠른 시작

```sh
cd ~/SPEEDCUT/engine

# 대시보드 열기 → 첫 화면은 1 · 기획 페이지
uv run speedcut dash

# 애니메이션: 참고 영상 링크 하나만으로 (대시보드에서는 새로 만들기 → 애니메이션 → 링크만 넣고 생성)
uv run speedcut film init my-film --title "달빛 열차" --topic "달빛 열차 증편" --link https://www.youtube.com/watch?v=...
uv run speedcut film upload my-film        # 업로드 페이지에서 확인한 제목·설명으로 비공개 업로드

# 예시 스토리보드로 쇼츠 만들기 (TTS는 AI Studio에서 자동 생성)
uv run speedcut gen init shortcuts --storyboard assets/examples/shorts_demo.json
uv run speedcut gen tts shortcuts
uv run speedcut gen render shortcuts --profile shorts

# 촬영본 자동 편집
uv run speedcut edit init my-edit --src screen.mp4 --face face.mp4 --audio mic.wav
uv run speedcut resume my-edit          # 07 가편집에서 멈춤 → 대시보드에서 검토
uv run speedcut edit approve-roughcut my-edit
```

---

## 5. SPEEDCUT FILM: 기획 → 애니메이션 → 업로드

대시보드 상단의 **1 기획 → 2 제작 → 3 업로드**가 그대로 파이프라인이다.

### 5.1 기획

- 기획에서 **주제별 소재** 또는 **경쟁 채널**을 엽니다. 옆의 **설정**에서 첫 화면을 정합니다.
- 주제마다 키워드와 검색 AI를 선택할 수 있습니다. 레딧, 해커뉴스, 스레드, 인스타그램과 직접 입력한 도메인을 추가할 수 있습니다.
- 주제의 **더 찾기**를 누르면 이전 소재를 유지하면서 최대 10개를 찾습니다. 각 카드에서 제목과 근거 링크를 검토합니다.
- 고른 소재는 오른쪽 제작 대기열에 들어갑니다. 제작 방식을 정하고 시작하세요.

### 5.2 제작

새로 만들기의 **애니메이션** 탭에서는 **참고 영상 링크 하나만 넣어도** 된다. 영상 제목을 읽어 프로젝트명과 주제로 쓰고, 내용은 자료 조사에서 영상을 분석해 정한다.

**작업 모델**에서 Claude 또는 Codex를 고른다. 기획에서 소재를 찾은 AI와 별도로 선택할 수 있다. 새로 만들기와 기획 제작 대기열에 똑같이 적용된다.

**추론 모드**는 모델별로 마지막 선택을 기억합니다. **자동**은 기존 설정을 유지합니다. 직접 고르면 해당 모델이 자료 조사, 대본 작성, 애니메이션 제작에 그 강도를 요청합니다. 높은 강도는 시간과 사용량이 늘 수 있습니다.

- Claude와 Codex에서 낮음, 보통, 높음, 매우 높음, 최대를 선택할 수 있습니다. Codex에는 울트라도 있습니다.
- 실제 지원 범위는 사용하는 모델과 계정에 따라 다릅니다. 오류가 나면 자동으로 변경하세요.
- 다른 PC에 작업을 보낸다면 해당 PC의 AI 연결 앱과 렌더 워커도 업데이트하세요. 이전 버전은 추론 모드 설정을 읽지 못합니다.

| 단계 | 하는 일 |
| --- | --- |
| 자료 조사 | 선택한 작업 모델이 공식 자료·뉴스·커뮤니티 글을 검색한다. SpeedCut은 원문을 확인하고 부족한 자료를 일반 웹 검색으로 보충한다. 실사 클립은 선택한 모델이 관련 영상 후보를 고른다. 참고 영상 파일 분석은 Gemini가 맡는다. |
| 대본 | 같은 작업 모델에 대본 작성을 요청한다. 아래 규칙을 어기면 다시 쓰게 한다. |
| 음성 | 선택한 음성 엔진으로 줄마다 내레이션을 만든다. 대본 AI가 줄마다 말투 태그(`[warm, cheerful]`), 강조 쉼(`…`), 발음 표기(AI → 에이아이)를 연출한다 |
| 애니메이션 | Claude가 `speedcut-film` 스킬과 lemo-opuscar 스타일로 장면 코드를 쓰고 렌더한다. 한도에 걸리면 Codex → Grok → Antigravity가 `HANDOFF.md`를 보고 이어받는다 |
| 완성 | 자막, 시청자용 설명·출처(`credits_public.txt`), 작업용 상세 출처(`credits.txt`)를 낸다 |

**모든 영상에 항상 들어가는 규칙** (대본 검증, BRIEF, 공용 스킬에 모두 들어 있다)

- **첫 화면 어그로 제목 2줄**: 0초부터 화면 가운데에 아주 굵은 글자로 1줄 흰색(구체적 사실·숫자), 2줄 노란색(궁금증을 터뜨리는 결론·질문). 예: "축제 첫날 손님 5명 / 별빛 카페가 텅 빈 이유". 이 화면이 `poster.jpg`(썸네일)가 된다.
- **쇼츠는 첫 2초에 임팩트**: 첫 줄 16자 이하, 인사·배경 설명으로 시작하지 않는다.
- **끝은 핵심 키워드 되새김**: 마지막 줄 내레이션에 핵심 키워드를 다시 넣고, 키워드를 큰 글자 카드로 보여 주며 끝낸다.
- **속도**: 한 줄 한 문장, 줄 사이 0.1~0.25초, 1.5~3초마다 화면 변화, 끝 여유 0.8초 이하.

**진행 보기와 수정**

- 제작 화면 왼쪽 단계 목록의 **애니메이션** 아래에 세부 단계가 보인다. 새로 만들기는 지침 읽기 → 연출안 → 자료 준비 → 장면 → 화면 확인 → 사운드 → 렌더 → 최종 점검 → 마무리, 수정은 요청 분석 → 수정 → 화면 확인 → 사운드 → 렌더 → 최종 점검 → 마무리이고, 단계마다 걸린 시간이 붙는다.
- **단계별 확인** 모드는 자료 조사·대본·음성이 끝날 때마다 멈춘다. 확인하거나, 요청을 적어(또는 말로) 그 단계를 다시 만든다.
- 완성 영상은 **말로 수정**으로 고친다. 이전 영상은 `output/prev/`에 남는다.

### 5.3 산출물

```text
projects/<id>/
├── film/                 AI 작업 폴더: BRIEF.md, TREATMENT.md, HANDOFF.md, index.html, voice/, final.mp4, poster.jpg,
│                         CREDITS(작업용 상세), CREDITS_PUBLIC.md(설명란용)
├── work/                 film_research.json, film_script.json(hook_title·keywords·lines), film_voice.json, events.jsonl
└── output/               final.mp4, final.srt, metadata.md, research.md, credits.txt, credits_public.txt, youtube.json
```

### 5.4 업로드 (YouTube)

- **3 · 업로드** 페이지에 완성된 영상이 모인다. **확인하고 올리기**로 제목·설명·태그·공개 범위·카테고리를 확인하고 버튼을 눌러야만 올라간다. 기본 공개 범위는 **비공개**이다.
- 설명은 시청자용으로 자동 작성된다: 요약 한 줄, `#Shorts`와 키워드 해시태그, 참고 매체 이름, AI 제작 안내, 표기 의무가 있는 출처(CC BY 등)만. 파일 경로나 작업 메모는 올리지 않는다.
- AI로 만든 영상이라 YouTube의 변경·합성 콘텐츠 표시를 켜서 올린다. 썸네일은 첫 화면(`poster.jpg`)으로 올린다.
- 이미 올린 영상은 **제목·설명 고치기**로 YouTube의 정보만 바꾼다(영상은 다시 올리지 않음).
- 처음 한 번 연결: Google Cloud 프로젝트에서 YouTube Data API v3를 켜고, OAuth 동의 화면(외부·테스트, 테스트 사용자에 본인 계정)과 **데스크톱 앱** OAuth 클라이언트를 만든 뒤, 클라이언트 JSON을 업로드 페이지에 붙여 넣고 **YouTube 채널 연결하기**로 로그인한다. 클라이언트 정보와 토큰은 `~/SPEEDCUT/youtube_client.json`, `youtube_token.json`에만 저장된다.
- 심사(audit)를 받지 않은 Google Cloud 프로젝트로 올린 영상은 비공개로 제한될 수 있다. 하루 할당량은 10,000단위이고 업로드 1번에 약 1,600단위를 쓴다.

<a id="telegram"></a>

### 텔레그램 개인 채팅

스튜디오 한 곳에 봇 하나와 개인 계정 하나를 연결합니다. 서버에서는 처음 등록한 계정으로 관리하세요. 스피드컷에서 **설정 → 텔레그램**을 엽니다. [BotFather](https://t.me/BotFather)에서 전용 봇을 만든 뒤 토큰을 입력합니다. 기존 토큰이 있으면 그대로 사용할 수 있습니다. **1:1 연결 링크 만들기 → 텔레그램 열기 → 시작 → 연결 확인** 순서로 진행하세요. 링크는 5분 동안 유효합니다. 이전 단체방에는 알림을 보내지 않습니다.

| 채팅에 입력할 내용 | 동작 |
| --- | --- |
| `/short 달이 커 보이는 이유` | 세로 쇼츠를 만듭니다. |
| `/long 10 달 탐사의 역사` | 10분 분량의 가로 영상을 만듭니다. 4분부터 분 단위로 지정하세요. |
| `/find` | 기획 메뉴의 소재를 검색합니다. |
| `/status`, `/projects` | 작업 현황 또는 최근 프로젝트 10개와 ID를 확인합니다. |
| `/next ID` | 대시보드에서 검토한 단계를 승인합니다. |
| `/stop ID`, `/resume ID` | 진행 중인 제작을 중단하거나 중단된 제작을 재개합니다. |
| `/upload ID` | 공개할 제목과 프로젝트를 확인합니다. |

ID 자리에 실제 프로젝트 ID를 넣으세요. 주제 대신 지원하는 참고 영상 링크 하나를 넣어도 됩니다. 제작 옵션에서 선택한 모델, 추론 모드, 목소리와 진행 방식을 따릅니다. 스피드컷이 실행 중이어야 합니다.

YouTube 계정은 먼저 업로드 메뉴에서 연결하세요. 완성 알림이나 공개 확인 메시지에서 **승인 · YouTube 공개**를 누르거나 해당 메시지에 **승인**이라고 답하면 공개합니다. 승인은 한 번만 사용할 수 있습니다. 24시간이 지나거나 영상이 바뀌면 다시 확인하세요. 이미 올린 영상의 수정본은 업로드 메뉴에서 처리하세요.

**연결 해제**를 누르면 명령과 알림이 중단됩니다. 서버는 봇 정보를 암호화해 보관합니다. 로컬 설치에서는 데이터 폴더의 `.telegram-private.json`에 저장합니다. 이 파일과 토큰, 연결 링크를 공유하지 마세요. 기존 환경 파일의 토큰은 연결 해제 후에도 파일에 남습니다.

### 5.5 CLI

```sh
uv run speedcut film init <id> --title T --topic 주제 [--link URL] [--style auto] [--aspect 9:16] [--seconds 60] [--confirm]
uv run speedcut film run <id> [--rerender]       # 이어서 실행
uv run speedcut film approve <id>                # 단계별 확인 모드에서 다음 단계로
uv run speedcut film redo <id> --step film_script --request "더 짧게"
uv run speedcut film revise <id> --request "오프닝을 더 세게"
uv run speedcut film ideas it|finance|life       # Grok 아이템 찾기
uv run speedcut film batch <id> <id> ...         # 순서대로 만들기
uv run speedcut film upload <id>                 # YouTube 업로드
uv run speedcut film styles | install-skills | publish <id>
```

---

## 6. SPEEDCUT EDIT: 촬영본 13단계 자동 편집

### 6.1 단계

| # | 단계 | 내용 |
| --- | --- | --- |
| 01 | 싱크 | 화면·얼굴캠·외장 마이크를 공통 음성으로 정렬한다. 공통 음성이 없으면 박수 시각을 직접 입력한다 |
| 02 | 받아쓰기 | faster-whisper로 단어 단위 타임스탬프를 만든다 |
| 03 | 테이크 매칭 | 대본이 있으면 같은 줄의 여러 테이크 중 하나를 고른다 |
| 04 | 클린 컷 | 습관어("음", "그니까" 등), 말실수, 긴 무음을 제거한다 |
| 05 | 내용 컷 | 반복 설명, 지시어만 있는 구간 등을 내용 단위로 자른다 |
| 06 | 연출 | 자동 줌, 얼굴캠 PIP(화면 내용과 겹치면 자동 숨김), OCR 개인정보 블러, 챕터, 클립 삽입, 오프닝 후킹을 적용한다 |
| 07 | 가편집 ✋ | 가편집 영상(`work/rough_cut.mp4`), 컷 목록(`work/cut_list.md`), 잘린 구간 확인 영상(`output/cut_review_clip.mp4`)을 만들고 **사용자 승인을 기다린다** |
| 08 | 구성 재편집 | 구간을 옮기고 외부 클립을 앞·중간·끝에 삽입한다 |
| 09 | 중간 검증 | 전체 QG를 실행하고 컨택트 시트를 만든다(`work/09_qa_report.json`, `09_contact_sheet.jpg`) |
| 10 | 본편 | 청크 단위로 렌더해 스트림 복사로 연결하고 라우드니스를 마스터링한다(`output/final.mp4`) |
| 11 | 제목·설명·목차 ✍ | **Claude 입력을 기다린다**(`WAITING_CLAUDE`). 영·일 번역, 제목 3종, 설명, 챕터명, 썸네일 문구 10개를 받아 SRT 3종, `metadata.md`, 썸네일 3장을 만든다 |
| 12 | 마무리 보고 | 줄인 시간, 컷 통계, 학습 후보를 정리한다(`output/edit_report.md`) |
| 13 | 업로드 안내 | 수동 업로드 체크리스트를 만든다(`output/upload_checklist.md`). 자동 업로드는 하지 않는다 |

### 6.2 기본 흐름

```sh
uv run speedcut edit init my-edit --src screen.mp4 --face face.mp4 --audio mic.wav [--script script.txt] [--vertical]
uv run speedcut resume my-edit
```

- `init`은 원본을 `raw/`에 복사하고 01~02를 실행한다. 원본 등록만 하려면 `--no-run`을 붙인다.
- `--src`만 지정해 단일 영상으로 시작할 수 있다. `--audio`만 지정하면 오디오 파형을 영상으로 렌더한다.
- 대본(`--script`)이 있으면 03에서 후보를 보여 주고 멈춘다. `edit take my-edit <행번호> <후보ID|KEEP>`로 고른다.
- 싱크에 공통 음성이 없으면 `edit sync my-edit --clap 'facecam=0.66,1.04,42,42.32'`처럼 박수 시각을 직접 입력한다.

### 6.3 07 가편집 검토

```sh
uv run speedcut edit restore my-edit 3                          # 컷 3번 복원
uv run speedcut edit cut my-edit 10:27-10:31 --reason "중복 설명"  # 컷 추가
uv run speedcut edit toggle my-edit 5                           # 컷 켜고 끄기
uv run speedcut edit approve-roughcut my-edit                   # 승인 → 08~13 진행
```

대시보드 타임라인에서도 컷을 복원하거나 다시 삭제할 수 있다. 새 가편집이 만들어지면 직전 영상은 `output/prev/`에 보관된다.

### 6.4 본편 수정(revise)

```sh
uv run speedcut edit import my-edit /path/to/intro.mp4 --kind insert   # 삽입 클립 등록 → 복사본 경로 출력
uv run speedcut edit revise my-edit --file revision.json
```

```json
{
  "insertions": [{"source": "raw/edit_assets/insert-<digest>.mp4", "at": 25, "source_start": 0, "source_end": 3, "title": "데모"}],
  "moves": [{"start": 12.0, "end": 20.0, "to": 40.0}],
  "disable_zoom_at": [32.4],
  "no_period": true,
  "audio_mix": {"sfx_gain_db": -9}
}
```

- `insertions[].at`은 앞에서 요청한 삽입까지 반영된 출력 시각(초)이다.
- `moves`의 시각은 오프닝 후킹을 제외한 본문 시각이다. `to`는 이동 구간을 뺀 뒤의 시각이다.
- 그 밖에 `disable_motion_at`, `pip_overrides`, `chapters`, `sfx`, `bgm`으로 개별 항목을 바꿀 수 있다.

### 6.5 11단계: 번역과 패키지(Claude 작성)

```sh
uv run speedcut edit export-cues my-edit              # → work/cues_ko.json
uv run speedcut edit export-package-context my-edit   # → work/11_package_context.json
# Claude가 work/cues_en.json, work/cues_ja.json, work/11_package_input.json 작성
uv run speedcut edit apply-translation my-edit
uv run speedcut edit package my-edit
```

- 두 export 파일의 `input_format`에 작성할 JSON 형식이 들어 있다. `source_hash`가 맞지 않으면 거부된다.
- 영어와 일본어는 각각 **한국어에서 직접** 번역한다. 영어를 거쳐 일본어로 옮기지 않는다.
- QG-28은 큐 수와 타임코드에 더해 번역 환각을 검사한다. 원문 대비 길이 비율, 서로 다른 원문이 같은 번역으로 나오는 경우, 웹 고지문·쿠키·URL 패턴, 숫자 보존을 본다. 위반하면 BLOCK된다.
- Claude 입력이 없는 언어는 로컬 번역 모델로 폴백한다. 그 결과는 항상 ESCALATE("기계 번역, 검수 필요")로 표시된다.
- 패키지 입력이 없으면 11단계는 `WAITING_CLAUDE`로 멈춘다. 파일명이나 받아쓰기를 잘라 만든 대체 제목은 쓰지 않는다.
- 썸네일은 자막이 번인되기 전 프레임을 배경으로 쓴다. 메인 문구는 썸네일 높이의 18% 이상, 굵기 800, 대비 4.5:1 이상이며 어절 중간에서 끊지 않는다(QG-38).

### 6.6 스타일

- 받아쓰기 직후 대시보드가 실제 화면에 적용한 **스타일 팩 3종 미리보기**를 제안한다.
- 스타일 팩 15종, 색 조합 6종(A~F), 썸네일 강조색 7종, 자막 글꼴 4종을 고를 수 있다.

### 6.7 시험 영상

```sh
uv run speedcut edit selftest p1-edit-fixture
```

이 명령은 소개 영상의 한국어 음성, 합성 화면, 박수 소리와 가짜 이메일을 사용해 시험 파일을 만듭니다. 따로 음성 엔진을 설치할 필요가 없습니다. 파일만 생성하려면 `uv run python assets/test_fixture/generate.py`를 실행하세요.

---

## 7. SPEEDCUT GEN: 스토리보드 → 모션그래픽 영상

### 7.1 흐름

```sh
uv run speedcut gen export-storyboard --output my.json           # 편집 가능한 예시
uv run speedcut gen validate-storyboard my.json                  # 구조 검증
uv run speedcut gen init my-gen --storyboard my.json             # 프로젝트 등록
uv run speedcut gen tts-list my-gen --json                       # 씬별 목소리·파일명·text_hash
uv run speedcut gen tts my-gen [--scene s01 --scene s02] [--voice Kore]
uv run speedcut gen render my-gen [--profile shorts|reels|longform] [--model small] [--no-period]
```

- 검사용으로는 `gen render my-gen --fake-tts --model small`을 쓴다. 맥의 Yuna 음성을 로컬 개인 테스트에만 사용한다. 이 출력물을 게시하거나 재배포하지 않는다.
- 결과물은 `output/final.mp4`, `final.srt`, `metadata.md`, `qa.json`, `review_list.md`이다.

### 7.2 스토리보드 형식

예시 전체는 [assets/examples/shorts_demo.json](assets/examples/shorts_demo.json)에 있다.

```json
{
  "topic": "맥 단축키 5개로 하루 30분 아끼기",
  "profile": "shorts",
  "style": "A",
  "caption_style": "word_highlight",
  "sfx": "auto",
  "bgm": {"path": "library:bgm/test_synth_bed.wav", "gain_db": -24},
  "voice_profile": {"provider": "google_ai_studio", "voice_name": "Kore", "speaking_rate": 1.05},
  "ai_disclosure_required": true,
  "opening_text": "아직도 마우스로 캡처하세요?",
  "opening_text_type": "EVENT",
  "scenes": [
    {
      "scene_id": "s03",
      "template": "rank",
      "narration_ko": "오 위, 커맨드 탭. 앱 사이를 한 번에 오갑니다.",
      "caption": "5위, ⌘ Tab. 앱 사이를 한 번에 오갑니다.",
      "data": {"rank": 5, "keys": ["⌘", "Tab"], "title": "앱 전환"}
    }
  ]
}
```

- **`narration_ko`는 TTS 발음용**(예: "커맨드 탭")이고, **`caption`과 `data`는 화면 표기용**(예: "⌘ Tab")이다. 발음 텍스트가 화면에 나오면 QG-34가 막는다.
- `beats`로 씬 안의 연출 단위를 직접 지정할 수 있다. 지정하지 않으면 단어 타이밍으로 최대 2.0초 비트로 자동 분할하고, 결과는 `work/gen_beats.json`에 남는다.
- `caption_style`은 `sentence`, `word_highlight`, `pop` 중 하나이며 씬마다 바꿀 수 있다. `caption`이 비어 있으면 자막 없이 렌더한다.
- 씬마다 `voice`를 따로 지정할 수 있다. 우선순위는 씬, 프로젝트, 학습된 기본값 순이다.

### 7.3 템플릿 19종

`title`, `bullets`, `number`, `quote`, `hook`, `kinetic`, `rank`, `compare`, `checklist`, `chart_bar`, `chart_line`, `timeline`, `steps`, `media`, `screen_focus`, `split`, `icon_burst`, `cta`, `loop_end`

```sh
uv run speedcut gen gallery [--profile shorts|longform] [--output DIR]
```

위 명령은 `speedcut/motion/templates/_gallery/`에 템플릿별 PNG와 2초 MP4를 두 비율로 만든다.

연출 규칙은 다음과 같다.

- **씬 안에서는 누적(build-up)한다.** 비트마다 요소를 더하고, 이미 나온 핵심 요소(순위 숫자, 제목, 키캡, 다른 막대)는 씬이 끝날 때까지 남긴다. 강조할 때는 다른 요소를 지우지 않고 흐리게 만든다.
- 템플릿별 비트 연출:
  - `rank`: 숫자 → 키캡 순차 눌림 → 제목
  - `compare`: 왼쪽 → VS → 오른쪽 → 탈락 표시 → 승자 강조
  - `chart_bar`: 막대 순차 성장 → 차이 수치 → 강조 펄스
  - `checklist`: 항목 하나씩 체크
  - `media`: 켄번스 확대와 포커스 이동
- 배경은 스타일 프리셋 토큰 안에서 명도만 바꾼다.

### 7.4 소재·사운드

- 프로젝트 소재는 `raw/media/`에 둔다. 공유 소재는 `~/SPEEDCUT/user_memory/library/{images,video,screen,bgm,sfx}`에 두고 `library:video/clip.mp4`처럼 참조한다.
- 영상 소재는 `in`, `out`, `speed`로 사용할 구간과 속도를 정한다.
- `sfx: "auto"`는 비트마다 내장 합성 효과음을 넣는다. 라이브러리에 같은 이름의 WAV가 있으면 그것을 쓴다.
- BGM은 내레이션 구간에서 자동으로 덕킹된다.

### 7.5 HTML 모션 직접 작성

`work/motion_scenes/<scene_id>.html`을 두거나 씬의 `assets.motion`에 HTML 경로를 지정하면 그 HTML을 사용한다. 페이지는 `window.__setTime(ms)`로 시간을 받아 해당 프레임 상태를 그려야 한다. Chromium이 캡처한 투명 PNG는 알파 MOV로 보관했다가 합성한다.

### 7.6 목소리(AI Studio TTS)

- `~/SPEEDCUT/user_memory/voices.json`에 70개 목소리 카탈로그가 있다(이름, 톤, 음높이, 분류). 샘플은 `voice-samples/<이름>.wav`이다.
- 대시보드 **목소리** 패널에서 프로젝트 기본 또는 씬별 목소리를 고르고 샘플을 들을 수 있다. 목소리가 바뀐 씬은 `재생성 필요`로 표시된다.
- `gen tts`는 ego-browser로 AI Studio를 조작한다.
  - 목소리 선택 → Run → 오디오 data URL을 디코드해 `work/gen_assets/tts_<scene_id>.wav`(24 kHz mono PCM)로 저장한다.
  - 로그인이나 캡차가 나오면 사용자에게 제어를 넘긴다.
- **Flow(이미지)와 Veo(영상) 생성은 메뉴만 있고 비활성 상태**이다("비활성 · 준비 중"). 스토리보드에 해당 필드가 있어도 무시한다.

---

## 8. SPEEDCUT SHORTS: 세로 쇼츠·릴스

### 8.1 GEN 스토리보드에서

```sh
uv run speedcut gen render my-gen --profile shorts     # 또는 reels
```

| 항목 | 기준(1080×1920) |
| --- | --- |
| 세이프존 | 위 220px, 아래 420px, 오른쪽 160px |
| 콘텐츠 폭 | 세이프 폭의 88% 이상(풀블리드) |
| 글자 크기 | 메인 120px 이상, 핵심 숫자·순위 280px 이상, 보조 56px 이상, 최소 44px |
| 자막 | 가운데 정렬, 64px 이상, 최대 2줄, 화면 높이 62~72% 위치. 어절·수량(세 개, 5분)·키 조합(⌘ ⇧ 4)은 끊지 않는다 |
| 전환 | 비트 최대 2.0초, 비트마다 콘텐츠 변화량 기준 이상(QG-39b/39c) |
| 빈 영역 | 화면 높이의 25% 이하 |

롱폼(1920×1080)은 메인 96px, 보조 44px, 최소 36px이다.

### 8.2 EDIT 촬영본에서

```sh
uv run speedcut edit shorts-plan my-edit                   # 하이라이트 후보 3개 → work/shorts_plan.json
uv run speedcut edit shorts-render my-edit --candidate 1   # 9:16 리프레이밍 렌더
```

- 화면의 관심 영역을 따라 크롭 위치를 움직인다.
- 얼굴캠 PIP는 합성하지 않는다.
- 자막과 그래픽은 얼굴 검출 영역을 피한다.
- 승인된 OCR 블러 마스크를 그대로 적용한다.
- 대시보드의 **쇼츠** 탭에서 추천 갱신 → 후보 선택 → 렌더 → 재생을 할 수 있다.

---

## 9. Claude와 함께 작업하기

엔진 폴더를 Claude Code로 열면 **[CLAUDE.md](CLAUDE.md)** 가 운영 지침이 된다. 반복 작업은 스킬 네 개로 정리되어 있다.

| 스킬 | 언제 | 절차 |
| --- | --- | --- |
| [cues-translation](.claude/skills/cues-translation/SKILL.md) | 11단계 영·일 자막 | `edit export-cues` → `work/cues_{en,ja}.json` 작성 → `edit apply-translation` |
| [edit-package](.claude/skills/edit-package/SKILL.md) | 11단계 제목·설명·챕터·썸네일 | `edit export-package-context` → `work/11_package_input.json` 작성 → `edit package` |
| [gen-storyboard](.claude/skills/gen-storyboard/SKILL.md) | 주제 → GEN 스토리보드 | `gen export-storyboard` → 작성 → `gen validate-storyboard` → `gen init` → `gen tts` → `gen render` |
| [feedback-classification](.claude/skills/feedback-classification/SKILL.md) | 대시보드 피드백 처리 | `memory export` → 분류 JSON → `memory log` → 필요 시 `edit revise` |

Claude의 상태는 다음 명령으로 대시보드 상단 pill에 표시된다.

```sh
uv run speedcut claude-status working my-edit   # 작업 중 (30초 안팎마다 갱신)
uv run speedcut claude-status idle my-edit      # 검토·입력 대기
uv run speedcut claude-status offline           # 연결 종료 (프로젝트 생략 시 전역)
```

상태는 `work/claude_status.json`(프로젝트) 또는 `~/SPEEDCUT/.claude_status.json`(전역)에 기록된다. 60초가 지나면 만료되어 "연결 대기"로 바뀐다.

---

## 10. 대시보드

```sh
uv run speedcut dash [--port 8430] [--no-open]
```

브라우저에서 **http://127.0.0.1:8430** 을 연다. 로컬호스트에서만 접근할 수 있다.

- **작업 흐름 내비게이션**: 상단 **1 기획 → 2 제작 → 3 업로드**. 첫 화면은 기획 페이지이다(§5).
- **설정 → 시스템**: AI CLI 연결·로그인 상태, 대본을 쓸 AI 선택, VoiceStudio와 ElevenLabs 목소리 미리 듣기와 남은 글자 수.
- **모드별 화면**: FILM, EDIT, GEN, SHORTS마다 헤더(`SPEEDCUT EDIT/GEN/SHORTS`), 프로그램 모니터, 통계가 바뀐다.
  - EDIT 통계: 줄인 시간, 습관어 컷, 무음 압축 등
  - GEN 통계: 씬 수, 비트 수, TTS 완료/전체, 최대 정지 시간
- **작업 진행 단계**: 단계별 상태와 소요 시간이 표시된다. 상태는 `READY → ON EDIT → REVIEW WAIT → EDIT DONE / GEN DONE`으로 바뀐다.
- **로봇 컨베이어**: 오디오, 자막, 연출, 감독 로봇이 실시간 이벤트에 맞춰 움직인다.
- **타임라인**: 원본, 컷 구간, 파형을 보여 주고 컷 복원·삭제를 할 수 있다.
- **작업 기록 탭**: EDIT LOG, 확인 목록, 학습(후보 승인·거절)
- **산출물 바**: 가편집, 완성 영상, 잘린 조각, 자막 3종, 메타데이터, 마무리 보고, 업로드 안내, 컨택트 시트
- **목소리 패널**: 70개 목소리 검색, 샘플 재생, 씬별 지정
- **스타일 설정**: 스타일 팩, 색, 강조색, 글꼴, 받아쓰기 직후 추천 3종
- **시스템**: 합성 픽스처 자가 검사, 마스킹 진단 ZIP 생성

디자인 토큰은 명세 7.3을 따른다(`--bg-canvas #090A0D`, `--accent-amber #F5B82E`, 숫자는 JetBrains Mono). 대시보드 소스를 수정했다면 `cd dashboard && npm ci && npm run build`로 번들을 다시 만든다. 실행에 필요한 번들은 Python 패키지에 포함되어 있다.

---

## 11. 품질 게이트(QG)

모든 렌더는 품질 게이트를 통과해야 완료된다. 게이트마다 결과는 넷 중 하나이다.

| 결과 | 의미 |
| --- | --- |
| `PASS` | 통과 |
| `AUTO_FIX` | 엔진이 자동 보정 후 재검사(예: 피크 초과 시 리미터 재적용) |
| `ESCALATE` | 사람이나 Claude의 확인이 필요하며 `review_list.md`에 기록된다 |
| `BLOCK` | 출력 중단, 종료 코드 2 |

주요 검사 항목은 다음과 같다.

- **오디오**: 통합 라우드니스 -11 LUFS(±1), 트루 피크 -1 dBTP 이하, 무음·클리핑, BGM 덕킹
- **싱크·컷**: 트랙 정렬 오차, 컷 경계 단어 잘림, 재-STT로 컷 후 문장 연속성 검사(QG-26)
- **자막**: 타임코드 정합, 줄 수·길이, 어절 분절, 마침표 규칙, 번역 환각(QG-28)
- **화면**: 해상도·fps·코덱, 세이프존, 최소 글자 크기(렌더 중 DOM 측정), 비트 지각 변화량(QG-39c), 최대 정지 시간(QG-39b), 그래픽 줄바꿈(QG-27b), 스타일 팔레트(QG-20b)
- **개인정보**: OCR로 이메일·전화번호·이름 라벨 등을 찾아 블러하고, 본편에서 다시 검출되는 건이 0이어야 한다
- **콘텐츠**: 발음 텍스트 화면 누출·견본 문구(QG-34), 삽입 클립 픽셀 대응(QG-35), 썸네일 가독성·번인 자막 겹침(QG-38)

결과는 `work/09_qa_report.json`(EDIT) 또는 `output/qa.json`(GEN)에 측정값과 함께 남는다.

---

## 12. 학습·메모리 시스템

사용자 피드백은 세 단계로 쌓인다(명세 10장).

1. **세션 로그**: 대시보드 피드백은 inbox로 들어간다. Claude가 `ONE_OFF`(이번 구간만), `EXPLICIT_RULE`(앞으로의 규칙), `RECURRING_PATTERN`(반복되는 선호) 중 하나로 분류한다.
2. **학습 후보**: 같은 제약의 근거가 두 건 이상 모이면 후보가 된다. 기존 규칙과 충돌하면 함께 표시된다.
3. **내 스타일 노트 / 루이 노트**: 사용자가 승인한 후보만 규칙이 된다. 규칙은 **새 프로젝트가 생성될 때** 적용되고, 진행 중인 프로젝트는 시작할 때 저장한 설정을 유지한다.

```sh
uv run speedcut memory export my-edit
uv run speedcut memory log my-edit --file classified.json
uv run speedcut memory list
uv run speedcut memory decide <후보-id> accept|replace|exception|reject [--condition <태그>]
```

지원하는 규칙 키는 다음과 같다.

- `tts.voice`
- `cut.fillers`
- `visual.style`
- `visual.style_pack`
- `visual.subtitle_font`
- `visual.thumbnail_accent`
- `audio.sfx_gain_db`
- `subtitle.strip_trailing_period`

`exception`은 특정 프로젝트 태그(예: `lecture`)에만 예외를 둔다.

---

## 13. 재개와 부분 재렌더

- `uv run speedcut resume <id>`는 단계별 입력 해시를 비교해, 바뀌지 않은 단계는 `CHECKPOINT HIT`로 건너뛰고 바뀐 단계부터 실행한다.
- 본편은 GOP에 맞춘 **청크** 단위로 렌더한다. 수정의 영향을 받은 청크만 다시 인코딩하고(효과와 자막을 한 번의 인코딩으로 합성), 나머지는 스트림 복사로 연결한다.
- 다시 검사하는 범위도 수정 구간과 앞뒤 버퍼, 전역 오디오·자막 게이트로 한정한다. 예를 들어 컷 복원 시 재-STT는 복원 구간 앞뒤 0.8초만 검사한다.
- 교체 직전 버전은 항상 `output/prev/`에 남는다.

부분 재렌더 실측(약 50초 본편 기준):

| 변경 | 목표 | 실측 | 재렌더 범위 |
| --- | ---: | ---: | --- |
| 효과음 게인 | ~5초 | 5.80초 | 영상 청크 0개, 오디오 믹스·마스터만 |
| 전체 자막 마침표 제거 | ~10초 | 11.08초 | 문구가 바뀐 청크 3개 |
| HTML 모션 색 변경 | ~6초 | 5.55초 | HTML 씬 1개, 청크 1개 |
| 모션 오버레이 제거 | ~8초 | 5.14초 | 청크 1개 |
| 줌 제거 | ~8초 | 5.14초 | 청크 1개 |
| 컷 복원 | ~15초 | 13.80초 | 청크 1개, 재-STT 2.3초 구간 |

프로파일을 남기려면 명령 앞에 `SPEEDCUT_PROFILE_OUTPUT=/path/profile.json`을 붙인다.

---

## 14. 디렉터리 구조와 데이터 계약

### 14.1 저장소

```text
engine/
├── CLAUDE.md                 Claude 운영 지침
├── .claude/skills/           Claude 스킬 4개
├── INSTALL.md                설치 가이드
├── pyproject.toml, uv.lock, version.json
├── speedcut/
│   ├── cli.py                CLI 진입점 (speedcut)
│   ├── pipeline/             EDIT 01~07 단계 (s01_sync … s07_10_render)
│   ├── edit/                 EDIT 08~13, 연출, 번역, 패키지, 쇼츠, 스타일
│   ├── film/                 FILM: 기획(ideas), 자료 조사, 대본, 음성(VoiceStudio·ElevenLabs), 애니메이션 지시(direct), YouTube, 공용 스킬(skill/)
│   ├── agents.py             AI CLI 연결(Claude·Codex·Grok·Antigravity), 폴백 순서
│   ├── gen/                  GEN 렌더, 비트, 자막, 사운드, 프로필, 갤러리, 목소리, AI Studio
│   ├── motion/templates/     HTML/CSS/JS 모션 템플릿 (beats.js, scene.css …)
│   ├── browser_auto/         ego-browser 스크립트 (aistudio.mjs)
│   ├── core/                 상태 관리, 의존성 그래프, 프로파일, Claude 상태
│   ├── qa.py, quality.py     품질 게이트 레지스트리
│   ├── memory.py, feedback_classifier.py   학습·메모리
│   ├── system.py             백업, 업데이트, 초기화, 진단
│   └── assets/fonts/         번들 글꼴 (OFL)
├── dashboard/                FastAPI 서버 + React/Vite 프런트엔드
├── assets/
│   ├── examples/             shorts_demo.json, 예시 소재
│   └── test_fixture/         합성 시험 촬영본
├── docs/
│   ├── aistudio-tts.md       AI Studio TTS 브라우저 절차
└── tests/                    pytest
```

### 14.2 사용자 데이터 (`$SPEEDCUT_HOME`, 기본 `~/SPEEDCUT`)

```text
~/SPEEDCUT/
├── engine/                   이 저장소
├── projects/<id>/
│   ├── project.json          상태, 단계별 체크포인트, 입력 해시
│   ├── raw/                  원본 (읽기 전용), storyboard.json, media/
│   ├── work/                 단계별 계약 JSON, 청크, 캐시, events.jsonl, settings.resolved.json
│   └── output/               완성본, SRT, 메타데이터, 썸네일, 보고서, prev/
├── ideas/                    기획 아이템(카테고리별 JSON, 찾는 중이면 draft)
├── .env                      ELEVENLABS_API_KEY (git에 넣지 않음)
├── youtube_client.json, youtube_token.json   YouTube 연결 정보 (git에 넣지 않음)
├── user_memory/
│   ├── voices.json, voice-samples/
│   ├── library/{images,video,screen,bgm,sfx}/
│   ├── my_style_note.md, louis_notes.md, glossary.json
│   ├── history/              학습 이력 스냅샷
│   └── models/               OCR·번역 모델
├── diagnostics/              마스킹된 진단 ZIP
└── .claude_status.json       전역 Claude 상태
```

### 14.3 주요 계약 파일 (명세 5장)

| 파일 | 내용 |
| --- | --- |
| `project.json` | 모드, 프로필, 상태(`WAITING_HUMAN_REVIEW`, `WAITING_CLAUDE`, `BLOCKED` 등), 단계별 해시 |
| `work/01_sync.json` ~ `work/09_qa_report.json` | EDIT 단계별 입력과 결과 |
| `raw/storyboard.json` | GEN 스토리보드(5.8) |
| `work/shorts_plan.json` | 쇼츠 계획(5.9) |
| `work/gen_beats.json`, `work/gen_layout.json` | GEN 비트 분할, DOM 측정값(글자 크기·세이프존) |
| `work/cues_ko.json` → `cues_en.json` / `cues_ja.json` | 번역 export와 Claude 입력 |
| `work/11_package_context.json` → `11_package_input.json` | 패키지 export와 Claude 입력 |
| `work/events.jsonl` | 대시보드 SSE로 전달되는 진행 이벤트 |

---

## 15. 시스템 관리

```sh
uv run speedcut self-test --full                       # 합성 픽스처로 EDIT 13단계 전체 검사 (37/37)
uv run speedcut system baseline                        # 현재 설치본을 공장 초기화 기준으로 등록
uv run speedcut system rollback my-edit                # output/prev 에서 완성본 복원
uv run speedcut system update --source /abs/release    # 업데이트 계획 확인
uv run speedcut system update --source /abs/release --apply
uv run speedcut system backups                         # 엔진 백업 목록
uv run speedcut system rollback --engine-backup <id> --apply
uv run speedcut system factory-reset --apply --snapshot-memory
uv run speedcut system diagnose my-edit                # 마스킹 진단 ZIP → ~/SPEEDCUT/diagnostics/
```

- 업데이트와 초기화는 `--apply` 없이 실행하면 계획만 출력한다.
- 엔진을 교체하기 전에는 항상 자동 백업을 만든다.
- 초기화해도 프로젝트와 사용자 메모리는 보존된다. `--snapshot-memory`를 붙이면 메모리 사본도 백업한다.
- 진단 ZIP은 API 키, 비밀번호, 이메일, Bearer 토큰을 가린 상태로 만들어진다.

---

## 16. CLI 명령 전체 목록

| 그룹 | 명령 |
| --- | --- |
| 공통 | `dash`, `resume`, `self-test`, `claude-status` |
| `film` | `init`, `run`, `approve`, `redo`, `revise`, `ideas`, `batch`, `upload`, `styles`, `install-skills`, `publish` |
| `edit` | `init`, `sync`, `transcribe`, `plan`, `render`, `approve-roughcut`, `take`, `restore`, `toggle`, `cut`, `revise`, `import`, `export-cues`, `export-package-context`, `apply-translation`, `package`, `install-translation`, `install-ocr`, `shorts-plan`, `shorts-render`, `selftest` |
| `gen` | `init`, `export-storyboard`, `validate-storyboard`, `gallery`, `tts-list`, `tts`, `render` |
| `memory` | `export`, `log`, `list`, `decide` |
| `system` | `baseline`, `backups`, `rollback`, `update`, `factory-reset`, `diagnose` |

각 명령의 옵션은 `uv run speedcut <그룹> <명령> -h`로 확인한다.

---

## 17. 개발

```sh
uv run --locked pytest -q                  # 단위·통합 테스트 (107개)
node --check speedcut/motion/templates/beats.js
npm --prefix dashboard ci && npm --prefix dashboard run build
uv run speedcut self-test --full            # 종단 검사
```

- 렌더 검증은 실제 데이터를 건드리지 않도록 격리된 홈에서 한다: `SPEEDCUT_HOME=$PWD/.local/<작업>/home`.
- `.local/`에는 Chromium과 단계별 검수 증빙(`p2-checks`, `p3`, `p4a`, `p5` …)이 쌓이며 git에서 제외된다.

---

## 18. 알려진 한계

- **실제 촬영본 검증 부족**: EDIT 세로 쇼츠의 관심 영역 추적과 얼굴 회피는 합성 픽스처와 공개 사진으로 만든 영상으로만 검증했다.
- **부분 재렌더 시간**: 효과음 게인 변경과 전체 자막 수정은 목표보다 약 1초 더 걸린다. 라우드니스 2패스 측정과 화질 기준을 유지하기 위한 비용이다.
- **Flow/Veo 미지원**: AI 이미지·영상 생성은 메뉴만 있고 비활성이다.
- **EDIT 업로드는 수동**: EDIT 13단계는 체크리스트만 만든다. FILM은 업로드 페이지에서 버튼으로 올린다(자동 예약 업로드는 아직 없음).
- **애니메이션 시간·비용**: 영상 하나에 Claude가 30~45분, 약 1,500만~2,000만 토큰(대부분 캐시 읽기)을 쓴다. 렌더 자체는 1~6분이다.
- **플랫폼**: FILM은 Windows 11에서, EDIT/GEN은 macOS(Apple Silicon)에서 주로 검증했다. OCR 폴백(Vision)과 GEN 전용 Yuna 테스트 음성은 macOS에 의존한다.

---

## 19. 라이선스와 출처

- 번들 글꼴 4종(나눔바른고딕, 프리텐다드, 검은고딕, 주아)은 모두 SIL OFL 1.1이다. 상세 조건과 원본 고지는 [speedcut/assets/fonts/README.md](../speedcut/assets/fonts/README.md)에 있다.
- 얼굴 회피 검증 이미지: scikit-image `astronaut`(NASA, 퍼블릭 도메인). 저장소에는 포함하지 않는다.
- TTS 음성은 Google AI Studio(GEN), VoiceStudio·ElevenLabs·edge-tts(FILM)에서 생성하며 각 서비스의 이용 약관을 따른다. GEN·FILM 결과물에는 AI 생성 고지가 포함된다.
- FILM 애니메이션은 lemo-opuscar 스타일 라이브러리로 만든다. 영상에 쓴 제3자 자료의 출처는 프로젝트의 `credits.txt`와 `credits_public.txt`에 남는다.
