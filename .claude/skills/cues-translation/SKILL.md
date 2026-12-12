---
name: cues-translation
description: "EDIT 한국어 큐를 직접 영·일 번역해 QG-28과 SRT에 반영한다."
---

# EDIT 자막 번역

1. `uv run speedcut edit export-cues <id>`로 `work/cues_ko.json`을 만든다. `source_hash`, 전체 `cues`, 앞뒤 문맥, 용어집을 읽는다.
2. 한국어에서 영어와 일본어를 각각 직접 번역한다. 원문에 있는 발화, 숫자, 고유명사만 옮기고 가편집은 영어 rough cut, 일본어 仮編集로 쓴다. 광고, 쿠키 고지, 설명을 덧붙이지 않는다. 큐 순서, ID와 시작·끝 시각을 그대로 복사한다.
3. `work/cues_en.json`과 `work/cues_ja.json`에 각각 저장한다. 아래 예제의 해시와 시각은 export로 대체한다.

```json
{
  "source_language": "ko",
  "language": "en",
  "source_hash": "<export의 source_hash>",
  "cues": [{"id": 1, "start": 0.2, "end": 3.1, "text": "Review the rough cut."}]
}
```

4. `uv run speedcut edit apply-translation <id>`로 검증한다. `WAITING_CLAUDE`면 패키지 스킬을 실행한다. QG-28이 BLOCK하면 해당 큐와 원문을 검토하고 다시 적용한다. 로컬 대체 번역의 ESCALATE는 확인 목록에서 보고한다.
5. 단계가 완료되면 `output/final_en.srt`, `output/final_ja.srt`의 내용과 `work/09_qa_report.json`을 확인한다.
