/*! OpenFilm contributors, MIT. plugins/film/src/lib/timeline-drag.ts @ a097e440f3c1b34f89f63887a2bdb095526eca80. */
/** Past this many pixels a press is a drag; under it, a click. */
export const DRAG_THRESHOLD_PX = 5;

/**
 * Whether a press `dx`, `dy` px along has become a drag. A move lifts past the threshold in either direction (up to
 * another row), so a click on a clip is a click; a trimmed edge follows at once.
 */
export function dragLifted(mode: DragMode, dx: number, dy: number): boolean {
  if (mode === 'move') return Math.abs(dx) >= DRAG_THRESHOLD_PX || Math.abs(dy) >= DRAG_THRESHOLD_PX;
  return Math.abs(dx) >= 1;
}

/** Snap reach, in screen pixels (converted to ms with the current zoom). */
export const SNAP_THRESHOLD_PX = 8;

/** The shortest a clip can be. A zero-length clip cannot be seen, and usually means a negative number got written. */
export const MIN_BLOCK_MS = 100;

export interface SnapTarget {
  ms: number;
  /** What it snapped to. Snapping to the playhead draws no guide: the playhead is already there. */
  kind: 'playhead' | 'edge' | 'zero' | 'marker';
}

/** Snap a time to the nearest target within reach. Without a target in reach it comes back as is. */
export function snapMs(
  ms: number,
  targets: readonly SnapTarget[],
  pxPerMs: number,
): { ms: number; target: SnapTarget | null } {
  if (!(pxPerMs > 0)) return { ms, target: null };
  const withinMs = SNAP_THRESHOLD_PX / pxPerMs;
  let best: SnapTarget | null = null;
  let bestDist = Infinity;
  for (const t of targets) {
    const dist = Math.abs(ms - t.ms);
    if (dist <= withinMs && dist < bestDist) {
      bestDist = dist;
      best = t;
    }
  }
  return best ? { ms: best.ms, target: best } : { ms, target: null };
}

export interface Block {
  id: string;
  startMs: number;
  endMs: number;
}

/**
 * Who moves along when a clip of a selection is dragged: the others of the selection (not the dragged clip itself).
 * A clip outside the selection is a new single selection and moves alone.
 */
export function dragCompanions(id: string, selected: readonly string[]): string[] {
  if (!selected.includes(id)) return [];
  return selected.filter((one) => one !== id);
}

/**
 * Where a drag can snap to: zero, the playhead, the edges of every clip not moving, and the markers (`markersMs`).
 *
 * The moving clips are left out (a clip would stick to its own edge; a group would pull itself apart). `edgeMs` is
 * where the dragged edge is now, given for trims: a target sitting exactly there is left out too, or clips placed end
 * to end would hold the edge in place within the snap reach and then jump.
 *
 * Word cues are not targets: five or six words a second are closer together than the snap reach, so everything would
 * snap somewhere — and a few ms off a neighbor's edge, which looks flush but overlaps and opens a new track. The cues
 * are still drawn on the clip.
 */
export function snapTargetsFor(
  blocks: readonly Block[],
  except: string | readonly string[] | null,
  playheadMs: number,
  edgeMs?: number,
  markersMs: readonly number[] = [],
): SnapTarget[] {
  const skip = new Set(Array.isArray(except) ? except : except ? [except] : []);
  const out: SnapTarget[] = [{ ms: 0, kind: 'zero' }, { ms: playheadMs, kind: 'playhead' }, ...markersMs.map((ms) => ({ ms, kind: 'marker' as const }))];
  for (const b of blocks) {
    if (skip.has(b.id)) continue;
    out.push({ ms: b.startMs, kind: 'edge' }, { ms: b.endMs, kind: 'edge' });
  }
  return edgeMs == null ? out : out.filter((t) => Math.abs(t.ms - edgeMs) >= 1);
}
