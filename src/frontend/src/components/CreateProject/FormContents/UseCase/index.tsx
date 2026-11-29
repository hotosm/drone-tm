import { useTypedDispatch, useTypedSelector } from "@Store/hooks";
import { setCreateProjectState } from "@Store/actions/createproject";
import { useCaseOptions } from "@Constants/createProject";
import hasErrorBoundary from "@Utils/hasErrorBoundary";
import Icon from "@Components/common/Icon";
import { m } from "@/paraglide/messages";
import type { UseCase as UseCaseValue } from "@Store/slices/createproject";

const THERMAL: UseCaseValue = "THERMAL_ORTHOPHOTO";

const UseCase = () => {
  const dispatch = useTypedDispatch();
  const useCase = useTypedSelector((state) => state.createproject.useCase);

  const toggleUseCase = (value: UseCaseValue) => {
    // Thermal is exclusive: selecting it clears the other outputs, and vice versa.
    const compatible = value === THERMAL ? [] : useCase.filter((v) => v !== THERMAL);
    const next = useCase.includes(value)
      ? useCase.filter((v) => v !== value)
      : [...compatible, value];
    dispatch(setCreateProjectState({ useCase: next }));
  };

  return (
    <div className="naxatw-flex naxatw-h-full naxatw-w-full naxatw-flex-col naxatw-items-center naxatw-justify-center naxatw-py-6">
      <div className="naxatw-mb-8 naxatw-max-w-2xl naxatw-text-center">
        <h4 className="naxatw-text-body-btn naxatw-text-xl">{m.create_use_case_title()}</h4>
        <p className="naxatw-mt-2 naxatw-text-body-md naxatw-text-[#555]">
          {m.create_use_case_description()}
        </p>
      </div>
      <div className="naxatw-grid naxatw-w-full naxatw-max-w-5xl naxatw-grid-cols-1 naxatw-gap-6 md:naxatw-grid-cols-4">
        {useCaseOptions().map((option) => {
          const value = option.value as UseCaseValue;
          const isSelected = useCase.includes(value);
          return (
            <label
              key={option.value}
              className={`naxatw-relative naxatw-flex naxatw-cursor-pointer naxatw-flex-col naxatw-items-center naxatw-rounded-lg naxatw-border-2 naxatw-p-6 naxatw-text-center naxatw-shadow-sm naxatw-transition hover:naxatw-border-red hover:naxatw-shadow-md ${
                isSelected
                  ? "naxatw-border-red naxatw-bg-redlight"
                  : "naxatw-border-[#D7D7D7] naxatw-bg-white"
              }`}
            >
              <img src={option.icon} alt="" className="naxatw-mb-4 naxatw-h-20 naxatw-w-20" />
              <p className="naxatw-mb-2 naxatw-text-body-btn">{option.label}</p>
              <p className="naxatw-text-body-md naxatw-text-[#555]">{option.description}</p>
              <input
                type="checkbox"
                name="useCase"
                value={option.value}
                checked={isSelected}
                onChange={() => toggleUseCase(value)}
                className="naxatw-sr-only"
              />
              {isSelected && (
                <div className="naxatw-absolute naxatw-right-3 naxatw-top-3 naxatw-flex naxatw-h-6 naxatw-w-6 naxatw-items-center naxatw-justify-center naxatw-rounded-full naxatw-bg-red">
                  <Icon name="check" className="!naxatw-text-base naxatw-text-white" />
                </div>
              )}
            </label>
          );
        })}
      </div>
      {useCase.includes(THERMAL) && (
        <div className="naxatw-mt-6 naxatw-max-w-5xl naxatw-rounded-md naxatw-border-l-4 naxatw-border-l-[#F59E0B] naxatw-bg-[#FFFBEB] naxatw-p-4">
          <p className="naxatw-text-body-md naxatw-text-[#B45309]">
            {m.create_use_case_thermal_recommendation()}
          </p>
        </div>
      )}
    </div>
  );
};

export default hasErrorBoundary(UseCase);
