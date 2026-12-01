import { describe, expect, it } from "vitest";
import type { TaskArea } from "../src/core/aoi";
import { freeFileName, planSort } from "../src/core/photo-sort";
import type { PhotoInfo } from "../src/core/photos";

const M_PER_DEG_LAT = 111_320;

/** A photo `metresNorth` of the origin, taken `minute` minutes after 10:00. */
function photo(name: string, minute: number, metresNorth = 0, cameraSerial = "A"): PhotoInfo {
  const iso = new Date(Date.UTC(2026, 10, 16, 10) + minute * 60_000).toISOString();
  return {
    name,
    lon: 0,
    lat: metresNorth / M_PER_DEG_LAT,
    heightM: 100,
    yawDeg: 0,
    focal35mm: 24,
    aspect: 4 / 3,
    takenAt: `${iso.slice(0, 10).replaceAll("-", ":")} ${iso.slice(11, 19)}`,
    zoomRatio: null,
    cameraSerial,
  };
}

/** A square task `size` metres across, starting `metresNorth` of the origin. */
function task(id: number | null, metresNorth: number, size = 200): TaskArea {
  const south = metresNorth / M_PER_DEG_LAT;
  const north = (metresNorth + size) / M_PER_DEG_LAT;
  const half = size / 2 / M_PER_DEG_LAT;
  const ring: Array<[number, number]> = [
    [-half, south],
    [half, south],
    [half, north],
    [-half, north],
    [-half, south],
  ];
  return { id, ring };
}

function folderSummary(photos: PhotoInfo[], tasks: TaskArea[] = []) {
  return planSort(photos, tasks).folders.map((folder) => ({
    name: folder.name,
    photos: folder.photos.map((p) => p.name),
  }));
}

describe("planSort", () => {
  it("keeps a short battery swap in one flight", () => {
    const photos = [photo("a1", 0), photo("a2", 0.1, 5), photo("a3", 5, 10)];
    expect(folderSummary(photos)).toEqual([
      { name: "flight-2026-11-16_1000", photos: ["a1", "a2", "a3"] },
    ]);
  });

  it("starts a new flight after a long pause", () => {
    const photos = [photo("a1", 0), photo("b1", 11)];
    expect(folderSummary(photos).map((f) => f.name)).toEqual([
      "flight-2026-11-16_1000",
      "flight-2026-11-16_1011",
    ]);
  });

  it("starts a new flight after a jump of over a kilometre", () => {
    const photos = [photo("a1", 0), photo("b1", 2, 1500)];
    expect(folderSummary(photos)).toHaveLength(2);
  });

  it("starts a new flight when the drone would have had to fly impossibly fast", () => {
    const photos = [photo("a1", 0), photo("b1", 0.1, 600)];
    expect(folderSummary(photos)).toHaveLength(2);
  });

  it("keeps two aircraft flying at once apart", () => {
    const photos = [photo("a1", 0, 0, "A"), photo("b1", 0, 10, "B"), photo("a2", 0.1, 5, "A")];
    expect(folderSummary(photos)).toEqual([
      { name: "flight-2026-11-16_1000", photos: ["a1", "a2"] },
      { name: "flight-2026-11-16_1000-2", photos: ["b1"] },
    ]);
  });

  it("orders photos by capture time, not by file name", () => {
    const photos = [photo("DJI_0002", 0.2), photo("DJI_0001", 0.1)];
    expect(folderSummary(photos)[0].photos).toEqual(["DJI_0001", "DJI_0002"]);
  });

  it("names folders by the task most of a flight covers", () => {
    const tasks = [task(12, 0), task(13, 300)];
    // The last photo strays into the overlap with task 13, but the flight is task 12's.
    const photos = [photo("a1", 0, 50), photo("a2", 0.1, 100), photo("a3", 0.2, 310)];
    expect(folderSummary(photos, tasks)).toEqual([{ name: "task-12", photos: ["a1", "a2", "a3"] }]);
  });

  it("puts every flight over one task in the same folder", () => {
    const tasks = [task(12, 0)];
    const photos = [photo("a1", 0, 50), photo("b1", 30, 60)];
    expect(folderSummary(photos, tasks)).toEqual([{ name: "task-12", photos: ["a1", "b1"] }]);
  });

  it("falls back to a flight name outside every task, or for an unnumbered task", () => {
    const tasks = [task(null, 0)];
    const photos = [photo("a1", 0, 50), photo("b1", 30, 5000)];
    expect(folderSummary(photos, tasks).map((f) => f.name)).toEqual([
      "flight-2026-11-16_1000",
      "flight-2026-11-16_1030",
    ]);
  });

  it("leaves photos without a capture time out of every folder", () => {
    const untimed = { ...photo("x1", 0), takenAt: "" };
    const plan = planSort([photo("a1", 0), untimed], []);
    expect(plan.untimed.map((p) => p.name)).toEqual(["x1"]);
    expect(plan.folders.flatMap((f) => f.photos).map((p) => p.name)).toEqual(["a1"]);
  });
});

describe("freeFileName", () => {
  it("keeps a name the folder doesn't use", () => {
    expect(freeFileName("DJI_0001.JPG", new Set(["dji_0002.jpg"]))).toBe("DJI_0001.JPG");
  });

  it("numbers a clashing name, ignoring case as Windows does", () => {
    expect(freeFileName("DJI_0001.JPG", new Set(["dji_0001.jpg"]))).toBe("DJI_0001_2.JPG");
  });

  it("skips numbers that are taken too", () => {
    const taken = new Set(["dji_0001.jpg", "dji_0001_2.jpg"]);
    expect(freeFileName("DJI_0001.JPG", taken)).toBe("DJI_0001_3.JPG");
  });
});
