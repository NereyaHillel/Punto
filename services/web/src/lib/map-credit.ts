// The map's credit: OpenStreetMap's, as OSMF's attribution guidelines allow. Open when
// the map appears, then folded into its (i) button after 5 s or on the first move.
import { AttributionControl, type Map } from "maplibre-gl";

export const CREDIT_OPEN_MS = 5000;

export function addCredit(map: Map): { open: boolean } {
  const control = new AttributionControl({ compact: true });
  map.addControl(control, "bottom-right");
  const credit = { open: true };
  const close = () => {
    if (!credit.open) return;
    credit.open = false;
    clearTimeout(timer);
    map.getContainer?.().querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show");
  };
  const timer = setTimeout(close, CREDIT_OPEN_MS);
  map.once("movestart", close);
  return credit;
}
