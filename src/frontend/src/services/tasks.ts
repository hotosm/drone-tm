import { buildFlightPlanQuery } from "@Utils/index";
import type { ThermalFlightConditions } from "@Services/classification";
import { api, authenticated } from ".";

export const getTaskWaypoint = (
  projectId: string,
  taskId: string,
  mode: string,
  droneModel: string,
  rotationAngle: number | null,
  gimbalAngle: string,
  allowMissingDem = false,
) =>
  authenticated(api).post(
    `/waypoint/task/${taskId}/?${buildFlightPlanQuery({
      projectId,
      mode,
      droneModel,
      rotationAngle,
      gimbalAngle,
      download: false,
      allowMissingDem,
    })}`,
  );

export const getIndividualTask = (taskId: string) => authenticated(api).get(`/tasks/${taskId}`);

export const getTaskByProjectAndIndex = (projectId: string, taskIndex: string | number) =>
  authenticated(api).get(`/tasks/project/${projectId}/${taskIndex}`);

// TODO refactor this out and replace with getTaskWaypoint?
// This is used to update the take off point
export const postTaskWaypoint = (payload: Record<string, any>) => {
  const {
    taskId,
    projectId,
    mode,
    rotationAngle,
    droneModel,
    takeOffPoint,
    gimbalAngle,
    allowMissingDem = false,
  } = payload;

  return authenticated(api).post(
    `/waypoint/task/${taskId}/?${buildFlightPlanQuery({
      projectId,
      mode,
      droneModel,
      rotationAngle,
      gimbalAngle,
      download: false,
      allowMissingDem,
    })}`,
    takeOffPoint,
    {
      headers: { "Content-Type": "application/json" },
    },
  );
};
export const getTaskAssetsInfo = (projectId: string, taskId: string) =>
  authenticated(api).get(`/projects/assets/${projectId}/?task_id=${taskId}`);

export const getAllTaskAssetsInfo = (projectId: string) =>
  authenticated(api).get(`/projects/assets/${projectId}/`);

export const postProcessImagery = (
  projectId: string,
  taskId: string,
  odmUrl?: string,
  flightConditions?: ThermalFlightConditions,
) =>
  authenticated(api).post(
    `/projects/process_imagery/${projectId}/${taskId}/${odmUrl ? `?odm_url=${encodeURIComponent(odmUrl)}` : ""}`,
    flightConditions,
    { headers: { "Content-Type": "application/json" } },
  );

export const postReconcileProcessing = (projectId: string) =>
  authenticated(api).post(`/projects/assets/${projectId}/reconcile`);

export const postRetryTransfer = (projectId: string, taskId: string) =>
  authenticated(api).post(`/projects/retry_transfer/${projectId}/${taskId}/`);

export const postRotatedTaskWayPoint = (payload: Record<string, any>) => {
  const { taskId, data } = payload;
  return authenticated(api).post(`/waypoint/${taskId}/generate-kmz/`, data, {
    headers: { "Content-Type": "application/json" },
  });
};
