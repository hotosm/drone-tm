import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { beforeAll, describe, expect, it } from "vitest";
import { DemSampler } from "../src/core/dem";
import { DEFAULT_PARAMS, areaCentre, buildPlan, type PlanParams } from "../src/core/flightplan";
import { buildOutputs } from "../src/core/outputs";
import type { PlanMeta } from "../src/core/storage";

const fixtures = new URL("./fixtures/", import.meta.url);

function ring(name: string): Array<[number, number]> {
  const doc = JSON.parse(readFileSync(fileURLToPath(new URL(name, fixtures)), "utf-8"));
  return doc.features[0].geometry.coordinates[0];
}

const SMALL: Array<[number, number]> = [
  [85.295, 27.695],
  [85.302, 27.695],
  [85.302, 27.701],
  [85.295, 27.701],
  [85.295, 27.695],
];

const meta: PlanMeta = {
  id: "test-plan",
  name: "Test plan",
  createdAt: "2026-01-01T00:00:00.000Z",
  updatedAt: "2026-01-01T00:00:00.000Z",
};

const params = (overrides: Partial<PlanParams> = {}): PlanParams => ({
  ...DEFAULT_PARAMS,
  ...overrides,
});

describe("buildPlan", () => {
  let dem: DemSampler;

  beforeAll(async () => {
    const bytes = readFileSync(fileURLToPath(new URL("dem-kathmandu.tif", fixtures)));
    dem = await DemSampler.fromBytes(
      bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer,
    );
  });

  it("produces a flat plan when there is no DEM", () => {
    const result = buildPlan(SMALL, params({ terrainFollow: false }), null);

    expect(result.terrainFollowing).toBe(false);
    expect(result.waypoints.features.length).toBeGreaterThan(10);

    const agl = result.parameters.altitude_above_ground_level;
    for (const feature of result.waypoints.features) {
      expect(feature.geometry.coordinates[2]).toBe(agl);
      expect(feature.properties.altitude).toBe(agl);
      expect(feature.properties.speed).toBe(result.parameters.ground_speed);
    }
  });

  it("varies altitude across sloping ground when terrain following", () => {
    const result = buildPlan(SMALL, params(), dem);

    expect(result.terrainFollowing).toBe(true);
    expect(result.sampled?.missing).toBe(0);
    expect(result.sampled?.ok).toBeGreaterThan(0);

    const altitudes = result.waypoints.features.map((f) => f.geometry.coordinates[2] as number);
    expect(new Set(altitudes).size).toBeGreaterThan(1);
  });

  it("keeps terrain-following altitudes within a sane band of the target", () => {
    const result = buildPlan(SMALL, params(), dem);
    const target = result.parameters.altitude_above_ground_level;
    const altitudes = result.waypoints.features.map((f) => f.geometry.coordinates[2] as number);

    for (const altitude of altitudes) {
      expect(altitude).toBeGreaterThan(target - 400);
      expect(altitude).toBeLessThan(target + 400);
    }
  });

  it("simplifies to fewer waypoints in waylines mode than waypoints mode", () => {
    const waypoints = buildPlan(SMALL, params({ flightMode: "waypoints" }), dem);
    const waylines = buildPlan(SMALL, params({ flightMode: "waylines" }), dem);

    expect(waylines.waypoints.features.length).toBeLessThan(waypoints.waypoints.features.length);
  });

  it("counts the same photos in waylines mode as in waypoints mode", () => {
    const waypoints = buildPlan(SMALL, params({ flightMode: "waypoints" }), dem);
    const terrain = buildPlan(SMALL, params({ flightMode: "waylines" }), dem);
    const flat = buildPlan(SMALL, params({ flightMode: "waylines", terrainFollow: false }), null);

    expect(waypoints.photos).toBeGreaterThan(0);
    expect(terrain.photos).toBe(waypoints.photos);
    expect(flat.photos).toBe(waypoints.photos);
  });

  it("re-indexes waypoints sequentially after simplification", () => {
    const result = buildPlan(SMALL, params(), dem);

    result.waypoints.features.forEach((feature, index) => {
      expect(feature.properties.index).toBe(index);
    });
  });

  it("puts the takeoff point first in the flight path", () => {
    const takeoffPoint = { lon: 85.2955, lat: 27.6955 };
    const result = buildPlan(SMALL, params({ takeoffPoint }), dem);
    const line = result.flightpath.features[0].geometry.coordinates;

    expect(line[0]).toEqual([takeoffPoint.lon, takeoffPoint.lat]);
    expect(line.length).toBe(result.waypoints.features.length + 1);
  });

  it("takes off from the middle of the area when none is set", () => {
    const result = buildPlan(SMALL, params(), dem);
    const line = result.flightpath.features[0].geometry.coordinates;
    const centre = areaCentre(SMALL);

    expect(line[0]).toEqual([centre.lon, centre.lat]);
    expect(line.length).toBe(result.waypoints.features.length + 1);
  });

  it("finds the middle of an area", () => {
    const square: Array<[number, number]> = [
      [85, 27],
      [85.01, 27],
      [85.01, 27.01],
      [85, 27.01],
      [85, 27],
    ];
    expect(areaCentre(square).lon).toBeCloseTo(85.005, 6);
    expect(areaCentre(square).lat).toBeCloseTo(27.005, 4);
  });

  it("warns about the battery on an area too big for one flight", () => {
    const result = buildPlan(ring("aoi-kathmandu.geojson"), params({ terrainFollow: false }), null);

    expect(result.batteryWarning).toBe(true);
    expect(result.estimatedFlightTimeMinutes).toBeGreaterThan(30);
  });

  it("flies higher and faster at a coarser GSD", () => {
    const fine = buildPlan(SMALL, params({ gsd: 2, terrainFollow: false }), null);
    const coarse = buildPlan(SMALL, params({ gsd: 6, terrainFollow: false }), null);

    expect(coarse.parameters.altitude_above_ground_level).toBeGreaterThan(
      fine.parameters.altitude_above_ground_level,
    );
    expect(coarse.waypoints.features.length).toBeLessThan(fine.waypoints.features.length);
  });
});

describe("buildOutputs", () => {
  it("gives a DJI drone a KMZ, a WPML and the two GeoJSONs", () => {
    const result = buildPlan(SMALL, params({ terrainFollow: false }), null);
    const files = buildOutputs(result, params({ terrainFollow: false }), meta);

    expect(files.map((f) => f.name.split(".").pop())).toEqual([
      "kmz",
      "wpml",
      "geojson",
      "geojson",
    ]);
    const kmz = new Uint8Array(files[0].data as ArrayBuffer);
    expect([...kmz.slice(0, 4)]).toEqual([0x50, 0x4b, 0x03, 0x04]);
    expect(files[1].data as string).toContain("<wpml:waylineId>");
  });

  it("gives a Potensic Atom 2 a ZIP instead", () => {
    const potensic = params({ droneType: "POTENSIC_ATOM_2", terrainFollow: false });
    const result = buildPlan(SMALL, potensic, null);
    const files = buildOutputs(result, potensic, meta);

    expect(files[0].name).toMatch(/_potensic\.zip$/);
    const zip = new Uint8Array(files[0].data as ArrayBuffer);
    expect([...zip.slice(0, 4)]).toEqual([0x50, 0x4b, 0x03, 0x04]);
  });

  it("shoots a Pilot 2 drone's waylines continuously by distance", () => {
    const m3ta = params({
      droneType: "DJI_MAVIC_3TA",
      terrainFollow: false,
      useGsd: false,
      agl: 100,
    });
    const result = buildPlan(SMALL, m3ta, null);
    const wpml = buildOutputs(result, m3ta, meta)[1].data as string;
    const turnModes = [...wpml.matchAll(/<wpml:waypointTurnMode>(\w+)</g)].map((m) => m[1]);

    expect(wpml).toContain("<wpml:autoFlightSpeed>7</wpml:autoFlightSpeed>");
    expect(wpml).toContain("<wpml:startActionGroup>");
    // One start and stop per flight line, so turns aren't shot
    const lineCount = wpml.match(/startContinuousShooting/g)!.length;
    expect(lineCount).toBeGreaterThan(1);
    expect(wpml.match(/stopContinuousShooting/g)).toHaveLength(lineCount);
    expect(Number(wpml.match(/<wpml:distance>([^<]+)</)![1])).toBeGreaterThan(0);
    expect(wpml).toContain(
      `<wpml:actionTriggerParam>${result.parameters.forward_spacing}</wpml:actionTriggerParam>`,
    );
    expect(wpml).not.toContain("takePhoto");
    expect(new Set(turnModes.slice(1, -1))).toEqual(new Set(["coordinateTurn"]));
    expect([turnModes[0], turnModes.at(-1)]).toEqual([
      "toPointAndStopWithDiscontinuityCurvature",
      "toPointAndStopWithDiscontinuityCurvature",
    ]);
    expect(new Set(wpml.match(/(?<=<wpml:gimbalPitchRotateAngle>)[^<]+/g))).toEqual(
      new Set(["-90"]),
    );
  });

  it("adds the template.kml Pilot 2 needs to import a KMZ", () => {
    const m3ta = params({ droneType: "DJI_MAVIC_3TA", terrainFollow: false });
    const fly = params({ terrainFollow: false });
    const kmzText = (p: typeof fly) => {
      const kmz = buildOutputs(buildPlan(SMALL, p, null), p, meta)[0].data as ArrayBuffer;
      return new TextDecoder().decode(kmz);
    };

    const pilot2 = kmzText(m3ta);
    expect(pilot2).toContain("wpmz/template.kml");
    expect(pilot2).toContain("<wpml:templateType>waypoint</wpml:templateType>");
    expect(pilot2).toContain("wpmz/waylines.wpml");
    expect(kmzText(fly)).not.toContain("wpmz/template.kml");
  });

  it("keeps a DJI Fly drone's waylines on the manual photo timer", () => {
    const result = buildPlan(SMALL, params({ terrainFollow: false }), null);
    const wpml = buildOutputs(result, params({ terrainFollow: false }), meta)[1].data as string;

    expect(wpml).toContain("<wpml:autoFlightSpeed>2.5</wpml:autoFlightSpeed>");
    expect(wpml).not.toContain("ContinuousShooting");
    expect(wpml).not.toContain("coordinateTurn");
  });

  it("names files after the task when the plan came from a DroneTM handoff", () => {
    const result = buildPlan(SMALL, params({ terrainFollow: false }), null);
    const files = buildOutputs(result, params({ terrainFollow: false }), {
      ...meta,
      taskId: "42",
    });

    expect(files[0].name).toMatch(/^task_42_/);
  });
});
