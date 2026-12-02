import type { DroneTypeKey, WaypointCollection } from "./types";

/** Which Potensic Eve app the Atom 2 mission is imported into. */
export type PotensicAppKey = "android" | "ios";

/** Eve refuses missions with more than this many waypoints. */
export const POTENSIC_EVE_MAX_WAYPOINTS = 200;

export interface PotensicOptions {
  potensicApp?: PotensicAppKey;
}

// The app platform is an Atom 2 export setting, not a separate drone type. Fall back
// to Android whenever another drone is selected so it cannot leak into a later plan.
export function potensicAppForDrone(
  droneType: DroneTypeKey,
  requested: PotensicAppKey,
): PotensicAppKey {
  return droneType === "POTENSIC_ATOM_2" ? requested : "android";
}

export function exceedsEveWaypointLimit(waypoints: WaypointCollection): boolean {
  return waypoints.features.length > POTENSIC_EVE_MAX_WAYPOINTS;
}
