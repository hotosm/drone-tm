import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { createTemplateKml, createWpml } from "../src/core/qfield";
import type { DroneTypeKey, FlightModeKey, WaypointCollection } from "../src/core/types";

// Regenerate with tests/fixtures/dump_python_wpml.py
const reference = JSON.parse(
  readFileSync(fileURLToPath(new URL("./fixtures/python-wpml.json", import.meta.url)), "utf-8"),
) as Record<
  string,
  {
    droneType: DroneTypeKey;
    flightMode: FlightModeKey;
    placemarks: WaypointCollection;
    wpml: string;
    template: string | null;
  }
>;

// The whole document must match. Only formatting differs: Python writes
// single-quoted declarations, no indentation and "7.0" where JS writes "7".
function canonical(xml: string): string {
  return xml
    .replace(/^<\?xml[^>]*\?>/, "")
    .replace(/>\s+</g, "><")
    .replace(/>([^<]+)</g, (_, text: string) => {
      const value = text.trim();
      return `>${Number.isFinite(Number(value)) ? Number(value) : value}<`;
    })
    .trim();
}

describe("DJI WPML matches drone_flightplan.output.dji", () => {
  it.each(Object.entries(reference))("%s", (_name, { droneType, flightMode, placemarks, wpml }) => {
    const globalHeight = placemarks.features[0].geometry.coordinates[2] as number;
    const js = createWpml(placemarks, globalHeight, droneType, flightMode);

    expect(canonical(js)).toBe(canonical(wpml));
  });

  it.each(Object.entries(reference))(
    "%s template",
    (_name, { droneType, flightMode, placemarks, template }) => {
      const globalHeight = placemarks.features[0].geometry.coordinates[2] as number;
      const js = createTemplateKml(placemarks, globalHeight, droneType, flightMode);

      expect(js && canonical(js)).toBe(template && canonical(template));
    },
  );
});
