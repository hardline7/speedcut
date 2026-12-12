"""YouTube 업로드: 채널 연결(OAuth), 완성 영상의 제목·설명·태그 초안, 이어 올리기(resumable) 업로드.

- 사용자가 Google Cloud에서 만든 OAuth 클라이언트(데스크톱 앱) JSON을 한 번 넣고, 브라우저에서 채널 로그인을 직접 합니다.
- 클라이언트 정보와 토큰은 데이터 폴더(~/SPEEDCUT)에만 저장합니다. 화면이나 기록에 남기지 않습니다.
- 업로드는 사용자가 버튼을 눌렀을 때만 하고, 기본 공개 범위는 비공개입니다.
"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from speedcut.film import youtube_seo
from speedcut.film.script import ENDING
from speedcut.project import Project, ProjectError, atomic_text, file_hash, json_text, speedcut_home

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
EDIT_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"   # 올린 영상의 제목·설명 수정(조회 포함)
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"   # 시청 유지율·평균 시청 시간 등
SCOPES = f"https://www.googleapis.com/auth/youtube.upload {EDIT_SCOPE} {ANALYTICS_SCOPE}"
CHUNK = 8 * 1024 * 1024          # 256KB의 배수여야 합니다
PRIVACY = ("private", "unlisted", "public")
CAPTION_NAME = "SpeedCut 한국어"
# 기획 카테고리 → YouTube 카테고리(28 과학기술, 25 뉴스·정치, 27 교육, 26 노하우·스타일)
CATEGORY = {"it": "28", "finance": "27", "life": "26"}
# AI가 고르는 YouTube 카테고리 이름 → ID
CATEGORY_NAMES = {"과학기술": "28", "뉴스/정치": "25", "교육": "27", "노하우/스타일": "26", "인물/블로그": "22", "엔터테인먼트": "24"}


def _home(home: Path | None = None) -> Path:
    return Path(home) if home else speedcut_home()


def _client_file(home=None) -> Path:
    return _home(home) / "youtube_client.json"


def _token_file(home=None) -> Path:
    return _home(home) / "youtube_token.json"


def _pending_file(home=None) -> Path:
    return _home(home) / "cache" / "youtube_oauth.json"


# YouTube 인증 정보: 서버(DB 켜짐)에서는 암호화해 DB에, 로컬 PC에서는 예전처럼 데이터 폴더의 JSON 파일에 둡니다.
_VAULT = {"client": "youtube_client", "token": "youtube_token", "pending": "youtube_oauth_pending"}


def _file_of(kind: str, home=None) -> Path:
    return {"client": _client_file, "token": _token_file, "pending": _pending_file}[kind](home)


def _load(kind: str, home=None) -> dict:
    from speedcut import vault

    return vault.get_json(_VAULT[kind]) if vault.enabled() else _read(_file_of(kind, home))


def _store(kind: str, data: dict | None, home=None) -> None:
    from speedcut import vault

    if vault.enabled():
        vault.put_json(_VAULT[kind], data)
        return
    path = _file_of(kind, home)
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, json_text(data))


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_client(text: str, home=None) -> None:
    """Google Cloud에서 내려받은 client_secret JSON(데스크톱 앱)을 저장합니다."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ProjectError("OAuth 클라이언트 JSON을 읽지 못했습니다. 내려받은 파일 내용을 그대로 넣어 주세요.") from exc
    body = data.get("installed") or data.get("web") or data
    client_id, client_secret = str(body.get("client_id") or ""), str(body.get("client_secret") or "")
    if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
        raise ProjectError("client_id와 client_secret이 있는 OAuth 클라이언트 JSON이 아닙니다.")
    _store("client", {"client_id": client_id, "client_secret": client_secret,
                      "kind": "installed" if data.get("installed") else "web"}, home)


def _client(home=None) -> dict:
    client = _load("client", home)
    if not client.get("client_id"):
        raise ProjectError("YouTube 연결 설정이 없습니다. 업로드 페이지에서 OAuth 클라이언트 JSON을 먼저 넣어 주세요.")
    return client


def _post_form(url: str, fields: dict) -> dict:
    try:
        with urlopen(Request(url, data=urlencode(fields).encode(), method="POST",
                             headers={"Content-Type": "application/x-www-form-urlencoded"}), timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        if "invalid_grant" in detail:
            raise ProjectError("YouTube 로그인이 만료됐거나 취소됐습니다. 업로드 페이지에서 채널을 다시 연결해 주세요.") from exc
        raise ProjectError(f"Google 인증 요청이 실패했습니다({exc.code}): {detail}") from exc
    except URLError as exc:
        raise ProjectError("Google에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from exc


def login_url(redirect: str, home=None) -> str:
    client = _client(home)
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _store("pending", {"state": state, "verifier": verifier, "redirect": redirect, "at": time.time()}, home)
    return AUTH + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def finish_login(code: str, state: str, home=None) -> dict:
    pending = _load("pending", home)
    _store("pending", None, home)
    if not pending or not secrets.compare_digest(str(pending.get("state")), str(state)) or time.time() - pending.get("at", 0) > 900:
        raise ProjectError("로그인 요청이 맞지 않거나 너무 오래됐습니다. 업로드 페이지에서 다시 연결해 주세요.")
    client = _client(home)
    data = _post_form(TOKEN_URL, {"code": code, "client_id": client["client_id"], "client_secret": client["client_secret"],
                                  "redirect_uri": pending["redirect"], "grant_type": "authorization_code",
                                  "code_verifier": pending["verifier"]})
    if not data.get("refresh_token"):
        raise ProjectError("Google이 갱신 토큰을 주지 않았습니다. 다시 연결해 주세요.")
    token = {"refresh_token": data["refresh_token"], "access_token": data.get("access_token"),
             "expires_at": time.time() + int(data.get("expires_in") or 0) - 60, "scope": data.get("scope", "")}
    _store("token", token, home)
    token["channel"] = _channel(home)
    _store("token", token, home)
    return token["channel"]


def _access(home=None) -> str:
    token = _load("token", home)
    if not token.get("refresh_token"):
        raise ProjectError("YouTube 채널이 연결되지 않았습니다. 업로드 페이지에서 채널을 연결해 주세요.")
    if token.get("access_token") and token.get("expires_at", 0) > time.time():
        return token["access_token"]
    client = _client(home)
    data = _post_form(TOKEN_URL, {"client_id": client["client_id"], "client_secret": client["client_secret"],
                                  "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
    token.update(access_token=data["access_token"], expires_at=time.time() + int(data.get("expires_in") or 0) - 60)
    _store("token", token, home)
    return token["access_token"]


def _problem(exc: HTTPError) -> ProjectError:
    detail = exc.read().decode("utf-8", errors="replace")
    if exc.code == 401:
        return ProjectError("YouTube 인증이 거부됐습니다. 채널을 다시 연결해 주세요.")
    if "quotaExceeded" in detail:
        return ProjectError("오늘 YouTube API 사용량(할당량)을 다 썼습니다. 내일 다시 올려 주세요(업로드 1번 = 약 1,600 단위, 하루 10,000).")
    if "uploadLimitExceeded" in detail:
        return ProjectError("이 채널의 하루 업로드 한도에 걸렸습니다. 나중에 다시 올려 주세요.")
    if "youtubeSignupRequired" in detail:
        return ProjectError("이 Google 계정에는 YouTube 채널이 없습니다. 채널을 만든 뒤 다시 연결해 주세요.")
    return ProjectError(f"YouTube 요청이 실패했습니다({exc.code}): {detail[:300]}")


def _api(method: str, url: str, *, body=None, data: bytes | None = None, headers: dict | None = None,
         home=None, timeout: int = 60):
    head = {"Authorization": f"Bearer {_access(home)}", **(headers or {})}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        head["Content-Type"] = "application/json; charset=UTF-8"
    try:
        with urlopen(Request(url, data=data, method=method, headers=head), timeout=timeout) as response:
            return response.headers, (json.loads(response.read() or b"{}") if response.status != 204 else {})
    except HTTPError as exc:
        raise _problem(exc) from exc
    except URLError as exc:
        raise ProjectError("YouTube에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from exc


def _channel(home=None) -> dict:
    _, data = _api("GET", f"{API}/channels?" + urlencode({"part": "snippet", "mine": "true"}), home=home)
    rows = data.get("items") or []
    if not rows:
        raise ProjectError("이 Google 계정에는 YouTube 채널이 없습니다.")
    return {"id": rows[0]["id"], "title": rows[0]["snippet"].get("title", "")}


def status(home=None) -> dict:
    client, token = _load("client", home), _load("token", home)
    return {"client": bool(client.get("client_id")), "connected": bool(token.get("refresh_token")),
            "channel": token.get("channel"), "can_edit": EDIT_SCOPE in str(token.get("scope") or ""),
            "can_analyze": ANALYTICS_SCOPE in str(token.get("scope") or "")}


def logout(home=None) -> None:
    token = _load("token", home)
    if token.get("refresh_token"):
        try:
            _post_form(REVOKE, {"token": token["refresh_token"]})
        except ProjectError:
            pass
    _store("token", None, home)


# ---- 제목·설명·태그 초안 ---------------------------------------------------------------

def _clean(text: str, limit: int) -> str:
    return re.sub(r"[<>]", "", str(text or "")).strip()[:limit]


def _state_file(project) -> Path:
    return project.output / "youtube.json"


def _project_info(project) -> dict:
    manifest = _read(project.root / "project.json")
    script = _read(project.work / "film_script.json")
    return {"brief": manifest.get("film_brief") or {}, "idea": manifest.get("film_idea") or {}, "script": script,
            "bgm": manifest.get("film_bgm") or {}}


def share_title(project) -> str:
    saved = (_read(_state_file(project)).get("meta") or {}).get("title")
    info = _project_info(project)
    return _clean(saved or info["script"].get("title") or info["brief"].get("title") or project.root.name, 100)


def news_outlets(metadata: Path) -> list[str]:
    """metadata.md의 '참고한 자료'(제목 / 채널 · 링크)에서 채널 이름만 뽑습니다(설명란에는 링크 목록 대신 매체명만)."""
    try:
        text = metadata.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = re.search(r"## 참고한 자료\n(.*?)(?:\n\n|$)", text, re.S)
    names = []
    for line in (found.group(1).splitlines() if found else []):
        head = line.rsplit(" · http", 1)[0]
        if " / " not in head:
            continue
        name = head.rsplit(" / ", 1)[1]
        name = re.sub(r"\([^)]*\)|\[[^\]]*\]|\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.?", "", name)
        name = " ".join(name.split()).strip(" ·-")
        if name and len(name) <= 30 and name not in names:
            names.append(name)
    return names[:6]


def public_credits(project, *, full: bool = False) -> list[str]:
    """설명란에 올릴 짧은 출처 표기. 제작 AI가 쓴 시청자용 파일(credits_public.txt)이 있으면 그걸 쓰고,
    없으면 작업용 출처 문서에서 표기 의무가 있는 CC BY 자료 줄만 골라 씁니다(파일 경로·작업 메모는 올리지 않음)."""
    public = project.output / "credits_public.txt"
    if public.is_file():
        rows = [line.strip().lstrip("-•· ").strip() for line in public.read_text(encoding="utf-8", errors="replace").splitlines()]
        return [row[:650 if full else 200] for row in rows if row and not row.startswith("#")][:6]
    credits = project.output / "credits.txt"
    if not credits.is_file():
        return []
    rows = []
    for line in credits.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("- ") or not re.search(r"CC BY(?!-NC)|ODbL|attribution", line, re.I):
            continue
        label, _, rest = line[2:].partition(": ")
        if rest and re.search(r"화면|표시|자막|영상 내내", label):
            continue   # 화면에 띄운 출처 줄 설명 같은 작업 메모
        row = (rest or label).strip()
        row = re.sub(r"\(?(?:tools|raw|assets|out)/\S*", "", row).strip()
        if row and row not in rows:
            rows.append(row[:200])
    return rows[:6]


def _seo_inputs(project):
    from speedcut.film import youtube_copy

    info, copy = _project_info(project), youtube_copy.load(project)
    return info, copy, youtube_seo.context(project, info, copy)


def _hashtags(copy, keywords, shorts):
    available = copy.get("hashtags") or ["#" + re.sub(r"\s+", "", word) for word in keywords[:5]]
    topic = [tag for tag in available if not youtube_seo.SHORTS.fullmatch(tag)]
    return " ".join([*(["#Shorts"] if shorts else []), *topic])


def _tags(values, info, ctx):
    keywords = info["script"].get("keywords") or []
    topical = youtube_seo.tags([*values, *keywords, ctx["keyword"]])
    if len([tag for tag in topical if not youtube_seo.SHORTS.fullmatch(tag)]) < 5:
        cues = [label for _, label in ctx["cues"] if 3 <= len(label) <= 27]
        topical = youtube_seo.tags([*topical, *cues[:11]])
    topical = [tag for tag in topical if not youtube_seo.SHORTS.fullmatch(tag)]
    if ctx["shorts"]:
        topical = [*topical[:14], "Shorts"]
    return youtube_seo.tags(topical)


def draft(project, *, fresh=False) -> dict:
    """업로드할 제목·설명·태그. 사용자가 고친 값이 있으면 그걸, 없으면 대본과 출처로 새로 만듭니다."""
    saved = _read(_state_file(project))
    if saved.get("meta") and not fresh:
        return saved["meta"]
    info, copy, ctx = _seo_inputs(project)
    brief, script = info["brief"], info["script"]
    keywords = [word for word in script.get("keywords") or [] if word]
    title = youtube_seo.title(copy.get("title") or script.get("title") or brief.get("title") or project.root.name,
                              ctx["keyword"], ctx["shorts"], improve=bool(copy.get("title")))
    tags = _tags(copy.get("tags") or keywords, info, ctx)
    hashtags = _hashtags(copy, keywords, ctx["shorts"])
    outlets = news_outlets(project.output / "metadata.md")
    links = [url for url in (info["idea"].get("sources") or []) if str(url).startswith("http")][:4]
    live_action = brief.get("presentation") == "footage"
    credits = public_credits(project, full=live_action)
    if copy.get("intro"):
        # AI가 쓴 설명란: 훅 → 요약 → 핵심 정리 → 댓글 질문·구독 → 참고 자료 → AI 고지·출처 → 해시태그
        parts = [copy["hook"], copy["intro"],
                 "📌 핵심 정리\n" + "\n".join(f"• {point}" for point in copy["points"]),
                 f"💬 {copy['question'] or ENDING} 댓글로 의견 남겨 주세요!\n"
                 "🔔 구독하고 다음 이야기도 받아보세요."]
    else:
        parts = [script.get("logline") or brief.get("topic", "").split(" — ")[0]]
    sources = (["참고 보도: " + ", ".join(outlets)] if outlets else []) + [f"• {url}" for url in links]
    if sources:
        parts.append("📰 참고 자료\n" + "\n".join(sources))
    disclosure = ("이 영상은 편집한 영상 클립과 AI 합성 음성을 사용했습니다." if live_action
                  else "이 영상은 AI로 만든 애니메이션과 합성 음성을 사용했습니다.")
    if (info.get("bgm") or {}).get("generated"):
        disclosure += " 배경 음악은 AI(ACE-Step)로 만들었습니다."
    parts.append(disclosure
                 + ("\n자료 출처\n" + "\n".join(f"- {line}" for line in credits) if credits else ""))
    parts.append(hashtags)
    description = youtube_seo.description(youtube_seo.chapter_text("\n\n".join(part for part in parts if part), ctx, copy))
    # AI가 고른 카테고리(설명란 문구 → 대본 순)를 먼저 쓰고, 없으면 예전 규칙으로
    chosen = CATEGORY_NAMES.get(str(copy.get("category") or "")) or CATEGORY_NAMES.get(str(script.get("category") or ""))
    category = chosen or ("25" if brief.get("format") == "news" else CATEGORY.get(info["idea"].get("category"), "27"))
    return {"title": title, "description": description, "tags": tags, "privacy": "private", "category": category}


def seo_preview(project, meta=None):
    _, _, ctx = _seo_inputs(project)
    return youtube_seo.checks(ctx, draft(project) if meta is None else meta)


def prepare_metadata(project, meta, *, inputs=None):
    """Keep edited copy and fill the metadata required by the publication flow."""
    info, copy, ctx = inputs or _seo_inputs(project)
    title = meta["title"]
    if len(title) < 20 and copy.get("title"):
        title = copy["title"]
    title = youtube_seo.title(title, ctx["keyword"], ctx["shorts"], ensure_keyword=True)
    description = meta["description"] or draft(project, fresh=True)["description"]
    if ctx["shorts"] and not re.search(r"(?<!\w)#shorts\b", description, re.I):
        description = youtube_seo.description(description.encode("utf-8")[:4989].decode("utf-8", "ignore") + "\n\n#Shorts")
    if not ctx["shorts"]:
        description = re.sub(r"(?<!\w)#shorts\b", "", description, flags=re.I)
    description = youtube_seo.description(youtube_seo.chapter_text(description, ctx, copy))
    values = meta["tags"]
    if len([tag for tag in values if not youtube_seo.SHORTS.fullmatch(tag)]) < 5:
        values = [*values, *(copy.get("tags") or [])]
    return {**meta, "title": title, "description": description, "tags": _tags(values, info, ctx)}


def save_draft(project, meta: dict, *, revision=None) -> dict:
    title = _clean(meta.get("title"), 100)
    if not title:
        raise ProjectError("제목을 적어 주세요.")
    privacy = meta.get("privacy") if meta.get("privacy") in PRIVACY else "private"
    tags = youtube_seo.tags(meta.get("tags") or [])
    clean = {"title": title, "description": youtube_seo.description(meta.get("description")), "tags": tags,
             "privacy": privacy, "category": str(meta.get("category") or "27")}
    state = _read(_state_file(project))
    state["meta"] = clean
    if revision:
        state["draft_revision"] = revision
    atomic_text(_state_file(project), json_text(state))
    return clean


def _revision_hash(state, video_hash, modified_at):
    if not state.get("video_id"):
        return None
    uploaded = state.get("video_hash")
    if uploaded:
        return video_hash if video_hash != uploaded else None
    # Older receipts stored local upload time to the second, without a file hash.
    try:
        uploaded_at = datetime.fromisoformat(state.get("at") or "").timestamp()
    except (ValueError, TypeError, OSError, OverflowError):
        return None
    return video_hash if modified_at >= uploaded_at + 1 else None


def upload_state(project, *, check_revision=False) -> dict:
    state = _read(_state_file(project))
    result = {key: state.get(key) for key in ("status", "progress", "video_id", "url", "at", "error", "privacy",
                                              "thumbnail", "updated", "publication_error")}
    captions = state.get("captions") or {}
    result["captions"] = {key: captions.get(key) for key in ("status", "error")}
    result["previous_uploads"] = state.get("previous_uploads") or []
    if check_revision and state.get("video_id"):
        final = project.output / "final.mp4"
        if final.is_file() and (revision := _revision_hash(state, file_hash(final), final.stat().st_mtime)):
            result["revision"] = revision
            result["revision_draft"] = state.get("draft_revision") == revision
            failure = state.get("revision_error") or {}
            result["revision_error"] = failure.get("error") if failure.get("hash") == revision else None
    return result


def _set(project, **values) -> None:
    state = _read(_state_file(project))
    state.update(values)
    atomic_text(_state_file(project), json_text(state))


def _caption_upload(project, video_id, srt, home, *, required=False, pauses=(3, 3)):
    if not srt:
        return
    upload = _read(_state_file(project))
    state = upload.get("captions") or {}
    digest = hashlib.sha256(srt).hexdigest()
    if state.get("video_id") == video_id and state.get("hash") == digest and state.get("status") == "done":
        return
    try:
        current_video = project.output / "final.mp4"
        if upload.get("video_hash") and (not current_video.is_file() or file_hash(current_video) != upload["video_hash"]):
            raise ProjectError("프로젝트의 완성 영상이 업로드한 버전과 달라 자막 시각을 맞출 수 없습니다.")
        if not status(home)["can_edit"]:
            raise ProjectError("한국어 자막을 올리려면 YouTube 채널 연결에서 수정 권한을 받아 주세요.")
        tracks_url = f"{API}/captions?" + urlencode({"part": "snippet", "videoId": video_id})
        _, found = _api("GET", tracks_url, home=home)
        track = next((row for row in found.get("items", []) if row["snippet"].get("name") == CAPTION_NAME
                      and row["snippet"].get("language") == "ko" and row["snippet"].get("trackKind") != "ASR"), None)
        # A previously accepted file can finish processing between two publish attempts.
        if (track and track["id"] == state.get("id") and state.get("hash") == digest
                and not track["snippet"].get("isDraft") and track["snippet"].get("status") != "failed"):
            result = track
        else:
            metadata = ({"id": track["id"], "snippet": {"isDraft": False}} if track else
                        {"snippet": {"videoId": video_id, "language": "ko", "name": CAPTION_NAME, "isDraft": False}})
            boundary = secrets.token_hex(16)
            body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
                    + json.dumps(metadata, ensure_ascii=False).encode()
                    + f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
                    + srt + f"\r\n--{boundary}--\r\n".encode())
            query = urlencode({"part": "snippet", "uploadType": "multipart"})
            _, result = _api("PUT" if track else "POST", f"{UPLOAD}/captions?{query}", data=body,
                             headers={"Content-Type": f"multipart/related; boundary={boundary}"}, home=home)
        for attempt in range(len(pauses) + 1):
            snippet = result.get("snippet") or {}
            if not result.get("id") or snippet.get("status") == "failed":
                raise ProjectError(f"YouTube가 한국어 자막을 처리하지 못했습니다. {snippet.get('failureReason') or ''}".strip())
            ready = snippet.get("status") == "serving"
            state = {"id": result["id"], "video_id": video_id, "hash": digest, "error": None,
                     "status": "done" if ready else "uploaded"}
            _set(project, captions=state)
            if not required or ready or attempt == len(pauses):
                break
            time.sleep(pauses[attempt])
            _, found = _api("GET", tracks_url, home=home)
            result = next((row for row in found.get("items", []) if row["id"] == result["id"]), result)
    except ProjectError as exc:
        _set(project, captions={**state, "video_id": video_id, "status": "failed", "error": str(exc)})
        if required:
            raise ProjectError(f"한국어 자막 업로드를 완료한 뒤 공개할 수 있습니다. {exc}") from exc
        return
    if required and state["status"] != "done":
        raise ProjectError("YouTube에서 자막을 처리 중입니다. 잠시 후 '올린 영상 고치기'로 공개를 다시 시도해 주세요.")


# ---- 업로드 ----------------------------------------------------------------------------

def upload(project, *, home=None, log=print, revision=None) -> dict:
    with Project(project.root).locked():
        return _upload(project, home=home, log=log, revision=revision)


def _upload(project, *, home, log, revision=None) -> dict:
    video = project.output / "final.mp4"
    if not video.is_file():
        raise ProjectError("완성 영상(output/final.mp4)이 없습니다.")
    video_hash = file_hash(video)
    existing = _read(_state_file(project))
    replacement = _revision_hash(existing, video_hash, video.stat().st_mtime)
    if revision is not None and (revision != video_hash or not existing.get("video_id")):
        raise ProjectError("선택한 수정본이 바뀌었습니다. 업로드 화면을 새로고침해 주세요.")
    if replacement and not revision:
        raise ProjectError("새로 렌더한 수정본이 있습니다. 업로드 화면에서 수정본을 새 영상으로 올려 주세요.")
    if not replacement and existing.get("video_id"):
        return _update(project, home=home, wait_for_caption=True)
    inputs = _seo_inputs(project)
    meta = save_draft(project, prepare_metadata(project, draft(project), inputs=inputs), revision=revision)
    srt = inputs[2]["caption"]
    stage_private = bool(srt and meta["privacy"] != "private")
    if stage_private and not status(home)["can_edit"]:
        raise ProjectError("영상과 한국어 자막을 함께 올리려면 YouTube 채널 연결에서 수정 권한을 받아 주세요.")
    initial_privacy = "private" if stage_private else meta["privacy"]
    size = video.stat().st_size
    body = {"snippet": {"title": meta["title"], "description": meta["description"], "tags": meta["tags"],
                        "categoryId": meta["category"], "defaultLanguage": "ko", "defaultAudioLanguage": "ko"},
            "status": {"privacyStatus": initial_privacy, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True}}
    if replacement:
        _set(project, progress=0, revision_error=None)
    else:
        _set(project, status="uploading", progress=0, error=None, publication_error=None, privacy=initial_privacy)
    try:
        log(f"YouTube 업로드를 시작합니다 · {meta['title']} ({meta['privacy']}, {size / 1e6:.1f}MB)")
        query = urlencode({"uploadType": "resumable", "part": "snippet,status"})
        headers = {"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"}
        try:
            response, _ = _api("POST", f"{UPLOAD}/videos?{query}", body=body, headers=headers, home=home)
        except ProjectError as exc:
            if "containsSyntheticMedia" not in str(exc):
                raise
            body["status"].pop("containsSyntheticMedia")
            response, _ = _api("POST", f"{UPLOAD}/videos?{query}", body=body, headers=headers, home=home)
        location = response.get("Location")
        if not location:
            raise ProjectError("YouTube가 업로드 주소를 주지 않았습니다.")
        result = _send(location, video, size, project, log, home)
        video_id = result["id"]
        url = f"https://www.youtube.com/watch?v={video_id}"
        privacy = (result.get("status") or {}).get("privacyStatus") or initial_privacy
        previous = list(existing.get("previous_uploads") or [])
        if replacement:
            previous.append({key: existing.get(key) for key in ("video_id", "url", "video_hash", "at", "privacy")})
        _set(project, status="done", progress=1.0, video_id=video_id, url=url, video_hash=video_hash,
             privacy=privacy, at=time.strftime("%Y-%m-%dT%H:%M:%S"), updated=None, previous_uploads=previous,
             error=None, revision_error=None, publication_error=None, captions={}, thumbnail=None)
        log(f"영상 파일 업로드 완료 · {url}")
        _thumbnail(project, video_id, home, log)
    except ProjectError as exc:
        if replacement:
            _set(project, progress=existing.get("progress"), revision_error={"hash": revision, "error": str(exc)})
        else:
            _set(project, status="failed", error=str(exc))
        raise
    try:
        _caption_upload(project, video_id, srt, home, required=stage_private, pauses=(3, 6, 12, 18))
        if stage_private:
            _update_video(project, video_id, meta, home)
        log(f"YouTube 처리 완료 · {url} ({upload_state(project)['privacy']})")
        return upload_state(project)
    except ProjectError as exc:
        _set(project, publication_error=str(exc))
        raise


def _send(location: str, video: Path, size: int, project, log, home=None) -> dict:
    start, shown = 0, -1
    with video.open("rb") as handle:
        while start < size:
            handle.seek(start)
            chunk = handle.read(CHUNK)
            end = start + len(chunk) - 1
            request = Request(location, data=chunk, method="PUT", headers={
                "Authorization": f"Bearer {_access(home)}", "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            try:
                with urlopen(request, timeout=300) as response:
                    return json.loads(response.read() or b"{}")
            except HTTPError as exc:
                if exc.code != 308:
                    raise _problem(exc) from exc
                received = exc.headers.get("Range")
                start = int(received.split("-")[1]) + 1 if received else 0
            except URLError as exc:
                raise ProjectError("업로드 중 연결이 끊겼습니다. 다시 올려 주세요.") from exc
            percent = int(start * 100 / size)
            _set(project, progress=round(start / size, 3))
            if percent // 10 != shown:
                shown = percent // 10
                log(f"업로드 {percent}%")
    raise ProjectError("업로드가 끝났지만 YouTube가 영상 정보를 돌려주지 않았습니다.")


def _thumbnail(project, video_id: str, home, log) -> None:
    poster = project.root / "film" / "poster.jpg"
    if not poster.is_file() or poster.stat().st_size > 2_000_000:
        return
    try:
        _api("POST", f"{UPLOAD}/thumbnails/set?" + urlencode({"videoId": video_id}), data=poster.read_bytes(),
             headers={"Content-Type": "image/jpeg"}, home=home)
        _set(project, thumbnail=True)
    except ProjectError as exc:
        _set(project, thumbnail=False)
        log(f"썸네일은 올리지 못했습니다(채널 인증이 필요할 수 있음): {str(exc)[:120]}")


def _update_video(project, video_id, meta, home):
    _, found = _api("GET", f"{API}/videos?" + urlencode({"part": "snippet,status", "id": video_id}), home=home)
    rows = found.get("items") or []
    if not rows:
        raise ProjectError("YouTube에서 이 영상을 찾지 못했습니다. 삭제됐을 수 있습니다.")
    previous, current = rows[0]["snippet"], rows[0]["status"]
    snippet = {key: previous[key] for key in ("defaultLanguage", "defaultAudioLanguage") if key in previous}
    snippet.update(title=meta["title"], description=meta["description"], tags=meta["tags"], categoryId=meta["category"])
    body = {"id": video_id, "snippet": snippet,
            "status": {"privacyStatus": meta["privacy"], "selfDeclaredMadeForKids": current.get("selfDeclaredMadeForKids", False),
                       **({"containsSyntheticMedia": True} if "containsSyntheticMedia" in current else {})}}
    _, updated = _api("PUT", f"{API}/videos?" + urlencode({"part": "snippet,status"}), body=body, home=home)
    actual = (updated.get("status") or {}).get("privacyStatus") or meta["privacy"]
    _set(project, privacy=actual, publication_error=None, updated=time.strftime("%Y-%m-%dT%H:%M:%S"))


def update(project, *, home=None, meta=None) -> dict:
    """Apply the edited upload draft and send its Korean subtitle track."""
    with Project(project.root).locked():
        _require_uploaded_revision(project)
        if meta is not None:
            save_draft(project, meta)
        return _update(project, home=home)


def _update(project, *, home, wait_for_caption=False) -> dict:
    video_id = upload_state(project).get("video_id")
    if not video_id:
        raise ProjectError("아직 올리지 않은 영상입니다.")
    if not status(home)["can_edit"]:
        raise ProjectError("영상 수정 권한이 없습니다. 업로드 페이지에서 '수정 권한 받기'로 채널을 다시 연결해 주세요.")
    inputs = _seo_inputs(project)
    meta = save_draft(project, prepare_metadata(project, draft(project), inputs=inputs))
    try:
        _caption_upload(project, video_id, inputs[2]["caption"], home, required=meta["privacy"] != "private",
                        pauses=(3, 6, 12, 18) if wait_for_caption else (3, 3))
        _update_video(project, video_id, meta, home)
    except ProjectError as exc:
        _set(project, publication_error=str(exc))
        raise
    return upload_state(project)


def _require_uploaded_revision(project):
    if upload_state(project, check_revision=True).get("revision"):
        raise ProjectError("새로 렌더한 수정본이 있습니다. 업로드 화면에서 수정본을 새 영상으로 올려 주세요.")


def make_public(project, *, home=None, log=print) -> dict:
    """텔레그램 승인: 아직 안 올렸으면 공개로 올리고, 올렸으면 공개로 바꿉니다. YouTube가 실제로 공개했는지 확인해 돌려줍니다."""
    with Project(project.root).locked():
        return _make_public(project, home=home, log=log)


def _make_public(project, *, home, log):
    _require_uploaded_revision(project)
    meta = draft(project)
    save_draft(project, {**meta, "privacy": "public"})
    state = upload_state(project)
    if state.get("status") == "done" and state.get("video_id"):
        _update(project, home=home, wait_for_caption=True)
    else:
        _upload(project, home=home, log=log)
    state = upload_state(project)
    _, found = _api("GET", f"{API}/videos?" + urlencode({"part": "status", "id": state["video_id"]}), home=home)
    rows = found.get("items") or []
    actual = rows[0]["status"].get("privacyStatus") if rows else None
    _set(project, privacy=actual or state.get("privacy"))
    return {**upload_state(project), "actual_privacy": actual}
