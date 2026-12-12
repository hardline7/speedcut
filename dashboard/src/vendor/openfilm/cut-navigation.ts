/*! OpenFilm contributors, MIT. plugins/cut/src/lib/timeline-nav.ts @ a097e440f3c1b34f89f63887a2bdb095526eca80. */
type TimelineTrack = { locked?: boolean; hidden?: boolean; blocks: readonly { startMs: number; endMs: number; loc: boolean }[] };

export function cutPoints(tracks: readonly TimelineTrack[]): number[] {
  const out = new Set<number>();
  for (const tr of tracks) {
    if (tr.locked || tr.hidden) continue;
    for (const b of tr.blocks) {
      if (!b.loc) continue;
      out.add(Math.round(b.startMs));
      out.add(Math.round(b.endMs));
    }
  }
  return [...out].sort((a, b) => a - b);
}

/** The next cut after `nowMs` (`dir` 1), or the one before it (-1); null when there is none that way. */
export function nextCut(points: readonly number[], nowMs: number, dir: 1 | -1): number | null {
  /* within a millisecond is where the playhead already is */
  if (dir > 0) return points.find((p) => p > nowMs + 1) ?? null;
  for (let i = points.length - 1; i >= 0; i--) if (points[i]! < nowMs - 1) return points[i]!;
  return null;
}
