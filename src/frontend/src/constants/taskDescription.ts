/* eslint-disable import/prefer-default-export */
import { m } from "@/paraglide/messages";

export const getTakeOffPointOptions = () => [
  {
    label: m.task_takeoff_my_current_location(),
    value: "current_location",
    name: "take_off_point",
  },
  {
    label: m.task_takeoff_place_on_map(),
    value: "place_on_map",
    name: "take_off_point",
  },
];

export const getWaypointModeOptions = () => [
  { label: m.task_waypoint_mode_waylines(), value: "waylines" },
  { label: m.task_waypoint_mode_waypoints(), value: "waypoints" },
];

export const waypointUpperLimit = 200;

// FIXME we need a separate DroneType and OutputFormat
// instead of this hack to reuse DroneType
// Drone model names are technical identifiers (brand product names) - not localized.
export const droneModelOptions = [
  { label: "DJI Mini 4 Pro", value: "DJI_MINI_4_PRO" },
  { label: "DJI Mini 5 Pro", value: "DJI_MINI_5_PRO" },
  { label: "DJI Air 3", value: "DJI_AIR_3" },
  { label: "Potensic Atom 1", value: "POTENSIC_ATOM_1" },
  { label: "Potensic Atom 2", value: "POTENSIC_ATOM_2" },
  { label: "Litchi", value: "LITCHI" },
  { label: "QGroundControl", value: "QGROUNDCONTROL" },
];

export const thermalDroneModelOptions = [
  { label: "DJI Mavic 3T Advanced", value: "DJI_MAVIC_3TA" },
  { label: "DJI Mavic 3T", value: "DJI_MAVIC_3T" },
];

export const getDroneModelOptions = (isThermal: boolean) =>
  isThermal ? thermalDroneModelOptions : droneModelOptions;

// The stored value may belong to the other project type, so fall back to the first valid one.
const getActiveOption = (options: { value: string }[], value: string) =>
  options.some((option) => option.value === value) ? value : options[0].value;

export const getActiveDroneModel = (droneModel: string, isThermal: boolean) =>
  getActiveOption(getDroneModelOptions(isThermal), droneModel);

// Flightplan file extension per drone model, mirroring the backend
// OUTPUT_FORMAT mapping (app/waypoints/flightplan_output.py).
const flightplanFileExtensions: Record<string, string> = {
  DJI_MINI_4_PRO: ".kmz",
  DJI_MINI_5_PRO: ".kmz",
  DJI_AIR_3: ".kmz",
  DJI_MAVIC_3T: ".kmz",
  DJI_MAVIC_3TA: ".kmz",
  POTENSIC_ATOM_1: ".db",
  POTENSIC_ATOM_2: ".zip",
  LITCHI: ".csv",
  QGROUNDCONTROL: ".plan",
};

export const getFlightplanFileExtension = (droneModel: string) =>
  flightplanFileExtensions[droneModel] ?? ".kmz";

// Numeric gimbal angle values - not localized.
export const gimbalAngleOptions = [
  { label: "-80", value: "-80" },
  { label: "-90", value: "-90" },
  { label: "45", value: "-45" },
];

// Thermal drones are flown with DJI Pilot 2, which maps at nadir
const thermalGimbalAngleOptions = [{ label: "-90", value: "-90" }];

export const getGimbalAngleOptions = (isThermal: boolean) =>
  isThermal ? thermalGimbalAngleOptions : gimbalAngleOptions;

export const getActiveGimbalAngle = (gimbalAngle: string, isThermal: boolean) =>
  getActiveOption(getGimbalAngleOptions(isThermal), gimbalAngle);
