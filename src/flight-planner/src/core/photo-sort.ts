// Splits a card's photos into flights and names a folder for each, by task when task areas are known.
// The flight breaks match the backend's (src/backend/app/images/flight_segments.py).

import type { TaskArea } from "./aoi";
import { exifSeconds, matchTask } from "./photo-coverage";
import type { PhotoInfo } from "./photos";

const GAP_SECONDS = 600;
const JUMP_METRES = 1000;
const MAX_SPEED_MPS = 50;
const M_PER_DEG_LAT = 111_320;

export interface PhotoFolder<T extends PhotoInfo> {
  name: string;
  photos: T[];
}

export interface SortPlan<T extends PhotoInfo> {
  /** In the order they were flown. */
  folders: Array<PhotoFolder<T>>;
  /** Without a capture time a photo can't be placed in a flight, so it stays where it is. */
  untimed: T[];
}

interface Timed<T> {
  photo: T;
  seconds: number;
}

function metresBetween(a: PhotoInfo, b: PhotoInfo): number {
  const mPerDegLon = M_PER_DEG_LAT * Math.cos((a.lat * Math.PI) / 180);
  return Math.hypot((b.lon - a.lon) * mPerDegLon, (b.lat - a.lat) * M_PER_DEG_LAT);
}

function startsNewFlight<T extends PhotoInfo>(prev: Timed<T>, next: Timed<T>): boolean {
  if (prev.photo.cameraSerial !== next.photo.cameraSerial) return true;
  const seconds = next.seconds - prev.seconds;
  const metres = metresBetween(prev.photo, next.photo);
  if (seconds > GAP_SECONDS || metres > JUMP_METRES) return true;
  return seconds > 0 && metres / seconds > MAX_SPEED_MPS;
}

function byCameraThenTime<T extends PhotoInfo>(a: Timed<T>, b: Timed<T>): number {
  const camera = (a.photo.cameraSerial ?? "").localeCompare(b.photo.cameraSerial ?? "");
  return camera || a.seconds - b.seconds || a.photo.name.localeCompare(b.photo.name);
}

function splitFlights<T extends PhotoInfo>(timed: Array<Timed<T>>): T[][] {
  const flights: T[][] = [];
  timed.sort(byCameraThenTime);
  for (const [i, shot] of timed.entries()) {
    if (i === 0 || startsNewFlight(timed[i - 1], shot)) flights.push([]);
    flights[flights.length - 1].push(shot.photo);
  }
  return flights;
}

/** "2026:11:16 13:51:44" reads as "2026-11-16 13:51". */
export function startedAt(photo: PhotoInfo): string {
  const [date, time] = photo.takenAt.split(" ");
  return `${date.replaceAll(":", "-")} ${time.slice(0, 5)}`;
}

/** "flight-2026-11-16_1351", which sorts by time. */
function flightName(photo: PhotoInfo): string {
  return `flight-${startedAt(photo).replace(" ", "_").replace(":", "")}`;
}

/** Two aircraft can start in the same minute, and without a task nothing else tells them apart. */
function unusedName(base: string, taken: Map<string, unknown>): string {
  let name = base;
  for (let n = 2; taken.has(name); n++) name = `${base}-${n}`;
  return name;
}

/** Flights over the same task share a folder, as a task often takes more than one battery. */
export function planSort<T extends PhotoInfo>(photos: T[], tasks: TaskArea[]): SortPlan<T> {
  const timed: Array<Timed<T>> = [];
  const untimed: T[] = [];
  for (const photo of photos) {
    const seconds = exifSeconds(photo.takenAt);
    if (seconds === null) untimed.push(photo);
    else timed.push({ photo, seconds });
  }

  const flights = splitFlights(timed);
  const flownOrder = (a: T[], b: T[]) => a[0].takenAt.localeCompare(b[0].takenAt);
  const folders = new Map<string, T[]>();
  for (const flight of flights.sort(flownOrder)) {
    const task = matchTask(tasks, flight).task;
    const name =
      task && task.id !== null ? `task-${task.id}` : unusedName(flightName(flight[0]), folders);
    folders.set(name, [...(folders.get(name) ?? []), ...flight]);
  }
  return { folders: [...folders].map(([name, grouped]) => ({ name, photos: grouped })), untimed };
}

/**
 * A browser move silently replaces a file of the same name, so every photo gets a name its
 * folder doesn't use yet. `taken` holds lower-case names, as Windows ignores case.
 */
export function freeFileName(name: string, taken: Set<string>): string {
  const dot = name.lastIndexOf(".");
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const extension = dot > 0 ? name.slice(dot) : "";
  let candidate = name;
  for (let n = 2; taken.has(candidate.toLowerCase()); n++) candidate = `${stem}_${n}${extension}`;
  return candidate;
}
