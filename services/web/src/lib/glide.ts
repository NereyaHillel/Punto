// How the bus's marker gets from one known place to the next: along its drawn line.
type Point = [number, number]; // [lat, lon]

/** Farther than this between two refreshes isn't a drive but a gap in the data: jump. */
const MAX_GLIDE_M = 3_000;
/** A way along the line this much longer than the straight one is the wrong street. */
const DETOUR = 3;
const DETOUR_SPARE_M = 100;

const M_PER_DEGREE = 111_320;
/** Metres east and north of `o`: flat is exact enough for a few kilometres. */
const flat = (p: Point, o: Point): Point => [
  (p[1] - o[1]) * M_PER_DEGREE * Math.cos((o[0] * Math.PI) / 180),
  (p[0] - o[0]) * M_PER_DEGREE,
];
const metres = (a: Point, b: Point) => Math.hypot(...flat(b, a));
const lengthOf = (way: Point[]) => way.slice(1).reduce((sum, p, i) => sum + metres(way[i], p), 0);

/** Where on the line `p` is nearest: 2.5 is halfway between its points 2 and 3. */
function placeOn(line: Point[], p: Point): number {
  let best = { distance: Infinity, place: 0 };
  for (let i = 0; i + 1 < line.length; i++) {
    const [ax, ay] = flat(line[i], p);
    const [bx, by] = flat(line[i + 1], p);
    const [dx, dy] = [bx - ax, by - ay];
    const square = dx * dx + dy * dy;
    const part = square === 0 ? 0 : Math.min(1, Math.max(0, -(ax * dx + ay * dy) / square));
    const distance = Math.hypot(ax + part * dx, ay + part * dy);
    if (distance < best.distance) best = { distance, place: i + part };
  }
  return best.place;
}

/** The way from one place to another along `line`, or straight when the line doesn't help;
 * null when there is nothing to glide: the same place, or too far. */
export function glidePath(line: Point[], from: Point, to: Point): Point[] | null {
  const straight = metres(from, to);
  if (straight === 0 || straight > MAX_GLIDE_M) return null;
  if (line.length < 2) return [from, to];
  const [a, b] = [placeOn(line, from), placeOn(line, to)];
  const between = line.filter((_, i) => i > Math.min(a, b) && i < Math.max(a, b));
  const way = [from, ...(a <= b ? between : between.reverse()), to];
  return lengthOf(way) > straight * DETOUR + DETOUR_SPARE_M ? [from, to] : way;
}

/** The point `part` (0 to 1) of the way along, by distance. */
export function pointAlong(way: Point[], part: number): Point {
  let left = lengthOf(way) * Math.max(0, part);
  if (part < 1) {
    for (let i = 0; i + 1 < way.length; i++) {
      const [a, b] = [way[i], way[i + 1]];
      const length = metres(a, b);
      if (length > 0 && left <= length) {
        const share = left / length;
        return [a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share];
      }
      left -= length;
    }
  }
  return way[way.length - 1];
}
