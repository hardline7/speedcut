"""GEN delivery profiles, platform safe zones and measured retention checks."""
import re
from pathlib import Path

import numpy as np

from speedcut.media import ffmpeg
from speedcut.qa import Measurement

SAFE_ZONES = {"avoid_top_px": 220, "avoid_bottom_px": 420, "avoid_right_px": 160}
PERCEPTUAL_MINIMUM = 0.075


def layout_check(rows: list[dict], portrait: bool, size: tuple[int, int]) -> Measurement:
    if not rows:
        return Measurement(None, detail="코드 모션 템플릿 미사용")
    limit = {"main": 120, "hero": 280, "support": 56, "value": 72} if portrait else {
        "main": 96, "hero": 96, "support": 44, "value": 72,
    }
    floor = 44 if portrait else 36

    def statistics(key: str, fn=min):
        values = [row[key] for row in rows if row.get(key) is not None]
        return round(fn(values), 4) if values else None

    fonts = {key: min(sizes) for key in limit
             if (sizes := [row["fonts_px"][key] for row in rows if key in row.get("fonts_px", {})])}
    failures = []
    for row in rows:
        fault = [item["type"] for item in row.get("faults", [])]
        fault.extend(f"{role}_font_floor" for role, value in row.get("fonts_px", {}).items()
                     if value < limit.get(role, floor))
        if portrait and "content_width_ratio" in row:
            for name, threshold in (("content_width_ratio", .88), ("keycap_min_px", 180),
                                    ("bar_thickness_min_px", 90), ("image_area_ratio", .70)):
                if row.get(name) is not None and row[name] < threshold - .001:
                    fault.append(name)
            if row["empty_band_ratio"] > .25:
                fault.append("empty_band_ratio")
        if fault:
            failures.append({"scene": row.get("scene"), "timecode": row["timecode"], "faults": sorted(set(fault))})
    return Measurement(not failures, {
        "resolution": list(size), "samples": len(rows), "min_font_px": statistics("min_font_px"),
        "min_by_role_px": fonts, "min_content_width_ratio": statistics("content_width_ratio"),
        "max_empty_band_ratio": statistics("empty_band_ratio", max), "min_keycap_px": statistics("keycap_min_px"),
        "min_bar_px": statistics("bar_thickness_min_px"), "min_image_area_ratio": statistics("image_area_ratio"),
        "violations": failures,
    }, "렌더 크기로 정규화한 DOM 글자 크기, 세이프존과 가장 긴 빈 수직 띠", failures[0]["timecode"] if failures else None)


def key_continuity(rows: list[dict]) -> Measurement:
    seen: dict[str, set[str]] = {}
    failures = []
    transitions = 0
    for row in rows:
        scene = row["scene"]
        transitions += scene in seen
        expected = seen.setdefault(scene, set())
        snapshots = [set(row[field]) for field in ("entry_keys", "key_ids", "exit_keys")]
        missing = expected - set.intersection(*snapshots)
        if missing:
            failures.append({"scene": scene, "timecode": row["entry_timecode"], "keys": sorted(missing)})
        expected.update(*snapshots)
    return Measurement(not failures, {
        "transitions": transitions, "keys": sum(map(len, seen.values())), "violations": failures,
    }, "비트 첫 프레임·중간·끝 직전의 핵심 요소 가시성", failures[0]["timecode"] if failures else None)


def foreground_difference(before: np.ndarray, after: np.ndarray) -> float:
    """Use the union of visible DOM ink on a fixed neutral matte."""
    left, right = (frame.astype(np.float32) / 255 for frame in (before, after))
    alpha_l, alpha_r = left[..., 3], right[..., 3]
    mask = np.maximum(alpha_l, alpha_r) > .065
    if not mask.any():
        return 0.0
    delta = ((left[..., :3] - .125) * alpha_l[..., None] -
             (right[..., :3] - .125) * alpha_r[..., None])
    return round(float(np.abs(delta[mask]).mean()), 6)


def beat_changes(tracks: list[tuple[Path, int, int]], beats: list[dict], fps: int) -> Measurement:
    """Compare the actual rendered alpha tracks at beat boundaries and on the exported grid."""
    if not tracks:
        return Measurement(None, detail="사용자 HTML의 전경 레이어 분리 정보 없음")
    boundaries = []
    for left, right in zip(beats, beats[1:]):
        frame = round(right["start"] * fps)
        before = max(round(left["start"] * fps), frame - round(.30 * fps))
        after = min(round(right["end"] * fps) - 1, frame + round(.30 * fps))
        boundaries.append((before, after, frame, right["beat_id"], right["template"]))
    grid_frames = list(range(0, tracks[-1][2], 2 * fps))
    grid = [(left, right, right, None, None) for left, right in zip(grid_frames, grid_frames[1:])]
    if not (boundaries or grid):
        return Measurement(None, detail="비트 전환과 인접 그리드 프레임 없음")
    indices = {frame for before, after, *_ in boundaries + grid for frame in (before, after)}
    frames = {}
    sample = 144
    for path, start, end in tracks:
        local = sorted(frame - start for frame in indices if start <= frame < end)
        if not local:
            continue
        selections = "+".join(f"eq(n\\,{index})" for index in local)
        result = ffmpeg("-i", path, "-an", "-vf", f"select={selections},scale={sample}:{sample}:flags=area",
                        "-fps_mode", "passthrough", "-pix_fmt", "rgba", "-f", "rawvideo", "pipe:1")
        images = np.frombuffer(result.stdout, dtype=np.uint8).reshape((-1, sample, sample, 4))
        if len(images) != len(local):
            return Measurement(False, detail=f"전경 샘플이 일부 누락됐습니다. {path.name}")
        frames.update({start + index: image for index, image in zip(local, images)})

    def report(pairs):
        return [{"beat_id": key, "template": template, "timecode": stamp / fps,
                 "before_frame": before, "after_frame": after,
                 "mean_rgb_difference": foreground_difference(frames[before], frames[after])}
                for before, after, stamp, key, template in pairs]

    by_boundary, by_grid = report(boundaries), report(grid)
    worst = min(by_boundary + by_grid, key=lambda row: row["mean_rgb_difference"])
    return Measurement(worst["mean_rgb_difference"] >= PERCEPTUAL_MINIMUM, {
        "minimum": worst["mean_rgb_difference"], "threshold": PERCEPTUAL_MINIMUM,
        "boundary_minimum": min((r["mean_rgb_difference"] for r in by_boundary), default=None),
        "grid_minimum": min((r["mean_rgb_difference"] for r in by_grid), default=None),
        "below_threshold": sum(r["mean_rgb_difference"] < PERCEPTUAL_MINIMUM for r in by_boundary),
        "grid_below_threshold": sum(r["mean_rgb_difference"] < PERCEPTUAL_MINIMUM for r in by_grid),
        "boundaries": by_boundary, "grid": by_grid,
    }, "알파 전경 실프레임 · 비트 경계 ±0.30초 및 2초 간격 · RGB 평균 절대차 (0–1)", worst["timecode"])


def motion_check(rendered: Path, duration: float, beats: list[dict], limit: float) -> Measurement:
    result = ffmpeg(
        "-i", rendered, "-an", "-vf",
        "scale=216:-2,freezedetect=n=-48dB:d=0.14,select=gt(scene\\,0.11),showinfo",
        "-f", "null", "-", log="info",
    ).stderr.decode(errors="replace")
    changes = [float(match) for match in re.findall(r"n:\s*\d+\s+pts:\s*\d+\s+pts_time:([\d.]+)", result)]
    frozen = []
    start = None
    for kind, stamp in re.findall(r"lavfi\.freezedetect\.freeze_(start|end): ([\d.]+)", result):
        if kind == "start":
            start = float(stamp)
        elif start is not None:
            frozen.append((float(stamp) - start, start))
            start = None
    if start is not None:
        frozen.append((duration - start, start))
    still, at = max(frozen, default=(0, 0))
    longest = max((row["end"] - row["start"] for row in beats), default=0)
    values = {"maximum_still_sec": round(still, 3), "longest_beat_sec": round(longest, 3),
              "scene_detect_count": len(changes), "beat_count": len(beats), "threshold_sec": limit}
    return Measurement(still <= limit + 1e-6 and longest <= limit + 1e-6, values,
                       "자막 제외 렌더의 화면 변화와 비트 로그를 측정했습니다.", at)


def opening_check(document: dict) -> Measurement:
    first = document["first_transition_sec"]
    duration = document["duration_sec"]
    event = document["opening_text"] and document["opening_text_type"] == "EVENT"
    return Measurement(bool(event and .5 <= first <= 2 and 15 <= duration <= 60),
                       {"type": document["opening_text_type"], "duration_sec": duration,
                        "first_transition_sec": first},
                       "EVENT 첫 화면·0.5~2.0초 전환·15~60초 전체 길이를 확인합니다.")
