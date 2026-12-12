/*! OpenFilm contributors, MIT. plugins/cut/src/lib/thumb-strips.ts @ a097e440f3c1b34f89f63887a2bdb095526eca80. */
/** A strip as loaded: its image's address, its grid, each picture's size, and each one's moment in the file (ms). */
export type ThumbStrip = { url: string; cols: number; rows: number; w: number; h: number; times: readonly number[] };

/** A picture of a strip, as a shot's address: the strip's image, and after the `#` where the picture is in it. */
export function stripCell(strip: ThumbStrip, i: number): string {
  return `${strip.url}#cell=${i},${strip.cols},${strip.rows},${strip.w},${strip.h}`;
}

/** The place a shot's address names in a strip's image; null for a picture of its own. */
export function parseStripCell(url: string): { src: string; col: number; row: number; cols: number; rows: number; w: number; h: number } | null {
  const at = url.lastIndexOf('#cell=');
  if (at < 0) return null;
  const [i, cols, rows, w, h] = url.slice(at + 6).split(',').map(Number);
  if (!(cols! > 0 && rows! > 0 && w! > 0 && h! > 0) || !(i! >= 0)) return null;
  return { src: url.slice(0, at), col: i! % cols!, row: Math.floor(i! / cols!), cols: cols!, rows: rows!, w: w!, h: h! };
}

/**
 * How a strip's picture fills a cell `width` × `height` px: the strip's image as the cell's background, sized and
 * placed so that this one picture covers the cell, cropped about its middle as a picture of its own is (object-fit:
 * cover).
 */
export function stripCellStyle(cell: NonNullable<ReturnType<typeof parseStripCell>>, width: number, height: number) {
  const k = Math.max(width / cell.w, height / cell.h);
  const x = cell.col * cell.w * k + (cell.w * k - width) / 2;
  const y = cell.row * cell.h * k + (cell.h * k - height) / 2;
  return {
    backgroundImage: `url(${JSON.stringify(cell.src)})`,
    backgroundRepeat: 'no-repeat',
    backgroundSize: `${cell.cols * cell.w * k}px ${cell.rows * cell.h * k}px`,
    backgroundPosition: `${-x}px ${-y}px`,
  } as const;
}
