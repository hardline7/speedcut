"""Offline Korean speech recognition with word timestamps."""

from dataclasses import asdict, dataclass
from math import isfinite
import os
from pathlib import Path

from speedcut.core.profile import measured, span
from speedcut.project import LOCAL, ProjectError, data_hash


@dataclass(frozen=True)
class Word:
    w: str
    start: float
    end: float
    prob: float = 1.0

    def shifted(self, offset: float) -> "Word":
        return Word(self.w, self.start + offset, self.end + offset, self.prob)


@dataclass(frozen=True)
class Transcript:
    words: list[Word]
    segments: list[dict]

    def as_json(self) -> dict:
        return {"words": [asdict(word) for word in self.words], "segments": self.segments}

    @classmethod
    def from_json(cls, data: dict) -> "Transcript":
        return cls([Word(**word) for word in data["words"]], data["segments"])


class Recognizer:
    def __init__(self, model: str = "large-v3", hint: str | None = None):
        models = Path(os.environ.get("SPEEDCUT_MODELS", LOCAL / "models")).expanduser()
        local_directory = models / Path(model).expanduser()
        self.model_name = str(local_directory.resolve()) if local_directory.is_dir() else model
        self.hint = hint
        self.model = None
        self.load_error: str | None = None

    @property
    def fingerprint(self) -> str:
        directory = Path(self.model_name)
        identity = [self.model_name, self.hint]
        if directory.is_dir():
            identity.extend(
                (file.name, file.stat().st_size, file.stat().st_mtime_ns)
                for file in sorted(directory.iterdir()) if file.is_file()
            )
        return data_hash(identity)

    @measured("stt", "transcribe")
    def transcribe(self, path: Path, *, vad: bool = False) -> Transcript:
        if self.load_error:
            raise ProjectError(self.load_error)
        if self.model is None:
            try:
                with span("model", "Whisper load"):
                    from faster_whisper import WhisperModel

                    self.model = WhisperModel(
                        self.model_name, device="cpu", compute_type="int8",
                        cpu_threads=min(6, os.cpu_count() or 1), local_files_only=True,
                    )
            except (OSError, ValueError, RuntimeError, ImportError) as exc:
                self.load_error = f"로컬 STT 모델을 사용할 수 없습니다. {self.model_name}"
                raise ProjectError(self.load_error) from exc
        try:
            spans, _ = self.model.transcribe(
                str(path), language="ko", word_timestamps=True, initial_prompt=self.hint,
                temperature=0, condition_on_previous_text=False, vad_filter=vad,
                vad_parameters={"min_silence_duration_ms": 450, "speech_pad_ms": 140} if vad else None,
            )
            result = Transcript([], [])
            for segment in spans:
                result.segments.append({
                    "start": segment.start, "end": segment.end, "text": segment.text.strip(),
                })
                result.words.extend(
                    Word(word.word, word.start, word.end, word.probability)
                    for word in segment.words or ()
                )
        except (OSError, ValueError, RuntimeError) as exc:
            raise ProjectError(f"STT 실패. {path.name}: {exc}") from exc
        if not result.segments:
            raise ProjectError(f"STT가 발화를 찾지 못했습니다. {path.name}")
        return result


def timestamp_errors(transcript: Transcript, duration: float) -> list[dict]:
    errors = []
    previous = 0.0
    for word in transcript.words:
        start, end = word.start, word.end
        valid = all(isinstance(t, (int, float)) and isfinite(t) for t in (start, end))
        if not valid or not word.w.strip() or not (previous - 0.001 <= start <= end <= duration + 0.06):
            timecode = start if valid else previous
            errors.append({"timecode": timecode, "word": word.w, "reason": "단어 시각 역전·누락"})
        if valid:
            previous = max(previous, end)
    for segment in transcript.segments:
        if segment["text"] and not any(
            word.start is not None and word.end is not None
            and word.start <= segment["end"] and word.end >= segment["start"]
            for word in transcript.words
        ):
            errors.append({"timecode": segment["start"], "reason": "구간에 단어 시각 없음"})
    return errors
