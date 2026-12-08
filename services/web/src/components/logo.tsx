/** "Punto" is a point: a stop-sign plate whose P has the point as its bowl. The same
 * drawing as app/icon.svg. */
export function Logo({ size = 34 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true" className="shrink-0">
      <rect width="48" height="48" rx="13" fill="#FFC928" />
      <rect x="11" y="9" width="8" height="31" rx="4" fill="#142038" />
      <circle cx="26" cy="20" r="12" fill="#142038" />
      <circle cx="26" cy="20" r="4.5" fill="#FFC928" />
    </svg>
  );
}
