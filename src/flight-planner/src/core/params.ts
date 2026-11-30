import { DEFAULT_PARAMS, type PlanParams } from "./flightplan";
import { DRONE_CHOICES } from "./qfield";
import type { DroneTypeKey, FlightModeKey, GimbalAngleKey, PotensicAppKey } from "./types";
import { dtmFetch } from "./http";

export class ParamsError extends Error {
  readonly guidance: string;
  constructor(message: string, guidance: string) {
    super(message);
    this.name = "ParamsError";
    this.guidance = guidance;
  }
}

const DRONE_KEYS = new Set<string>(DRONE_CHOICES.map((choice) => choice.value));
const GIMBAL_KEYS = new Set(["-80", "-90", "-45"]);
const FLIGHT_MODES = new Set(["waylines", "waypoints"]);
const POTENSIC_APPS = new Set(["android", "ios"]);

// The app platform is an Atom 2 export setting, not a separate drone type. Clear it
// whenever another drone is selected so it cannot leak into a later plan.
export function potensicAppForDrone(
  droneType: DroneTypeKey,
  requested: PotensicAppKey,
): PotensicAppKey {
  return droneType === "POTENSIC_ATOM_2" ? requested : "android";
}

function num(
  raw: unknown,
  fallback: number,
  { min, max, label }: { min: number; max: number; label: string },
): number {
  if (raw === undefined || raw === null || raw === "") return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value)) {
    throw new ParamsError(
      `"${label}" is not a number.`,
      "Fix the file, or enter the settings manually.",
    );
  }
  if (value < min || value > max) {
    throw new ParamsError(
      `"${label}" is ${value}, outside the usable range ${min}-${max}.`,
      "Fix the file, or enter the settings manually.",
    );
  }
  return value;
}

function bool(raw: unknown, fallback: boolean): boolean {
  if (typeof raw === "boolean") return raw;
  if (raw === "true") return true;
  if (raw === "false") return false;
  return fallback;
}

// A malformed zone must fail loudly, as ignoring it would plan straight through it.
function parseNoFlyZones(raw: unknown): PlanParams["noFlyZones"] {
  if (raw === undefined || raw === null) return [];
  const valid =
    Array.isArray(raw) &&
    raw.every(
      (ring) =>
        Array.isArray(ring) &&
        ring.length >= 4 &&
        ring.every(
          (point) => Array.isArray(point) && point.length >= 2 && point.every(Number.isFinite),
        ),
    );
  if (!valid) {
    throw new ParamsError(
      "The no-fly zones could not be read.",
      "Open this project from DroneTM again.",
    );
  }
  return raw as PlanParams["noFlyZones"];
}

// An import can add restrictions, but must never remove them.
export function mergeNoFlyZones(
  current: PlanParams["noFlyZones"],
  imported: PlanParams["noFlyZones"],
): PlanParams["noFlyZones"] {
  const known = new Set(current.map((ring) => JSON.stringify(ring)));
  return [...current, ...imported.filter((ring) => !known.has(JSON.stringify(ring)))];
}

export function parseParams(raw: unknown): PlanParams {
  if (!raw || typeof raw !== "object") {
    throw new ParamsError(
      "That file does not contain flight parameters.",
      "Upload a params.json downloaded from this app, or enter the settings manually.",
    );
  }
  const input = raw as Record<string, unknown>;

  const droneType = String(input.droneType ?? DEFAULT_PARAMS.droneType);
  if (!DRONE_KEYS.has(droneType)) {
    throw new ParamsError(
      `Unknown drone "${droneType}".`,
      `Supported drones: ${[...DRONE_KEYS].join(", ")}.`,
    );
  }

  const requestedPotensicApp = String(input.potensicApp ?? DEFAULT_PARAMS.potensicApp);
  if (droneType === "POTENSIC_ATOM_2" && !POTENSIC_APPS.has(requestedPotensicApp)) {
    throw new ParamsError(
      `Unknown Potensic app "${requestedPotensicApp}".`,
      "Choose Atom 2 (Android) or Atom 2 (iOS).",
    );
  }
  const potensicApp = potensicAppForDrone(
    droneType as DroneTypeKey,
    requestedPotensicApp as PotensicAppKey,
  );

  const gimbalAngle = String(input.gimbalAngle ?? DEFAULT_PARAMS.gimbalAngle);
  if (!GIMBAL_KEYS.has(gimbalAngle)) {
    throw new ParamsError(`Unknown gimbal angle "${gimbalAngle}".`, "Use -80, -90 or -45.");
  }

  const flightMode = String(input.flightMode ?? DEFAULT_PARAMS.flightMode);
  if (!FLIGHT_MODES.has(flightMode)) {
    throw new ParamsError(`Unknown flight mode "${flightMode}".`, "Use waylines or waypoints.");
  }

  const takeoffRaw = input.takeoffPoint as Record<string, unknown> | null | undefined;
  let takeoffPoint: PlanParams["takeoffPoint"] = null;
  if (takeoffRaw && typeof takeoffRaw === "object") {
    const lon = Number(takeoffRaw.lon);
    const lat = Number(takeoffRaw.lat);
    if (
      Number.isFinite(lon) &&
      Number.isFinite(lat) &&
      Math.abs(lon) <= 180 &&
      Math.abs(lat) <= 90
    ) {
      takeoffPoint = { lon, lat };
    }
  }

  return {
    droneType: droneType as DroneTypeKey,
    potensicApp,
    gimbalAngle: gimbalAngle as GimbalAngleKey,
    flightMode: flightMode as FlightModeKey,
    useGsd: bool(input.useGsd, DEFAULT_PARAMS.useGsd),
    // Reject only values that can collapse flight-line spacing.
    gsd: num(input.gsd, DEFAULT_PARAMS.gsd, { min: 0.1, max: 20, label: "gsd" }),
    agl: num(input.agl, DEFAULT_PARAMS.agl, { min: 10, max: 500, label: "agl" }),
    forwardOverlap: num(input.forwardOverlap, DEFAULT_PARAMS.forwardOverlap, {
      min: 0,
      max: 99,
      label: "forwardOverlap",
    }),
    sideOverlap: num(input.sideOverlap, DEFAULT_PARAMS.sideOverlap, {
      min: 0,
      max: 99,
      label: "sideOverlap",
    }),
    autoRotation: bool(input.autoRotation, DEFAULT_PARAMS.autoRotation),
    rotationAngle: num(input.rotationAngle, DEFAULT_PARAMS.rotationAngle, {
      min: 0,
      max: 359,
      label: "rotationAngle",
    }),
    imageInterval: num(input.imageInterval, DEFAULT_PARAMS.imageInterval, {
      min: 1,
      max: 10,
      label: "imageInterval",
    }),
    terrainFollow: bool(input.terrainFollow, DEFAULT_PARAMS.terrainFollow),
    threshold: num(input.threshold, DEFAULT_PARAMS.threshold, {
      min: 1,
      max: 50,
      label: "threshold",
    }),
    takeoffPoint,
    noFlyZones: parseNoFlyZones(input.noFlyZones),
  };
}

export function paramsBlocker(params: PlanParams): string | null {
  try {
    parseParams(params);
    return null;
  } catch (error) {
    return error instanceof ParamsError ? error.message : "Check the flight settings.";
  }
}

export async function readParamsFile(file: File): Promise<PlanParams> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(await file.text());
  } catch {
    throw new ParamsError(
      `"${file.name}" is not valid JSON.`,
      "Upload a params.json downloaded from this app.",
    );
  }
  return parseParams(parsed);
}

export const THERMAL_DRONES: DroneTypeKey[] = ["DJI_MAVIC_3T", "DJI_MAVIC_3TA"];

/** DroneTM names a drone only for thermal projects; keep the pilot's thermal drone if they fly one. */
export function droneForProject(
  projectDrone: DroneTypeKey,
  pilotDrone: DroneTypeKey,
): DroneTypeKey {
  const projectIsThermal = THERMAL_DRONES.includes(projectDrone);
  if (projectIsThermal && !THERMAL_DRONES.includes(pilotDrone)) return projectDrone;
  return pilotDrone;
}

export async function fetchParams(url: string): Promise<PlanParams> {
  const response = await dtmFetch(url);
  if (!response.ok) {
    throw new ParamsError(
      `Could not load the parameters (${response.status}).`,
      response.status === 401 || response.status === 403
        ? "Sign in to DroneTM, then open this link again. Or enter the settings manually."
        : "The link may have expired. Enter the settings manually instead.",
    );
  }
  return parseParams(await response.json());
}
