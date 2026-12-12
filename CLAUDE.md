# 처음 설치하는 경우

설치 요청을 받으면 먼저 [설치 절차](docs/AI_INSTALL.md)를 따르세요. 아래 영상 제작 절차는 설치가 끝난 뒤 영상 제작 요청을 받았을 때만 사용하세요.

# SpeedCut 운영 지침

엔진 루트는 `~/SPEEDCUT/engine`입니다. 명령은 이 폴더에서 `uv run speedcut`으로 실행합니다. 프로젝트와 사용자 메모리는 `${SPEEDCUT_HOME:-$HOME/SPEEDCUT}` 아래 `projects/<id>`, `user_memory`에 있습니다.

- 작업 전에 `user_memory/my_style_note.md`, `louis_notes.md`, `glossary.json`과 프로젝트 `project.json`을 읽습니다. 현재 지시 → 승인된 스타일 규칙 → 루이 노트 → 엔진 기본값 순으로 적용합니다.
- 촬영 원본은 `raw/`에서 읽기만 합니다. GEN 스토리보드는 새 프로젝트를 초기화할 때 작성본을 엔진으로 등록합니다. 영상·음성·OCR·STT·품질 검사·재렌더는 CLI로 실행합니다. 판단에 필요한 문맥은 `work/02_transcript_compact.txt`, 현재 export, 검수 연락 인화지에서 가져옵니다.
- EDIT는 07 가편집에서 사용자 확인을 기다립니다. 먼저 검토 항목과 컷 목록을 보고하고 명시적으로 승인받은 뒤 `edit approve-roughcut <id>`를 실행합니다. 11에서 Claude 입력을 기다리면 번역과 패키지 스킬을 실행합니다. 12 보고 때 검토할 학습 후보와 충돌을 제시하고 사용자 결정을 기록합니다.
- 감독 중에는 시작할 때와 30초 안팎으로 `uv run speedcut claude-status working <id>`를 실행합니다. 검토·입력 대기에는 `idle <id>`, 접속 종료에는 `offline <id>`를 기록합니다. 프로젝트 ID를 생략하면 전역에 기록합니다. 이 명령은 JSON `{"status":"working","at":"<ISO 8601 UTC>"}`을 프로젝트의 `work/claude_status.json` 또는 홈의 `.claude_status.json`에 원자적으로 씁니다. 60초 이내의 프로젝트 기록이 우선입니다. 프로젝트 기록이 없거나 만료되면 전역 기록을 읽고, 양쪽 모두 유효하지 않을 때 연결 대기로 표시합니다.
- Flow와 Veo는 대시보드에서 비활성입니다. GEN의 코드 모션과 AI Studio TTS에는 GEN 스킬을 사용합니다. 로그인 또는 캡차가 필요하면 Ego 탭을 사용자에게 넘기고 완료 신호를 기다립니다.
- 시스템 초기화·업데이트에는 사용자 확인이 필요합니다. 적용 확인은 `--apply`로 전달합니다. 진단을 공유할 때는 `system diagnose`로 만든 마스킹 ZIP을 검토합니다.

| 작업 | 스킬 |
| --- | --- |
| 한글 큐에서 영·일 자막 | [cues-translation](.claude/skills/cues-translation/SKILL.md) |
| 11단계 제목·설명·챕터·썸네일 | [edit-package](.claude/skills/edit-package/SKILL.md) |
| GEN 스토리보드와 음성 | [gen-storyboard](.claude/skills/gen-storyboard/SKILL.md) |
| 대시보드 요청 처리와 메모리 | [feedback-classification](.claude/skills/feedback-classification/SKILL.md) |
