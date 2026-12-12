"""Build the synthetic P1 test media from the bundled SpeedCut trailer using FFmpeg."""

from pathlib import Path
from tempfile import TemporaryDirectory
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from speedcut import audio
from speedcut.media import ffmpeg
from speedcut.project import ENGINE, FONTS, ProjectError, json_text

RATE = audio.RATE

TRAILER = ENGINE / "docs/media/speedcut.mp4"
# Seconds in the public trailer. Repeat one take and add gaps for the cut detector.
TAKES = (
    (0.03, 2.45, 0.40),
    (2.49, 5.99, 0.58),
    (6.00, 9.16, 2.20),
    (9.17, 12.63, 0.96),
    (12.65, 14.48, 0.38),
    (14.49, 16.68, 0.32),
    (6.00, 9.16, 0.32),
    (16.70, 19.40, 1.10),
    (32.90, 35.91, 0.31),
    (35.94, 38.46, 0.25),
)


def _pcm(work: Path) -> Path:
    decoded = work / "trailer.wav"
    ffmpeg("-i", TRAILER, "-vn", "-ac", 1, "-ar", RATE, "-c:a", "pcm_s16le", decoded)
    with wave.open(str(decoded)) as stream:
        track = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
    blocks = [np.zeros(round(RATE * 1.35), dtype=np.int16)]
    fade = np.linspace(0, 1, round(RATE * 0.018))
    for start, end, silence in TAKES:
        part = track[round(start * RATE):round(end * RATE)].copy()
        part[:len(fade)] = part[:len(fade)] * fade
        part[-len(fade):] = part[-len(fade):] * fade[::-1]
        blocks.extend((part, np.zeros(round(silence * RATE), dtype=np.int16)))
    blocks.append(np.zeros(round(1.6 * RATE), dtype=np.int16))
    mix = np.concatenate(blocks)
    random = np.random.default_rng(26)
    for instant in (0.66, len(mix) / RATE - 0.85):
        start = round(RATE * instant)
        samples = np.arange(round(RATE * 0.095))
        pulse = random.uniform(-1, 1, len(samples)) * np.exp(-samples / (0.016 * RATE))
        mix[start:start + len(pulse)] = np.rint(pulse * 29_000).astype(np.int16)
    source = work / "test-voice.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        stream.writeframes(mix.astype("<i2").tobytes())
    return source


def generate(output: Path) -> None:
    if not TRAILER.is_file():
        raise ProjectError("시험에 필요한 docs/media/speedcut.mp4가 없습니다. 저장소 전체를 받아 주세요.")
    output.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output) as temporary:
        work = Path(temporary)
        voice = _pcm(work)
        with wave.open(str(voice)) as stream:
            seconds = stream.getnframes() / RATE
        card = Image.new("RGBA", (640, 360))
        draw = ImageDraw.Draw(card)
        draw.rounded_rectangle((360, 32, 620, 100), 8, fill="#11141d", outline="#f5b82e", width=2)
        font = ImageFont.truetype(str(FONTS / "Pretendard-SemiBold.otf"), 22)
        draw.text((488, 66), "demo@example.test", anchor="mm", font=font, fill="white")
        overlay = work / "fixture-email.png"
        card.save(overlay)
        codec = ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "28", "-preset", "veryfast",
                 "-g", "60", "-threads:v", "4", "-c:a", "aac", "-b:a", "96k")
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30",
               "-loop", "1", "-framerate", 30, "-i", overlay, "-i", voice,
               "-filter_complex", "[0:v][1:v]overlay=0:0:enable='between(t,5,12)'[v]",
               "-map", "[v]", "-map", "2:a:0", "-t", f"{seconds:.6f}", *codec, output / "screen.mp4")
        for filename, clock, delay in (("facecam.mp4", 48_072, 380), ("external_audio.m4a", 47_880, 210)):
            transform = f"asetrate={clock},aresample=48000,adelay={delay}:all=1"
            if filename.endswith(".mp4"):
                duration = seconds * RATE / clock + delay / 1000
                ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30",
                       "-i", voice, "-map", "0:v:0", "-map", "1:a:0", "-vf", "hue=h=110",
                       "-af", transform, "-t", f"{duration:.6f}", *codec, output / filename)
            else:
                ffmpeg("-i", voice, "-af", transform, "-c:a", "aac", "-b:a", "96k", output / filename)
        (output / "source.json").write_text(json_text({
            "synthetic": True, "audio_source": "docs/media/speedcut.mp4", "duration_sec": seconds, "claps_sec": [0.66, seconds - 0.85],
            "facecam": {"clock_hz": 48_072, "delay_ms": 380},
            "external_audio": {"clock_hz": 47_880, "delay_ms": 210},
            "fake_email": "demo@example.test",
        }), encoding="utf-8")
        (output / "script.txt").write_text("먼저 경쟁 채널에서 반응이 터진 영상을 찾아요." + "\n", encoding="utf-8")
