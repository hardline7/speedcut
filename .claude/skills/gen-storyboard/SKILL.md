---
name: gen-storyboard
description: "SpeedCut GEN 스토리보드, 촬영 소재, 한국어 내레이션과 코드 모션을 기획한다."
---

# GEN 스토리보드

1. `uv run speedcut gen export-storyboard --output <작성본경로>.json`으로 수정 가능한 예시를 만든다. 기존 프로젝트 구조를 참조할 때는 `gen export-storyboard <id> --output <작성본경로>.json`으로 복사본을 만든다. 숏폼은 `assets/examples/shorts_demo.json`의 비트·세이프존 구성을 참고한다.
2. 주제, 프로필, 목소리와 씬을 작성한다. 화면 문구는 `data`와 `caption`, 정확한 발음은 `narration_ko`에 둔다. 필요하면 씬별 `voice`, `beats`, `caption_style`을 쓴다. 씬 선택이 프로젝트와 학습 목소리보다 우선한다. 촬영 소재는 작성본과 함께 상대 경로로 제공하거나 `library:` 경로를 사용한다.

```json
{
  "topic": "빠른 화면 전환",
  "profile": "shorts",
  "opening_text": "두 키로 창을 바꿨습니다",
  "opening_text_type": "EVENT",
  "caption_style": "word_highlight",
  "scenes": [{
    "scene_id": "s01",
    "template": "title",
    "data": {"headline": "두 키로 창을 바꿨습니다"},
    "narration_ko": "두 키로 창을 바꿨습니다.",
    "caption": "두 키로 창을 바꿨습니다"
  }]
}
```

3. `uv run speedcut gen validate-storyboard <작성본경로>.json`로 구조를 검증하고 `uv run speedcut gen init <새-id> --storyboard <작성본경로>.json`으로 등록한다.
4. `uv run speedcut gen tts-list <id> --json`으로 음성 요청을 확인한다. 필요한 경우 사용자 승인된 Ego 세션에서 `uv run speedcut gen tts <id>`를 실행한다. 로그인과 캡차는 브라우저에 제어권을 넘겨 처리한다. Flow·Veo는 비활성이다.
5. `uv run speedcut gen render <id>`로 합성한다. 렌더·자막·게이트 결과, 자산에 해당하는 AI 생성 고지를 확인한다.
