// Task number badges drawn to canvas, so no glyph server is needed
import { useEffect, useMemo } from "react";
import { MapStyleImageMissingEvent } from "maplibre-gl";
import bbox from "@turf/bbox";
import booleanPointInPolygon from "@turf/boolean-point-in-polygon";
import centroid from "@turf/centroid";
import { Feature, FeatureCollection, MultiPolygon, Polygon, Position } from "geojson";
import { useMap } from "../MapContext";
import { GeojsonType } from "../types";
import VectorLayer from "./VectorLayer";

const IMAGE_PREFIX = "task-label-";
const PIXEL_RATIO = 2;
const BADGE_HEIGHT = 18;
const BADGE_PADDING_X = 5;
const BADGE_FONT = "bold 11px sans-serif";

const PLACEMENTS = {
  bottom: { heightRatio: 0.08, anchor: "bottom" },
  center: { heightRatio: 0.5, anchor: "center" },
} as const;

type TaskPolygon = Feature<Polygon | MultiPolygon>;

function drawBadge(label: string) {
  const ctx = document.createElement("canvas").getContext("2d")!;
  ctx.font = BADGE_FONT;
  const textWidth = Math.ceil(ctx.measureText(label).width);
  const width = Math.max(BADGE_HEIGHT, textWidth + 2 * BADGE_PADDING_X);

  // Resizing resets context state
  ctx.canvas.width = width * PIXEL_RATIO;
  ctx.canvas.height = BADGE_HEIGHT * PIXEL_RATIO;
  ctx.scale(PIXEL_RATIO, PIXEL_RATIO);

  ctx.fillStyle = "#ffffff";
  ctx.strokeStyle = "#484848";
  ctx.beginPath();
  ctx.roundRect(0.5, 0.5, width - 1, BADGE_HEIGHT - 1, BADGE_HEIGHT / 2);
  ctx.fill();
  ctx.stroke();

  ctx.font = BADGE_FONT;
  ctx.fillStyle = "#212121";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label, width / 2, BADGE_HEIGHT / 2 + 0.5);

  return ctx.getImageData(0, 0, ctx.canvas.width, ctx.canvas.height);
}

function labelPosition(task: TaskPolygon, heightRatio: number): Position {
  const [minLng, minLat, maxLng, maxLat] = bbox(task);
  const position = [(minLng + maxLng) / 2, minLat + (maxLat - minLat) * heightRatio];
  if (booleanPointInPolygon(position, task)) return position;
  return centroid(task).geometry.coordinates;
}

interface ITaskLabelLayerProps {
  id: string;
  tasks: FeatureCollection;
  indexProperty: string;
  placement: keyof typeof PLACEMENTS;
}

export default function TaskLabelLayer({
  id,
  tasks,
  indexProperty,
  placement,
}: ITaskLabelLayerProps) {
  const { map } = useMap();
  const { heightRatio, anchor } = PLACEMENTS[placement];

  const labelPoints = useMemo(
    () => ({
      type: "FeatureCollection",
      features: (tasks.features as TaskPolygon[]).map((task) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: labelPosition(task, heightRatio) },
        properties: { index: task.properties?.[indexProperty] },
      })),
    }),
    [tasks, indexProperty, heightRatio],
  );

  useEffect(() => {
    if (!map) return undefined;
    const onImageMissing = ({ id: imageId }: MapStyleImageMissingEvent) => {
      if (!imageId.startsWith(IMAGE_PREFIX) || map.hasImage(imageId)) return;
      const badge = drawBadge(imageId.slice(IMAGE_PREFIX.length));
      map.addImage(imageId, badge, { pixelRatio: PIXEL_RATIO });
    };
    map.on("styleimagemissing", onImageMissing);
    return () => {
      map.off("styleimagemissing", onImageMissing);
    };
  }, [map]);

  return (
    <VectorLayer
      id={id}
      geojson={labelPoints as GeojsonType}
      layerOptions={{
        type: "symbol",
        layout: {
          "icon-image": ["concat", IMAGE_PREFIX, ["to-string", ["get", "index"]]],
          "icon-anchor": anchor,
        },
      }}
    />
  );
}
