// The marks as a drawing, for surfaces with `Svg`. A font can draw the filled and the
// outline circle at different heights. Here both share one center and one outer radius.

import type { Mark } from './status-model'

const CELL_WIDTH = 8
const HEIGHT = 16
const RADIUS = 3.5
const STROKE = 1

// An image cannot read the theme colors, so these are mid tones for light and dark.
const PAINT: Record<Mark, string> = {
  done: 'fill="#3fa35b"',
  current: 'fill="#d9a21b"',
  failed: 'fill="#d9534f"',
  waiting: `fill="none" stroke="#8a8a8a" stroke-width="${STROKE}"`,
}

function circle(mark: Mark, cell: number): string {
  // A stroke is centered on its path, so the outline path is half a stroke smaller.
  const radius = mark === 'waiting' ? RADIUS - STROKE / 2 : RADIUS
  const center = cell * CELL_WIDTH + CELL_WIDTH / 2
  return `<circle cx="${center}" cy="${HEIGHT / 2}" r="${radius}" ${PAINT[mark]}/>`
}

/** One circle for each mark, left to right, one character cell each. */
export function marksSvg(marks: readonly Mark[]): string {
  const width = marks.length * CELL_WIDTH
  const size = `width="${width}" height="${HEIGHT}" viewBox="0 0 ${width} ${HEIGHT}"`
  return `<svg xmlns="http://www.w3.org/2000/svg" ${size}>${marks.map(circle).join('')}</svg>`
}
