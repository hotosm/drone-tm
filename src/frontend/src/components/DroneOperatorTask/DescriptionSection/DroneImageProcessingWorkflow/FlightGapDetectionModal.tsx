import { useState, useEffect, useCallback, useRef } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  Map as MapLibreMap,
  NavigationControl,
  AttributionControl,
  LngLatBoundsLike,
} from "maplibre-gl";
import bbox from "@turf/bbox";
import { toast } from "react-toastify";
import {
  FlightGapDetectionData,
  getFlightGapDetectionData,
  downloadFlightGapGenerationPlan,
} from "@Services/classification";
import { FlexRow } from "@Components/common/Layouts";
import { Button } from "@Components/RadixComponents/Button";
import Select from "@Components/common/FormUI/Select";
import MapContainer from "@Components/common/MapLibreComponents/MapContainer";
import VectorLayer from "@Components/common/MapLibreComponents/Layers/VectorLayer";
import BaseLayerSwitcherUI from "@Components/common/BaseLayerSwitcher";
import { GeojsonType } from "@Components/common/MapLibreComponents/types";
import AsyncPopup from "@Components/common/MapLibreComponents/NewAsyncPopup";
import { useGetProjectsDetailQuery } from "@Api/projects";
import { getDroneModelOptions } from "@Constants/taskDescription";
import { isThermalOutput } from "@Utils/index";
import { m } from "@/paraglide/messages";

interface FlightGapDetectionModalProps {
  isOpen: boolean;
  onClose: () => void;
  projectId: string;
  taskId: string;
  taskIndex: number;
  gapAnalysisData: FlightGapDetectionData | null;
}

const FlightGapDetectionModal = ({
  isOpen,
  onClose,
  projectId,
  taskId,
  taskIndex,
  gapAnalysisData,
}: FlightGapDetectionModalProps) => {
  const [map, setMap] = useState<MapLibreMap | null>(null);
  const [isMapLoaded, setIsMapLoaded] = useState(false);
  const [isStyleReady, setIsStyleReady] = useState(false);
  const [popupData, setPopupData] = useState<Record<string, any>>();
  const [selectedImageId, setSelectedImageId] = useState<string | null>(null);
  const [manualGapData, setManualGapData] = useState<GeoJSON.FeatureCollection | null>(null);
  const [currentGapData, setCurrentGapData] = useState<FlightGapDetectionData | null>(
    gapAnalysisData,
  );
  const [selectedDroneType, setSelectedDroneType] = useState<string | null>(
    gapAnalysisData?.drone_type ?? null,
  );
  const hasFitRef = useRef(false);
  const { data: projectData } = useGetProjectsDetailQuery(projectId);
  const isThermal = isThermalOutput((projectData as any)?.final_output);

  // Reset map when modal closes
  useEffect(() => {
    if (!isOpen && map) {
      map.remove();
      setMap(null);
      setIsMapLoaded(false);
      setIsStyleReady(false);
      hasFitRef.current = false;
    }
  }, [isOpen]);

  useEffect(() => {
    setCurrentGapData(gapAnalysisData);
    setManualGapData(gapAnalysisData?.gap_polygons ?? null);
    setSelectedDroneType(gapAnalysisData?.drone_type ?? null);
    hasFitRef.current = false;
  }, [gapAnalysisData]);

  // Initialize map after data is loaded and DOM is ready
  useEffect(() => {
    if (!isOpen || !currentGapData || map) return;

    // Use a small delay to ensure DOM is rendered after loading state changes
    const timer = setTimeout(() => {
      const container = document.getElementById("flight-gap-analysis-map");
      if (!container) {
        console.error("Map container not found");
        return;
      }

      const mapInstance = new MapLibreMap({
        container: container,
        style: { version: 8, sources: {}, layers: [] },
        center: [0, 0],
        zoom: 2,
        maxZoom: 22,
        attributionControl: false,
        renderWorldCopies: false,
      });

      mapInstance.on("load", () => {
        setIsMapLoaded(true);
        // Additional delay to ensure style is fully ready
        setTimeout(() => {
          if (mapInstance.getStyle()) {
            setIsStyleReady(true);
          }
        }, 100);
      });

      mapInstance.dragRotate.disable();
      mapInstance.touchZoomRotate.disableRotation();

      setMap(mapInstance);
    }, 100);

    return () => clearTimeout(timer);
  }, [isOpen, currentGapData, map]);

  // Add map controls
  useEffect(() => {
    if (isMapLoaded && map) {
      map.addControl(new NavigationControl(), "top-right");
      map.addControl(new AttributionControl({ compact: true }), "bottom-right");
    }
  }, [isMapLoaded, map]);

  // Fit to task extent with appropriate zoom, matching the verification modal behavior
  useEffect(() => {
    if (
      !map ||
      !isMapLoaded ||
      !isStyleReady ||
      !currentGapData?.task_geometry ||
      hasFitRef.current
    )
      return;
    hasFitRef.current = true;

    try {
      const geojson = {
        type: "FeatureCollection" as const,
        features: [currentGapData.task_geometry],
      };
      const [minLng, minLat, maxLng, maxLat] = bbox(geojson);
      map.fitBounds(
        [
          [minLng, minLat],
          [maxLng, maxLat],
        ] as LngLatBoundsLike,
        {
          padding: 60,
          maxZoom: 17,
          duration: 300,
        },
      );
    } catch {
      // ignore invalid geometry
    }
  }, [map, isMapLoaded, isStyleReady, currentGapData]);

  // Convert images to GeoJSON for map display
  const imagesGeoJson = useCallback(() => {
    if (!currentGapData?.images) return null;

    const features = currentGapData.images.features.flatMap((img) => {
      const properties = img.properties;
      if (!properties || !img.geometry || img.geometry.type !== "Point") {
        return [];
      }

      return [
        {
          type: "Feature" as const,
          properties: {
            id: properties.id,
            filename: properties.filename,
            status: properties.status,
            thumbnail_url: properties.thumbnail_url,
            url: properties.url,
          },
          geometry: img.geometry,
        },
      ];
    });

    return {
      type: "FeatureCollection" as const,
      features,
    };
  }, [currentGapData]);

  const getPopupUI = useCallback(
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    (_properties: Record<string, any>) => {
      if (!popupData) {
        return <div>{m.common_loading()}</div>;
      }

      return (
        <div className="naxatw-flex naxatw-max-w-[300px] naxatw-flex-col naxatw-gap-2">
          <p className="naxatw-truncate naxatw-text-sm naxatw-font-medium">{popupData.filename}</p>
          {(popupData.thumbnail_url || popupData.url) && (
            <img
              src={popupData.thumbnail_url || popupData.url}
              alt={popupData.filename}
              className="naxatw-h-auto naxatw-w-full naxatw-rounded"
            />
          )}
          <p className="naxatw-text-xs naxatw-capitalize">
            {m.common_status_label()} {popupData.status?.replace("_", " ")}
          </p>
        </div>
      );
    },
    [popupData],
  );

  // Manual gaps modified and finalized by user
  const finalizeGapMutation = useMutation({
    mutationFn: (gapPolygons: GeoJSON.FeatureCollection) =>
      getFlightGapDetectionData(projectId, taskId, {
        manualGapPolygons: gapPolygons,
        droneType: selectedDroneType,
      }),
    onSuccess: (data) => {
      setCurrentGapData(data);
      setManualGapData(data.gap_polygons);
      setSelectedDroneType(data.drone_type ?? selectedDroneType);

      toast.info(data.message || m.flight_gap_gaps_updated_no_plan());
    },
    onError: (error: any) => {
      const message =
        error?.response?.data?.detail || error.message || m.flight_gap_finalize_failed();
      toast.error(message);
    },
  });

  const handleDownloadPlan = async () => {
    if (!currentGapData || !selectedDroneType) {
      toast.error(m.flight_gap_select_drone_model_first());
      return;
    }

    try {
      const blob = await downloadFlightGapGenerationPlan(projectId, taskId, {
        manualGapPolygons: manualGapData,
        gapType: currentGapData.gap_type,
        droneType: selectedDroneType,
        altitude: currentGapData.altitude,
        rotation: currentGapData.rotation,
        overlap: currentGapData.overlap,
      });

      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `reflight_task_${taskIndex}.kmz`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);

      toast.success(m.flight_gap_plan_downloaded());
    } catch (error: any) {
      const detail = error?.response?.data?.detail;
      toast.error(detail || m.flight_gap_generate_failed());
    }
  };

  if (!isOpen || !currentGapData) return null;

  const imageGeoJsonData = imagesGeoJson();
  const taskGeometryGeoJson = {
    type: "FeatureCollection" as const,
    features: [currentGapData.task_geometry],
  } as unknown as GeojsonType;

  return (
    <div className="naxatw-fixed naxatw-inset-0 naxatw-z-[9999] naxatw-flex naxatw-items-center naxatw-justify-center naxatw-bg-black naxatw-bg-opacity-50">
      <div className="naxatw-relative naxatw-flex naxatw-h-[90vh] naxatw-w-[90vw] naxatw-flex-col naxatw-rounded-lg naxatw-bg-white naxatw-shadow-xl">
        {/* Header */}
        <div className="naxatw-flex naxatw-items-center naxatw-justify-between naxatw-border-b naxatw-px-6 naxatw-py-4">
          <div>
            <h2 className="naxatw-text-xl naxatw-font-semibold naxatw-text-gray-800">
              {m.flight_gap_analysis_title({ taskIndex })}
            </h2>
            <p className="naxatw-text-sm naxatw-text-gray-500">
              {m.flight_gap_review_finalize_desc()}
            </p>
          </div>
          <button
            onClick={onClose}
            className="naxatw-rounded-full naxatw-p-2 naxatw-text-gray-500 hover:naxatw-bg-gray-100"
          >
            <span className="material-icons">close</span>
          </button>
        </div>

        <div className="naxatw-flex naxatw-flex-1 naxatw-overflow-hidden">
          {/* Map Section */}
          <div className="naxatw-relative naxatw-flex-1">
            <MapContainer
              map={map}
              isMapLoaded={isMapLoaded}
              containerId="flight-gap-analysis-map"
              style={{
                width: "100%",
                height: "100%",
              }}
            >
              <BaseLayerSwitcherUI />
              {/* Task polygon */}
              {map && isMapLoaded && isStyleReady && currentGapData?.task_geometry && (
                <VectorLayer
                  map={map}
                  isMapLoaded={isMapLoaded}
                  id="task-polygon"
                  geojson={taskGeometryGeoJson}
                  visibleOnMap={true}
                  layerOptions={{
                    type: "fill",
                    paint: {
                      "fill-color": "#98BBC8",
                      "fill-outline-color": "#484848",
                      "fill-opacity": 0.4,
                    },
                  }}
                />
              )}

              {/* Task polygon outline */}
              {map && isMapLoaded && isStyleReady && currentGapData?.task_geometry && (
                <VectorLayer
                  map={map}
                  isMapLoaded={isMapLoaded}
                  id="task-polygon-outline"
                  geojson={taskGeometryGeoJson}
                  visibleOnMap={true}
                  layerOptions={{
                    type: "line",
                    paint: {
                      "line-color": "#484848",
                      "line-width": 2,
                    },
                  }}
                />
              )}

              {/* Gap Polygons */}
              {map && isMapLoaded && isStyleReady && currentGapData?.gap_polygons && (
                <VectorLayer
                  map={map}
                  isMapLoaded={isMapLoaded}
                  id="task-gap-polygons"
                  geojson={currentGapData.gap_polygons as GeojsonType}
                  visibleOnMap={true}
                  layerOptions={{
                    type: "fill",
                    paint: {
                      "fill-color": "#f32424",
                      "fill-opacity": 0.4,
                    },
                  }}
                />
              )}

              {/* Image points */}
              {map &&
                isMapLoaded &&
                isStyleReady &&
                imageGeoJsonData &&
                imageGeoJsonData.features.length > 0 && (
                  <VectorLayer
                    map={map}
                    isMapLoaded={isMapLoaded}
                    id="task-image-points"
                    geojson={imageGeoJsonData as GeojsonType}
                    visibleOnMap={true}
                    layerOptions={{
                      type: "circle",
                      paint: {
                        "circle-color": "#22c55e",
                        "circle-radius": 6,
                        "circle-stroke-width": 2,
                        "circle-stroke-color": "#ffffff",
                        "circle-stroke-opacity": 0.8,
                      },
                    }}
                  />
                )}

              {/* Popup for image preview */}
              <AsyncPopup
                showPopup={(feature: Record<string, any>) =>
                  feature?.source === "task-image-points"
                }
                popupUI={getPopupUI}
                fetchPopupData={(properties: Record<string, any>) => {
                  setPopupData(properties);
                }}
                title={m.flight_gap_image_preview_title()}
                hideButton
              />
            </MapContainer>
          </div>

          {/* Sidebar - Image List */}
          <div className="naxatw-w-80 naxatw-overflow-y-auto naxatw-border-l">
            <div className="naxatw-p-4">
              <div className="naxatw-mb-4 naxatw-space-y-3">
                <div>
                  <h4 className="naxatw-text-sm naxatw-font-semibold naxatw-text-gray-700">
                    {m.flight_gap_drone_model_label()}
                  </h4>
                  <p className="naxatw-mt-1 naxatw-text-xs naxatw-text-gray-500">
                    {m.flight_gap_drone_model_help()}
                  </p>
                </div>
                <Select
                  options={getDroneModelOptions(isThermal)}
                  labelKey="label"
                  valueKey="value"
                  selectedOption={selectedDroneType}
                  onChange={(value: string | number) => {
                    setSelectedDroneType(String(value));
                    if (manualGapData) finalizeGapMutation.mutate(manualGapData);
                  }}
                  className="naxatw-w-full naxatw-bg-[#F4F7FE]"
                  placeholder={m.flight_gap_select_model_placeholder()}
                />
                <p className="naxatw-text-xs naxatw-text-gray-500">{currentGapData.message}</p>
              </div>
              <h4 className="naxatw-mb-3 naxatw-text-sm naxatw-font-semibold naxatw-text-gray-700">
                {m.common_images_count({
                  count: currentGapData?.images?.features?.length || 0,
                })}
              </h4>
              <div className="naxatw-grid naxatw-grid-cols-2 naxatw-gap-2">
                {currentGapData?.images.features.map((image, index) => {
                  const properties = image.properties ?? {};
                  const imageId = String(properties.id ?? index);

                  return (
                    <div
                      key={imageId}
                      className={`naxatw-relative naxatw-aspect-square naxatw-cursor-pointer naxatw-overflow-hidden naxatw-rounded naxatw-border naxatw-transition-all hover:naxatw-shadow-md ${
                        selectedImageId === imageId
                          ? "naxatw-border-blue-500 naxatw-ring-2 naxatw-ring-blue-200"
                          : "naxatw-border-gray-200"
                      }`}
                      onClick={() => setSelectedImageId(imageId)}
                    >
                      <img
                        src={String(properties.thumbnail_url || properties.url || "")}
                        alt={String(properties.filename || "Task image")}
                        className="naxatw-h-full naxatw-w-full naxatw-object-cover"
                        loading="lazy"
                      />
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="naxatw-flex naxatw-items-center naxatw-justify-between naxatw-border-t naxatw-px-6 naxatw-py-4">
          <div className="naxatw-text-sm naxatw-text-gray-500">
            {m.flight_gap_review_detected_gap_desc()}
          </div>
          <FlexRow className="naxatw-gap-3">
            <Button
              variant="ghost"
              className="naxatw-border naxatw-border-gray-300"
              onClick={onClose}
            >
              {m.common_cancel()}
            </Button>
            <Button
              variant="ghost"
              className="naxatw-border naxatw-border-gray-300"
              onClick={handleDownloadPlan}
            >
              {m.flight_gap_download_flight_plan()}
            </Button>
          </FlexRow>
        </div>
      </div>
    </div>
  );
};

export default FlightGapDetectionModal;
