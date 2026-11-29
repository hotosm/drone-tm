/* eslint-disable jsx-a11y/interactive-supports-focus */
/* eslint-disable jsx-a11y/click-events-have-key-events */
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { toast } from "react-toastify";
import centroid from "@turf/centroid";
import html2canvas from "html2canvas";
import { useGetProjectsDetailQuery, useGetUserDetailsQuery } from "@Api/projects";
import BreadCrumb from "@Components/common/Breadcrumb";
import Tab from "@Components/common/Tabs";
import { Contributions, Instructions, MapSection, Tasks } from "@Components/IndividualProject";
import ExportSection from "@Components/IndividualProject/ExportSection";
import GcpEditor from "@Components/IndividualProject/GcpEditor";
import ProjectPromptDialog from "@Components/IndividualProject/ModalContent";
import DeleteProjectPromptDialog from "@Components/IndividualProject/ModalContent/DeleteProjectConfirmation";
import CloneProjectDialog from "@Components/IndividualProject/ModalContent/CloneProjectDialog";
import { Button } from "@Components/RadixComponents/Button";
import Skeleton from "@Components/RadixComponents/Skeleton";
import DescriptionSection from "@Components/RegulatorsApprovalPage/Description/DescriptionSection";
import { ARCHIVE_REQUEST_URL, projectOptions } from "@Constants/index";
import { deleteProject } from "@Services/project";
import {
  triggerMeshConversion,
  triggerOrthophotoConversion,
  postCreateProject,
  postTaskBoundary,
} from "@Services/createproject";
import { setProjectState } from "@Store/actions/project";
import { useTypedDispatch, useTypedSelector } from "@Store/hooks";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { buildDownloadUrl, buildFlightPlannerSeedUrl, isThermalOutput } from "@Utils/index";
import { convertGeojsonToFile } from "@Utils/convertLayerUtils";
import prepareFormData from "@Utils/prepareFormData";
import hasErrorBoundary from "@Utils/hasErrorBoundary";
import QFieldExportDialog from "@Components/IndividualProject/QFieldExport";
import QFieldLogo from "@Components/IndividualProject/QFieldExport/QFieldLogo";
import {
  UploadImageryDialog,
  ClassifyImageryDialog,
  VerifyImageryDialog,
} from "@Components/DroneOperatorTask/DescriptionSection/DroneImageProcessingWorkflow";
import { getRuntimeConfig } from "@/runtimeConfig";
import { m } from "@/paraglide/messages";

// eslint-disable-next-line camelcase
const API_URL = getRuntimeConfig("VITE_API_URL", "/api");

// function to render the content based on active tab
const getActiveTabContent = (
  activeTab: string,
  data: Record<string, any>,
  isProjectDataLoading: boolean,
  // eslint-disable-next-line no-unused-vars
  handleTableRowClick: (rowData: any) => {},
  // eslint-disable-next-line no-unused-vars
  onOpenUpload?: () => void,
  // eslint-disable-next-line no-unused-vars
  onOpenClassify?: () => void,
  // eslint-disable-next-line no-unused-vars
  onOpenVerify?: () => void,
) => {
  if (activeTab === "about")
    return (
      <DescriptionSection
        projectData={data}
        isProjectDataLoading={isProjectDataLoading}
        page="project-description"
        onOpenUpload={onOpenUpload}
        onOpenClassify={onOpenClassify}
        onOpenVerify={onOpenVerify}
      />
    );
  if (activeTab === "tasks")
    return <Tasks isFetching={isProjectDataLoading} handleTableRowClick={handleTableRowClick} />;
  if (activeTab === "instructions")
    return <Instructions projectData={data} isProjectDataLoading={isProjectDataLoading} />;
  if (activeTab === "contributions")
    return (
      <Contributions isFetching={isProjectDataLoading} handleTableRowClick={handleTableRowClick} />
    );
  return <></>;
};

const IndividualProject = () => {
  const { id } = useParams();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const dispatch = useTypedDispatch();
  const exportRef = useRef<any>(null);
  const [exportingContent, setExportingContent] = useState(false);
  const [showProjectDeletePrompt, setShowProjectDeletePrompt] = useState(false);
  const [showClonePrompt, setShowClonePrompt] = useState(false);
  const [isCloning, setIsCloning] = useState(false);
  const [showDownloadOptions, setShowDownloadOptions] = useState<boolean>(false);
  const [isUploadDialogOpen, setIsUploadDialogOpen] = useState(false);
  const [isClassifyDialogOpen, setIsClassifyDialogOpen] = useState(false);
  const [isVerifyDialogOpen, setIsVerifyDialogOpen] = useState(false);
  const [showQFieldDialog, setShowQFieldDialog] = useState(false);
  const Token = localStorage.getItem("token");

  const individualProjectActiveTab = useTypedSelector(
    (state) => state.project.individualProjectActiveTab,
  );
  const tasksList = useTypedSelector((state) => state.project.tasksData);
  const showGcpEditor = useTypedSelector((state) => state.project.showGcpEditor);

  const { data: userDetails }: Record<string, any> = useGetUserDetailsQuery();

  const { data: projectData, isFetching: isProjectDataFetching }: Record<string, any> =
    useGetProjectsDetailQuery(id as string);
  useEffect(() => {
    if (projectData) {
      dispatch(
        setProjectState({
          // modify each task geojson and set locked user id and name to properties and save to redux state called taskData
          tasksData: projectData.tasks?.map((task: Record<string, any>) => ({
            ...task,
            outline: {
              ...task.outline,
              properties: {
                ...task.outline.properties,
                locked_user_id: task?.user_id,
                locked_user_name: task?.name,
                lock_comment: task?.comment,
              },
            },
          })),
          projectArea: projectData.outline,
        }),
      );
    }
  }, [projectData, dispatch]);

  // Hold Ctrl/Cmd to reveal the 3D Tiles controls in place of the GLB viewer.
  const [showTilesControls, setShowTilesControls] = useState(false);
  useEffect(() => {
    const isModifier = (e: KeyboardEvent) => e.key === "Control" || e.key === "Meta";
    const onKeyDown = (e: KeyboardEvent) => {
      if (isModifier(e)) setShowTilesControls(true);
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (isModifier(e)) setShowTilesControls(false);
    };
    // keyup can be missed if the window loses focus mid-hold.
    const reset = () => setShowTilesControls(false);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", reset);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", reset);
    };
  }, []);

  const { mutate, isPending } = useMutation({
    mutationFn: (projectId: string) => deleteProject(projectId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["projects-list"] });
      toast.error(m.individual_project_project_deleted_success());
      navigate("/projects");
    },
  });

  // Conversion triggers: enqueue + invalidate the project query so the UI
  // flips to "Converting" immediately. We don't poll for completion - the
  // user refreshes manually once the conversion finishes (repaint churn
  // from polling was worse UX than asking for a refresh).
  const { mutate: convertOrthophoto, isPending: isOrthophotoTriggering } = useMutation({
    mutationFn: (projectId: string) => triggerOrthophotoConversion(projectId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-detail", id] });
    },
    onError: () => toast.error(m.individual_project_convert_failed()),
  });
  const { mutate: convertMesh, isPending: isMeshTriggering } = useMutation({
    mutationFn: (projectId: string) => triggerMeshConversion(projectId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["project-detail", id] });
    },
    onError: () => toast.error(m.individual_project_convert_failed()),
  });

  const handleTableRowClick = (taskData: any) => {
    const clickedTask = tasksList?.find(
      (task: Record<string, any>) => taskData?.task_id === task?.id,
    );
    const taskDetailToSave = {
      id: clickedTask?.id,
      locked_user_id: clickedTask?.user_id,
      locked_user_name: clickedTask?.name,
      lock_comment: clickedTask?.comment,
      centroidCoordinates: centroid(clickedTask?.outline).geometry.coordinates,
    };

    dispatch(
      setProjectState({
        taskClickedOnTable: taskDetailToSave,
      }),
    );

    return {};
  };

  useEffect(
    () => () => {
      dispatch(setProjectState({}));
      dispatch(setProjectState({ showGcpEditor: false }));
      dispatch(setProjectState({ visibleOrthophotoList: [] }));
    },
    [dispatch, queryClient, id],
  );

  const handleCloneProject = async (newName: string) => {
    if (!projectData) {
      toast.error(m.individual_project_clone_no_data());
      return;
    }
    setIsCloning(true);

    try {
      const projectInfo = {
        name: newName,
        description: projectData.description,
        per_task_instructions: projectData.per_task_instructions,
        task_split_dimension: projectData.task_split_dimension,
        gsd_cm_px: projectData.gsd_cm_px,
        altitude_from_ground: projectData.altitude_from_ground,
        front_overlap: projectData.front_overlap,
        side_overlap: projectData.side_overlap,
        gimble_angles_degrees: projectData.gimble_angles_degrees,
        is_terrain_follow: projectData.is_terrain_follow ?? false,
        dem_source: projectData.dem_source || "GLO30",
        final_output: projectData.final_output,
        outline: projectData.outline,
        ...(projectData.no_fly_zones ? { no_fly_zones: projectData.no_fly_zones } : {}),
        requires_approval_from_manager_for_locking:
          projectData.requires_approval_from_manager_for_locking ?? false,
        requires_approval_from_regulator: projectData.requires_approval_from_regulator ?? false,
        ...(projectData.regulator_emails ? { regulator_emails: projectData.regulator_emails } : {}),
      };

      const formData = new FormData();
      formData.append("project_info", JSON.stringify(projectInfo));

      // API call
      const createRes = await postCreateProject(formData);
      const newProjectId = createRes.data.project_id;

      if (projectData.tasks && projectData.tasks.length > 0) {
        const taskFeatureCollection = {
          type: "FeatureCollection",
          features: projectData.tasks.map((task: any) => ({
            type: "Feature",
            geometry: task.outline?.geometry || task.outline,
            properties: {
              project_task_index: task.project_task_index,
            },
          })),
        };
        const taskFile = convertGeojsonToFile(taskFeatureCollection);
        const taskFormData = prepareFormData({ geojson: taskFile });
        await postTaskBoundary({ id: newProjectId, data: taskFormData });
      }
      toast.success(m.individual_project_clone_success());
      setShowClonePrompt(false);
      navigate(`/projects/${newProjectId}`);
    } catch (err: any) {
      toast.error(
        err?.response?.data?.detail || err?.message || m.individual_project_clone_failed(),
      );
    } finally {
      setIsCloning(false);
    }
  };

  const handleDeleteProject = () => {
    mutate(projectData?.id || (id as string));
  };

  const downloadProjectTaskGeojson = () => {
    fetch(
      `${API_URL}/projects/${projectData?.id}/download-boundaries?split_area=true&export_type=geojson`,
      { method: "GET", headers: { "Access-token": Token || "" }, credentials: "include" },
    )
      .then((response) => {
        if (!response.ok) {
          throw new Error(`Network response was ${response.statusText}`);
        }
        return response.blob();
      })
      .then((blob) => {
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `project-${projectData?.name}-tasks.geojson`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.URL.revokeObjectURL(url);
      })
      .catch((error) => toast.error(m.individual_project_download_error({ error: String(error) })));
  };

  const downloadTerrainDem = () => {
    const projectId = projectData?.id || id;
    if (!projectId) return;
    fetch(`${API_URL}/projects/${projectId}/terrain-dem`, {
      method: "GET",
      headers: { "Access-token": Token || "" },
      credentials: "include",
    })
      .then((response) => {
        if (response.status === 404) {
          throw new Error(m.individual_project_no_terrain_dem_found());
        }
        if (!response.ok) {
          throw new Error(`Network response was ${response.statusText}`);
        }
        return response.blob();
      })
      .then((blob) => {
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `terrain_dem-${projectData?.name || projectId}.tif`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.URL.revokeObjectURL(url);
      })
      .catch((error) => toast.error(m.individual_project_download_error({ error: String(error) })));
  };

  const downloadOutputFile = (url: string | null | undefined, filename: string) => {
    if (!url) return;
    try {
      const link = document.createElement("a");
      link.href = buildDownloadUrl(url);
      link.setAttribute("download", filename);
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (error) {
      toast.error(m.individual_project_download_error({ error: String(error) }));
    }
  };

  const downloadEntireOdmProject = async () => {
    const projectId = projectData?.id || id;
    if (!projectId) return;

    const assetsPath = `/projects/odm/export/${projectId}/`;
    const downloadUrl = buildDownloadUrl(assetsPath);

    try {
      const response = await fetch(downloadUrl, { method: "HEAD" });
      if (response.status === 404) {
        toast.warning(m.individual_project_no_odm_export_found());
        return;
      }
      if (response.status === 403) {
        toast.error(`${m.imagery_archived()} ${ARCHIVE_REQUEST_URL}`);
        return;
      }
      if (!response.ok) {
        toast.error(m.individual_project_failed_check_odm_export());
        return;
      }

      const link = document.createElement("a");
      link.href = downloadUrl;
      link.setAttribute("download", `entire_odm_project_${projectId}.zip`);
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (error) {
      toast.error(m.individual_project_download_error({ error: String(error) }));
    }
  };

  return (
    <>
      <section className="individual project naxatw-h-screen-nav naxatw-px-4 naxatw-py-8 lg:naxatw-px-16">
        <div className="naxatw-flex naxatw-flex-wrap naxatw-items-center naxatw-justify-between naxatw-gap-3 naxatw-py-3">
          <BreadCrumb
            data={[
              { name: m.individual_project_breadcrumb_project(), navLink: "/projects" },
              { name: projectData?.name || "--", navLink: "" },
            ]}
          />
          <div className="naxatw-flex naxatw-flex-wrap naxatw-gap-3">
            <Button
              variant="ghost"
              className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
              leftIcon="pin_drop"
              iconClassname="naxatw-text-[1.125rem]"
              onClick={() => dispatch(setProjectState({ showGcpEditor: true }))}
            >
              {m.individual_project_button_gcp_editor()}
            </Button>
            {/* 2D orthophoto: Convert → Converting → View. Hidden entirely
                until ODM completes. */}
            {projectData?.image_processing_status === "SUCCESS" &&
              (projectData?.cloud_ortho_ready ? (
                <Button
                  variant="ghost"
                  className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
                  leftIcon="image"
                  iconClassname="naxatw-text-[1.125rem]"
                  onClick={() => navigate(`/projects/${projectData?.id || id}/orthophoto`)}
                >
                  {m.individual_project_button_view_orthophoto()}
                </Button>
              ) : projectData?.cloud_ortho_generating || isOrthophotoTriggering ? (
                <Button
                  variant="ghost"
                  disabled
                  className="naxatw-border naxatw-border-[#D73F3F]/40 naxatw-text-[0.875rem] naxatw-text-[#D73F3F]/60"
                  leftIcon="hourglass_empty"
                  iconClassname="naxatw-text-[1.125rem]"
                >
                  {m.individual_project_button_converting_orthophoto()}
                </Button>
              ) : (
                <Button
                  variant="ghost"
                  className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
                  leftIcon="image"
                  iconClassname="naxatw-text-[1.125rem]"
                  onClick={() => convertOrthophoto(projectData?.id || (id as string))}
                >
                  {m.individual_project_button_convert_orthophoto()}
                </Button>
              ))}
            {/* 3D mesh: same tri-state. Backend probes S3 for the textured
                OBJ and surfaces mesh_source_available - we gate on that
                rather than final_output, since ODM produces the mesh on
                every run regardless of what the user picked at create time. */}
            {projectData?.image_processing_status === "SUCCESS" &&
              projectData?.mesh_source_available &&
              (() => {
                const projId = projectData?.id || id;
                // Open the GLB in the drone-mesh viewer. Available as soon as
                // ODM produces the GLB - no conversion step needed.
                const meshViewerButton = projectData?.mesh_glb_url ? (
                  <Button
                    variant="ghost"
                    className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
                    leftIcon="view_in_ar"
                    iconClassname="naxatw-text-[1.125rem]"
                    onClick={() => {
                      const viewerBase = getRuntimeConfig("VITE_DRONE_MESH_URL", "/mesh");
                      window.open(
                        `${viewerBase}/index.html?glb=${encodeURIComponent(
                          projectData.mesh_glb_url,
                        )}`,
                        "_blank",
                        "noopener",
                      );
                    }}
                  >
                    {m.individual_project_button_view_3d()}
                  </Button>
                ) : null;

                // 3D Tiles controls (Convert / Converting / View). Shown on
                // Ctrl/Cmd, or as fallback when there's no GLB yet.
                const tilesButton = projectData?.cloud_mesh_ready ? (
                  <Button
                    variant="ghost"
                    className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
                    leftIcon="view_in_ar"
                    iconClassname="naxatw-text-[1.125rem]"
                    onClick={() => navigate(`/projects/${projId}/3d-model`)}
                  >
                    {m.individual_project_button_view_3d()}
                  </Button>
                ) : projectData?.cloud_mesh_generating || isMeshTriggering ? (
                  <Button
                    variant="ghost"
                    disabled
                    className="naxatw-border naxatw-border-[#D73F3F]/40 naxatw-text-[0.875rem] naxatw-text-[#D73F3F]/60"
                    leftIcon="hourglass_empty"
                    iconClassname="naxatw-text-[1.125rem]"
                  >
                    {m.individual_project_button_converting_3d()}
                  </Button>
                ) : (
                  <Button
                    variant="ghost"
                    className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
                    leftIcon="view_in_ar"
                    iconClassname="naxatw-text-[1.125rem]"
                    onClick={() => convertMesh(projId as string)}
                  >
                    {m.individual_project_button_convert_3d()}
                  </Button>
                );

                if (showTilesControls) return tilesButton;
                return meshViewerButton ?? tilesButton;
              })()}
            <Button
              variant="ghost"
              className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
              leftIcon="flight_takeoff"
              iconClassname="naxatw-text-[1.125rem]"
              title={m.individual_project_flight_planner_hint()}
              onClick={() => {
                window.location.assign(
                  buildFlightPlannerSeedUrl((projectData?.id || id) as string, projectData?.name),
                );
              }}
            >
              {m.individual_project_button_flight_planner()}
            </Button>
            <Button
              variant="ghost"
              className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
              leftIcon="content_copy"
              iconClassname="naxatw-text-[1.125rem]"
              title={m.individual_project_clone_hint()}
              onClick={() => {
                setShowClonePrompt(true);
              }}
            >
              {m.individual_project_button_clone()}
            </Button>
            <div className="naxatw-relative">
              <Button
                variant="ghost"
                className="naxatw-border naxatw-border-[#D73F3F] naxatw-text-[0.875rem] naxatw-text-[#D73F3F]"
                leftIcon="download"
                iconClassname="naxatw-text-[1.125rem]"
                onClick={() => setShowDownloadOptions((prev) => !prev)}
              >
                {m.individual_project_button_export()}
              </Button>
              {showDownloadOptions && (
                <div className="naxatw-absolute naxatw-right-0 naxatw-top-10 naxatw-z-20 naxatw-w-[200px] naxatw-rounded-sm naxatw-border naxatw-bg-white naxatw-shadow-2xl">
                  <div
                    className="naxatw-cursor-pointer naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                    role="button"
                    tabIndex={0}
                    onKeyDown={() => downloadProjectTaskGeojson()}
                    onClick={() => {
                      downloadProjectTaskGeojson();
                      setShowDownloadOptions(false);
                    }}
                  >
                    {m.individual_project_export_task_areas()}
                  </div>
                  <div
                    className="naxatw-cursor-pointer naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                    role="button"
                    tabIndex={0}
                    onKeyDown={() => {}}
                    onClick={() => {
                      setExportingContent(true);
                      html2canvas(exportRef?.current).then((canvas: any) => {
                        const link = document.createElement("a");
                        link.download = `${projectData?.name}.png`;
                        link.href = canvas.toDataURL();
                        link.click();
                      });
                      setExportingContent(false);
                      setShowDownloadOptions(false);
                    }}
                  >
                    {m.individual_project_export_project_printout()}
                  </div>
                  <div
                    className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                    role="button"
                    tabIndex={0}
                    onKeyDown={() => {}}
                    onClick={() => {
                      setShowQFieldDialog(true);
                      setShowDownloadOptions(false);
                    }}
                  >
                    <QFieldLogo />
                    {m.individual_project_export_qfield()}
                  </div>
                  {projectData?.is_terrain_follow && (
                    <div
                      className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                      role="button"
                      tabIndex={0}
                      onKeyDown={() => {}}
                      onClick={() => {
                        setShowDownloadOptions(false);
                        downloadTerrainDem();
                      }}
                    >
                      <span className="material-icons naxatw-text-base">terrain</span>
                      {m.individual_project_export_terrain_dem()}
                    </div>
                  )}
                  {projectData?.orthophoto_url && (
                    <div
                      className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                      role="button"
                      tabIndex={0}
                      onKeyDown={() => {}}
                      onClick={() => {
                        setShowDownloadOptions(false);
                        downloadOutputFile(
                          projectData.orthophoto_url,
                          `orthophoto_${projectData.id}.tif`,
                        );
                      }}
                    >
                      <span className="material-icons naxatw-text-base">image</span>
                      {m.proj_desc_output_orthophoto()}
                    </div>
                  )}
                  {projectData?.dsm_url && (
                    <div
                      className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                      role="button"
                      tabIndex={0}
                      onKeyDown={() => {}}
                      onClick={() => {
                        setShowDownloadOptions(false);
                        downloadOutputFile(projectData.dsm_url, `dsm_${projectData.id}.tif`);
                      }}
                    >
                      <span className="material-icons naxatw-text-base">landscape</span>
                      {m.individual_project_export_dsm()}
                    </div>
                  )}
                  {projectData?.dtm_url && (
                    <div
                      className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                      role="button"
                      tabIndex={0}
                      onKeyDown={() => {}}
                      onClick={() => {
                        setShowDownloadOptions(false);
                        downloadOutputFile(projectData.dtm_url, `dtm_${projectData.id}.tif`);
                      }}
                    >
                      <span className="material-icons naxatw-text-base">terrain</span>
                      {m.individual_project_export_dtm()}
                    </div>
                  )}
                  {projectData?.pointcloud_url && (
                    <div
                      className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                      role="button"
                      tabIndex={0}
                      onKeyDown={() => {}}
                      onClick={() => {
                        setShowDownloadOptions(false);
                        downloadOutputFile(
                          projectData.pointcloud_url,
                          `pointcloud_${projectData.id}.laz`,
                        );
                      }}
                    >
                      <span className="material-icons naxatw-text-base">scatter_plot</span>
                      {m.individual_project_export_pointcloud()}
                    </div>
                  )}
                  {projectData?.image_processing_status === "SUCCESS" && (
                    <div
                      className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-3 naxatw-py-2 hover:naxatw-bg-redlight"
                      role="button"
                      tabIndex={0}
                      onKeyDown={() => {}}
                      onClick={() => {
                        setShowDownloadOptions(false);
                        downloadEntireOdmProject();
                      }}
                    >
                      <span className="material-icons naxatw-text-base">folder_zip</span>
                      {m.individual_project_export_entire_odm_project()}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
        {showGcpEditor ? (
          <div className="naxatw-relative naxatw-h-full naxatw-bg-slate-300">
            <button
              type="button"
              className="material-icons naxatw-absolute naxatw-right-4 naxatw-top-2 naxatw-cursor-pointer hover:naxatw-text-red"
              onClick={() => {
                dispatch(setProjectState({ showGcpEditor: false }));
              }}
            >
              close
            </button>
            <GcpEditor
              finalButtonText={m.individual_project_button_save_gcp()}
              // eslint-disable-next-line camelcase
              rawImageUrl={`${API_URL}/gcp/find-project-images/?project_id=${projectData?.id || id}`}
            />
          </div>
        ) : (
          <div className="naxatw-flex naxatw-flex-col naxatw-gap-6 lg:naxatw-flex-row">
            <div className="naxatw-order-2 naxatw-w-full lg:naxatw-flex lg:naxatw-h-[calc(100vh-10rem)] lg:naxatw-max-w-[35rem] lg:naxatw-flex-col">
              <div className="no-scrollbar naxatw-flex-shrink-0 naxatw-overflow-x-auto">
                <Tab
                  orientation="row"
                  className="naxatw-bg-transparent hover:naxatw-border-b-2 hover:naxatw-border-red"
                  activeClassName="naxatw-border-b-2 naxatw-bg-transparent naxatw-border-red"
                  onTabChange={(val: string | number) =>
                    dispatch(
                      setProjectState({
                        individualProjectActiveTab: String(val),
                      }),
                    )
                  }
                  tabOptions={projectOptions}
                  activeTab={individualProjectActiveTab}
                  clickable
                />
              </div>
              <div className="naxatw-border-t lg:naxatw-min-h-0 lg:naxatw-flex-1 lg:naxatw-overflow-y-auto lg:naxatw-pr-3">
                {getActiveTabContent(
                  individualProjectActiveTab,
                  projectData as Record<string, any>,
                  isProjectDataFetching,
                  handleTableRowClick,
                  () => setIsUploadDialogOpen(true),
                  () => setIsClassifyDialogOpen(true),
                  () => setIsVerifyDialogOpen(true),
                )}
                {projectData?.author_id === userDetails?.id && (
                  <div className="naxatw-mt-6 naxatw-flex naxatw-justify-center naxatw-border-t naxatw-py-6">
                    <Button
                      leftIcon="delete"
                      size="default"
                      className="naxatw-border naxatw-bg-gray-500 naxatw-px-2"
                      title={m.individual_project_button_delete()}
                      withLoader
                      isLoading={exportingContent}
                      onClick={() => {
                        setShowProjectDeletePrompt(true);
                      }}
                    >
                      {m.individual_project_button_delete()}
                    </Button>
                  </div>
                )}
              </div>
            </div>
            <div className="naxatw-order-1 naxatw-h-[calc(100vh-10rem)] naxatw-w-full lg:naxatw-order-2">
              {isProjectDataFetching ? (
                <Skeleton className="naxatw-h-full naxatw-w-full" />
              ) : (
                <MapSection projectData={projectData as Record<string, any>} />
              )}
            </div>
          </div>
        )}
      </section>
      <div
        className={`naxatw-absolute naxatw-left-0 naxatw-top-0 naxatw-h-full naxatw-w-full naxatw-opacity-0 ${exportingContent ? "naxatw-flex" : "naxatw-hidden"}`}
      >
        <div
          className="naxatw-flex naxatw-w-full naxatw-max-w-[600px] naxatw-justify-center"
          ref={exportRef}
        >
          <ExportSection projectData={projectData} />
        </div>
      </div>

      <ProjectPromptDialog
        title={m.individual_project_button_delete()}
        show={showProjectDeletePrompt}
        onClose={() => setShowProjectDeletePrompt(false)}
      >
        <DeleteProjectPromptDialog
          projectName={projectData?.name || ""}
          isLoading={isPending}
          handleDeleteProject={handleDeleteProject}
          setShowUnlockDialog={setShowProjectDeletePrompt}
        />
      </ProjectPromptDialog>
      <ProjectPromptDialog
        title={m.individual_project_button_clone()}
        show={showClonePrompt}
        onClose={() => setShowClonePrompt(false)}
      >
        <CloneProjectDialog
          currentProjectName={projectData?.name || ""}
          isLoading={isCloning}
          onClose={() => setShowClonePrompt(false)}
          onClone={handleCloneProject}
        />
      </ProjectPromptDialog>

      <UploadImageryDialog
        isOpen={isUploadDialogOpen}
        onClose={() => setIsUploadDialogOpen(false)}
        projectId={projectData?.id || (id as string)}
        askFlightConditions={
          isThermalOutput(projectData?.final_output) && projectData?.author_id === userDetails?.id
        }
      />

      <ClassifyImageryDialog
        isOpen={isClassifyDialogOpen}
        onClose={() => setIsClassifyDialogOpen(false)}
        projectId={projectData?.id || (id as string)}
      />

      <VerifyImageryDialog
        isOpen={isVerifyDialogOpen}
        onClose={() => setIsVerifyDialogOpen(false)}
        projectId={projectData?.id || (id as string)}
      />

      <QFieldExportDialog
        show={showQFieldDialog}
        onClose={() => setShowQFieldDialog(false)}
        projectId={projectData?.id || (id as string)}
      />
    </>
  );
};

export default hasErrorBoundary(IndividualProject);
