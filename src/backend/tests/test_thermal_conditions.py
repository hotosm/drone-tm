import uuid
from datetime import UTC, datetime, timedelta

import aiohttp
import pytest
from app.db.enums import FinalOutput
from app.images import thermal_conditions
from app.images.image_schemas import ThermalFlightConditions
from app.projects import project_logic
from app.projects.project_schemas import ProjectIn
from pydantic import ValidationError


def _options(options: list[dict]) -> dict:
    return {option["name"]: option["value"] for option in options}


# ── Flight conditions input ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "field, value",
    [
        ("air_temp_c", float("nan")),
        ("air_temp_c", float("inf")),
        ("air_temp_c", 71.0),
        ("reflected_temp_c", -61.0),
        ("humidity_pct", 101.0),
    ],
)
def test_flight_conditions_reject_implausible_values(field, value):
    conditions = {"air_temp_c": 25.0, field: value}

    with pytest.raises(ValidationError):
        ThermalFlightConditions(**conditions)


def test_thermal_output_cannot_be_combined_with_other_outputs(project_info):
    outputs = [FinalOutput.THERMAL_ORTHOPHOTO, FinalOutput.ORTHOPHOTO_2D]

    with pytest.raises(ValidationError):
        ProjectIn.model_validate({**project_info.model_dump(), "final_output": outputs})


# ── ScaleODM options ──────────────────────────────────────────────────────────


def test_thermal_options_use_the_confirmed_conditions():
    conditions = ThermalFlightConditions(
        air_temp_c=26.0, humidity_pct=80, reflected_temp_c=20.0
    )

    options = thermal_conditions.thermal_odm_options(conditions, distance_m=100.0)

    assert _options(options) == {
        "thermal-emissivity": thermal_conditions.DEFAULT_EMISSIVITY,
        "thermal-ambient": 26.0,
        "thermal-reflection": 20.0,
        "thermal-humidity": 80,
        "thermal-distance": 100.0,
    }


def test_thermal_options_default_reflection_to_air_and_omit_unknowns():
    conditions = ThermalFlightConditions(air_temp_c=25.0)

    options = thermal_conditions.thermal_odm_options(conditions, distance_m=None)

    assert _options(options) == {
        "thermal-emissivity": thermal_conditions.DEFAULT_EMISSIVITY,
        "thermal-ambient": 25.0,
        "thermal-reflection": 25.0,
    }


def test_flight_height_follows_the_planner():
    """GSD projects store no altitude, so derive it as the planner does."""
    gsd_height = 9 * thermal_conditions.THERMAL_GSD_TO_AGL

    assert thermal_conditions.flight_height_m(9, None) == gsd_height
    assert thermal_conditions.flight_height_m(9, 50.0) == gsd_height
    assert thermal_conditions.flight_height_m(None, 50.0) == 50.0
    assert thermal_conditions.flight_height_m(None, None) is None


# ── Open-Meteo lookup ─────────────────────────────────────────────────────────


def test_capture_hour_uses_local_time_without_a_zone():
    hour, timezone = thermal_conditions.capture_hour(
        {"DateTimeOriginal": "2026:03:14 05:42:10"}
    )

    assert hour == datetime(2026, 3, 14, 6)
    assert timezone == "auto"


def test_capture_hour_prefers_utc_when_the_exif_has_it():
    hour, timezone = thermal_conditions.capture_hour(
        {
            "DateTimeOriginal": "2026:03:14 07:12:00",
            "GPSDateTime": "2026:03:14 06:12:00Z",
        }
    )

    assert hour == datetime(2026, 3, 14, 6)
    assert timezone == "GMT"


def test_open_meteo_url_uses_the_archive_for_old_captures():
    now = datetime.now()

    assert thermal_conditions.open_meteo_url(now) == thermal_conditions.OPEN_METEO_URL
    assert (
        thermal_conditions.open_meteo_url(now - timedelta(days=365))
        == thermal_conditions.OPEN_METEO_HISTORICAL_URL
    )


def test_conditions_at_hour_picks_the_hour_and_converts_to_utc():
    response = {
        "utc_offset_seconds": 3600,
        "hourly": {
            "time": ["2026-03-14T05:00", "2026-03-14T06:00"],
            "temperature_2m": [24.1, 24.6],
            "relative_humidity_2m": [91, 88],
        },
    }

    conditions = thermal_conditions.conditions_at_hour(
        response, datetime(2026, 3, 14, 6)
    )

    assert conditions == {
        "captured_at": datetime(2026, 3, 14, 5, tzinfo=UTC),
        "air_temp_c": 24.6,
        "humidity_pct": 88,
    }


class _FakeCursor:
    def __init__(self, row):
        self._row = row

    async def execute(self, query, params=None):
        pass

    async def fetchone(self):
        return self._row

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeDb:
    def __init__(self, row):
        self._row = row

    def cursor(self, **kwargs):
        return _FakeCursor(self._row)


@pytest.mark.asyncio
async def test_suggestion_is_empty_without_task_photos():
    db = _FakeDb({"image_count": 0, "lat": None, "lon": None, "median_exif": None})

    suggestion = await thermal_conditions.suggest_flight_conditions(
        db, uuid.uuid4(), uuid.uuid4()
    )

    assert suggestion.air_temp_c is None


@pytest.mark.asyncio
async def test_suggestion_is_empty_when_open_meteo_fails(monkeypatch):
    db = _FakeDb(
        {
            "image_count": 120,
            "lat": 8.48,
            "lon": -13.23,
            "median_exif": {"DateTimeOriginal": "2026:03:14 05:42:10"},
        }
    )

    async def failing_fetch(*args):
        raise aiohttp.ClientError("Open-Meteo unreachable")

    monkeypatch.setattr(thermal_conditions, "fetch_open_meteo", failing_fetch)

    suggestion = await thermal_conditions.suggest_flight_conditions(
        db, uuid.uuid4(), uuid.uuid4()
    )

    assert suggestion.air_temp_c is None


# ── Processing ────────────────────────────────────────────────────────────────


def test_thermal_projects_use_thermal_mode_and_options():
    project_row = {
        "final_output": [FinalOutput.THERMAL_ORTHOPHOTO.value],
        "gsd_cm_px": None,
        "altitude_from_ground": 20.0,
    }

    mode, options = project_logic.processing_mode_and_options(
        project_row, {"air_temp_c": 25.0}
    )

    assert mode == "thermal"
    assert _options(options)["thermal-ambient"] == 25.0
    assert _options(options)["thermal-distance"] == 20.0


def test_rgb_projects_keep_standard_mode():
    project_row = {"final_output": [FinalOutput.ORTHOPHOTO_2D.value]}

    mode, options = project_logic.processing_mode_and_options(project_row, None)

    assert (mode, options) == ("standard", [])
