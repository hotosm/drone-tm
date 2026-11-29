import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useDispatch } from "react-redux";
import useTaskParams from "@Hooks/useTaskParams";
import { FeatureCollection } from "geojson";
import { toast } from "react-toastify";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LngLatBoundsLike, Map } from "maplibre-gl";
import getBbox from "@turf/bbox";
import centroid from "@turf/centroid";
import { point } from "@turf/helpers";
import { coordAll } from "@turf/meta";
import { useTypedSelector } from "@Store/hooks";
import { useGetTaskByIndexQuery, useGetTaskAssetsInfo, useGetTaskWaypointQuery } from "@Api/tasks";
import { postTaskWaypoint } from "@Services/tasks";
import { useMapLibreGLMap } from "@Components/common/MapLibreComponents";
import { GeojsonType } from "@Components/common/MapLibreComponents/types";
import BaseLayerSwitcherUI from "@Components/common/BaseLayerSwitcher";
import {
  getWaypointModeOptions,
  waypointUpperLimit,
  getDroneModelOptions,
  getActiveDroneModel,
  getGimbalAngleOptions,
  getActiveGimbalAngle,
} from "@Constants/taskDescription";
import {
  setRotationAngle as setFinalRotationAngle,
  setRotatedFlightPlan,
  setSelectedTakeOffPoint,
  setSelectedTakeOffPointOption,
  setTaskAreaPolygon,
  setTaskAssetsInformation,
  setWaypointMode,
  setDroneModel,
  setGimbalAngle,
} from "@Store/actions/droneOperatorTask";
import rotateGeoJSON from "@Utils/rotateGeojsonData";
import RotatingCircle from "@Components/common/RotationCue";
import marker from "@Assets/images/marker.png";
import right from "@Assets/images/rightArrow.png";
import areaIcon from "@Assets/images/area-icon.png";
import { m } from "@/paraglide/messages";
import hasErrorBoundary from "@Utils/hasErrorBoundary";
import { toggleModal } from "@Store/actions/common";
import { mapLayerIDs } from "@Constants/droneOperator";
import { Button } from "@Components/RadixComponents/Button";
import AsyncPopup from "@Components/common/MapLibreComponents/NewAsyncPopup";
import SwitchTab from "@Components/common/SwitchTab";
import Select from "@Components/common/FormUI/Select";
import ToolTip from "@Components/RadixComponents/ToolTip";
import LocateUser from "@Components/common/MapLibreComponents/LocateUser";
import MapContainer from "@Components/common/MapLibreComponents/MapContainer";
import Modal from "@Components/common/Modal";
import VectorLayer from "@Components/common/MapLibreComponents/Layers/VectorLayer";
import GetCoordinatesOnClick from "./GetCoordinatesOnClick";
import ShowInfo from "./ShowInfo";
import Icon from "@Components/common/Icon";

const MapSection = ({ className }: { className?: string }) => {
  const dispatch = useDispatch();
  const queryClient = useQueryClient();
  const { projectId, taskId, taskData, taskIndex, isThermal } = useTaskParams();
  const [popupData, setPopupData] = useState<Record<string, any>>({});
  const [showFlightPlan, setShowFlightPlan] = useState(true);
  const [showTaskArea, setShowTaskArea] = useState(true);
  const [dragging, setDragging] = useState(false);
  const [isRotationEnabled, setIsRotationEnabled] = useState(false);
  const [rotationAngle, setRotationAngle] = useState(0);
  const [allowMissingDem, setAllowMissingDem] = useState(false);
  const [demWarningShown, setDemWarningShown] = useState(false);
  const [showMissingDemModal, setShowMissingDemModal] = useState(false);
  const [initialWaypointData, setInitialWaypointData] = useState<Record<string, any> | null>();
  const [modifiedWaypointModeOptions, setModifiedWaypointModeOptions] =
    useState(getWaypointModeOptions());

  const centroidRef = useRef<[number, number]>(null);

  const waypointMode = useTypedSelector((state) => state.droneOperatorTask.waypointMode);
  const storedDroneModel = useTypedSelector((state) => state.droneOperatorTask.droneModel);
  const storedGimbalAngle = useTypedSelector((state) => state.droneOperatorTask.gimbalAngle);
  const newTakeOffPoint = useTypedSelector((state) => state.droneOperatorTask.selectedTakeOffPoint);
  // const taskAssetsInformation = useTypedSelector(
  //   state => state.droneOperatorTask.taskAssetsInformation,
  // );
  const finalRotationAngle = useTypedSelector((state) => state.droneOperatorTask.rotationAngle);
  const modelOptions = getDroneModelOptions(isThermal);
  const droneModel = getActiveDroneModel(storedDroneModel, isThermal);
  const gimbalAngle = getActiveGimbalAngle(storedGimbalAngle, isThermal);

  const { map, isMapLoaded }: any = useMapLibreGLMap({
    containerId: "dashboard-map",
    mapOptions: {
      zoom: 5,
      center: [84.124, 28.3949],
      maxZoom: 19,
    },
    disableRotation: true,
  });

  const {
    data: taskAssetsInformation,
    // isFetching: taskAssetsInfoLoading,
  }: Record<string, any> = useGetTaskAssetsInfo(projectId as string, taskId as string);

  // Don't regenerate the flightplan once processing has started - the
  // flight is done and the backend call is a waste of resources.
  // IMAGE_UPLOADED is intentionally excluded: partial uploads may still
  // need new flights. If a user needs to re-add photos to a processed
  // task, they must first reset the processing status.
  const taskState = (taskData as any)?.state;
  const isPostFlightState =
    taskState === "IMAGE_PROCESSING_STARTED" ||
    taskState === "IMAGE_PROCESSING_FINISHED" ||
    taskState === "IMAGE_PROCESSING_FAILED";

  const {
    data: taskWayPointsData,
    isLoading: taskWayPointsLoading,
    isFetching: taskWayPointsFetching,
    isError: isTaskWaypointsError,
    error: taskWaypointsError,
  }: any = useGetTaskWaypointQuery(
    projectId as string,
    taskId as string,
    waypointMode as string,
    droneModel,
    finalRotationAngle,
    gimbalAngle,
    {
      enabled: !!(projectId && taskId) && !isPostFlightState,
      select: ({ data }: any) => {
        const modifiedTaskWayPointsData = {
          geojsonListOfPoints: data.results,
          geojsonAsLineString: {
            type: "FeatureCollection",
            features: [
              {
                type: "Feature",
                properties: {},
                geometry: {
                  type: "LineString",
                  // get all coordinates
                  coordinates: coordAll(data.results),
                },
              },
            ],
          },
          battery_warning: data.battery_warning,
          no_fly_return_warning: data.no_fly_return_warning,
          estimated_flight_time_minutes: data.estimated_flight_time_minutes,
          rotationAngle: data.rotation_angle ?? 0,
        };

        return modifiedTaskWayPointsData;
      },
    },
    allowMissingDem,
  );

  useEffect(() => {
    if (!isTaskWaypointsError) {
      setDemWarningShown(false);
      return;
    }

    if (demWarningShown) {
      return;
    }

    const detail = taskWaypointsError?.response?.data?.detail;
    const code = detail?.code;

    if (code === "MISSING_TERRAIN_DEM") {
      setDemWarningShown(true);
      setShowMissingDemModal(true);
      return;
    }

    const message = detail?.message || detail || taskWaypointsError?.message;
    toast.error(message || "Failed to generate task waypoints.");
  }, [isTaskWaypointsError, taskWaypointsError, demWarningShown]);

  useEffect(() => {
    if (taskWayPointsData?.battery_warning) {
      const friendlyModelName = modelOptions.find((drone) => drone.value === droneModel)?.label;

      toast.warn(
        `The estimated flight time of ${taskWayPointsData.estimated_flight_time_minutes} minutes
         exceeds 80% of ${friendlyModelName}'s battery life. Consider splitting the task into smaller parts.`,
      );
    }
    if (taskWayPointsData?.no_fly_return_warning) {
      toast.warn(
        "Returning home early would cross a no-fly zone. Don't press Return to Home mid-flight, and keep enough battery to finish.",
      );
    }
  }, [taskWayPointsData]);

  const { mutate: postWaypoint, isPending: isUpdatingTakeOffPoint } = useMutation<
    any,
    any,
    any,
    unknown
  >({
    mutationFn: postTaskWaypoint,
    onSuccess: async () => {
      queryClient.invalidateQueries({ queryKey: ["task-waypoints"] });
      dispatch(setSelectedTakeOffPoint(null));
      dispatch(setSelectedTakeOffPointOption("current_location"));
    },
    onError: (err: any) => {
      toast.error(err?.response?.data?.detail || err.message);
      dispatch(setSelectedTakeOffPoint(null));
    },
  });

  const taskDataPolygon = useMemo(() => {
    const geometry = (taskData as any)?.outline?.geometry;
    if (!geometry) return null;

    return {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          geometry: {
            type: "Polygon",
            coordinates: geometry.coordinates,
          },
          properties: {},
        },
      ],
    };
  }, [taskData]);
  const taskDataPolygonIsFetching = !taskDataPolygon;

  useEffect(() => {
    if (taskDataPolygon) {
      dispatch(setTaskAreaPolygon(taskDataPolygon));
    }
  }, [taskDataPolygon, dispatch]);

  useEffect(() => {
    if (taskDataPolygon && map) {
      const layers = map.getStyle()?.layers;
      if (layers && layers.length > 0) {
        const firstLayerId = layers[4]?.id; // Get the first layer
        if (firstLayerId) {
          map.moveLayer("task-polygon-layer", firstLayerId); // Move the layer before the first layer
        }
      }
    }
  }, [taskDataPolygon, map]);

  useEffect(() => {
    if (!map || !isMapLoaded || (!taskWayPointsData && !taskDataPolygon)) return;

    if (taskWayPointsData) {
      const bbox = getBbox(
        taskWayPointsData.geojsonAsLineString as FeatureCollection,
      ) as LngLatBoundsLike;
      map?.fitBounds(bbox as LngLatBoundsLike, {
        padding: 105,
        duration: 500,
      });
      return;
    }
    if (taskDataPolygon) {
      const bbox = getBbox(taskDataPolygon as FeatureCollection) as LngLatBoundsLike;
      map?.fitBounds(bbox as LngLatBoundsLike, {
        padding: 105,
        duration: 500,
      });
    }
  }, [map, isMapLoaded, taskWayPointsData, taskDataPolygon]);

  // rotation***start**************************

  // The angle the rendered plan was built at, which auto-alignment makes non-zero
  const effectiveRotationAngle: number = taskWayPointsData?.rotationAngle ?? 0;

  // Match the pivot the backend grids around
  useEffect(() => {
    if (!taskDataPolygon) return;
    centroidRef.current = centroid(taskDataPolygon as FeatureCollection).geometry.coordinates as [
      number,
      number,
    ];
  }, [taskDataPolygon]);

  useEffect(() => {
    if (dragging) return;
    setRotationAngle(effectiveRotationAngle);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveRotationAngle]);

  const previewRotation = rotationAngle - effectiveRotationAngle;

  // Approximates the regenerated grid until the operator saves, pinning the take off point
  const previewWaypointData = useMemo(() => {
    if (!previewRotation || !taskWayPointsData) return null;

    const pivot = centroidRef.current ?? undefined;
    const pointFeatures = taskWayPointsData.geojsonListOfPoints?.features ?? [];
    if (pointFeatures.length < 2) return null;

    const [takeOffFeature, ...flightFeatures] = pointFeatures;
    const rotatedPoints = rotateGeoJSON(
      { type: "FeatureCollection", features: flightFeatures } as FeatureCollection,
      -previewRotation, // turf rotates clockwise, the backend anticlockwise
      pivot,
    ) as FeatureCollection;

    const features = [takeOffFeature, ...rotatedPoints.features];

    return {
      ...taskWayPointsData,
      geojsonListOfPoints: { type: "FeatureCollection", features },
      geojsonAsLineString: {
        type: "FeatureCollection",
        features: [
          {
            type: "Feature",
            properties: {},
            geometry: {
              type: "LineString",
              coordinates: coordAll({
                type: "FeatureCollection",
                features,
              } as FeatureCollection),
            },
          },
        ],
      },
    };
  }, [previewRotation, taskWayPointsData]);

  const displayedWaypointData = previewWaypointData ?? taskWayPointsData;

  useEffect(() => {
    if (!taskWayPointsData) {
      return;
    }

    const numberOfFeatures = taskWayPointsData?.geojsonListOfPoints.features.length;

    if (numberOfFeatures > waypointUpperLimit) {
      setModifiedWaypointModeOptions(
        modifiedWaypointModeOptions.map((option) => {
          if (option.label === "Waypoints") {
            return {
              icon: "info",
              message: `> 200 waypoints detected. If you are using a DJI RC-2 controller or low-spec device with RC-N2,
                then Waylines mode is recommended to avoid device input lag and delay due to an excessive number of waypoints.`,
              ...option,
            };
          }
          return option;
        }),
      );
    }
  }, [taskWayPointsData]);

  useEffect(() => {
    if (!taskWayPointsData || initialWaypointData) return;
    setInitialWaypointData(taskWayPointsData);
  }, [initialWaypointData, taskWayPointsData]);

  // to set bulk of ids (waypoint, way line and arrow symbols )
  function setVisibilityOfLayers(layerIds: string[], visibility: string) {
    layerIds.forEach((layerId) => {
      if (map?.getLayer(layerId)) {
        map?.setLayoutProperty(layerId, "visibility", visibility);
      }
    });
  }

  useEffect(() => {
    if (!taskWayPointsData) return;
    dispatch(
      setRotatedFlightPlan({
        geojsonListOfPoints: taskWayPointsData.geojsonListOfPoints,
        geojsonAsLineString: taskWayPointsData.geojsonAsLineString,
      }),
    );
  }, [taskWayPointsData, dispatch]);

  // *********rotation end *******************

  const getPopupUI = useCallback(() => {
    const lat = popupData?.coordinates?.lat?.toFixed(8);
    const lng = popupData?.coordinates?.lng?.toFixed(8);
    const isTakeOffPoint = popupData?.index === 0;
    const googleMapsUrl = `https://www.google.com/maps/search/?api=1&query=${lat},${lng}`;

    return (
      <div>
        <center>
          <h3>{popupData?.index}</h3>
          <div className="naxatw-flex naxatw-items-center naxatw-justify-center naxatw-gap-1">
            <p>
              {lat},&nbsp;{lng}
            </p>
            <span
              id="copy-coords-btn"
              data-coords={`${lat}, ${lng}`}
              className="naxatw-cursor-pointer naxatw-rounded naxatw-p-0.5 hover:naxatw-bg-grey-200"
              title={m.drone_task_popup_copy_coordinates()}
            >
              <i className="material-symbols-outlined" style={{ fontSize: "16px" }}>
                content_copy
              </i>
            </span>
            {isTakeOffPoint && (
              <span
                id="download-gpx-btn"
                data-lat={lat}
                data-lng={lng}
                className="naxatw-cursor-pointer naxatw-rounded naxatw-p-0.5 hover:naxatw-bg-grey-200"
                title={m.drone_task_popup_download_coordinates()}
              >
                <i className="material-symbols-outlined" style={{ fontSize: "16px" }}>
                  download
                </i>
              </span>
            )}
          </div>
        </center>
        <div className="naxatw-flex naxatw-flex-col naxatw-gap-2">
          <p className="naxatw-text-base">
            {m.drone_task_popup_speed_label()} {popupData?.speed} m/s
          </p>
          {popupData?.elevation && (
            <p className="naxatw-text-base">
              {m.drone_task_popup_elevation_label()} {popupData?.elevation} meter
            </p>
          )}
          <p className="naxatw-text-base">
            {m.drone_task_popup_take_photo_label()}{" "}
            {popupData?.take_photo ? m.common_yes() : m.common_no()}
          </p>
          <p className="naxatw-text-base">
            {m.drone_task_gimbal_angle_label()}: {popupData?.gimbal_angle} degree
          </p>
          <p className="naxatw-text-base">
            {m.drone_task_popup_heading_label()} {popupData?.heading}
          </p>
          {popupData?.altitude && (
            <p className="naxatw-text-base">
              {m.drone_task_altitude_label()}: {popupData?.altitude} meter
            </p>
          )}
          {isTakeOffPoint && (
            <a
              href={googleMapsUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="naxatw-flex naxatw-items-center naxatw-justify-center naxatw-gap-1 naxatw-rounded naxatw-bg-red naxatw-px-3 naxatw-py-1.5 naxatw-text-sm naxatw-text-white naxatw-no-underline hover:naxatw-opacity-80"
            >
              <i className="material-symbols-outlined" style={{ fontSize: "16px" }}>
                map
              </i>
              {m.drone_task_popup_open_google_maps()}
            </a>
          )}
        </div>
      </div>
    );
  }, [popupData]);

  // attach click handler for copy-coords button in popup (rendered via renderToString)
  // sibling button to download coordinates as a gpx file
  useEffect(() => {
    function handleCopyCoords(e: MouseEvent) {
      const btn = (e.target as HTMLElement).closest("#copy-coords-btn");
      if (!btn) return;
      const coords = btn.getAttribute("data-coords");
      if (coords) {
        navigator.clipboard.writeText(coords);
        toast.success(m.drone_task_popup_coordinates_copied());
      }
    }
    function handleDownloadGpx(e: MouseEvent) {
      const btn = (e.target as HTMLElement).closest("#download-gpx-btn");
      if (!btn) return;
      const lat = btn.getAttribute("data-lat");
      const lng = btn.getAttribute("data-lng");
      if (!lat || !lng) return;
      const gpx = `<?xml version="1.0" encoding="UTF-8"?>
      <gpx version="1.1" creator="DroneTM" xmlns="http://www.topografix.com/GPX/1/1">
        <wpt lat="${lat}" lon="${lng}">
          <name>Takeoff Point</name>
        </wpt>
      </gpx>`;

      const blob = new Blob([gpx], { type: "application/gpx+xml" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "takeoff-point.gpx";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      toast.success(m.drone_task_popup_coordinates_downloaded());
    }
    document.addEventListener("click", handleCopyCoords);
    document.addEventListener("click", handleDownloadGpx);
    return () => {
      document.removeEventListener("click", handleCopyCoords);
      document.removeEventListener("click", handleDownloadGpx);
    };
  }, []);

  // toggle layers

  function handleRotationToggle() {
    if (!map || !isMapLoaded) return;
    if (isRotationEnabled) setRotationAngle(effectiveRotationAngle); // discard preview
    setIsRotationEnabled(!isRotationEnabled);
  }

  const handleSaveRotation = () => {
    dispatch(setFinalRotationAngle(rotationAngle));
    setIsRotationEnabled(false);
  };

  const handleToggleFlightPlan = () => {
    if (!map || !isMapLoaded) return;
    setVisibilityOfLayers(mapLayerIDs, `${!showFlightPlan ? "visible" : "none"}`);
    setShowFlightPlan(!showFlightPlan);
  };

  const handleToggleTaskArea = () => {
    map?.setLayoutProperty("task-polygon-layer", "visibility", showTaskArea ? "none" : "visible");
    setShowTaskArea(!showTaskArea);

    if (taskDataPolygon && !showTaskArea && map) {
      const bbox = getBbox(taskDataPolygon as FeatureCollection) as LngLatBoundsLike;
      map?.fitBounds(bbox as LngLatBoundsLike, {
        padding: 105,
        duration: 500,
      });
    }
  };

  // end toggle layers

  const zoomToExtent = () => {
    if (taskWayPointsData) {
      const bbox = getBbox(
        taskWayPointsData.geojsonAsLineString as FeatureCollection,
      ) as LngLatBoundsLike;
      map?.fitBounds(bbox as LngLatBoundsLike, {
        padding: 105,
        duration: 500,
      });
    }
  };

  const handleSaveStartingPoint = () => {
    const { geometry: startingPonyGeometry } = newTakeOffPoint as Record<string, any>;
    const [lng, lat] = startingPonyGeometry.coordinates;
    postWaypoint({
      projectId,
      taskId,
      mode: waypointMode,
      rotationAngle: finalRotationAngle,
      droneModel: droneModel,
      allowMissingDem,
      takeOffPoint: {
        longitude: lng,
        latitude: lat,
      },
      gimbalAngle: gimbalAngle,
    });
  };

  // Clean up on unmount
  useEffect(
    () => () => {
      dispatch(setSelectedTakeOffPoint(null));
      dispatch(setSelectedTakeOffPointOption("current_location"));
      dispatch(setFinalRotationAngle(null));
      dispatch(
        setTaskAssetsInformation({
          total_image_uploaded: 0,
          assets_url: "",
          state: "",
        }),
      );
    },
    [dispatch],
  );

  return (
    <div
      className={`naxatw-relative naxatw-h-[calc(100vh-180px)] naxatw-w-full naxatw-rounded-xl naxatw-bg-gray-200 max-lg:[&_.maplibregl-ctrl-bottom-right]:naxatw-bottom-12 ${className}`}
    >
      <Modal
        show={showMissingDemModal}
        title={m.drone_task_no_dem_found()}
        className="naxatw-w-[92vw] naxatw-max-w-[32rem]"
        onClose={() => {
          setShowMissingDemModal(false);
          toast.warn(m.drone_task_missing_dem_canceled());
        }}
      >
        <div className="naxatw-space-y-4">
          <p className="naxatw-text-sm naxatw-text-[#7A7676]">
            {m.drone_task_missing_dem_blocked()}
          </p>
          <p className="naxatw-text-sm naxatw-text-[#7A7676]">
            {m.drone_task_missing_dem_override()}
          </p>
          <div className="naxatw-flex naxatw-justify-end naxatw-gap-2">
            <Button
              variant="outline"
              onClick={() => {
                setShowMissingDemModal(false);
                toast.warn(m.drone_task_missing_dem_canceled());
              }}
            >
              {m.common_cancel()}
            </Button>
            <Button
              className="naxatw-bg-red"
              onClick={() => {
                setShowMissingDemModal(false);
                setAllowMissingDem(true);
              }}
            >
              {m.drone_task_generate_anyway()}
            </Button>
          </div>
        </div>
      </Modal>

      <MapContainer
        map={map}
        isMapLoaded={isMapLoaded}
        containerId="dashboard-map"
        style={{
          width: "100%",
          height: "100%",
        }}
      >
        <BaseLayerSwitcherUI />
        <LocateUser />

        <VectorLayer
          map={map as Map}
          id="task-polygon"
          visibleOnMap={!!taskDataPolygon && !taskDataPolygonIsFetching}
          geojson={taskDataPolygon as GeojsonType}
          interactions={["feature"]}
          layerOptions={{
            type: "fill",
            paint: {
              "fill-color": "#98BBC8",
              "fill-outline-color": "#484848",
              "fill-opacity": 0.6,
            },
          }}
        />

        {/* task waypoints/way lines plot */}
        {/* render line, points and image (only if index is 0)  */}
        {displayedWaypointData &&
          !taskWayPointsLoading && [
            <VectorLayer
              key="waypoint-line"
              id="waypoint-line"
              geojson={displayedWaypointData?.geojsonAsLineString as GeojsonType}
              visibleOnMap={!!displayedWaypointData}
              layerOptions={{
                type: "line",
                paint: {
                  "line-color": "#000000",
                  "line-width": 1,
                  "line-dasharray": [6, 3],
                },
              }}
              hasImage
              image={right}
              symbolPlacement="line"
              iconAnchor="center"
            />,
            <VectorLayer
              key="waypoint-points"
              id="waypoint-points"
              geojson={displayedWaypointData?.geojsonListOfPoints as GeojsonType}
              visibleOnMap={!!displayedWaypointData}
              interactions={["feature"]}
              layerOptions={{
                type: "circle",
                paint: {
                  "circle-color": "#176149",
                  "circle-stroke-width": 2,
                  "circle-stroke-color": "red",
                  "circle-stroke-opacity": 1,
                  "circle-opacity": [
                    "match",
                    ["get", "index"],
                    0,
                    0,
                    Number(
                      // @ts-ignore
                      // eslint-disable-next-line no-unsafe-optional-chaining
                      displayedWaypointData?.geojsonListOfPoints?.features?.length - 1,
                    ),
                    0,
                    1,
                  ],
                },
              }}
            />,
            <VectorLayer
              key="waypoint-points-image"
              id="waypoint-points-image"
              geojson={displayedWaypointData?.geojsonListOfPoints as GeojsonType}
              visibleOnMap={!!displayedWaypointData}
              layerOptions={{}}
              hasImage
              image={marker}
              iconAnchor="bottom"
              imageLayerOptions={{
                filter: ["==", "index", 0],
              }}
            />,
          ]}

        {/* end of waypoint/way line plot */}

        {/* Update take off point */}
        <div className="naxatw-absolute naxatw-bottom-3 naxatw-right-[calc(50%-5.4rem)] naxatw-z-30 naxatw-h-fit lg:naxatw-right-3 lg:naxatw-top-3">
          <Button
            withLoader
            leftIcon="place"
            className="naxatw-w-[11.8rem] naxatw-bg-red"
            onClick={() => {
              if (newTakeOffPoint) {
                handleSaveStartingPoint();
              } else {
                dispatch(toggleModal("update-flight-take-off-point"));
              }
            }}
            isLoading={isUpdatingTakeOffPoint}
          >
            {newTakeOffPoint ? m.task_takeoff_save() : m.task_takeoff_change()}
          </Button>
        </div>
        {newTakeOffPoint && typeof newTakeOffPoint !== "string" && (
          <VectorLayer
            map={map as Map}
            isMapLoaded={isMapLoaded}
            id="new-take-Off-Point"
            geojson={newTakeOffPoint as GeojsonType}
            visibleOnMap
            layerOptions={{}}
            hasImage
            image={marker}
            iconAnchor="bottom"
          />
        )}

        {newTakeOffPoint === "place_on_map" && (
          <GetCoordinatesOnClick
            getCoordinates={(coordinates: Record<string, any>) =>
              dispatch(setSelectedTakeOffPoint(point([coordinates.lng, coordinates?.lat])))
            }
          />
        )}

        {newTakeOffPoint === "place_on_map" && (
          <ShowInfo
            heading={m.task_takeoff_choose_starting_point()}
            message={m.task_takeoff_choose_on_map_help()}
          />
        )}
        {/* Update take off end */}

        {/* rotating tool */}
        {isRotationEnabled && (
          <div className="naxatw-absolute naxatw-bottom-10 naxatw-right-[calc(50%-5.4rem)] naxatw-z-30 lg:naxatw-right-2 lg:naxatw-top-10">
            <RotatingCircle
              setRotation={setRotationAngle}
              rotation={rotationAngle}
              dragging={dragging}
              setDragging={setDragging}
            />
          </div>
        )}

        {isRotationEnabled && (
          <div className="naxatw-absolute naxatw-bottom-3 naxatw-right-[calc(50%-5.4rem)] naxatw-z-30 naxatw-h-fit lg:naxatw-right-3 lg:naxatw-top-3">
            <Button
              withLoader
              leftIcon="rotate_90_degrees_cw"
              className="naxatw-w-[11.8rem] naxatw-bg-red"
              onClick={handleSaveRotation}
              disabled={previewRotation === 0}
              isLoading={taskWayPointsFetching}
            >
              {m.drone_task_save_rotation()}
            </Button>
          </div>
        )}

        {/* rotating tool end */}

        <AsyncPopup
          map={map as Map}
          showPopup={(feature: Record<string, any>) =>
            feature?.source === "waypoint-points" || feature?.source === "waypoint-points-image"
          }
          popupUI={getPopupUI}
          fetchPopupData={(properties: Record<string, any>) => {
            setPopupData(properties);
          }}
          hideButton
          getCoordOnProperties
        />

        <div className="flex gap-3 lg:gap-6 naxatw-absolute naxatw-right-3 naxatw-top-3 naxatw-z-10 lg:naxatw-right-64">
          <Select
            options={modelOptions}
            labelKey="label"
            valueKey="value"
            selectedOption={droneModel}
            onChange={(value: string | number) => {
              dispatch(setDroneModel(value));
            }}
            className="naxatw-w-40 naxatw-bg-[#F4F7FE]"
            placeholder={m.flight_gap_select_model_placeholder()}
          />

          <SwitchTab
            activeClassName="naxatw-bg-red naxatw-text-white"
            options={getGimbalAngleOptions(isThermal)}
            labelKey="label"
            valueKey="value"
            selectedValue={gimbalAngle}
            onChange={(value: Record<string, any>) => {
              dispatch(setGimbalAngle(value.value));
            }}
          />

          <SwitchTab
            activeClassName="naxatw-bg-red naxatw-text-white"
            options={modifiedWaypointModeOptions}
            labelKey="label"
            valueKey="value"
            selectedValue={waypointMode}
            onChange={(value: Record<string, any>) => {
              dispatch(setWaypointMode(value.value));
            }}
          />
        </div>

        {/* additional controls */}
        <div className="naxatw-absolute naxatw-left-[0.575rem] naxatw-top-[5.75rem] naxatw-z-30 naxatw-flex naxatw-h-fit naxatw-w-fit naxatw-flex-col naxatw-gap-3">
          <ToolTip message={m.drone_task_enable_rotation()} className="naxatw-mt-[-4px]">
            <Button
              className={`naxatw-grid naxatw-h-[1.85rem] naxatw-place-items-center naxatw-border !naxatw-p-[0.315rem] ${isRotationEnabled ? "naxatw-border-red naxatw-bg-[#ffe0e0]" : "naxatw-border-gray-400 naxatw-bg-[#F5F5F5]"}`}
              onClick={() => handleRotationToggle()}
            >
              <Icon
                name="rotate_90_degrees_cw"
                iconSymbolType="material-icons"
                className="!naxatw-text-xl !naxatw-text-black"
              />
            </Button>
          </ToolTip>
          <ToolTip message={m.drone_task_show_flight_plan()} className="naxatw-mt-[-4px]">
            <Button
              className={`naxatw-grid naxatw-h-[1.85rem] naxatw-place-items-center naxatw-border !naxatw-p-[0.315rem] ${showFlightPlan ? "naxatw-border-red naxatw-bg-[#ffe0e0]" : "naxatw-border-gray-400 naxatw-bg-[#F5F5F5]"}`}
              onClick={() => handleToggleFlightPlan()}
            >
              <Icon
                name="flight_take_off"
                iconSymbolType="material-icons"
                className="naxatw-w-[1.25rem] !naxatw-text-xl !naxatw-text-black"
              />
            </Button>
          </ToolTip>

          <Button
            variant="ghost"
            className={`naxatw-flex naxatw-h-[1.85rem] naxatw-w-[] naxatw-items-center naxatw-justify-center naxatw-border !naxatw-px-[0.315rem] ${showTaskArea ? "naxatw-border-red naxatw-bg-[#ffe0e0]" : "naxatw-border-gray-400 naxatw-bg-[#F5F5F5]"}`}
            onClick={() => handleToggleTaskArea()}
            title={m.map_button_task_area()}
          >
            <div className="naxatw-h-4 naxatw-w-4">
              <img src={areaIcon} alt="area-icon" />
            </div>
          </Button>

          <ToolTip message={m.drone_task_zoom_to_task_area()} className="naxatw-mt-[-4px]">
            <Button
              className="naxatw-grid naxatw-h-[1.85rem] naxatw-place-items-center naxatw-border naxatw-border-gray-400 naxatw-bg-[#F5F5F5] !naxatw-p-[0.315rem]"
              onClick={() => zoomToExtent()}
            >
              <Icon
                name="zoom_out_map"
                iconSymbolType="material-icons"
                className="naxatw-w-[1.25rem] !naxatw-text-xl !naxatw-text-black"
              />
            </Button>
          </ToolTip>
        </div>
      </MapContainer>
    </div>
  );
};

export default hasErrorBoundary(MapSection);
