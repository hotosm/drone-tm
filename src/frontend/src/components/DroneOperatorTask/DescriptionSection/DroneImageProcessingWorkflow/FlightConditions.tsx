import { useEffect, useState } from "react";
import { toast } from "react-toastify";
import { useQueryClient } from "@tanstack/react-query";
import { FormControl, Input, Label } from "@Components/common/FormUI";
import { Button } from "@Components/RadixComponents/Button";
import {
  useGetFlightConditionsSuggestionQuery,
  useSaveFlightConditionsMutation,
} from "@Api/projects";
import { m } from "@/paraglide/messages";

// Poll until ingested images have GPS and capture time, for at most 5 minutes.
const INGEST_POLL_MS = 5000;
const INGEST_POLL_MAX_TRIES = 60;

const toNumberOrNull = (value: string) => (value === "" ? null : Number(value));

interface FlightConditionsProps {
  projectId: string;
  batchId: string;
  showCapturedAt: boolean;
  onSaved: () => void;
}

const FlightConditions = ({
  projectId,
  batchId,
  showCapturedAt,
  onSaved,
}: FlightConditionsProps) => {
  const [airTemp, setAirTemp] = useState("");
  const [humidity, setHumidity] = useState("");
  const [reflectedTemp, setReflectedTemp] = useState("");

  const queryClient = useQueryClient();
  const { data: suggestion } = useGetFlightConditionsSuggestionQuery(projectId, batchId, {
    refetchInterval: (query) =>
      query.state.data?.image_count || query.state.dataUpdateCount >= INGEST_POLL_MAX_TRIES
        ? false
        : INGEST_POLL_MS,
  });

  useEffect(() => {
    if (suggestion?.air_temp_c == null) return;
    setAirTemp((current) => current || String(suggestion.air_temp_c));
    setHumidity((current) => current || String(suggestion.humidity_pct ?? ""));
  }, [suggestion]);

  const saveMutation = useSaveFlightConditionsMutation({
    onSuccess: () => {
      toast.success(m.thermal_conditions_saved());
      onSaved();
    },
    onError: (error: any) =>
      toast.error(
        error?.response?.data?.detail || error?.message || m.thermal_conditions_save_failed(),
      ),
  });

  const handleSave = () => {
    const conditions = {
      captured_at: suggestion?.captured_at ?? null,
      air_temp_c: Number(airTemp),
      humidity_pct: toNumberOrNull(humidity),
      reflected_temp_c: toNumberOrNull(reflectedTemp),
    };
    const acceptedUnchanged =
      conditions.air_temp_c === suggestion?.air_temp_c &&
      conditions.humidity_pct === suggestion?.humidity_pct &&
      conditions.reflected_temp_c === null;
    saveMutation.mutate({
      projectId,
      batchId,
      conditions: { ...conditions, source: acceptedUnchanged ? "open_meteo" : "user" },
    });
  };

  // The query result does not expose dataUpdateCount, so read it from the cache.
  const pollCount =
    queryClient.getQueryState(["flight-conditions-suggestion", projectId, batchId])
      ?.dataUpdateCount ?? 0;
  const stillReading = !suggestion?.image_count && pollCount < INGEST_POLL_MAX_TRIES;
  let note = m.thermal_conditions_lookup_note();
  if (stillReading) note = m.thermal_conditions_waiting();
  else if (suggestion?.air_temp_c == null) note = m.thermal_conditions_no_suggestion();

  const capturedAt =
    showCapturedAt && suggestion?.captured_at
      ? new Date(suggestion.captured_at).toLocaleString()
      : null;

  return (
    <div className="naxatw-mt-4 naxatw-flex naxatw-flex-col naxatw-gap-3 naxatw-rounded naxatw-border naxatw-border-[#D7D7D7] naxatw-bg-[#FAFAFA] naxatw-p-4">
      <p className="naxatw-text-body-btn">
        {m.thermal_conditions_title()}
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
        <summary className="naxatw-cursor-pointer naxatw-text-body-btn naxatw-select-none">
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
      <Button
        variant="ghost"
        className="naxatw-w-fit naxatw-bg-red naxatw-text-white"
        onClick={handleSave}
        disabled={airTemp === "" || saveMutation.isPending}
      >
        {m.common_save()}
      </Button>
    </div>
  );
};

export default FlightConditions;
