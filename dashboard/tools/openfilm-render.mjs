import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [packagePath, folder, final, metadata, format] = process.argv.slice(2);
const source = name => pathToFileURL(join(packagePath, name));
const { readFilmFile } = await import(source('plugins/film/lib/film-doc.mjs'));
const { readVtt, cuePlain } = await import(source('src/webvtt.mjs'));
const { open } = await import(source('plugins/film/lib/shared.mjs'));
const { render } = await import(source('plugins/film/lib/render.mjs'));
const { doc, problems } = readFilmFile(readFileSync(join(folder, 'film.html'), 'utf8'));
if (problems.length) throw new Error(problems.join('\n'));
if (doc.stage.w * doc.stage.h > 4096 * 2160) throw new Error('영상 화면 크기가 너무 큽니다.');
const opened = await open(folder);
let duration;
try {
  duration = opened.film.meta.duration;
  if (!Number.isFinite(duration)) throw new Error('편집한 영상 길이를 확인할 수 없습니다.');
  if (duration < 0.3) throw new Error('최종 영상은 0.3초 이상이어야 합니다.');
  if (format !== 'long' && duration > 180) throw new Error('최종 쇼츠는 0.3초 이상, 180초 이하여야 합니다.');
} finally {
  await opened.close();
}
const audible = (track, clip) => !track.muted && !track.hidden && !clip.disabled && clip.volume !== 0;
const voices = doc.tracks.flatMap(track => track.clips.filter(clip => /^assets\/voice-\d+\.wav/.test(clip.src))
  .map(clip => audible(track, clip)));
const music = doc.tracks.some(track => track.clips.some(clip => /^assets\/bgm\.m4a/.test(clip.src) && audible(track, clip)));
const shots = doc.tracks.filter(track => !track.hidden)
  .flatMap(track => track.clips.filter(clip => !clip.disabled && /^assets\/[\w-]+\.(?:mp4|webm)$/.test(clip.src)))
  .map(clip => ({ asset: clip.src.slice(7, clip.src.lastIndexOf('.')), at: clip.at ?? 0,
    speed: clip.speed ?? 1, reverse: !!clip.reverse, source_start: clip.time?.[0] ?? 0, source_end: clip.time?.[1] ?? null }));
const captions = doc.tracks.filter(track => !track.hidden && track.captions?.src === 'captions.vtt')
  .flatMap(() => existsSync(join(folder, 'captions.vtt')) ? readVtt(readFileSync(join(folder, 'captions.vtt'), 'utf8')).cues : [])
  .filter(cue => cue.start < duration)
  .map(cue => ({ start_frame: Math.round(cue.start * 30), end_frame: Math.round(Math.min(duration, cue.end) * 30),
    caption: cuePlain(cue.text) }))
  .filter(cue => cue.end_frame > cue.start_frame);
await render([folder], { out: final, fps: 30, workers: 2 });
writeFileSync(metadata, JSON.stringify({ captions, music, shots, narrationMuted: !voices.some(Boolean) }));
