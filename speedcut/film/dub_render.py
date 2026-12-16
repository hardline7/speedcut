"""Render the same frame-indexed edit list at preview and delivery resolution."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from speedcut.film import script_footage
from speedcut.film.dub_plan import FPS
from speedcut.media import ffmpeg, probe, VIDEO_CODEC
from speedcut.project import FONTS, ProjectError, atomic_text, data_hash


def subtitles(cues, frames):
    from speedcut.film.pipeline import _srt

    return _srt([{"start": cue["start"]/FPS, "end": (cues[i+1]["start"] if i+1 < len(cues) else frames)/FPS,
                  "text": cue["text"]} for i, cue in enumerate(cues)])


def render(project, clips, plan, target, preview, log, *, director=None):
    width, height = (768, 432) if preview else (1920, 1080)
    cache = project.work / "dub-cuts"
    project.mkdir(cache)
    sources = {c["id"]: project.root / "film" / "clips" / c["file"] for c in clips}
    with TemporaryDirectory(dir=cache) as scratch:
        folder = Path(scratch)
        cuts = []
        for index, shot in enumerate(plan["shots"], 1):
            length = shot["length"]
            text = plan["cues"][shot["line"]]["text"] if shot["clip"] == "graphic" else None
            if text is None:
                source = sources[shot["clip"]]
            elif director:
                source = director.folder / director.clip(shot["line"], length)["file"]
            else:
                source = cache / script_footage.offline_clip(cache, text, length)["file"]
            key = data_hash(["cut-v2", width, shot["clip"], shot["offset"], length,
                             source.name if text is not None and director else text, plan["fade"]])
            cut = cache / (key + ".mp4")
            cuts.append(f"file '{cut.name}'\nduration {length/FPS:.9f}\n")
            if cut.exists():
                continue
            log(f"장면 편집 · {index} / {len(plan['shots'])}")
            # Local text diagrams need a separate subtitle lane. Illustrated scenes fill the frame.
            inset = text is not None and not director
            w, h = (width*3//4, height*3//4) if inset else (width, height)
            top = "(oh-ih)/6" if inset else "(oh-ih)/2"
            vf = (f"setpts=PTS-STARTPTS,fps={FPS},scale={w}:{h}:force_original_aspect_ratio=decrease:"
                  f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:{top}:color=0x10192c,setsar=1,format=yuv420p,"
                  "tpad=stop_mode=clone:stop_duration=0.1")
            if plan["fade"] and length >= FPS:
                vf += f",fade=in:0:4,fade=out:{length-4}:4"
            tmp = folder / "part.mp4"
            ffmpeg("-ss", shot["offset"]/FPS, "-protocol_whitelist", "file,pipe", "-threads", 2, "-i", source,
                   "-map", "0:V:0", "-an", "-vf", vf, "-frames:v", length, *VIDEO_CODEC, tmp)
            if int(probe(tmp)["streams"][0].get("nb_frames", 0)) != length:
                raise ProjectError(f"{index}번째 장면에 영상이 부족합니다. 시작 위치를 앞당겨 주세요.")
            tmp.replace(cut)
        log("더빙과 자막 합성 중")
        listing = cache / "cuts.txt"
        atomic_text(listing, "".join(cuts))
        # Keep user-controlled strings out of the filter graph and concat list.
        cues = [{**c, "text": c["text"].translate(str.maketrans("<>{}\\", "＜＞｛｝＼"))} for c in plan["cues"]]
        atomic_text(folder / "captions.srt", subtitles(cues, plan["frames"]))
        fonts = folder / "fonts"
        fonts.mkdir()
        shutil.copyfile(FONTS / "NanumBarunGothic.ttf", fonts / "NanumBarunGothic.ttf")
        inputs = ["-f", "concat", "-safe", 1, "-i", listing, "-i", project.work / "dub.wav"]
        audio = ["-map", "1:a:0"]
        if plan["music"] and plan["volume"]:
            inputs += ["-stream_loop", -1, "-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,mp3,wav,flac,aac,ogg", "-i", project.work / plan["music"]]
            audio = ["-filter_complex", f"[2:a]volume={plan['volume']/100}[m];[1:a][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.96:latency=1[a]", "-map", "[a]"]
        vf = ("subtitles=captions.srt:fontsdir=fonts:force_style='Fontname=NanumBarunGothic,"
              "Fontsize=15,Outline=1,Shadow=0,MarginV=17,MarginL=24,MarginR=24,Alignment=2'")
        result = folder / "movie.mp4"
        ffmpeg(*inputs, "-map", "0:v:0", *audio, "-vf", vf, *VIDEO_CODEC, "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", result, cwd=folder)
        streams = probe(result)["streams"]
        if (len(streams) != 2 or int(streams[0]["nb_frames"]) != plan["frames"]
                or abs(float(streams[1]["duration"]) - plan["frames"]/FPS) > .08):
            raise ProjectError("완성 영상과 더빙 길이가 맞지 않습니다. 원본 파일을 확인해 주세요.")
        result.replace(target)
