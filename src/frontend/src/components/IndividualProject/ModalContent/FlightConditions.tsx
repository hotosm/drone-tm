import { useEffect, useState } from "react";
import { FormControl, Input, Label } from "@Components/common/FormUI";
import { Button } from "@Components/RadixComponents/Button";
import { useGetFlightConditionsSuggestionQuery } from "@Api/projects";
import type { ThermalFlightConditions } from "@Services/classification";
import { m } from "@/paraglide/messages";

const toNumberOrNull = (value: string) => (value === "" ? null : Number(value));

interface FlightConditionsProps {
  projectId: string;
  taskId: string;
  taskLabel: string;
  onSubmit: (conditions: ThermalFlightConditions) => void;
  onCancel: () => void;
}

const FlightConditions = ({
  projectId,
  taskId,
  taskLabel,
  onSubmit,
  onCancel,
}: FlightConditionsProps) => {
  const [airTemp, setAirTemp] = useState("");
  const [humidity, setHumidity] = useState("");
  const [reflectedTemp, setReflectedTemp] = useState("");

  const { data: suggestion, isFetching } = useGetFlightConditionsSuggestionQuery(projectId, taskId);

  useEffect(() => {
    if (suggestion?.air_temp_c == null) return;
    setAirTemp((current) => current || String(suggestion.air_temp_c));
    setHumidity((current) => current || String(suggestion.humidity_pct ?? ""));
  }, [suggestion]);

  let note = m.thermal_conditions_lookup_note();
  if (isFetching) note = m.thermal_conditions_waiting();
  else if (suggestion?.air_temp_c == null) note = m.thermal_conditions_no_suggestion();

  const capturedAt = suggestion?.captured_at
    ? new Date(suggestion.captured_at).toLocaleString()
    : null;

  return (
    <div className="naxatw-flex naxatw-flex-col naxatw-gap-3 naxatw-rounded naxatw-border naxatw-border-[#D7D7D7] naxatw-bg-[#FAFAFA] naxatw-p-4">
      <p className="naxatw-text-body-btn">
        {m.thermal_conditions_title({ task: taskLabel })}
        {capturedAt && ` · ${capturedAt}`}
      </p>
      <p className="naxatw-text-body-md naxatw-text-[#4A5568]">{note}</p>
      <FormControl className="naxatw-gap-1">
        <Label required>{m.thermal_conditions_air_temp()}</Label>
        <Input
          type="number"
          step="any"
          placeholder=""
          value={airTemp}
          onChange={(event) => setAirTemp(event.target.value)}
        />
      </FormControl>
      <details>
        <summary className="naxatw-cursor-pointer naxatw-select-none naxatw-text-body-btn">
          {m.create_advanced_options_toggle()}
        </summary>
        <div className="naxatw-mt-3 naxatw-grid naxatw-grid-cols-2 naxatw-gap-3">
          <FormControl className="naxatw-gap-1">
            <Label>{m.thermal_conditions_humidity()}</Label>
            <Input
              type="number"
              step="any"
              min={0}
              max={100}
              placeholder=""
              value={humidity}
              onChange={(event) => setHumidity(event.target.value)}
            />
          </FormControl>
          <FormControl className="naxatw-gap-1">
            <Label>{m.thermal_conditions_reflected_temp()}</Label>
            <Input
              type="number"
              step="any"
              placeholder={m.thermal_conditions_reflected_placeholder()}
              value={reflectedTemp}
              onChange={(event) => setReflectedTemp(event.target.value)}
            />
          </FormControl>
        </div>
      </details>
      <div className="naxatw-flex naxatw-gap-2">
        <Button
          variant="ghost"
          className="naxatw-bg-red naxatw-text-white"
          leftIcon="play_arrow"
          disabled={airTemp === ""}
          onClick={() =>
            onSubmit({
              air_temp_c: Number(airTemp),
              humidity_pct: toNumberOrNull(humidity),
              reflected_temp_c: toNumberOrNull(reflectedTemp),
            })
          }
        >
          {m.processing_dialog_button_process()}
        </Button>
        <Button variant="ghost" className="naxatw-border" onClick={onCancel}>
          {m.common_cancel()}
        </Button>
      </div>
    </div>
  );
};

export default FlightConditions;
