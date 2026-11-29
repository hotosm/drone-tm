import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { createWpml } from "../src/core/qfield";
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
  }
>;

// Python writes "7.0" where JS writes "7", so numbers are compared by value
function leafValues(wpml: string): string[] {
  return [...wpml.matchAll(/<([\w:]+)>([^<]*)<\/\1>/g)].map(([, tag, text]) => {
    const value = text.trim() !== "" && Number.isFinite(Number(text)) ? Number(text) : text;
    return `${tag}=${value}`;
  });
}

describe("DJI WPML matches drone_flightplan.output.dji", () => {
  it.each(Object.entries(reference))("%s", (_name, { droneType, flightMode, placemarks, wpml }) => {
    const globalHeight = placemarks.features[0].geometry.coordinates[2] as number;
    const js = createWpml(placemarks, globalHeight, droneType, flightMode);

    expect(leafValues(js)).toEqual(leafValues(wpml));
  });
});
