"""Thermal flight conditions per upload batch, and the ScaleODM options built from them.

DJI EXIF times are local with no zone, so Open-Meteo is queried in local time
(timezone=auto) unless the EXIF also has a UTC time.
"""

import uuid
from datetime import UTC, datetime, timedelta
from statistics import fmean
from typing import Any

import aiohttp
from app.db.enums import ImageStatus
from app.images.image_schemas import (
    FlightConditionsSuggestion,
    ThermalFlightConditionsIn,
    ThermalFlightConditionsOut,
)
from app.images.solar_position import derive_utc_datetime_from_exif
from drone_flightplan.drone_type import DRONE_PARAMS, DroneType
from loguru import logger as log
from psycopg import Connection
from psycopg.rows import class_row, dict_row

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# The forecast API reaches back about 3 months; older captures need the archive.
OPEN_METEO_HISTORICAL_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
OPEN_METEO_FORECAST_LOOKBACK = timedelta(days=90)
OPEN_METEO_TIMEOUT_SEC = 10
EXIF_DATETIME_FORMAT = "%Y:%m:%d %H:%M:%S"
DEFAULT_EMISSIVITY = 0.95
# Thermal projects are planned for the Mavic 3T Advanced.
THERMAL_GSD_TO_AGL = DRONE_PARAMS[DroneType.DJI_MAVIC_3TA]["GSD_TO_AGL_CONST"]
# A wider spread suggests the batches were flown at different times of day.
AIR_TEMP_SPREAD_WARN_C = 4.0
NO_CONDITIONS_WARNING = (
    "No flight conditions were saved for this imagery, so the thermal "
    "conversion uses the values the pilot app stored in the photos, which are "
    "often just app defaults. Add the air temperature for better accuracy."
)


async def suggest_flight_conditions(
    db: Connection, project_id: uuid.UUID, batch_id: uuid.UUID
) -> FlightConditionsSuggestion:
    """Look up the weather at the batch's median capture time and image centroid."""
    async with db.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """
            WITH batch AS (
                SELECT exif, location
                FROM project_images
                WHERE project_id = %(project_id)s
                  AND batch_id = %(batch_id)s
                  AND location IS NOT NULL
                  AND exif ? 'DateTimeOriginal'
            )
            SELECT
                COUNT(*) AS image_count,
                ST_Y(ST_Centroid(ST_Collect(location))) AS lat,
                ST_X(ST_Centroid(ST_Collect(location))) AS lon,
                (
                    SELECT exif FROM batch
                    ORDER BY exif->>'DateTimeOriginal'
                    OFFSET (SELECT COUNT(*) FROM batch) / 2
                    LIMIT 1
                ) AS median_exif
            FROM batch
            """,
            {"project_id": project_id, "batch_id": batch_id},
        )
        row = await cur.fetchone()

    image_count = row["image_count"]
    if not image_count:
        return FlightConditionsSuggestion(image_count=0)

    # Suggestions are optional: the user can type the values instead.
    try:
        weather = await fetch_open_meteo(row["lat"], row["lon"], row["median_exif"])
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError) as e:
        log.warning(f"No Open-Meteo suggestion for batch {batch_id}: {e}")
        return FlightConditionsSuggestion(image_count=image_count)
    return FlightConditionsSuggestion(image_count=image_count, **weather)


def capture_hour(exif: dict[str, Any]) -> tuple[datetime, str]:
    """The capture time rounded to the hour, and the Open-Meteo timezone it is in."""
    utc = derive_utc_datetime_from_exif(exif)
    if utc is not None:
        captured, timezone = utc.replace(tzinfo=None), "GMT"
    else:
        local = exif["DateTimeOriginal"][: len("YYYY:MM:DD HH:MM:SS")]
        captured, timezone = datetime.strptime(local, EXIF_DATETIME_FORMAT), "auto"
    rounded = (captured + timedelta(minutes=30)).replace(
        minute=0, second=0, microsecond=0
    )
    return rounded, timezone


async def fetch_open_meteo(
    lat: float, lon: float, exif: dict[str, Any]
) -> dict[str, Any]:
    """Hourly 2 m temperature and humidity at one place and capture time."""
    hour, timezone = capture_hour(exif)
    day = hour.date().isoformat()
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,relative_humidity_2m",
        "start_date": day,
        "end_date": day,
        "timezone": timezone,
    }
    timeout = aiohttp.ClientTimeout(total=OPEN_METEO_TIMEOUT_SEC)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(open_meteo_url(hour), params=params) as resp:
            resp.raise_for_status()
            data = await resp.json()
    return conditions_at_hour(data, hour)


def open_meteo_url(hour: datetime) -> str:
    """The forecast API for recent captures, the historical archive for older ones."""
    if datetime.now() - hour < OPEN_METEO_FORECAST_LOOKBACK:
        return OPEN_METEO_URL
    return OPEN_METEO_HISTORICAL_URL


def conditions_at_hour(data: dict[str, Any], hour: datetime) -> dict[str, Any]:
    """Pick one hour from an Open-Meteo hourly response."""
    hourly = data["hourly"]
    index = hourly["time"].index(hour.strftime("%Y-%m-%dT%H:%M"))
    utc_offset = timedelta(seconds=data["utc_offset_seconds"])
    return {
        "captured_at": (hour - utc_offset).replace(tzinfo=UTC),
        "air_temp_c": hourly["temperature_2m"][index],
        "humidity_pct": hourly["relative_humidity_2m"][index],
    }


async def save_flight_conditions(
    db: Connection,
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    conditions: ThermalFlightConditionsIn,
) -> ThermalFlightConditionsOut | None:
    """Insert or replace a batch's conditions. None if the batch has no images here."""
    async with db.cursor(row_factory=class_row(ThermalFlightConditionsOut)) as cur:
        await cur.execute(
            """
            INSERT INTO thermal_flight_conditions (
                batch_id, project_id, captured_at,
                air_temp_c, humidity_pct, reflected_temp_c, source
            )
            SELECT
                %(batch_id)s,
                %(project_id)s,
                %(captured_at)s,
                %(air_temp_c)s,
                %(humidity_pct)s,
                %(reflected_temp_c)s,
                %(source)s
            WHERE EXISTS (
                SELECT 1 FROM project_images
                WHERE project_id = %(project_id)s AND batch_id = %(batch_id)s
            )
            ON CONFLICT (batch_id) DO UPDATE SET
                captured_at = EXCLUDED.captured_at,
                air_temp_c = EXCLUDED.air_temp_c,
                humidity_pct = EXCLUDED.humidity_pct,
                reflected_temp_c = EXCLUDED.reflected_temp_c,
                source = EXCLUDED.source
            WHERE thermal_flight_conditions.project_id = EXCLUDED.project_id
            RETURNING *
            """,
            {
                "batch_id": batch_id,
                "project_id": project_id,
                **conditions.model_dump(),
            },
        )
        return await cur.fetchone()


def flight_height_m(gsd_cm_px: float | None, altitude_m: float | None) -> float | None:
    """The flight height the planner uses: from the GSD if set, else the altitude."""
    if gsd_cm_px is not None:
        return gsd_cm_px * THERMAL_GSD_TO_AGL
    return altitude_m


async def thermal_odm_options(
    conn: Connection,
    project_id: uuid.UUID,
    distance_m: float | None,
    task_id: uuid.UUID,
) -> tuple[list[dict[str, Any]], list[str]]:
    """ScaleODM thermal options and warnings for one task's imagery."""
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """
            SELECT c.air_temp_c, c.humidity_pct, c.reflected_temp_c
            FROM (
                SELECT DISTINCT batch_id FROM project_images
                WHERE project_id = %(project_id)s
                  AND status = %(status)s
                  AND batch_id IS NOT NULL
                  AND task_id = %(task_id)s
            ) AS job_batches
            LEFT JOIN thermal_flight_conditions c
                ON c.batch_id = job_batches.batch_id
                AND c.project_id = %(project_id)s
            """,
            {
                "project_id": project_id,
                "task_id": task_id,
                "status": ImageStatus.ASSIGNED.value,
            },
        )
        batches = await cur.fetchall()
    return build_thermal_odm_options(batches, distance_m)


def build_thermal_odm_options(
    batches: list[dict[str, Any]],
    distance_m: float | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Average the batches' conditions. Missing or mixed conditions only warn."""
    options: list[dict[str, Any]] = [
        {"name": "thermal-emissivity", "value": DEFAULT_EMISSIVITY},
    ]
    # ScaleODM clamps this to the camera's range (e.g. 25 m on the Mavic 3T).
    if distance_m is not None:
        options.append({"name": "thermal-distance", "value": distance_m})

    saved = [batch for batch in batches if batch["air_temp_c"] is not None]
    if not saved:
        return options, [NO_CONDITIONS_WARNING]

    warnings = []
    if len(saved) < len(batches):
        warnings.append(
            f"{len(batches) - len(saved)} of {len(batches)} upload batches have no "
            "saved flight conditions. Processing uses the conditions that were saved."
        )

    air_temps = [batch["air_temp_c"] for batch in saved]
    reflected_temps = [
        batch["air_temp_c"]
        if batch["reflected_temp_c"] is None
        else batch["reflected_temp_c"]
        for batch in saved
    ]
    humidities = [
        batch["humidity_pct"] for batch in saved if batch["humidity_pct"] is not None
    ]
    options.append({"name": "thermal-ambient", "value": fmean(air_temps)})
    options.append({"name": "thermal-reflection", "value": fmean(reflected_temps)})
    if humidities:
        options.append({"name": "thermal-humidity", "value": fmean(humidities)})

    spread = max(air_temps) - min(air_temps)
    if spread > AIR_TEMP_SPREAD_WARN_C:
        warnings.append(
            f"Air temperatures across these uploads differ by {spread:.1f} °C, so "
            "they look like different times of day. Thermal sessions should be "
            "separate projects."
        )
    return options, warnings
