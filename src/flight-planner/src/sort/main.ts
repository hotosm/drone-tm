// Moves a folder of drone photos, subfolders included, into one folder per task or flight.
// Reads and moves local files only. Moving needs the File System Access API (Chrome and Edge).

import "@hotosm/ui/dist/style.css";
import "@hotosm/ui/dist/webawesome-all.js";
import "maplibre-gl/dist/maplibre-gl.css";
import "../styles/app.css";

import maplibregl, { type GeoJSONSource } from "maplibre-gl";
import { registerPwa } from "../pwa";
import { taskAreas, type TaskArea } from "../core/aoi";
import { freeFileName, planSort, startedAt, type SortPlan } from "../core/photo-sort";
import { readPhoto, type PhotoInfo } from "../core/photos";
import { BasemapToggle, basemapStyle } from "../map/basemap";
import { mapColor } from "../map/palette";
import { busyNote, errorPanel, escapeHtml, plural, successPanel, warningPanel } from "../steps/ui";

registerPwa();

declare global {
  interface Window {
    showDirectoryPicker(options: { mode: "readwrite" }): Promise<FileSystemDirectoryHandle>;
  }
  interface FileSystemFileHandle {
    move(destination: FileSystemDirectoryHandle, newName: string): Promise<void>;
  }
}

interface DiskFile {
  handle: FileSystemFileHandle;
  /** The folder it is in, to leave alone a photo that is already sorted. */
  dir: FileSystemDirectoryHandle;
}

interface DiskPhoto extends PhotoInfo, DiskFile {}

interface Move {
  photo: DiskPhoto;
  name: string;
}

type LonLat = [number, number];

const JPEG = /\.jpe?g$/i;
// Each browser read and move waits on its own file checks, so several at once is far quicker.
const LANES = Math.min(8, navigator.hardwareConcurrency || 4);
const FOLDER_COLORS = [
  "#d43f3f",
  "#344f7b",
  "#00883c",
  "#f2a31b",
  "#8a4fd1",
  "#0f9fb5",
  "#a0522d",
  "#e05fa8",
];

let tasks: TaskArea[] = [];
/** Sorted folders go inside the scanned folder, so a re-run regroups every photo the same way. */
let planned: { folder: FileSystemDirectoryHandle; plan: SortPlan<DiskPhoto> } | null = null;
const sortButton = document.querySelector<HTMLElement>("#sort-photos")!;
const areaInput = document.querySelector<HTMLInputElement>("#area-input")!;
const areaSummary = document.querySelector<HTMLElement>("#area-summary")!;
const host = document.querySelector<HTMLElement>("#sort-status")!;

const map = new maplibregl.Map({
  container: "map",
  style: basemapStyle(),
  center: [0, 20],
  zoom: 2,
  attributionControl: { compact: true },
});
map.addControl(new BasemapToggle(), "top-right");
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");

map.on("load", () => {
  for (const id of ["tasks", "photos"]) {
    map.addSource(id, { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  }
  map.addLayer({
    id: "tasks",
    type: "line",
    source: "tasks",
    paint: { "line-color": mapColor("task"), "line-width": 1.5, "line-dasharray": [3, 2] },
  });
  map.addLayer({
    id: "photos",
    type: "circle",
    source: "photos",
    paint: {
      "circle-radius": 4,
      "circle-color": ["get", "color"],
      "circle-stroke-color": mapColor("white"),
      "circle-stroke-width": 1,
    },
  });
});

function setData(id: string, features: GeoJSON.Feature[]): void {
  (map.getSource(id) as GeoJSONSource | undefined)?.setData({
    type: "FeatureCollection",
    features,
  });
}

function fitTo(points: LonLat[]): void {
  if (points.length === 0) return;
  const bounds = new maplibregl.LngLatBounds(points[0], points[0]);
  for (const point of points) bounds.extend(point);
  map.fitBounds(bounds, { padding: 60, maxZoom: 18, duration: 0 });
}

function colorOf(index: number): string {
  return FOLDER_COLORS[index % FOLDER_COLORS.length];
}

async function* jpegsIn(dir: FileSystemDirectoryHandle): AsyncGenerator<DiskFile> {
  for await (const handle of dir.values()) {
    if (handle instanceof FileSystemDirectoryHandle) yield* jpegsIn(handle);
    else if (JPEG.test(handle.name)) yield { handle: handle as FileSystemFileHandle, dir };
  }
}

/** Stops starting new tasks after the first failure, and waits for those under way. */
async function inParallel<T>(items: T[], lanes: number, task: (item: T) => Promise<void>) {
  let next = 0;
  let failed = false;
  const lane = async () => {
    while (!failed && next < items.length) {
      await task(items[next++]).catch((error: unknown) => {
        failed = true;
        throw error;
      });
    }
  };
  const results = await Promise.allSettled(Array.from({ length: lanes }, lane));
  const failure = results.find((result) => result.status === "rejected");
  if (failure) throw failure.reason;
}

async function loadTaskAreas(file: File): Promise<void> {
  try {
    tasks = taskAreas(JSON.parse(await file.text())).tasks;
  } catch {
    tasks = [];
  }
  areaSummary.textContent = tasks.length
    ? `${plural(tasks.length, "task")} added`
    : "No task areas found in that file";
  setData(
    "tasks",
    tasks.map((task) => ({
      type: "Feature",
      geometry: { type: "Polygon", coordinates: [task.ring] },
      properties: {},
    })),
  );
  fitTo(tasks.flatMap((task) => task.ring));
}

function showOnMap(folders: SortPlan<DiskPhoto>["folders"]): void {
  setData(
    "photos",
    folders.flatMap((folder, i) =>
      folder.photos.map(
        (photo): GeoJSON.Feature => ({
          type: "Feature",
          geometry: { type: "Point", coordinates: [photo.lon, photo.lat] },
          properties: { color: colorOf(i) },
        }),
      ),
    ),
  );
  fitTo(folders.flatMap((folder) => folder.photos.map((p): LonLat => [p.lon, p.lat])));
}

function planPanel({ folders, untimed }: SortPlan<DiskPhoto>, unplaced: number): string {
  if (folders.length === 0) {
    return warningPanel(
      "No photos to sort.",
      "None of the photos have a location and capture time.",
    );
  }
  const sorted = folders.reduce((sum, folder) => sum + folder.photos.length, 0);
  const rows = folders
    .map(
      (folder, i) => `
        <li>
          <i class="swatch" style="background: ${colorOf(i)}"></i>
          <span>
            <strong>${escapeHtml(folder.name)}</strong><br />
            <span class="muted">${plural(folder.photos.length, "photo")}, from ${escapeHtml(startedAt(folder.photos[0]))}</span>
          </span>
        </li>`,
    )
    .join("");
  const left = untimed.length + unplaced;
  const leftNote = left
    ? `<p class="muted">${plural(left, "photo")} without a location or time will stay where they are.</p>`
    : "";
  return `
    <p><strong>${plural(sorted, "photo")} into ${plural(folders.length, "folder")}</strong></p>
    <ul class="check-uploads">${rows}</ul>
    ${leftNote}
    <wa-button id="sort-move" variant="brand" size="s">
      <wa-icon slot="start" name="folder-tree"></wa-icon>Move into these folders
    </wa-button>
    <p class="muted">The folders are made inside the one you chose.</p>`;
}

async function scan(source: FileSystemDirectoryHandle): Promise<void> {
  host.innerHTML = busyNote("Looking for photos…");
  const files: DiskFile[] = [];
  for await (const file of jpegsIn(source)) files.push(file);
  if (files.length === 0) {
    host.innerHTML = warningPanel(
      "No photos in this folder.",
      "Choose the folder copied from the SD card. Its subfolders are searched too.",
    );
    return;
  }

  const photos: DiskPhoto[] = [];
  let unplaced = 0;
  await inParallel(files, LANES, async (file) => {
    // Unreadable photos are counted with those lacking GPS, as both stay where they are.
    const photo = await readPhoto(await file.handle.getFile()).catch(() => null);
    if (photo) photos.push({ ...photo, ...file });
    else unplaced++;
    host.innerHTML = busyNote(`Reading photos… ${photos.length + unplaced} of ${files.length}`);
  });

  const plan = planSort(photos, tasks);
  planned = { folder: source, plan };
  showOnMap(plan.folders);
  host.innerHTML = planPanel(plan, unplaced);
}

/** Names every move up front, so no two photos, and no photo and existing file, share a name. */
async function plannedMoves(dir: FileSystemDirectoryHandle, photos: DiskPhoto[]): Promise<Move[]> {
  const taken = new Set<string>();
  for await (const name of dir.keys()) taken.add(name.toLowerCase());
  const moves: Move[] = [];
  for (const photo of photos) {
    if (await photo.dir.isSameEntry(dir)) continue;
    const name = freeFileName(photo.name, taken);
    taken.add(name.toLowerCase());
    moves.push({ photo, name });
  }
  return moves;
}

async function moveInto(root: FileSystemDirectoryHandle, current: SortPlan<DiskPhoto>) {
  const total = current.folders.reduce((sum, folder) => sum + folder.photos.length, 0);
  let inPlace = 0;
  let moved = 0;
  let renamed = 0;
  for (const folder of current.folders) {
    const dir = await root.getDirectoryHandle(folder.name, { create: true });
    const moves = await plannedMoves(dir, folder.photos);
    inPlace += folder.photos.length - moves.length;
    await inParallel(moves, LANES, async ({ photo, name }) => {
      await photo.handle.move(dir, name);
      if (name !== photo.name) renamed++;
      moved++;
      host.innerHTML = busyNote(`Moving photos… ${inPlace + moved} of ${total}`);
    });
  }
  const notes = [
    inPlace && `${plural(inPlace, "photo")} already in the right folder stayed put.`,
    renamed &&
      `${plural(renamed, "photo")} got a number added to the name, as their folder already ` +
        "had a file with the same name.",
  ].filter(Boolean);
  const summary = moved
    ? `Moved ${plural(moved, "photo")} into ${plural(current.folders.length, "folder")}.`
    : "These photos are already sorted.";
  host.innerHTML =
    successPanel(summary, "Check each task's folder in Photo Check before uploading.") +
    notes.map((note) => `<p class="muted">${note}</p>`).join("");
}

async function pickFolder(): Promise<FileSystemDirectoryHandle | null> {
  try {
    return await window.showDirectoryPicker({ mode: "readwrite" });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return null;
    throw error;
  }
}

let busy = false;

/** One step at a time, so two runs can never move the same photos. */
async function run(step: () => Promise<void>): Promise<void> {
  if (busy) return;
  busy = true;
  try {
    await step();
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    host.innerHTML = errorPanel(
      "Sorting stopped.",
      `${message} Photos already moved are in their folders. Sort the same folder again to finish.`,
    );
  } finally {
    busy = false;
  }
}

document.querySelector("#area-button")!.addEventListener("click", () => areaInput.click());
areaInput.addEventListener("change", () => {
  const file = areaInput.files?.[0];
  areaInput.value = "";
  if (file) void loadTaskAreas(file);
});

// Moving between folders the user picked is newer than the picker itself, so check for both.
if ("showDirectoryPicker" in window && "move" in FileSystemFileHandle.prototype) {
  sortButton.addEventListener(
    "click",
    () =>
      void run(async () => {
        const folder = await pickFolder();
        if (folder) await scan(folder);
      }),
  );
} else {
  sortButton.setAttribute("disabled", "");
  host.innerHTML = warningPanel(
    "Open this page in Chrome or Edge to sort photos.",
    "This browser can't move files into folders.",
  );
}

host.addEventListener("click", (event) => {
  const current = planned;
  if (!current || !(event.target as HTMLElement).closest("#sort-move")) return;
  // A plan is only good once: the photos it lists move away.
  planned = null;
  void run(() => moveInto(current.folder, current.plan));
});
