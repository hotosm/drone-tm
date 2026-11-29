"""Thermal flight conditions for one task, and the ScaleODM options built from them.

Nothing is stored: the creator confirms the conditions when processing a task,
and ScaleODM records the values it used in thermal_conversion.log.
DJI EXIF times are local with no zone, so Open-Meteo is queried in local time
(timezone=auto) unless the EXIF also has a UTC time.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp
from app.db.enums import ImageStatus
from app.images.image_schemas import FlightConditionsSuggestion, ThermalFlightConditions
from app.images.solar_position import derive_utc_datetime_from_exif
from drone_flightplan.drone_type import DRONE_PARAMS, DroneType
from loguru import logger as log
from psycopg import Connection
from psycopg.rows import dict_row

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# The forecast API reaches back about 3 months; older captures need the archive.
OPEN_METEO_HISTORICAL_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
OPEN_METEO_FORECAST_LOOKBACK = timedelta(days=90)
OPEN_METEO_TIMEOUT_SEC = 10
EXIF_DATETIME_FORMAT = "%Y:%m:%d %H:%M:%S"
DEFAULT_EMISSIVITY = 0.95
# Thermal projects are planned for the Mavic 3T Advanced.
THERMAL_GSD_TO_AGL = DRONE_PARAMS[DroneType.DJI_MAVIC_3TA]["GSD_TO_AGL_CONST"]


async def suggest_flight_conditions(
    db: Connection, project_id: uuid.UUID, task_id: uuid.UUID
) -> FlightConditionsSuggestion:
    """Look up the weather at the task's median capture time and image centroid."""
    async with db.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """
            WITH task_images AS (
                SELECT exif, location
                FROM project_images
                WHERE project_id = %(project_id)s
                  AND task_id = %(task_id)s
                  AND status = %(status)s
                  AND location IS NOT NULL
                  AND exif ? 'DateTimeOriginal'
            )
            SELECT
                COUNT(*) AS image_count,
                ST_Y(ST_Centroid(ST_Collect(location))) AS lat,
                ST_X(ST_Centroid(ST_Collect(location))) AS lon,
                (
                    SELECT exif FROM task_images
                    ORDER BY exif->>'DateTimeOriginal'
                    OFFSET (SELECT COUNT(*) FROM task_images) / 2
                    LIMIT 1
                ) AS median_exif
            FROM task_images
            """,
            {
                "project_id": project_id,
                "task_id": task_id,
                "status": ImageStatus.ASSIGNED.value,
            },
        )
        row = await cur.fetchone()

    if not row["image_count"]:
        return FlightConditionsSuggestion()

    # Suggestions are optional: the user can type the values instead.
    try:
        weather = await fetch_open_meteo(row["lat"], row["lon"], row["median_exif"])
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError) as e:
        log.warning(f"No Open-Meteo suggestion for task {task_id}: {e}")
        return FlightConditionsSuggestion()
    return FlightConditionsSuggestion(**weather)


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


def flight_height_m(gsd_cm_px: float | None, altitude_m: float | None) -> float | None:
    """The flight height the planner uses: from the GSD if set, else the altitude."""
    if gsd_cm_px is not None:
        return gsd_cm_px * THERMAL_GSD_TO_AGL
    return altitude_m


def thermal_odm_options(
    conditions: ThermalFlightConditions, distance_m: float | None
) -> list[dict[str, Any]]:
    """ScaleODM thermal-* options. Unset values fall back to those in the photos."""
    # A reflected temperature left empty means the same as the air.
    reflected = conditions.reflected_temp_c
    options: list[dict[str, Any]] = [
        {"name": "thermal-emissivity", "value": DEFAULT_EMISSIVITY},
        {"name": "thermal-ambient", "value": conditions.air_temp_c},
        {
            "name": "thermal-reflection",
            "value": conditions.air_temp_c if reflected is None else reflected,
        },
    ]
    if conditions.humidity_pct is not None:
        options.append({"name": "thermal-humidity", "value": conditions.humidity_pct})
    # ScaleODM clamps this to the camera's range (e.g. 25 m on the Mavic 3T).
    if distance_m is not None:
        options.append({"name": "thermal-distance", "value": distance_m})
    return options
