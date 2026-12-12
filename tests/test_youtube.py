import io
import json
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from speedcut.film import youtube, youtube_seo
from speedcut.project import ProjectError

CLIENT = json.dumps({"installed": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "s3cret"}})


def _project(tmp_path, aspect="9:16"):
    root = tmp_path / "projects" / "film-1"
    (root / "output").mkdir(parents=True)
    (root / "work").mkdir()
    (root / "film").mkdir()
    (root / "project.json").write_text(json.dumps({"film_brief": {"title": "달빛 열차", "aspect": aspect, "topic": "t"},
                                                   "film_idea": {"category": "it"}}), encoding="utf-8")
    (root / "work" / "film_script.json").write_text(json.dumps({"title": "달빛 열차, 별빛역까지", "logline": "요약 <b>",
                                                                "keywords": ["별빛역", "달빛 열차"]}), encoding="utf-8")
    (root / "output" / "metadata.md").write_text("# t\n\nl\n\n## 참고한 자료\n- 뉴스 · https://x\n\n끝\n", encoding="utf-8")
    (root / "output" / "credits.txt").write_text("## 위성\n- Sentinel-2 CC BY 4.0", encoding="utf-8")
    return SimpleNamespace(root=root, output=root / "output", work=root / "work")


def test_client_setup_and_login_flow(tmp_path, monkeypatch):
    with pytest.raises(ProjectError):
        youtube.save_client('{"installed": {"client_id": "x"}}', tmp_path)
    youtube.save_client(CLIENT, tmp_path)
    assert youtube.status(tmp_path) == {"client": True, "connected": False, "channel": None, "can_edit": False, "can_analyze": False}
    url = youtube.login_url("http://127.0.0.1:8430/api/youtube/callback", tmp_path)
    query = parse_qs(urlsplit(url).query)
    assert query["code_challenge_method"] == ["S256"] and "youtube.upload" in query["scope"][0]
    with pytest.raises(ProjectError, match="맞지 않"):
        youtube.finish_login("code", "wrong-state", tmp_path)
    url = youtube.login_url("http://127.0.0.1:8430/api/youtube/callback", tmp_path)
    state = parse_qs(urlsplit(url).query)["state"][0]
    monkeypatch.setattr(youtube, "_post_form", lambda url, fields: {"refresh_token": "r", "access_token": "a", "expires_in": 3600})
    monkeypatch.setattr(youtube, "_channel", lambda home=None: {"id": "UC1", "title": "내 채널"})
    assert youtube.finish_login("code", state, tmp_path)["title"] == "내 채널"
    assert youtube.status(tmp_path)["connected"] and "s3cret" not in json.dumps(youtube.status(tmp_path))


def test_draft_builds_shorts_metadata_and_keeps_user_edits(tmp_path):
    project = _project(tmp_path)
    meta = youtube.draft(project)
    assert meta["title"] == "달빛 열차, 별빛역까지 | Shorts" and meta["privacy"] == "private" and meta["category"] == "28"
    assert "#Shorts" in meta["description"] and "#별빛역" in meta["description"] and "<" not in meta["description"]
    assert "Sentinel-2 CC BY" in meta["description"] and "AI로 만든" in meta["description"]
    assert meta["tags"][:2] == ["별빛역", "달빛 열차"]
    youtube.save_draft(project, {**meta, "title": "새 제목", "privacy": "weird"})
    assert youtube.draft(project)["title"] == "새 제목" and youtube.draft(project)["privacy"] == "private"


def test_resumable_upload_sends_chunks_and_records_result(tmp_path, monkeypatch):
    project = _project(tmp_path)
    (project.output / "final.mp4").write_bytes(b"v" * 25)
    monkeypatch.setattr(youtube, "CHUNK", 10)
    monkeypatch.setattr(youtube, "_access", lambda home=None: "token")
    sent = {}

    def api(method, url, *, body=None, data=None, headers=None, home=None, timeout=60):
        sent["body"] = body
        return {"Location": "https://upload/session"}, {}
    monkeypatch.setattr(youtube, "_api", api)
    ranges = []

    class Done:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return b'{"id": "vid123"}'

    def fake_urlopen(request, timeout=0):
        ranges.append(request.headers["Content-range"])
        if len(ranges) < 3:
            end = int(ranges[-1].split("-")[1].split("/")[0])
            raise HTTPError(request.full_url, 308, "Resume", {"Range": f"bytes=0-{end}"}, io.BytesIO())
        return Done()
    monkeypatch.setattr(youtube, "urlopen", fake_urlopen)
    result = youtube.upload(project, home=tmp_path, log=lambda m: None)
    assert ranges == ["bytes 0-9/25", "bytes 10-19/25", "bytes 20-24/25"]
    assert result["video_id"] == "vid123" and result["status"] == "done" and result["url"].endswith("vid123")
    assert sent["body"]["status"]["privacyStatus"] == "private" and sent["body"]["status"]["containsSyntheticMedia"] is True


def test_description_is_for_viewers_not_the_production_log(tmp_path):
    project = _project(tmp_path)
    (project.output / "metadata.md").write_text(
        "# t\n\nl\n\n## 참고한 자료\n- 배차 달라진다 / 연합뉴스TV (YonhapnewsTV) · https://y/1\n"
        "- 내년부터 [9시 뉴스] / KBS 2026.11.13. · https://y/2\n- 또 / 연합뉴스TV (YonhapnewsTV) · https://y/3\n\n끝\n", encoding="utf-8")
    (project.output / "credits.txt").write_text(
        "## 지도 자료 (tools/fetch.py가 raw/에 내려받아)\n- 위성 영상: Sentinel-2 cloudless by EOX, CC BY 4.0.\n"
        "- 화면 왼쪽 아래에 출처 줄을 표시한다: 지형 · 영상 Sentinel-2 (CC BY 4.0)\n- 음악: VSCO CC0\n", encoding="utf-8")
    text = youtube.draft(project)["description"]
    assert "참고 보도: 연합뉴스TV, KBS" in text and "https://y/1" not in text
    assert "- Sentinel-2 cloudless by EOX, CC BY 4.0." in text
    assert "tools/" not in text and "화면 왼쪽" not in text and "CC0" not in text
    (project.output / "credits_public.txt").write_text("- 위성: Sentinel-2 · EOX · CC BY 4.0\n", encoding="utf-8")
    assert youtube.public_credits(project) == ["위성: Sentinel-2 · EOX · CC BY 4.0"]


def test_revision_upload_preserves_prior_video_and_uses_a_new_youtube_id(tmp_path, monkeypatch):
    from speedcut.project import file_hash

    project = _project(tmp_path)
    video = project.output / "final.mp4"
    video.write_bytes(b"original video")
    old = {"status": "done", "video_id": "original", "url": "https://www.youtube.com/watch?v=original",
           "video_hash": file_hash(video), "privacy": "public", "progress": 1.0,
           "at": "2026-12-06T22:00:00", "captions": {"status": "done"}}
    youtube._set(project, **old)
    assert "revision" not in youtube.upload_state(project, check_revision=True)
    video.write_bytes(b"revised video")
    revision = file_hash(video)
    assert youtube.upload_state(project, check_revision=True)["revision"] == revision
    with pytest.raises(ProjectError, match="업로드 화면에서 수정본"):
        youtube.upload(project)
    with pytest.raises(ProjectError, match="업로드 화면에서 수정본"):
        youtube.update(project, meta={**youtube.draft(project), "privacy": "private"})
    with pytest.raises(ProjectError, match="선택한 수정본이 바뀌었습니다"):
        youtube.upload(project, revision=old["video_hash"])

    requests = []

    def api(method, url, **kwargs):
        requests.append((method, url))
        assert method == "POST" and "uploadType=resumable" in url
        return {"Location": "https://upload/session"}, {}

    def send(location, path, *args):
        assert path.read_bytes() == b"revised video"
        if len(requests) == 1:
            raise ProjectError("연결 오류")
        return {"id": "revised"}

    monkeypatch.setattr(youtube, "_api", api)
    monkeypatch.setattr(youtube, "_send", send)
    with pytest.raises(ProjectError, match="연결 오류"):
        youtube.upload(project, revision=revision)
    pending = youtube.upload_state(project, check_revision=True)
    assert pending["video_id"] == "original" and pending["privacy"] == "public"
    assert pending["revision"] == revision and pending["revision_error"] == "연결 오류"
    assert pending["captions"]["status"] == "done"

    result = youtube.upload(project, revision=revision)
    assert result["status"] == "done" and result["video_id"] == "revised"
    assert result["previous_uploads"][0]["video_id"] == "original"
    assert result["captions"]["status"] is None
    assert "revision" not in youtube.upload_state(project, check_revision=True)
    assert len(requests) == 2


def test_legacy_upload_detects_a_render_newer_than_its_upload_time(tmp_path):
    from datetime import datetime
    import os

    project = _project(tmp_path)
    final = project.output / "final.mp4"
    final.write_bytes(b"video")
    stamp = "2026-12-07T20:00:00+09:00"
    time = datetime.fromisoformat(stamp).timestamp()
    youtube._set(project, status="done", video_id="original", at=stamp)
    os.utime(final, (time - 15, time - 15))
    assert "revision" not in youtube.upload_state(project, check_revision=True)
    os.utime(final, (time + 15, time + 15))
    assert youtube.upload_state(project, check_revision=True).get("revision")


def test_update_fixes_uploaded_video_metadata_when_allowed(tmp_path, monkeypatch):
    project = _project(tmp_path)
    (project.output / "youtube.json").write_text(json.dumps({"status": "done", "video_id": "vid1"}), encoding="utf-8")
    youtube.save_client(CLIENT, tmp_path)
    (tmp_path / "youtube_token.json").write_text(json.dumps({"refresh_token": "r", "scope": "https://www.googleapis.com/auth/youtube.upload"}), encoding="utf-8")
    with pytest.raises(ProjectError, match="수정 권한"):
        youtube.update(project, home=tmp_path)
    (tmp_path / "youtube_token.json").write_text(json.dumps({"refresh_token": "r", "scope": youtube.SCOPES}), encoding="utf-8")
    assert youtube.status(tmp_path)["can_edit"]
    calls = []

    def api(method, url, *, body=None, data=None, headers=None, home=None, timeout=60):
        calls.append((method, body))
        if method == "GET":
            return {}, {"items": [{"snippet": {"title": "old", "description": "long log", "thumbnails": {}, "categoryId": "1"},
                                   "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False}}]}
        return {}, {}
    monkeypatch.setattr(youtube, "_api", api)
    youtube.save_draft(project, {**youtube.draft(project), "description": "짧은 설명"})
    youtube.update(project, home=tmp_path)
    method, body = calls[-1]
    assert method == "PUT" and body["id"] == "vid1" and body["snippet"]["description"] == "짧은 설명\n\n#Shorts"
    assert "thumbnails" not in body["snippet"] and body["status"]["privacyStatus"] == "private"


def test_ai_copy_builds_a_full_description(tmp_path):
    from speedcut.film import youtube_copy

    project = _project(tmp_path)
    copy = youtube_copy._clean({"hook": "내 폰을 AI가 대신 누른다?", "intro": "무료 AI 비서가 화제입니다.",
                                "points": ["별 1만 개", "하루 9번 업데이트"], "question": "써 보실 건가요?",
                                "hashtags": ["Shorts", "#AI비서", "안드로이드"], "tags": ["AI 비서", "Mika"]})
    assert copy["hashtags"][:2] == ["#Shorts", "#AI비서"]
    (project.work / "youtube_copy.json").write_text(json.dumps(copy, ensure_ascii=False), encoding="utf-8")
    text = youtube.draft(project)["description"]
    assert text.startswith("내 폰을 AI가 대신 누른다?") and "📌 핵심 정리\n• 별 1만 개" in text and "💬 써 보실 건가요?" in text
    assert "구독" in text and text.rstrip().endswith("#Shorts #AI비서 #안드로이드") and youtube.draft(project)["tags"][:2] == ["AI 비서", "Mika"]


def test_category_follows_the_ai_choice_then_falls_back(tmp_path):
    project = _project(tmp_path)
    assert youtube.draft(project)["category"] == "28"   # 예비 규칙: 기획 IT → 과학기술
    (project.work / "youtube_copy.json").write_text(json.dumps({"hook": "h", "intro": "i", "points": ["a", "b"], "question": "q",
        "hashtags": ["#Shorts"], "tags": [], "category": "뉴스/정치"}, ensure_ascii=False), encoding="utf-8")
    assert youtube.draft(project)["category"] == "25"


def test_older_sparse_draft_uses_final_subtitle_slots_for_chapters_and_tags(tmp_path, monkeypatch):
    project = _project(tmp_path)
    (project.output / "final.mp4").touch()
    (project.output / "final.srt").write_text(
        "1\n00:00:00,000 --> 00:00:03,000\n달빛 열차 개편\n\n"
        "2\n00:00:12,200 --> 00:00:15,000\n주말 운행표\n\n"
        "3\n00:00:24,300 --> 00:00:28,000\n야간 운행 조건\n\n"
        "4\n00:00:32,400 --> 00:00:37,000\n티맵 도로 데이터\n", encoding="utf-8")
    monkeypatch.setattr(youtube_seo, "_video", lambda *args: (39.0, True))
    old = youtube.save_draft(project, {"title": "달빛 열차, 별빛역까지 들어오나", "description": "원래 설명", "tags": ["Shorts"]})
    meta = youtube.prepare_metadata(project, old)
    assert meta["title"].startswith("달빛 열차") and meta["title"].endswith("| Shorts")
    assert len(meta["tags"]) >= 5
    assert ["00:00 달빛 열차 개편", "00:12 주말 운행표", "00:24 야간 운행 조건"] == [
        line for line in meta["description"].splitlines() if line[:2] == "00"
    ]
    assert youtube.seo_preview(project, meta)["chapters"] and youtube.draft(project) == old
    monkeypatch.setattr(youtube_seo, "_video", lambda *args: (29.9, True))
    assert "00:24" not in youtube.prepare_metadata(project, old)["description"]
    monkeypatch.setattr(youtube_seo, "_video", lambda *args: (185.0, True))
    assert "Shorts" not in youtube.draft(project, fresh=True)["title"]


def test_youtube_metadata_respects_utf8_description_and_tag_limits():
    description = youtube_seo.description("가나다" * 2000)
    assert len(description.encode()) <= 5000
    values = ["TAG", "tag", "AI 기술", "a", *[str(n) + "가" * 97 for n in range(12)]]
    tags = youtube_seo.tags(values)
    assert tags[:2] == ["TAG", "AI 기술"] and "tag" not in tags and "a" not in tags
    assert youtube_seo.tag_length(tags) <= 500


def test_public_upload_keeps_single_video_until_subtitles_are_serving(tmp_path, monkeypatch):
    project = _project(tmp_path)
    video = project.output / "final.mp4"
    video.write_bytes(b"video")
    srt = b"1\n00:00:00,000 --> 00:00:03,000\nKorean subtitle\n"
    (project.output / "final.srt").write_bytes(srt)
    youtube.save_draft(project, {**youtube.draft(project), "privacy": "public"})
    monkeypatch.setattr(youtube, "status", lambda home=None: {"can_edit": True})
    monkeypatch.setattr(youtube, "_send", lambda *a: {"id": "vid1"})
    monkeypatch.setattr(youtube.time, "sleep", lambda _: None)
    history = []
    caption = {"id": "cap1", "snippet": {"name": youtube.CAPTION_NAME, "language": "ko", "status": "syncing"}}

    def api(method, url, *, body=None, data=None, headers=None, **kw):
        if "uploadType=resumable" in url:
            assert body["status"]["privacyStatus"] == "private"
            history.append("video")
            return {"Location": "https://upload/session"}, {}
        if "uploadType=multipart" in url:
            assert method == "POST" and headers["Content-Type"].startswith("multipart/related;")
            assert srt in data and b'"language": "ko"' in data
            history.append("caption")
            return {}, caption
        if "/captions?" in url:
            return {}, {"items": [caption] if "caption" in history else []}
        if method == "GET":
            return {}, {"items": [{"snippet": {}, "status": {"privacyStatus": "private"}}]}
        assert body["status"]["privacyStatus"] == "public"
        history.append("publish")
        return {}, {"status": {"privacyStatus": "public"}}

    monkeypatch.setattr(youtube, "_api", api)
    with pytest.raises(ProjectError, match="자막을 처리 중"):
        youtube.upload(project)
    assert history == ["video", "caption"]
    assert youtube.upload_state(project)["privacy"] == "private"
    assert youtube.upload_state(project)["captions"]["status"] == "uploaded"
    caption["snippet"]["status"] = "serving"
    assert youtube.upload(project)["privacy"] == "public"
    assert youtube.upload_state(project)["captions"]["status"] == "done"
    assert history == ["video", "caption", "publish"]


def test_analytics_collects_stats_comments_and_writes_a_report(tmp_path, monkeypatch):
    from speedcut import agents, notify
    from speedcut.film import analytics

    project = tmp_path / "projects" / "film-1"
    (project / "output").mkdir(parents=True)
    (project / "work").mkdir()
    (project / "project.json").write_text(json.dumps({"film_brief": {"agent": "codex", "format": "news", "seconds": 40}}), encoding="utf-8")
    (project / "output" / "youtube.json").write_text(json.dumps({"video_id": "v1", "meta": {"title": "환율 실화???", "category": "25"}}), encoding="utf-8")
    youtube.save_client(CLIENT, tmp_path)
    (tmp_path / "youtube_token.json").write_text(json.dumps({"refresh_token": "r", "scope": youtube.SCOPES}), encoding="utf-8")
    monkeypatch.setattr(analytics, "speedcut_home", lambda: tmp_path)

    def api(method, url, **kwargs):
        if "/videos?" in url:
            return {}, {"items": [{"id": "v1", "statistics": {"viewCount": "562", "likeCount": "3", "commentCount": "2"},
                                   "snippet": {"publishedAt": "2026-12-03T10:00:00Z"}}]}
        if "/channels?" in url:
            return {}, {"items": [{"statistics": {"subscriberCount": "12", "viewCount": "1400", "videoCount": "10"}}]}
        if "commentThreads" in url:
            return {}, {"items": [{"snippet": {"totalReplyCount": 0, "topLevelComment": {"snippet": {"textDisplay": "환율 더 내려가나요?", "likeCount": 4}}}}]}
        if "dimensions=video" in url:
            return {}, {"columnHeaders": [{"name": "video"}, {"name": "views"}, {"name": "averageViewPercentage"}], "rows": [["v1", 560, 71.5]]}
        return {}, {"columnHeaders": [{"name": "day"}, {"name": "views"}], "rows": [["2026-12-03", 560]]}
    monkeypatch.setattr(youtube, "_api", api)
    prompts, sent = [], []
    monkeypatch.setattr(agents, "settings", lambda *a, **k: {"writer": "claude", "auto": True})
    monkeypatch.setattr(agents, "ask_any", lambda agent, prompt, **kw: prompts.append(prompt) or json.dumps(
        {"headline": "토막 뉴스가 통한다", "summary": "s", "patterns": ["뉴스형 유지율 71%"], "next_actions": ["뉴스 더 만들기"]}))
    monkeypatch.setattr(notify, "send", lambda text, **kw: sent.append(text))
    result = analytics.run(home=tmp_path, log=lambda m: None)
    video = result["snapshot"]["videos"][0]
    assert video["views"] == 562 and video["analytics"]["averageViewPercentage"] == 71.5 and video["top_comments"][0]["likes"] == 4
    assert "avg_view_percent" in prompts[0] and "환율 더 내려가나요?" in prompts[0]
    assert result["report"]["headline"] == "토막 뉴스가 통한다" and "📊 채널 리포트" in sent[0] and "구독자 12명" in sent[0]
    assert analytics.reports(tmp_path)[0]["headline"] == "토막 뉴스가 통한다"
