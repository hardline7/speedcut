# 브라우저 자동화

`speedcut gen tts`는 `speedcut/gen/aistudio.py`에서 `ego-browser nodejs`를 실행합니다. `aistudio.mjs`가 사용자 Ego 세션에서 AI Studio TTS를 생성하고, Python에서 WAV 형식과 `.meta.json`을 검증합니다. 로그인이나 캡차가 나타나면 제어권을 사용자에게 넘깁니다. 확인한 뒤 같은 공간은 `--space`로 이어갑니다.

Google Flow와 Veo는 대시보드 메뉴에 **비활성 · 준비 중**으로 표시됩니다. 코드 모션은 오프라인 렌더러의 Playwright 세션에서 캡처합니다.
