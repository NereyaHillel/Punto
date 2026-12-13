import { vi } from "vitest";

/** A window that is (or isn't) at least 1024 px wide; the answer resizes it. */
export function stubWidth(wide: boolean): (wide: boolean) => void {
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", (media: string) => ({
    get matches() {
      return wide && media.includes("1024");
    },
    media,
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  }));
  return (next) => {
    wide = next;
    listeners.forEach((fn) => fn());
  };
}
