# AI Studio TTS 브라우저 절차 (Claude 담당, 2026-12-03 검증)

도구: `ego-browser` (사용자 로그인된 Ego Lite 프로필, 계정 PRO). API 키 사용 안 함.

`uv run speedcut gen tts <project>`는 아래 절차로 누락·재생성 필요 씬을 처리합니다. 여러 씬에 한정하려면 `--scene s01 --scene s02`를, 한 번만 목소리를 바꾸려면 `--voice Kore`를 지정합니다. 로그인이나 캡차가 표시되면 Ego에서 사람에게 제어를 넘깁니다. 필요한 확인 뒤 CLI가 안내한 공간 번호를 `--space`로 지정해 재개할 수 있습니다.

1. `https://aistudio.google.com/generate-speech` → 모델 `gemini-3.8-flash-tts`.
2. "Create new dialog" 클릭 → Speech block textarea에 씬 narration 입력.
3. **목소리 선택**: `button[aria-label="Open voice settings"]` → 패널의 `input[placeholder^="Search"]`에 목소리 이름 입력 → 목록에서 이름 클릭 → 패널 닫기(close).
   확인: Open voice settings 버튼 옆 텍스트 첫 줄이 목소리 이름.
   - 무료(PRO) 계정에서 70개 기본 목소리 사용 가능(카탈로그 `~/SPEEDCUT/user_memory/voices.json`). Language=Korean 필터 결과는 비어 있음("Link a Paid Key"), 기본 목소리로 한국어 발화는 정상.
4. `text="Run"` 클릭 (그냥 `text=Run`은 "Run settings"와 겹쳐 모호함).
5. **완성 대기**: 생성 중에는 `<audio>` src에 작은 임시 조각(약 2KB)이 들어갔다가 끝나면 완성본으로 바뀐다.
   src 길이가 이전과 다르고 50,000자 이상이며 3초 동안 변하지 않을 때까지 기다린다.
6. `document.querySelector("audio").src` (`data:audio/wav;base64,...`)를 디코드해 저장. (Download 버튼은 자동화 브라우저에서 download 이벤트를 내지 않음)
7. 저장 위치: `$SPEEDCUT_HOME/projects/<name>/work/gen_assets/tts_<scene_id>.wav` + 같은 이름 `.meta.json`에 `{voice, text_hash}` 기록. `text_hash`는 내레이션 UTF-8 바이트의 SHA-256이며 `speedcut gen tts-list <project> --json`이 출력한다.

출력 형식: WAV, PCM s16le, **24 kHz, mono**.
씬마다 2~7 반복(목소리가 같으면 3 생략). 문장 하나 생성에 약 10~20초.

## 목소리 샘플
`~/SPEEDCUT/user_memory/voice-samples/<name>.wav` — 같은 문장("안녕하세요. 오늘은 촬영본을 말 한마디로 편집하는 방법을 보여 드릴게요. 무려 오 분 십오 초를 줄였습니다.")
현재 8개: Kore, Charon, Achird, Zali, Tova, Gacrux, Puck, Sulafat. 대시보드의 "샘플 요청"(`~/SPEEDCUT/user_memory/voice-requests.json`)이 들어오면 같은 방식으로 추가.
