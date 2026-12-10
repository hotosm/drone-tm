/* eslint-disable camelcase */
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import ErrorMessage from "@Components/common/ErrorMessage";
import { useTypedDispatch, useTypedSelector } from "@Store/hooks";
import { FormControl, Label, Input } from "@Components/common/FormUI";
import { Button } from "@Components/RadixComponents/Button";
import { toast } from "react-toastify";
import { setCreateProjectState } from "@Store/actions/createproject";
import FileUpload from "@Components/common/UploadArea";
import flatten from "@turf/flatten";
import intersect from "@turf/intersect";
import { featureCollection, multiPolygon } from "@turf/helpers";
import type { AllGeoJSON } from "@turf/helpers";
import type { Feature, MultiPolygon, Polygon } from "geojson";
import {
  convertGeojsonToFile,
  hasOutOfRangeCoordinates,
  validateGeoJSON,
} from "@Utils/convertLayerUtils";
import prepareFormData from "@Utils/prepareFormData";
import { getProjectWayPoints, postPreviewSplitBySquare } from "@Services/createproject";
import { m } from "@/paraglide/messages";
import MapSection from "./MapSection";

// Bigger squares can't be flown in one flight. Matches the backend limit.
const MIN_DIMENSION_M = 50;
const MAX_DIMENSION_M = 500;
const TASK_SPLITTER_URL = "https://field.hotosm.org/planner";

export default function GenerateTasks({ formProps }: { formProps: any }) {
  const dispatch = useTypedDispatch();
  const [error, setError] = useState("");
  const isTerrainFollow = useTypedSelector((state) => state.createproject.isTerrainFollow);
  const demType = useTypedSelector((state) => state.createproject.demType);

  const { register, watch } = formProps;
  const {
    front_overlap,
    side_overlap,
    altitude_from_ground,
    gsd_cm_px,
    outline,
    task_split_dimension,
    dem: demFile,
  } = watch();

  const dimension = watch("task_split_dimension");

  const projectArea = useTypedSelector((state) => state.createproject.projectArea);
  const noFlyZone = useTypedSelector((state) => state.createproject.noFlyZone);

  const projectGeojsonFile =
    !!projectArea && convertGeojsonToFile(projectArea as Record<string, any>);
  const noFlyZoneGeojsonFile =
    !!noFlyZone && convertGeojsonToFile(noFlyZone as Record<string, any>);

  const payload = prepareFormData({
    project_geojson: projectGeojsonFile,
    dimension,
    ...(noFlyZone ? { no_fly_zones: noFlyZoneGeojsonFile } : {}), // add no fly zones it there are any
  });

  const {
    mutate: mutateProjectWayPoints,
    data: projectWayPoints,
    isPending: projectWaypointCountIsLoading,
  } = useMutation({
    mutationFn: (projectGeoJsonPayload: Record<string, any>) => {
      const { project_geojson, dem, ...params } = projectGeoJsonPayload;
      return getProjectWayPoints(params, {
        project_geojson,
        dem,
      });
    },
  });

  const { mutate, isPending } = useMutation<any, any, any, unknown>({
    mutationFn: postPreviewSplitBySquare,
    onSuccess: (res: any) => {
      dispatch(setCreateProjectState({ splitGeojson: res.data }));
      toast.success(m.create_generate_task_success());
    },
    onError: (err) => {
      toast.error(err.message);
    },
  });

  // console.log(dem, isTerrainFollow, demType, 'types');

  const uploadTasks = async (files: Record<string, any>[]) => {
    try {
      const geojson: any = await validateGeoJSON(files[0]?.file);
      if (hasOutOfRangeCoordinates(geojson)) {
        toast.error(m.create_aoi_projected_coordinates());
        return false;
      }
      const tasks = flatten(geojson as AllGeoJSON).features as Feature<Polygon>[];
      if (!tasks.every((task) => task.geometry.type === "Polygon")) {
        toast.error(m.create_generate_upload_invalid());
        return false;
      }
      const areas = flatten(projectArea as AllGeoJSON).features as Feature<Polygon>[];
      const aoi = multiPolygon(areas.map((area) => area.geometry.coordinates));
      const clipped = tasks.map((task) =>
        intersect(featureCollection<Polygon | MultiPolygon>([task, aoi])),
      );
      const clippedTasks = flatten(featureCollection(clipped.filter((task) => task !== null)));
      if (!clippedTasks.features.length) {
        toast.error(m.create_generate_upload_invalid());
        return false;
      }
      dispatch(setCreateProjectState({ splitGeojson: clippedTasks, capturedProjectMap: false }));
      return true;
    } catch (err: any) {
      toast.error(err?.message || m.create_aoi_invalid_geojson());
      return false;
    }
  };

  return (
    <div className="naxatw-grid naxatw-h-full naxatw-grid-cols-3 naxatw-gap-5">
      <div className="naxatw-col-span-3 md:naxatw-col-span-1">
        <FormControl>
          <Label>{m.create_generate_dimension_label()}</Label>
          <Input
            placeholder={m.create_generate_dimension_placeholder()}
            type="number"
            className="naxatw-mt-1"
            value={Number.isFinite(dimension) ? dimension : ""}
            min={MIN_DIMENSION_M}
            max={MAX_DIMENSION_M}
            {...register("task_split_dimension", { valueAsNumber: true })}
            onFocus={() => setError("")}
          />
          {error && <ErrorMessage message={error} />}
          <p className="naxatw-text-[#68707F]">{m.create_generate_dimension_range()}</p>
        </FormControl>
        <Button
          withLoader
          isLoading={isPending}
          rightIcon="settings"
          disabled={!dimension}
          className="naxatw-mt-4 naxatw-bg-red"
          onClick={() => {
            if (!projectArea) return () => {};
            if (dimension < MIN_DIMENSION_M || dimension > MAX_DIMENSION_M)
              return setError(m.create_generate_dimension_invalid());
            dispatch(
              setCreateProjectState({
                splitGeojson: null,
                capturedProjectMap: false,
              }),
            );
            const projectWayPointsPayload = {
              front_overlap: front_overlap || 0,
              side_overlap: side_overlap || 0,
              altitude_from_ground: altitude_from_ground || 0,
              gsd_cm_px: gsd_cm_px || 0,
              meters: task_split_dimension,
              project_geojson: convertGeojsonToFile(outline),
              is_terrain_follow: isTerrainFollow,
              dem: isTerrainFollow && demType === "UPLOAD" ? demFile[0]?.file : null,
            };
            mutateProjectWayPoints(projectWayPointsPayload);
            return mutate(payload);
          }}
        >
          {m.create_generate_button()}
        </Button>
        {!projectWaypointCountIsLoading && projectWayPoints && (
          <div className="naxatw-mt-4">
            <p className="naxatw-text-sm naxatw-font-semibold">
              {m.create_generate_waypoints_avg()}
            </p>
            <ul className="naxatw-ml-4 naxatw-list-disc">
              {projectWayPoints?.data?.waypoints && (
                <li>
                  <span className="naxatw-text-blue-500">
                    {m.create_generate_waypoints_mode({
                      count: projectWayPoints?.data?.waypoints,
                    })}
                  </span>
                </li>
              )}
              {projectWayPoints?.data?.waylines && (
                <li>
                  <span className="naxatw-text-green-500">
                    {m.create_generate_waylines_mode({
                      count: projectWayPoints.data.waylines,
                    })}
                  </span>
                </li>
              )}
            </ul>
          </div>
        )}
        <FormControl className="naxatw-mt-6">
          <Label>{m.create_generate_upload_label()}</Label>
          <FileUpload
            name="task_geojson"
            fileAccept=".geojson"
            placeholder={m.create_generate_upload_placeholder()}
            isValid={uploadTasks}
            {...formProps}
          />
          <p className="naxatw-mt-2 naxatw-text-sm naxatw-text-[#68707F]">
            {m.create_generate_bigger_tasks_note()}{" "}
            <a
              href={TASK_SPLITTER_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="naxatw-text-red naxatw-underline"
            >
              {m.create_generate_bigger_tasks_link()}
            </a>
          </p>
        </FormControl>
      </div>
      <div className="naxatw-col-span-3 naxatw-h-[50vh] naxatw-bg-green-50 md:naxatw-col-span-2 md:naxatw-h-full">
        <MapSection />
      </div>
    </div>
  );
}
