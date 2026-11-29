/* eslint-disable camelcase */
import { useTypedDispatch, useTypedSelector } from "@Store/hooks";
import { FormControl, Label, Input } from "@Components/common/FormUI";
import ErrorMessage from "@Components/common/FormUI/ErrorMessage";
import { UseFormPropsType } from "@Components/common/FormUI/types";
import { setCreateProjectState, setDemType } from "@Store/actions/createproject";
import hasErrorBoundary from "@Utils/hasErrorBoundary";
import { useQuery } from "@tanstack/react-query";
import { getDroneAltitude } from "@Services/createproject";
// import { terrainOptions } from '@Constants/createProject';
import { FlexRow } from "@Components/common/Layouts";
import Switch from "@Components/RadixComponents/Switch";
import FileUpload from "@Components/common/UploadArea";
import {
  demFileOptions,
  imageMergeTypeOptions,
  measurementTypeOptions,
} from "@Constants/createProject";
import InfoMessage from "@Components/common/FormUI/InfoMessage";
import {
  altitudeToGsd,
  getForwardSpacing,
  getFrontOverlap,
  getSideOverlap,
  getSideSpacing,
  gsdToAltitude,
  isThermalOutput,
  getCamera,
} from "@Utils/index";
import SwitchTab from "@Components/common/SwitchTab";
import { Controller } from "react-hook-form";
import RadioButton from "@Components/common/RadioButton";
import { m } from "@/paraglide/messages";

const renderStrongMessage = (message: string) => {
  const [beforeStrong, rest = ""] = message.split("<strong>");
  const [strongText, afterStrong = ""] = rest.split("</strong>");

  if (!strongText) return message;

  return (
    <>
      {beforeStrong}
      <strong>{strongText}</strong>
      {afterStrong}
    </>
  );
};

const MAX_ALTITUDE_M = 300;
// Matches the gsd limit in src/flight-planner/src/core/params.ts.
const PLANNER_MAX_GSD = 20;

const sectionHeadingClass = "naxatw-mb-3 naxatw-text-body-btn naxatw-text-black";
const helperTextClass = "naxatw-text-body-sm naxatw-text-[#68707F]";
const infoCalloutClass =
  "naxatw-rounded-md naxatw-border-l-4 naxatw-border-l-red naxatw-bg-[#F5F5F5] naxatw-p-4";
const warningCalloutClass =
  "naxatw-rounded-md naxatw-border-l-4 naxatw-border-l-[#F59E0B] naxatw-bg-[#FFFBEB] naxatw-p-4";

const KeyParameters = ({ formProps }: { formProps: UseFormPropsType }) => {
  const dispatch = useTypedDispatch();

  const { register, errors, watch, control, setValue } = formProps;
  const gsdInputValue = watch("gsd_cm_px");
  const altitudeInputValue = watch("altitude_from_ground");
  const frontOverlapInputValue = watch("front_overlap");
  const sideOverlapInputValue = watch("side_overlap");
  const forwardSpacingInputValue = watch("forward_spacing");
  const sideSpacingInputValue = watch("side_spacing");

  const useCase = useTypedSelector((state) => state.createproject.useCase);
  const keyParamOption = useTypedSelector((state) => state.createproject.keyParamOption);
  const measurementType = useTypedSelector((state) => state.createproject.measurementType);
  const isTerrainFollow = useTypedSelector((state) => state.createproject.isTerrainFollow);
  const imageMergeType = useTypedSelector((state) => state.createproject.imageMergeType);
  const projectCentroid = useTypedSelector((state) => state.createproject.projectCentroid);
  const demType = useTypedSelector((state) => state.createproject.demType);

  const { data: droneAltitude } = useQuery({
    queryKey: ["drone-altitude", projectCentroid],
    queryFn: () => getDroneAltitude({ lon: projectCentroid?.[0], lat: projectCentroid?.[1] }),
    select: (data) => data.data,
    enabled: !!projectCentroid,
  });

  const isThermal = isThermalOutput(useCase);
  const camera = getCamera(useCase);
  const maxGsd = Math.min(Math.floor(altitudeToGsd(MAX_ALTITUDE_M, camera)), PLANNER_MAX_GSD);

  // get altitude
  const agl = measurementType === "gsd" ? gsdToAltitude(gsdInputValue, camera) : altitudeInputValue;

  // Terrain/elevation outputs need higher overlap for triangulation
  const isTerrainOutput =
    useCase.includes("DIGITAL_SURFACE_MODEL") || useCase.includes("DIGITAL_TERRAIN_MODEL");
  // Thermal minimum matches THERMAL_OVERLAP_PERCENT in CreateprojectLayout.
  const thermalMinOverlap = isThermal ? 75 : 0;
  const frontOverlapRecommendation = `${Math.max(isTerrainOutput ? 85 : 75, thermalMinOverlap)}%`;
  const sideOverlapRecommendation = `${Math.max(isTerrainOutput ? 85 : 65, thermalMinOverlap)}%`;

  return (
    <div className="naxatw-h-fit">
      {/* <RadioButton
        options={KeyParametersOptions}
        direction="row"
        onChangeData={val => {
          dispatch(setCreateProjectState({ keyParamOption: val }));
        }}
        value={keyParamOption}
      /> */}
      {keyParamOption === "basic" ? (
        <div className="naxatw-space-y-8">
          <section>
            <p className={sectionHeadingClass}>{m.create_params_section_resolution()}</p>
            <div className="naxatw-space-y-4">
              <FormControl>
                <Label>{m.create_params_measurement_label()}</Label>
                <SwitchTab
                  options={measurementTypeOptions()}
                  valueKey="value"
                  selectedValue={measurementType}
                  activeClassName="naxatw-bg-red naxatw-text-white"
                  onChange={(selected: any) => {
                    setValue("gsd_cm_px", "");
                    setValue("altitude_from_ground", "");
                    dispatch(setCreateProjectState({ measurementType: selected.value }));
                  }}
                />
              </FormControl>

              {measurementType === "gsd" ? (
                <FormControl className="naxatw-gap-1">
                  <Label required>{m.create_params_gsd_label()}</Label>
                  <Input
                    placeholder={m.create_params_gsd_placeholder()}
                    type="number"
                    max={maxGsd}
                    min={0.1}
                    step="any"
                    {...register("gsd_cm_px", {
                      required: m.create_params_gsd_required(),
                      valueAsNumber: true,
                      max: {
                        value: maxGsd,
                        message: m.create_params_gsd_too_high({ max: maxGsd }),
                      },
                      min: { value: 0.1, message: m.create_params_gsd_too_low() },
                    })}
                  />
                  {gsdInputValue ? (
                    <InfoMessage
                      message={m.create_params_gsd_equivalent_altitude({
                        altitude: gsdToAltitude(Number(gsdInputValue), camera)
                          ?.toFixed(2)
                          ?.replace(/\.00$/, ""),
                      })}
                    />
                  ) : null}
                  {errors?.gsd_cm_px?.message && (
                    <ErrorMessage message={errors?.gsd_cm_px?.message as string} />
                  )}
                  <p className={helperTextClass}>
                    {isThermal
                      ? m.create_params_gsd_recommended_thermal()
                      : m.create_params_gsd_recommended()}
                  </p>
                </FormControl>
              ) : (
                <FormControl className="naxatw-gap-1">
                  <Label required>{m.create_params_altitude_label()}</Label>
                  <Input
                    placeholder={m.create_params_altitude_placeholder()}
                    type="number"
                    max={300}
                    min={10}
                    {...register("altitude_from_ground", {
                      required: m.create_params_altitude_required(),
                      valueAsNumber: true,
                      max: { value: 300, message: m.create_params_altitude_too_high() },
                      min: { value: 10, message: m.create_params_altitude_too_low() },
                    })}
                  />
                  {altitudeInputValue ? (
                    <InfoMessage
                      message={m.create_params_altitude_equivalent_gsd({
                        gsd: altitudeToGsd(Number(altitudeInputValue), camera)
                          ?.toFixed(2)
                          ?.replace(/\.00$/, ""),
                      })}
                    />
                  ) : null}
                  {errors?.altitude_from_ground?.message && (
                    <ErrorMessage message={errors?.altitude_from_ground?.message as string} />
                  )}
                </FormControl>
              )}

              {droneAltitude?.country &&
                droneAltitude?.max_altitude_ft &&
                (altitudeInputValue > droneAltitude?.max_altitude_m ||
                  gsdToAltitude(Number(gsdInputValue), camera) > droneAltitude?.max_altitude_m) && (
                  <div className={warningCalloutClass}>
                    <p className="naxatw-text-body-md naxatw-text-[#B45309]">
                      {m.create_params_country_max_altitude({
                        country: droneAltitude?.country,
                        altitude: droneAltitude?.max_altitude_m,
                      })}
                    </p>
                  </div>
                )}
            </div>
          </section>

          <section>
            <p className={sectionHeadingClass}>{m.create_params_section_overlap()}</p>
            <div className="naxatw-space-y-4">
              <FormControl>
                <Label>{m.create_params_merge_type_label()}</Label>
                <SwitchTab
                  options={imageMergeTypeOptions()}
                  valueKey="value"
                  selectedValue={imageMergeType}
                  activeClassName="naxatw-bg-red naxatw-text-white"
                  onChange={(selected: any) => {
                    setValue("front_overlap", "");
                    setValue("side_overlap", "");
                    setValue("forward_spacing", "");
                    setValue("side_spacing", "");
                    dispatch(setCreateProjectState({ imageMergeType: selected.value }));
                  }}
                />
              </FormControl>

              {imageMergeType === "overlap" ? (
                <>
                  <FlexRow className="naxatw-grid naxatw-grid-cols-2 naxatw-gap-3">
                    <FormControl className="naxatw-gap-1">
                      <Label required>{m.create_params_front_overlap_label()}</Label>
                      <Input
                        placeholder={m.create_params_front_overlap_placeholder()}
                        type="number"
                        max={99}
                        min={0}
                        {...register("front_overlap", {
                          required: m.create_params_front_overlap_required(),
                          valueAsNumber: true,
                          max: { value: 99, message: m.create_params_front_overlap_too_high() },
                          min: { value: 0, message: m.create_params_front_overlap_negative() },
                        })}
                      />
                      {frontOverlapInputValue && agl ? (
                        <InfoMessage
                          message={m.create_params_front_overlap_equivalent_spacing({
                            spacing: getForwardSpacing(
                              agl,
                              frontOverlapInputValue,
                              camera,
                            )?.replace(/\.00$/, ""),
                          })}
                        />
                      ) : null}
                      <ErrorMessage message={errors?.forward_overlap_percent?.message as string} />
                      <p className={helperTextClass}>
                        {m.create_params_recommended({ value: frontOverlapRecommendation })}
                      </p>
                    </FormControl>
                    <FormControl className="naxatw-gap-1">
                      <Label required>{m.create_params_side_overlap_label()}</Label>
                      <Input
                        placeholder={m.create_params_front_overlap_placeholder()}
                        type="number"
                        max={99}
                        min={0}
                        {...register("side_overlap", {
                          required: m.create_params_side_overlap_required(),
                          valueAsNumber: true,
                          max: { value: 99, message: m.create_params_side_overlap_too_high() },
                          min: { value: 0, message: m.create_params_side_overlap_negative() },
                        })}
                      />
                      {sideOverlapInputValue && agl ? (
                        <InfoMessage
                          message={m.create_params_side_overlap_equivalent_spacing({
                            spacing: getSideSpacing(agl, sideOverlapInputValue, camera)?.replace(
                              /\.00$/,
                              "",
                            ),
                          })}
                        />
                      ) : null}
                      <ErrorMessage message={errors?.side_overlap_percent?.message as string} />
                      <p className={helperTextClass}>
                        {m.create_params_recommended({ value: sideOverlapRecommendation })}
                      </p>
                    </FormControl>
                  </FlexRow>

                  <div className={infoCalloutClass}>
                    <p className="naxatw-mb-2 naxatw-text-body-btn naxatw-text-black">
                      {m.create_params_overlap_guidance_title()}
                    </p>
                    <ul className="naxatw-ml-4 naxatw-list-disc naxatw-space-y-1 naxatw-text-body-sm naxatw-text-[#4A5568]">
                      {isTerrainOutput ? (
                        <li>{renderStrongMessage(m.create_params_overlap_guidance_terrain())}</li>
                      ) : (
                        <li>{m.create_params_overlap_guidance_orthophoto()}</li>
                      )}
                      <li>{m.create_params_overlap_guidance_low_texture()}</li>
                      <li>{m.create_params_overlap_guidance_floor()}</li>
                    </ul>
                  </div>
                </>
              ) : (
                <FlexRow className="naxatw-grid naxatw-grid-cols-2 naxatw-gap-3">
                  <FormControl className="naxatw-gap-1">
                    <Label required>{m.create_params_forward_spacing_label()}</Label>
                    <Input
                      placeholder={m.create_params_forward_spacing_placeholder()}
                      type="number"
                      max={100}
                      min={0}
                      {...register("forward_spacing", {
                        required: m.create_params_forward_spacing_required(),
                        valueAsNumber: true,
                        max: { value: 100, message: m.create_params_forward_spacing_too_high() },
                        min: { value: 0, message: m.create_params_forward_spacing_negative() },
                      })}
                    />
                    {forwardSpacingInputValue && agl ? (
                      <InfoMessage
                        message={m.create_params_forward_spacing_equivalent_overlap({
                          overlap: getFrontOverlap(agl, forwardSpacingInputValue, camera)?.replace(
                            /\.00$/,
                            "",
                          ),
                        })}
                      />
                    ) : null}
                    <ErrorMessage message={errors?.forward_spacing?.message as string} />
                  </FormControl>
                  <FormControl className="naxatw-gap-1">
                    <Label required>{m.create_params_side_spacing_label()}</Label>
                    <Input
                      placeholder={m.create_params_forward_spacing_placeholder()}
                      type="number"
                      max={100}
                      min={0}
                      {...register("side_spacing", {
                        required: m.create_params_side_spacing_required(),
                        valueAsNumber: true,
                        max: { value: 100, message: m.create_params_side_spacing_too_high() },
                        min: { value: 0, message: m.create_params_side_spacing_negative() },
                      })}
                    />
                    {sideSpacingInputValue && agl ? (
                      <InfoMessage
                        message={m.create_params_side_spacing_equivalent_overlap({
                          overlap: getSideOverlap(agl, sideSpacingInputValue, camera)?.replace(
                            /\.00$/,
                            "",
                          ),
                        })}
                      />
                    ) : null}
                    <ErrorMessage message={errors?.side_spacing?.message as string} />
                  </FormControl>
                </FlexRow>
              )}
            </div>
          </section>

          <details className="naxatw-rounded naxatw-border naxatw-border-[#D7D7D7] naxatw-bg-[#FAFAFA] [&[open]>summary>svg]:naxatw-rotate-90">
            <summary className="naxatw-flex naxatw-cursor-pointer naxatw-items-center naxatw-gap-2 naxatw-px-4 naxatw-py-3 naxatw-text-body-btn naxatw-select-none">
              <svg
                className="naxatw-h-4 naxatw-w-4 naxatw-transition-transform"
                viewBox="0 0 20 20"
                fill="currentColor"
                aria-hidden="true"
              >
                <path fillRule="evenodd" d="M6 4l8 6-8 6V4z" clipRule="evenodd" />
              </svg>
              {m.create_advanced_options_toggle()}
            </summary>
            <div className="naxatw-space-y-4 naxatw-px-4 naxatw-py-4">
              <div className="naxatw-rounded-md naxatw-border naxatw-border-[#E0E0E0] naxatw-bg-white naxatw-p-4">
                <FlexRow className="naxatw-items-center naxatw-justify-between naxatw-gap-3">
                  <p className="naxatw-text-body-btn">{m.create_params_follow_terrain()}</p>
                  <Switch
                    checked={isTerrainFollow}
                    onClick={() => {
                      dispatch(
                        setCreateProjectState({
                          isTerrainFollow: !isTerrainFollow,
                        }),
                      );
                    }}
                  />
                </FlexRow>
                <p className="naxatw-mt-2 naxatw-text-body-md naxatw-text-[#4A5568]">
                  {m.create_params_follow_terrain_desc()}
                </p>
              </div>

              <div className={warningCalloutClass}>
                <p className="naxatw-text-body-md naxatw-text-[#B45309]">
                  {m.create_params_follow_terrain_warning()}
                </p>
              </div>

              {isTerrainFollow && (
                <FormControl>
                  <RadioButton
                    required
                    options={demFileOptions()}
                    direction="column"
                    onChangeData={(value) => {
                      dispatch(setDemType(value));
                    }}
                    value={demType}
                  />
                  <ErrorMessage message={errors?.dem?.message as string} />
                </FormControl>
              )}

              {demType === "UPLOAD" && isTerrainFollow && (
                <FormControl>
                  <Controller
                    control={control}
                    name="dem"
                    rules={{
                      validate: (value: any) =>
                        (Array.isArray(value) && value.length > 0 && !!value[0]?.file) ||
                        m.create_params_dem_required(),
                    }}
                    render={({ field: { value } }) => {
                      return (
                        <FileUpload
                          name="dem"
                          data={value}
                          fileAccept=".tif, .tiff"
                          placeholder={m.create_params_dem_upload_placeholder()}
                          {...formProps}
                        />
                      );
                    }}
                  />
                  <ErrorMessage message={errors?.dem?.message as string} />
                </FormControl>
              )}
            </div>
          </details>
        </div>
      ) : (
        <>
          <FormControl className="naxatw-mt-4 naxatw-gap-1">
            <Label>{m.create_params_advanced_altitude_label()}</Label>
            <Input placeholder={m.create_params_advanced_altitude_placeholder()} />
          </FormControl>
          <FormControl className="naxatw-mt-4 naxatw-gap-1">
            <Label>{m.create_params_advanced_gimbal_label()}</Label>
            <Input placeholder={m.create_params_advanced_gimbal_placeholder()} />
          </FormControl>
          <FormControl className="naxatw-mt-4 naxatw-gap-1">
            <Label>{m.create_params_advanced_distance_label()}</Label>
            <Input placeholder={m.create_params_advanced_distance_placeholder()} />
          </FormControl>
          <FormControl className="naxatw-mt-4 naxatw-gap-1">
            <Label>{m.create_params_advanced_overlap_label()}</Label>
            <Input placeholder={m.create_params_advanced_overlap_placeholder()} />
          </FormControl>
          <FormControl className="naxatw-mt-4 naxatw-gap-1">
            <Label>{m.create_params_advanced_line_orientation_label()}</Label>
            <Input placeholder={m.create_params_advanced_line_orientation_placeholder()} />
          </FormControl>
        </>
      )}
    </div>
  );
};

export default hasErrorBoundary(KeyParameters);
