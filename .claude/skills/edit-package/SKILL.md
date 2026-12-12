---
name: edit-package
description: "EDIT 11단계 Claude 입력을 작성하고 메타데이터와 썸네일을 게시한다."
---

# EDIT 패키징

1. `uv run speedcut edit export-package-context <id>`가 내보낸 `work/11_package_context.json`에서 압축 받아쓰기, 챕터 ID, 스타일 노트, 길이와 해시를 읽는다.
2. 실제 발화에 근거해 제목 3개, 설명, 현재 모든 챕터의 제목, 썸네일 문구 10쌍, 해시태그를 작성한다. 썸네일은 메인 문구와 보조 문구 각각 어절을 유지한 채 짧게 쓰고, 0~100 범위로 점수를 배정한다. 숫자·주의·단계는 해당 내용을 실제로 설명할 때 쓴다.
3. `work/11_package_input.json`에 저장한다. 아래 예시는 썸네일 한 항목만 보여 준다. 실제 입력은 서로 다른 문구 10개와 모든 챕터가 있어야 한다.

```json
{
  "source_hash": "<export의 source_hash>",
  "titles": ["가편집에서 본편까지", "촬영본 편집 흐름", "검토하고 승인하는 편집"],
  "description": "가편집을 검토한 뒤 본편을 완성합니다.",
  "chapters": [{"id": 1, "title": "가편집 확인"}],
  "thumbnails": [{"lead": "가편집 확인", "accent": "승인까지", "score": 90}],
  "hashtags": ["#편집"]
}
```

4. `uv run speedcut edit package <id>`로 11단계를 재개한다. 번역 입력이 필요한 경우 먼저 번역 스킬을 실행한다. `output/metadata.md`, `output/thumbnails/`, `output/thumbnail_selection.json`의 3개 썸네일과 QG-38 수치를 확인한다. 12단계 보고와 승인할 학습 후보를 사용자에게 전달한다.
