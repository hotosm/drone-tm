/* eslint-disable no-nested-ternary */
import { type ReactNode, useMemo } from "react";
import { useDispatch } from "react-redux";
import {
  descriptionItems,
  getDescriptionItems,
  getFinalOutputLabels,
} from "@Constants/projectDescription";
import { toggleModal } from "@Store/actions/common";
import { useGetUserDetailsQuery } from "@Api/projects";
import Skeleton from "@Components/RadixComponents/Skeleton";
import { formatString, gsdToAltitude, altitudeToGsd, getCamera } from "@Utils/index";
import { m } from "@/paraglide/messages";
import ApprovalSection from "./ApprovalSection";

const statusAfterImageUploaded = [
  "READY_FOR_PROCESSING",
  "IMAGE_PROCESSING_FAILED",
  "IMAGE_PROCESSING_STARTED",
  "IMAGE_PROCESSING_FINISHED",
];

type DescriptionDataType = (typeof descriptionItems)[number]["expectedDataType"];

const hasDescriptionValue = (value: unknown, dataType: DescriptionDataType) => {
  if (dataType === "boolean") return typeof value === "boolean";
  if (Array.isArray(value)) return value.length > 0;
  return value !== undefined && value !== null && value !== "";
};

const formatNumber = (value: unknown, decimalPlaces: number) => {
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) return String(value);
  return numericValue.toFixed(decimalPlaces).replace(/\.?0+$/, "");
};

const formatDate = (value: unknown) => {
  const dateValue = new Date(String(value));
  if (Number.isNaN(dateValue.getTime())) return String(value);

  return dateValue.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
};

const formatDescriptionValue = (value: unknown, dataType: DescriptionDataType) => {
  if (dataType === "boolean") return value ? m.proj_desc_value_yes() : m.proj_desc_value_no();
  if (dataType === "double") return formatNumber(value, 3);
  if (dataType === "number") return formatNumber(value, 2);
  if (dataType === "array") return Array.isArray(value) ? value.length : String(value);
  if (dataType === "date") return formatDate(value);
  if (dataType === "finalOutput") {
    const outputs = Array.isArray(value) ? value : [value];
    const labels = getFinalOutputLabels();
    return outputs
      .map((output) => labels[String(output)] || formatString(String(output)))
      .join(", ");
  }
  return String(value);
};

const getDescriptionValue = (projectData: Record<string, any>, key: string) => {
  const camera = getCamera(projectData?.final_output);
  if (key === "gsd_cm_px") {
    if (projectData?.gsd_cm_px !== undefined && projectData?.gsd_cm_px !== null) {
      return projectData.gsd_cm_px;
    }

    const altitude = Number(projectData?.altitude_from_ground);
    return Number.isFinite(altitude) && altitude > 0 ? altitudeToGsd(altitude, camera) : null;
  }

  if (key === "flight_altitude") {
    if (
      projectData?.altitude_from_ground !== undefined &&
      projectData?.altitude_from_ground !== null
    ) {
      return projectData.altitude_from_ground;
    }

    const gsd = Number(projectData?.gsd_cm_px);
    return Number.isFinite(gsd) && gsd > 0 ? gsdToAltitude(gsd, camera) : null;
  }

  return projectData?.[key];
};

const DetailRow = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="naxatw-flex naxatw-gap-3">
    <dt className="naxatw-w-[146px] naxatw-flex-shrink-0 naxatw-font-normal naxatw-text-gray-500">
      {label}
    </dt>
    <dd className="naxatw-font-semibold naxatw-text-gray-900">{children}</dd>
  </div>
);

const DescriptionSection = ({
  page = "project-approval",
  projectData,
  isProjectDataLoading = false,
  onOpenUpload,
  onOpenClassify,
  onOpenVerify,
  onOpenWorkflow,
}: {
  projectData: Record<string, any>;
  page?: "project-description" | "project-approval";
  isProjectDataLoading?: boolean;
  onOpenUpload?: () => void;
  onOpenClassify?: () => void;
  onOpenVerify?: () => void;
  onOpenWorkflow?: () => void;
}) => {
  const dispatch = useDispatch();

  const { data: userDetails }: Record<string, any> = useGetUserDetailsQuery();

  // know if any of the task is completed (assets_url) is the key that provides the final results of a task OR any of the task's status is the image uploaded or next step
  const isAbleToStartProcessing = useMemo(
    () =>
      projectData?.tasks?.some(
        (task: Record<string, any>) =>
          task?.assets_url || statusAfterImageUploaded.includes(task?.state),
      ),
    [projectData?.tasks],
  );

  const isProjectAuthor = String(projectData?.author_id || "") === String(userDetails?.id || "");
  const isRegulatorApproved =
    !projectData?.requires_approval_from_regulator ||
    projectData?.regulator_approval_status === "APPROVED";
  const oamUploadStatus = projectData?.oam_upload_status;
  const canUploadToOam =
    isProjectAuthor &&
    isRegulatorApproved &&
    projectData?.image_processing_status === "SUCCESS" &&
    Boolean(projectData?.orthophoto_url);
  const isPublishedToOam = oamUploadStatus === "UPLOADED";
  const canOpenOamDialog = isProjectAuthor && (isPublishedToOam || canUploadToOam);

  const localizedItems = getDescriptionItems();

  if (isProjectDataLoading)
    return (
      <div className="naxatw-py-4">
        <Skeleton className="naxatw-h-64 naxatw-bg-gray-100" />
      </div>
    );

  return (
    <div className="naxatw-mt-4 naxatw-flex naxatw-flex-col naxatw-gap-3">
      {page === "project-approval" && (
        <p className="naxatw-text-[0.875rem] naxatw-font-semibold naxatw-leading-normal naxatw-tracking-[0.0175rem] naxatw-text-[#D73F3F]">
          {m.proj_desc_description_heading()}
        </p>
      )}
      {page === "project-description" && (onOpenUpload || onOpenWorkflow) && (
        <div className="naxatw-flex naxatw-flex-col naxatw-gap-3">
          <p className="naxatw-text-sm naxatw-font-semibold naxatw-text-gray-800">
            {m.proj_desc_imagery_workflow_heading()}
          </p>

          {/* Step 1: Upload Imagery */}
          <button
            className="naxatw-flex naxatw-h-auto naxatw-items-center naxatw-gap-3 naxatw-rounded-lg naxatw-border naxatw-border-gray-200 naxatw-bg-white naxatw-p-3 naxatw-text-left naxatw-transition-all hover:naxatw-border-red-300 hover:naxatw-bg-red-50"
            onClick={onOpenUpload || onOpenWorkflow}
          >
            <div className="naxatw-flex naxatw-h-8 naxatw-w-8 naxatw-flex-shrink-0 naxatw-items-center naxatw-justify-center naxatw-rounded-full naxatw-bg-red naxatw-text-sm naxatw-font-bold naxatw-text-white">
              1
            </div>
            <div className="naxatw-flex-1">
              <p className="naxatw-text-sm naxatw-font-medium naxatw-text-gray-900">
                {m.proj_desc_step_upload_imagery()}
              </p>
              <p className="naxatw-text-xs naxatw-text-gray-500">
                {m.proj_desc_step_upload_imagery_desc()}
              </p>
            </div>
            <span className="material-icons naxatw-text-gray-400">chevron_right</span>
          </button>

          {/* Step 2: Classify Imagery */}
          <button
            className={`naxatw-flex naxatw-h-auto naxatw-items-center naxatw-gap-3 naxatw-rounded-lg naxatw-border naxatw-p-3 naxatw-text-left naxatw-transition-all ${
              onOpenClassify
                ? "naxatw-border-gray-200 naxatw-bg-white hover:naxatw-border-red-300 hover:naxatw-bg-red-50"
                : "naxatw-border-gray-100 naxatw-bg-gray-50 naxatw-cursor-not-allowed naxatw-opacity-60"
            }`}
            onClick={onOpenClassify}
            disabled={!onOpenClassify}
          >
            <div
              className={`naxatw-flex naxatw-h-8 naxatw-w-8 naxatw-flex-shrink-0 naxatw-items-center naxatw-justify-center naxatw-rounded-full naxatw-text-sm naxatw-font-bold naxatw-text-white ${onOpenClassify ? "naxatw-bg-red" : "naxatw-bg-gray-400"}`}
            >
              2
            </div>
            <div className="naxatw-flex-1">
              <p className="naxatw-text-sm naxatw-font-medium naxatw-text-gray-900">
                {m.proj_desc_step_classify_imagery()}
              </p>
              <p className="naxatw-text-xs naxatw-text-gray-500">
                {m.proj_desc_step_classify_imagery_desc()}
              </p>
            </div>
            <span className="material-icons naxatw-text-gray-400">chevron_right</span>
          </button>

          {/* Step 3: Verify Imagery */}
          <button
            className={`naxatw-flex naxatw-h-auto naxatw-items-center naxatw-gap-3 naxatw-rounded-lg naxatw-border naxatw-p-3 naxatw-text-left naxatw-transition-all ${
              onOpenVerify
                ? "naxatw-border-gray-200 naxatw-bg-white hover:naxatw-border-red-300 hover:naxatw-bg-red-50"
                : "naxatw-border-gray-100 naxatw-bg-gray-50 naxatw-cursor-not-allowed naxatw-opacity-60"
            }`}
            onClick={onOpenVerify}
            disabled={!onOpenVerify}
          >
            <div
              className={`naxatw-flex naxatw-h-8 naxatw-w-8 naxatw-flex-shrink-0 naxatw-items-center naxatw-justify-center naxatw-rounded-full naxatw-text-sm naxatw-font-bold naxatw-text-white ${onOpenVerify ? "naxatw-bg-red" : "naxatw-bg-gray-400"}`}
            >
              3
            </div>
            <div className="naxatw-flex-1">
              <p className="naxatw-text-sm naxatw-font-medium naxatw-text-gray-900">
                {m.proj_desc_step_verify_imagery()}
              </p>
              <p className="naxatw-text-xs naxatw-text-gray-500">
                {m.proj_desc_step_verify_imagery_desc()}
              </p>
            </div>
            <span className="material-icons naxatw-text-gray-400">chevron_right</span>
          </button>

          {/* Step 4: Processing */}
          <button
            className={`naxatw-flex naxatw-h-auto naxatw-items-center naxatw-gap-3 naxatw-rounded-lg naxatw-border naxatw-p-3 naxatw-text-left naxatw-transition-all ${
              isAbleToStartProcessing
                ? "naxatw-border-gray-200 naxatw-bg-white hover:naxatw-border-red-300 hover:naxatw-bg-red-50"
                : "naxatw-border-gray-100 naxatw-bg-gray-50 naxatw-cursor-not-allowed naxatw-opacity-60"
            }`}
            onClick={() => isAbleToStartProcessing && dispatch(toggleModal("processing-status"))}
            disabled={!isAbleToStartProcessing}
          >
            <div
              className={`naxatw-flex naxatw-h-8 naxatw-w-8 naxatw-flex-shrink-0 naxatw-items-center naxatw-justify-center naxatw-rounded-full naxatw-text-sm naxatw-font-bold naxatw-text-white ${isAbleToStartProcessing ? "naxatw-bg-red" : "naxatw-bg-gray-400"}`}
            >
              4
            </div>
            <div className="naxatw-flex-1">
              <p className="naxatw-text-sm naxatw-font-medium naxatw-text-gray-900">
                {m.proj_desc_step_processing()}
              </p>
              <p className="naxatw-text-xs naxatw-text-gray-500">
                {m.proj_desc_step_processing_desc()}
              </p>
            </div>
            <span className="material-icons naxatw-text-gray-400">chevron_right</span>
          </button>

          {/* Step 5: Upload to OAM - author only */}
          {isProjectAuthor && (
            <button
              className={`naxatw-flex naxatw-h-auto naxatw-items-center naxatw-gap-3 naxatw-rounded-lg naxatw-border naxatw-p-3 naxatw-text-left naxatw-transition-all ${
                canOpenOamDialog
                  ? "naxatw-border-gray-200 naxatw-bg-white hover:naxatw-border-red-300 hover:naxatw-bg-red-50"
                  : "naxatw-border-gray-100 naxatw-bg-gray-50 naxatw-cursor-not-allowed naxatw-opacity-60"
              }`}
              onClick={() => canOpenOamDialog && dispatch(toggleModal("upload-to-oam"))}
              disabled={!canOpenOamDialog}
            >
              <div
                className={`naxatw-flex naxatw-h-8 naxatw-w-8 naxatw-flex-shrink-0 naxatw-items-center naxatw-justify-center naxatw-rounded-full naxatw-text-sm naxatw-font-bold naxatw-text-white ${canOpenOamDialog ? "naxatw-bg-red" : "naxatw-bg-gray-400"}`}
              >
                5
              </div>
              <div className="naxatw-flex-1">
                <p className="naxatw-text-sm naxatw-font-medium naxatw-text-gray-900">
                  {isPublishedToOam
                    ? m.proj_desc_oam_view_published()
                    : oamUploadStatus === "FAILED"
                      ? m.proj_desc_reupload_to_oam()
                      : m.proj_desc_upload_to_oam()}
                </p>
                <p className="naxatw-text-xs naxatw-text-gray-500">
                  {/* UPLOADING means handed off; OAM does not report abandonment. */}
                  {oamUploadStatus === "UPLOADING"
                    ? m.proj_desc_step_oam_awaiting()
                    : oamUploadStatus && oamUploadStatus !== "NOT_STARTED"
                      ? m.proj_desc_step_upload_to_oam_status({
                          status: formatString(oamUploadStatus),
                        })
                      : m.proj_desc_step_upload_to_oam_desc()}
                </p>
              </div>
              <span className="material-icons naxatw-text-gray-400">chevron_right</span>
            </button>
          )}
        </div>
      )}

      {page !== "project-approval" &&
        (!projectData?.requires_approval_from_regulator ||
          projectData?.regulator_approval_status === "APPROVED") &&
        isAbleToStartProcessing && (
          <div className="naxatw-flex naxatw-flex-wrap naxatw-gap-2">
            {projectData?.image_processing_status === "PROCESSING" && (
              <div className="naxatw-flex naxatw-flex-col naxatw-gap-1">
                <div className="naxatw-flex naxatw-items-center naxatw-gap-2 naxatw-text-sm naxatw-text-gray-600">
                  <span className="material-icons naxatw-animate-spin !naxatw-text-base">sync</span>
                  <span>{m.proj_desc_imagery_processing_in_progress()}</span>
                </div>
                <p className="naxatw-text-xs naxatw-text-gray-400">
                  {m.proj_desc_download_upload_available_later()}
                </p>
              </div>
            )}
          </div>
        )}

      <div
        className={`naxatw-flex naxatw-flex-col naxatw-gap-3 naxatw-text-sm ${page === "project-description" ? "naxatw-mt-2 naxatw-border-t naxatw-pt-5" : ""}`}
      >
        {page === "project-description" && (
          <p className="naxatw-font-semibold naxatw-text-gray-800">
            {m.proj_desc_project_details_heading()}
          </p>
        )}
        <p>{projectData?.description || ""}</p>
        <dl className="naxatw-flex naxatw-flex-col naxatw-gap-1">
          {projectData?.id && (
            <DetailRow label={m.proj_desc_project_id()}>{projectData.id}</DetailRow>
          )}
          {localizedItems.map((descriptionItem) => {
            const dataType = descriptionItem.expectedDataType;
            const value = getDescriptionValue(projectData, descriptionItem.key);
            if (hasDescriptionValue(value, dataType)) {
              const unit = descriptionItem?.unit || descriptionItem?.unite || "";
              return (
                <DetailRow key={descriptionItem.key} label={descriptionItem.label}>
                  {formatDescriptionValue(value, dataType)} {unit}
                </DetailRow>
              );
            }
            return null;
          })}

          {(projectData?.oam_upload_status === "UPLOADING" ||
            projectData?.oam_upload_status === "FAILED" ||
            projectData?.oam_upload_status === "UPLOADED") && (
            <DetailRow label={m.proj_desc_uploaded_to_oam()}>
              {projectData?.oam_upload_status === "UPLOADING"
                ? m.proj_desc_oam_status_awaiting()
                : formatString(projectData?.oam_upload_status)}
              {projectData?.oam_browser_url && (
                <a
                  href={projectData.oam_browser_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="naxatw-ml-2 naxatw-inline-flex naxatw-items-center naxatw-gap-1 naxatw-text-blue-700 naxatw-underline-offset-2 hover:naxatw-underline"
                >
                  {m.individual_project_oam_view_in_browser()}
                  <i className="material-icons naxatw-text-base">open_in_new</i>
                </a>
              )}
            </DetailRow>
          )}
        </dl>
      </div>

      {page === "project-approval" && projectData?.regulator_approval_status === "PENDING" && (
        <ApprovalSection />
      )}
    </div>
  );
};

export default DescriptionSection;
