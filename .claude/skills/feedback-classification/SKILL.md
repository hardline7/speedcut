---
name: feedback-classification
description: "SpeedCut 대시보드 피드백을 분류하고 엔진 수정과 사용자 학습 결정을 연결한다."
---

# 피드백과 학습

1. `uv run speedcut claude-status working <id>`부터 시작한다. `uv run speedcut memory export <id>`로 내보낸 `work/feedback_export.json`에서 `pending`의 ID, 발화, 재생 시각, 소스와 힌트를 읽는다. 힌트는 참고 자료다.
2. 구간·컷 한 건은 `ONE_OFF`, 앞으로 사용할 명확한 규칙은 `EXPLICIT_RULE`, 반복되는 전역 선호는 `RECURRING_PATTERN`으로 분류한다. 시간과 해당 프로젝트 수정 의도는 그대로 유지한다. 반복 후보는 같은 제약의 근거가 두 건 이상일 때 생성된다.
3. 한 요청을 한 JSON에 작성한 뒤 `uv run speedcut memory log <id> --file <분류파일>.json`으로 기록한다.

```json
{
  "feedback_id": "<export에서 복사한 32자리 ID>",
  "classification": "EXPLICIT_RULE",
  "category": "subtitle",
  "proposed_rule": "자막 문장 끝 마침표를 제거한다",
  "machine_constraint": {"key": "subtitle.strip_trailing_period", "value": true, "target_gate": "QG-24"},
  "reflection": "다음 편에서도 자막 마침표를 확인한다"
}
```

`ONE_OFF`는 `feedback_id`, `classification`, `category`만 필요하다. 지원 키에는 `tts.voice`, `cut.fillers`(문자열 배열), `visual.style`(A–F), `visual.style_pack`, `visual.subtitle_font`, `visual.thumbnail_accent`, `audio.sfx_gain_db`, `subtitle.strip_trailing_period`가 있다. 태그 조건은 `machine_constraint.condition`을 사용한다.

4. 현재 프로젝트의 수정은 `edit revise <id> --file <수정본>.json`, `edit restore <id> <컷번호>` 또는 해당 작업 명령으로 적용한다. 예를 들어 `{"no_period": true}`로 현재 자막 마침표를 제거한다. `session_feedback.jsonl`에 기록한 학습 분류와 영상 수정 실행은 별개다.
5. 12 마무리 보고에 학습 탭의 후보를 제시한다. 사용자 결정에 따라 탭 또는 `memory decide <후보-id> accept|replace|exception|reject`를 사용한다. `exception`은 `--condition <프로젝트태그>`를 지정한다. 대기할 때 `claude-status idle <id>`, 종료할 때 `offline <id>`를 기록한다.
