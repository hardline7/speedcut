"""Project speech time onto deterministic frame-aligned visual beats."""
from dataclasses import asdict, dataclass
from itertools import accumulate
from math import ceil

from speedcut.project import MediaInput, ProjectError, Scene
from speedcut.stt import Word
from speedcut.subs import align_spoken
from speedcut.timeline import Span

MAX_BEAT_SECONDS = 2.0


@dataclass(frozen=True)
class Slice:
    frame: int
    end_frame: int
    text: str
    template: str
    data: dict
    emphasis: str | None
    media: MediaInput | None

    def log(self, fps: int) -> dict:
        return {**asdict(self), "media": self.media.model_dump() if self.media else None,
                "start": round(self.frame / fps, 6), "end": round(self.end_frame / fps, 6)}


def plan(scene: Scene, recognized: list[Word], speech: Span, count: int, fps: int) -> list[Slice]:
    words = align_spoken(scene.narration, speech, recognized)
    source = sorted({round(word.start * fps) for word in recognized
                     if 0 < round(word.start * fps) < count})
    clock = source or [round(word.start * fps) for word in words if 0 < round(word.start * fps) < count]
    punctuation = {round(words[i].start * fps) for i in range(1, len(words))
                   if words[i - 1].w.rstrip().endswith((".", ",", "!", "?", ";", "。", "？", "！"))}
    base = scene.data if isinstance(scene.data, dict) else scene.data.model_dump()
    directions = scene.beats
    if len(directions) > count:
        raise ProjectError(f"{scene.id}에 프레임 수보다 많은 비트가 있습니다.")
    anchors = [0]
    if directions:
        weights = [len(beat.text.split()) for beat in directions]
        authored = align_spoken(" ".join(beat.text for beat in directions), speech, recognized)
        for index, words_before in enumerate(list(accumulate(weights))[:-1]):
            left = anchors[-1] + 1
            right = count - (len(directions) - index - 1)
            if right < left:
                break
            target = round(authored[words_before].start * fps)
            targets = [frame for frame in clock if left <= frame <= right]
            anchors.append(min(targets, key=lambda frame: abs(frame - target), default=min(right, max(left, target))))
    anchors.append(count)
    result = []
    limit = max(1, int(MAX_BEAT_SECONDS * fps))
    min_punct = max(1, ceil(fps * .65))
    for i, (start, finish) in enumerate(zip(anchors, anchors[1:])):
        direction = directions[i] if directions else None
        while start < finish:
            edge = min(start + limit, finish)
            if edge < finish:
                eligible = [t for t in clock if start + min_punct <= t <= edge]
                edge = max((t for t in eligible if t in punctuation), default=max(eligible, default=edge))
            template = direction.template if direction and direction.template else scene.template
            payload = {**base, **direction.data} if direction and template == scene.template else (
                direction.data if direction else base)
            media = (direction.media if direction else None) or scene.media
            display = scene.caption or ""
            for field in ("headline", "title", "line", "word", "value", "caption_box", "text"):
                if isinstance(payload.get(field), (str, int, float)):
                    display = str(payload[field])
                    break
            emphasis = direction.emphasis if direction and direction.emphasis and direction.emphasis in display else None
            result.append(Slice(start, edge, display, template, payload, emphasis, media))
            start = edge
    return result
