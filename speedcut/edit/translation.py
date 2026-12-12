"""Claude cue translations, lexical QA, and opt-in local model fallback."""

from collections import Counter
from dataclasses import replace
from math import isfinite
import re
import unicodedata
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

from speedcut.core.profile import measured
from speedcut.edit.editorial import normalized
from speedcut.project import ProjectError, file_hash, speedcut_home
from speedcut.subs import Cue

MODELS = {
    "ko_en": "6da8f3db6ca40f42b1875570a1c06856f6e17c7ef62845d85de217ba548c1471",
}
FILES = ("sentencepiece.model", "model/model.bin", "model/shared_vocabulary.txt", "README.md")


def model_root() -> Path:
    return speedcut_home() / "user_memory/models/edit_translation"


def available(pair: str) -> bool:
    return all((model_root() / pair / name).is_file() for name in FILES)


def install(source: Path | None = None) -> None:
    root = model_root()
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as directory:
        scratch = Path(directory)
        for pair, digest in MODELS.items():
            if available(pair):
                continue
            archive = source / f"{pair}.argosmodel" if source else scratch / f"{pair}.argosmodel"
            if not source:
                url = f"https://argos-net.com/v1/translate-{pair}-1_1.argosmodel"
                with urlopen(Request(url, headers={"User-Agent": "SpeedCut/0.1 (local translation installer)"}), timeout=90) as response, archive.open("wb") as output:
                    copyfileobj(response, output)
            if not archive.is_file() or file_hash(archive) != digest:
                raise ProjectError(f"{pair} 번역 모델의 SHA-256을 확인해 주세요.")
            with ZipFile(archive) as model:
                for name in FILES:
                    member = f"{pair}/{name}"
                    output = scratch / member
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with model.open(member) as data, output.open("wb") as target:
                        copyfileobj(data, target)
            (scratch / pair).replace(root / pair)


def fingerprint() -> list:
    return [(pair, (model_root() / pair / "model/model.bin").stat().st_mtime_ns)
            if available(pair) else (pair, None) for pair in MODELS]


def _translate(texts: list[str], pair: str) -> list[str]:
    import ctranslate2
    import sentencepiece

    root = model_root() / pair
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(root / "sentencepiece.model"))
    model = ctranslate2.Translator(str(root / "model"), device="cpu", compute_type="int8", intra_threads=4)
    tokens = tokenizer.encode(texts, out_type=str)
    result = model.translate_batch(tokens, beam_size=3, max_batch_size=16, max_decoding_length=96)
    return [" ".join(tokenizer.decode(row.hypotheses[0]).split()) for row in result]


LANGUAGES = ("en", "ja")
LANG_FILES = {lang: f"cues_{lang}.json" for lang in LANGUAGES}

NOTICE = {
    "url": (r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|co\.jp|kr)\b",
            r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|co\.jp|kr)\b"),
    "cookie": (r"\bcookies?\b|クッキー", r"쿠키|\bcookies?\b"),
    "copyright": (r"copyright|all rights reserved|著作権|無断転載|©", r"저작권|무단 전재|판권|copyright|©"),
    "website_notice": (r"privacy policy|terms (?:of (?:use|service))|website (?:uses|to provide)|"
                       r"(?:本|当|この)ウェブサイト|プライバシーポリシー|利用規約",
                       r"개인정보 처리방침|이용 약관|웹사이트|웹 사이트|홈페이지"),
}
TERMS = {"가편집": {"en": r"\brough[ -]cut\b|\brough edit\b", "ja": r"仮編集|ラフ編集"}}


KO_COUNT = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7,
            "여덟": 8, "아홉": 9, "열": 10}
EN_COUNT = dict(zip(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"),
                    range(1, 11), strict=True)) | {"both": 2}
JA_COUNT = dict(zip("一二三四五六七八九十", range(1, 11), strict=True))


def _numbers(text: str, language: str) -> Counter:
    clean = unicodedata.normalize("NFKC", text).casefold()
    found = Counter(number.replace(",", "") for number in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", clean))
    if language == "ko":
        words = re.findall(r"(?<![가-힣])(" + "|".join(KO_COUNT) +
                           r")\s*(?=개|명|장|번|초|분|시간|일|파일|영상|트랙|단계|가지|쪽)", clean)
        found.update(str(KO_COUNT[word]) for word in words)
    elif language == "ja":
        words = re.findall(r"(?<!もう)([一二三四五六七八九十])(?=つ|件|枚|回|人|個|秒|分|本|段階)", clean)
        found.update(str(JA_COUNT[word]) for word in words)
    else:
        words = re.findall(r"\b(" + "|".join(EN_COUNT) +
                           r")(?=[ -]+(?:files?|clips?|tracks?|seconds?|minutes?|steps?|times?|items?|copies|people|frames?)\b)", clean)
        found.update(str(EN_COUNT[word]) for word in words)
    return found


def clock_matches(raw: dict, source: dict) -> bool:
    for field in ("start", "end"):
        value = raw.get(field)
        if type(value) not in (int, float) or not isfinite(value) or abs(value - source[field]) >= .0005:
            return False
    return type(raw.get("id")) is int and raw["id"] == source["id"]


def validate(source: list[dict], files: dict[str, dict], expected_hash: str) -> list[dict]:
    failures = []
    for language, doc in files.items():
        if (doc.get("source_hash") != expected_hash or doc.get("source_language") != "ko"
                or doc.get("language") != language):
            failures.append({"language": language, "reason": "source_hash_or_language"})
            continue
        rows = doc.get("cues")
        if not isinstance(rows, list) or len(rows) != len(source):
            failures.append({"language": language, "reason": "cue_count"})
            continue
        seen = {}
        for raw, original in zip(rows, source, strict=True):
            meta = {"language": language, "id": original["id"], "timecode": original["start"]}
            if not isinstance(raw, dict) or not clock_matches(raw, original):
                failures.append({**meta, "reason": "cue_id_or_timecode"})
                continue
            text = raw.get("text")
            if not isinstance(text, str) or not text.strip() or "\n" in text or "\r" in text or "-->" in text:
                failures.append({**meta, "reason": "cue_text"})
                continue
            before = unicodedata.normalize("NFKC", original["text"])
            after = unicodedata.normalize("NFKC", text)
            ratio = len("".join(after.split())) / max(1, len("".join(before.split())))
            if not .3 <= ratio <= 3:
                failures.append({**meta, "reason": "length_ratio", "ratio": round(ratio, 3)})
            if _numbers(before, "ko") != _numbers(after, language):
                failures.append({**meta, "reason": "number_mismatch"})
            current, translated = normalized(before), normalized(after)
            if translated in seen and seen[translated] != current:
                failures.append({**meta, "reason": "duplicate_translation"})
            seen[translated] = current
            for label, (target, allowed) in NOTICE.items():
                if re.search(target, after, re.I) and not re.search(allowed, before, re.I):
                    failures.append({**meta, "reason": label})
            for term, equivalents in TERMS.items():
                if term in before and not re.search(equivalents[language], after, re.I):
                    failures.append({**meta, "reason": "glossary", "term": term})
    return failures


def direct_model() -> Path:
    return model_root() / "m2m100"


def fallback_available(language: str) -> bool:
    return (language == "en" and available("ko_en")) or all(
        (direct_model() / filename).is_file() for filename in ("model.bin", "sentencepiece.bpe.model")
    )


@measured("model", "machine translation load and inference")
def fallback(texts: list[str], language: str) -> list[str]:
    if not texts:
        return []
    if language == "en" and available("ko_en"):
        return _translate(texts, "ko_en")

    import ctranslate2
    import sentencepiece

    root = direct_model()
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(root / "sentencepiece.bpe.model"))
    translator = ctranslate2.Translator(str(root), device="cpu", compute_type="int8", intra_threads=4)
    korean = [["__ko__", *tokens, "</s>"] for tokens in tokenizer.encode(texts, out_type=str)]
    prefix = f"__{language}__"
    output = translator.translate_batch(korean, target_prefix=[[prefix] for _ in korean],
                                        beam_size=3, max_batch_size=16, max_decoding_length=96)
    return [" ".join(tokenizer.decode([token for token in row.hypotheses[0] if token != prefix]).split())
            for row in output]


def fallback_fingerprint() -> list:
    model = direct_model()
    return [*fingerprint(), *[(name, (model / name).stat().st_mtime_ns) for name in
                             ("model.bin", "sentencepiece.bpe.model") if (model / name).is_file()]]


def aligned(cues: list[Cue], authored: dict) -> list[Cue]:
    return [replace(cue, text=item["text"]) for cue, item in zip(cues, authored["cues"], strict=True)]
