import asyncio
import math
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from math import cos, radians, sqrt
from typing import Any, Literal

import cv2
import numpy as np
from app.config import settings
from app.db.enums import ImageStatus, State, is_thermal
from app.images.exif_values import (
    drone_metadata,
    resolve_gimbal_pitch,
    to_float,
)
from app.images.solar_position import (
    derive_utc_datetime_from_exif,
    solar_elevation_deg,
)
from app.s3 import (
    delete_objects,
    delete_objects_by_prefix,
    get_obj_from_bucket,
    maybe_presign_s3_key,
    move_file_within_bucket,
    s3_object_exists,
)
from fastapi.concurrency import run_in_threadpool
from loguru import logger as log
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

# Number of concurrent workers for parallel classification.
# Must not exceed the connection pool size (default 4) to avoid pool
# exhaustion, which silently leaves images stuck in STAGED.
CLASSIFICATION_CONCURRENCY = 4

# Hard timeout per image to avoid a single stuck S3 read / decode hanging the whole batch.
# If exceeded, the image is marked as REJECTED with a generic "Classification failed".
CLASSIFICATION_PER_IMAGE_TIMEOUT_SECONDS = 120

# Fallback buffer radius in meters when altitude is unknown.
COVERAGE_BUFFER_METERS_FALLBACK = 20.0

# Default diagonal FOV in degrees for coverage calculations when no better
# data is available.  82.1° matches the DJI Mini 4 Pro (common platform).
_DEFAULT_DIAGONAL_FOV_DEG = 82.1

# Default image aspect ratio (width / height) when EXIF is unavailable.
_DEFAULT_ASPECT_RATIO = 4 / 3

# DJI thermal R-JPEGs, the only photos ScaleODM's thermal mode converts.
DJI_THERMAL_PHOTO = re.compile(r"_[TR]\.jpe?g$", re.IGNORECASE)

# Task states that indicate the task is ready for or past processing.
VERIFIED_TASK_STATES = {
    "READY_FOR_PROCESSING",
    "IMAGE_PROCESSING_STARTED",
    "IMAGE_PROCESSING_FINISHED",
    "IMAGE_PROCESSING_FAILED",
}

ImageUrlVariant = Literal["thumb", "full", "both"]


def _coverage_buffer_radius(
    gsd_cm_px: float | None,
    altitude: float | None,
    avg_img_width: float | None = None,
    avg_img_height: float | None = None,
) -> float:
    """Compute an area-equivalent circle radius for the image ground footprint.

    Priority:
    1. GSD + image pixel dimensions → exact ground footprint →
       area-equivalent circle radius = sqrt(W * H / pi)
    2. Altitude + default diagonal FOV + default aspect ratio → footprint
       from trigonometry → area-equivalent circle radius
    3. Fallback constant

    Using an area-equivalent radius (rather than circumscribing) avoids
    inflating coverage when ST_Buffer creates circles around each point.
    """
    img_w = avg_img_width or 4000  # reasonable default for most drones
    img_h = avg_img_height or 3000

    # Method 1: GSD-based (most accurate)
    if gsd_cm_px and gsd_cm_px > 0:
        ground_w = gsd_cm_px * img_w / 100  # meters
        ground_h = gsd_cm_px * img_h / 100
        return math.sqrt(ground_w * ground_h / math.pi)

    # Method 2: Altitude + FOV based
    if altitude and altitude > 0:
        fov_rad = math.radians(_DEFAULT_DIAGONAL_FOV_DEG)
        diagonal = 2 * altitude * math.tan(fov_rad / 2)
        aspect = img_w / img_h if img_w and img_h else _DEFAULT_ASPECT_RATIO
        footprint_h = diagonal / math.sqrt(1 + aspect**2)
        footprint_w = aspect * footprint_h
        return math.sqrt(footprint_w * footprint_h / math.pi)

    return COVERAGE_BUFFER_METERS_FALLBACK


@dataclass(frozen=True)
class QualityThresholds:
    """Tuning values for image quality checks."""

    # Accept images that point mostly down
    # DJI gimbal pitch is typically ~-90 (down), 0 (horizon), >0 (up)
    max_gimbal_pitch_deg: float = -20.0

    # Digital zoom crops the sensor while DJI retains the 1x focal-length EXIF,
    # so ODM fits zoomed frames to the wrong camera model. Small accidental
    # zoom (RC wheel nudge) is absorbed by bundle adjustment as camera height.
    max_digital_zoom_ratio: float = 1.05

    # Blurry detection (Laplacian variance)
    min_sharpness: float = 100.0

    # Lens-cap / underexposed / overexposed detection (simple luminance stats).
    black_pixel_threshold: int = 20
    white_pixel_threshold: int = 235
    saturation_ratio_threshold: float = 0.90
    low_dynamic_range_threshold: float = 25
    low_stddev_threshold: float = 15.0
    very_dark_mean_threshold: float = 40.0
    very_bright_mean_threshold: float = 215.0

    # Low-sun-angle rejection.  Requires (a) valid lat/lon and (b) an
    # unambiguous UTC capture time derivable from EXIF; if either is
    # missing the check is skipped, never speculated.
    min_sun_elevation_deg: float = 10.0

    # AOI sanity check (rough): if image is > ~100km away from project centroid, it's likely wrong project.
    far_from_project_km: float = 100.0

    # Buffer radius (meters) applied to peripheral (edge) tasks when an image
    # falls just outside the project AOI.  Helps capture near-boundary photos
    # needed for seamless ortho stitching.
    peripheral_buffer_meters: float = 100.0


Q = QualityThresholds()


class ImageClassifier:
    @staticmethod
    def _parse_gps(value: Any) -> float | None:
        """Parse EXIF GPS values into decimal degrees."""
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if not isinstance(value, str):
            return None

        s = value.strip()
        # Fast path: plain float string
        try:
            return float(s)
        except ValueError:
            pass

        # DMS like: 8 deg 17' 58.73" S
        direction = 1.0
        if s.endswith(("S", "W")):
            direction = -1.0
            s = s[:-1].strip()
        elif s.endswith(("N", "E")):
            s = s[:-1].strip()

        m = re.match(
            r"(\d+(?:\.\d+)?)\s*(?:deg|°)?\s*(\d+(?:\.\d+)?)?['\s]*(\d+(?:\.\d+)?)?",
            s,
        )
        if not m:
            return None

        deg = float(m.group(1))
        minutes = float(m.group(2)) if m.group(2) else 0.0
        seconds = float(m.group(3)) if m.group(3) else 0.0
        return direction * (deg + minutes / 60.0 + seconds / 3600.0)

    @staticmethod
    def _rough_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        """Cheap distance approximation (km) for sanity checks."""
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        mean_lat = (lat1 + lat2) / 2.0
        km_lat = dlat * 111.0
        km_lon = dlon * 111.0 * cos(radians(mean_lat))
        return float(sqrt(km_lat * km_lat + km_lon * km_lon))

    GRID_SIZE = 4
    LOW_TEXTURE_LAPLACIAN = 30.0
    LOW_TEXTURE_RATIO_WATER = 0.6
    TEXTURED_PERCENTILE = 75

    # Terrain types where low Laplacian variance is expected and does not
    # indicate an out-of-focus image.  Only includes types with strong color
    # signals (water, snow/ice, sand).  bare_soil is excluded because real
    # soil has grain/micro-shadows that produce some textured cells - a fully
    # featureless achromatic image is more likely defocused than actual soil.
    LOW_TEXTURE_TERRAINS = frozenset({"water", "snow_ice", "sand"})

    @staticmethod
    def calculate_sharpness(image_bytes: bytes) -> float:
        """Calculate image sharpness using grid-based Laplacian variance.

        Divides the image into a grid and computes per-cell Laplacian variance.
        The representative sharpness is derived from cells that have texture,
        which prevents uniform regions (water, sand, snow) from dragging down
        the score.

        Args:
            image_bytes: Raw image file bytes

        Returns:
            float: Sharpness score (Laplacian variance). Higher = sharper.
                   Typical values:
                   - < 50: Very blurry
                   - 50-100: Moderately blurry
                   - 100-500: Acceptable sharpness
                   - > 500: Very sharp

        Raises:
            ValueError: If image cannot be decoded
        """
        result = ImageClassifier.calculate_sharpness_grid(image_bytes)
        return result["sharpness"]

    @staticmethod
    def calculate_sharpness_grid(image_bytes: bytes) -> dict[str, Any]:
        """Calculate grid-based sharpness and detect terrain type.

        Returns a dict with:
            sharpness: float - representative sharpness score
            terrain_type: str - detected terrain ("mixed", "water", "uniform", "textured")
            cell_scores: list[float] - per-cell Laplacian variances
            low_texture_ratio: float - fraction of cells that are low-texture
        """
        try:
            nparr = np.frombuffer(image_bytes, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError("Failed to decode image")

            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            h, w = gray.shape
            grid = ImageClassifier.GRID_SIZE
            cell_h, cell_w = h // grid, w // grid

            cell_scores: list[float] = []
            for row in range(grid):
                for col in range(grid):
                    y0 = row * cell_h
                    x0 = col * cell_w
                    y1 = h if row == grid - 1 else y0 + cell_h
                    x1 = w if col == grid - 1 else x0 + cell_w
                    cell = gray[y0:y1, x0:x1]
                    lap = cv2.Laplacian(cell, cv2.CV_64F)
                    cell_scores.append(float(lap.var()))

            low_texture_cells = [
                s for s in cell_scores if s < ImageClassifier.LOW_TEXTURE_LAPLACIAN
            ]
            textured_cells = [
                s for s in cell_scores if s >= ImageClassifier.LOW_TEXTURE_LAPLACIAN
            ]
            low_texture_ratio = (
                len(low_texture_cells) / len(cell_scores) if cell_scores else 0.0
            )

            terrain_type = ImageClassifier._classify_terrain(
                img, low_texture_ratio, textured_cells
            )

            if textured_cells:
                sharpness = float(
                    np.percentile(textured_cells, ImageClassifier.TEXTURED_PERCENTILE)
                )
            else:
                sharpness = float(np.mean(cell_scores)) if cell_scores else 0.0

            log.debug(
                f"Grid sharpness: score={sharpness:.1f} terrain={terrain_type} "
                f"low_texture_ratio={low_texture_ratio:.0%} "
                f"cells={len(cell_scores)} textured={len(textured_cells)}"
            )

            return {
                "sharpness": sharpness,
                "terrain_type": terrain_type,
                "cell_scores": cell_scores,
                "low_texture_ratio": low_texture_ratio,
            }

        except Exception as e:
            log.error(f"Error calculating sharpness: {e}")
            raise ValueError(f"Failed to calculate sharpness: {e}") from e

    @staticmethod
    def _classify_terrain(
        bgr: np.ndarray,
        low_texture_ratio: float,
        textured_cells: list[float],
    ) -> str:
        """An heuristic for classifying dominant terrain type using color analysis (HSV/LAB).

        Uses HSV hue and saturation as the primary signal - these are largely
        invariant to brightness, solving false classifications caused by
        lighting conditions (e.g. bright water misclassified as snow).

        Returns one of:
            "water"            - blue/cyan hue, low texture (river, lake, ocean)
            "snow_ice"         - very low saturation, high value (snow, ice, glaciers)
            "sand"             - warm hue (yellow-orange), low saturation
            "bare_soil"        - warm-to-neutral hue, low saturation, mid-tone
            "dense_vegetation" - green hue, dark, low texture
            "urban"            - high texture, high contrast (buildings, roads)
            "vegetation"       - green hue, moderate texture (farmland, grassland)
            "mixed"            - mix of textured and low-texture regions
        """
        # --- Mostly textured image: use texture/contrast for urban vs vegetation ---
        if low_texture_ratio < 0.25:
            hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
            h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
            mean_hue = float(np.mean(h))
            mean_sat = float(np.mean(s))
            std_v = float(np.std(v))

            # Green-dominant → vegetation or dense_vegetation
            if 30 <= mean_hue <= 85 and mean_sat > 40:
                mean_v = float(np.mean(v))
                if mean_v < 90:
                    return "dense_vegetation"
                return "vegetation"

            if std_v > 50:
                return "urban"
            return "vegetation"

        # --- Mixed texture ---
        if low_texture_ratio < ImageClassifier.LOW_TEXTURE_RATIO_WATER:
            return "mixed"

        # --- High low-texture ratio: use color to distinguish terrain ---
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

        mean_hue = float(np.mean(h))  # 0-180 in OpenCV
        mean_sat = float(np.mean(s))  # 0-255
        mean_val = float(np.mean(v))  # 0-255

        blue_ratio = float(np.mean((h >= 85) & (h <= 135)))
        if blue_ratio > 0.3 and mean_sat > 20:
            return "water"

        if mean_val < 80 and mean_sat < 40 and blue_ratio > 0.15:
            return "water"

        # Dirty/muddy water: colored but extremely uniform texture.
        # Water (even turbid) has near-zero Laplacian variance across the entire
        # image, unlike sand/soil which show grain and micro-shadows.
        # Require minimum saturation (> 10) to avoid misclassifying genuinely
        # blurry achromatic images (gray, overcast) as water.
        if low_texture_ratio >= 0.9 and not textured_cells and mean_sat > 10:
            return "water"

        if mean_sat < 30 and mean_val > 180:
            return "snow_ice"

        # Sand: warm hue (10-30 in OpenCV = orange-yellow), moderate saturation
        warm_ratio = float(np.mean(((h >= 8) & (h <= 35)) | (h < 8)))
        if warm_ratio > 0.4 and mean_sat > 25 and mean_sat < 120:
            return "sand"

        # Bare soil: low saturation, mid-tone, no strong hue
        if mean_sat < 50 and 60 < mean_val < 180:
            return "bare_soil"

        # Dense vegetation: green hue, dark
        green_ratio = float(np.mean((h >= 30) & (h <= 85)))
        if green_ratio > 0.3 and mean_val < 120:
            return "dense_vegetation"

        # Fallback by brightness
        if mean_val > 160:
            return "sand"

        return "bare_soil"

    @staticmethod
    def _decode_gray(image_bytes: bytes) -> np.ndarray:
        nparr = np.frombuffer(image_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Failed to decode image")
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    @staticmethod
    def _exposure_issues(gray: np.ndarray) -> tuple[list[str], dict[str, float]]:
        p5, p95 = np.percentile(gray, [5, 95])
        dynamic_range = float(p95 - p5)
        black_ratio = float(np.mean(gray < Q.black_pixel_threshold))
        white_ratio = float(np.mean(gray > Q.white_pixel_threshold))
        mean_luma = float(np.mean(gray))
        std_luma = float(np.std(gray))

        issues: list[str] = []
        if (
            mean_luma <= Q.very_dark_mean_threshold
            and std_luma <= Q.low_stddev_threshold
        ) or (
            black_ratio >= Q.saturation_ratio_threshold
            and dynamic_range <= Q.low_dynamic_range_threshold
        ):
            issues.append(
                f"Image appears mostly black (lens cap or severe underexposure): "
                f"mean={mean_luma:.0f}, std={std_luma:.0f}, range={dynamic_range:.0f}, "
                f"black_ratio={black_ratio:.0%}"
            )

        if (
            mean_luma >= Q.very_bright_mean_threshold
            and std_luma <= Q.low_stddev_threshold
        ) or (
            white_ratio >= Q.saturation_ratio_threshold
            and dynamic_range <= Q.low_dynamic_range_threshold
        ):
            issues.append(
                f"Image appears overexposed (mostly white / blown highlights): "
                f"mean={mean_luma:.0f}, std={std_luma:.0f}, range={dynamic_range:.0f}, "
                f"white_ratio={white_ratio:.0%}"
            )

        metrics = {
            "mean": mean_luma,
            "std": std_luma,
            "dynamic_range": dynamic_range,
            "black_ratio": black_ratio,
            "white_ratio": white_ratio,
        }
        return issues, metrics

    @staticmethod
    async def find_matching_task(
        db: Connection, project_id: uuid.UUID, latitude: float, longitude: float
    ) -> uuid.UUID | None:
        query = """
            SELECT id
            FROM tasks
            WHERE project_id = %(project_id)s
            AND ST_Intersects(
                outline,
                ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326)
            )
            LIMIT 1;
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {
                    "project_id": str(project_id),
                    "latitude": latitude,
                    "longitude": longitude,
                },
            )
            result = await cur.fetchone()
            if not result:
                return None
            task_id = result["id"]
            return task_id if isinstance(task_id, uuid.UUID) else uuid.UUID(task_id)

    @staticmethod
    async def find_matching_peripheral_task(
        db: Connection,
        project_id: uuid.UUID,
        latitude: float,
        longitude: float,
        buffer_meters: float = 100.0,
    ) -> uuid.UUID | None:
        """Find the nearest peripheral (edge) task within *buffer_meters* of a point.

        Peripheral tasks are those whose outline touches the project boundary.
        A geographic buffer is applied so that images captured just outside the
        AOI can still be assigned to the closest edge task.
        """
        query = """
            WITH peripheral_tasks AS (
                SELECT t.id, t.outline
                FROM tasks t
                JOIN projects p ON p.id = t.project_id
                WHERE t.project_id = %(project_id)s
                  AND ST_Intersects(t.outline, ST_Boundary(p.outline))
            )
            SELECT
                id,
                ST_Distance(
                    outline::geography,
                    ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326)::geography
                ) AS dist_m
            FROM peripheral_tasks
            WHERE ST_Intersects(
                ST_Buffer(outline::geography, %(buffer_m)s)::geometry,
                ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326)
            )
            ORDER BY dist_m
            LIMIT 1;
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {
                    "project_id": str(project_id),
                    "latitude": latitude,
                    "longitude": longitude,
                    "buffer_m": buffer_meters,
                },
            )
            result = await cur.fetchone()
            if not result:
                return None
            task_id = result["id"]
            return task_id if isinstance(task_id, uuid.UUID) else uuid.UUID(task_id)

    @staticmethod
    async def classify_single_image(
        db: Connection,
        image_id: uuid.UUID,
        project_id: uuid.UUID,
        project_centroid: tuple[float, float] | None = None,
        is_thermal: bool = False,
    ) -> dict[str, Any]:
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT
                    id,
                    exif,
                    location,
                    ST_Y(location::geometry) AS lat,
                    ST_X(location::geometry) AS lon,
                    status,
                    rejection_reason,
                    s3_key
                FROM project_images
                WHERE id = %(image_id)s AND project_id = %(project_id)s
                """,
                {"image_id": str(image_id), "project_id": str(project_id)},
            )
            image = await cur.fetchone()

            if not image:
                return {
                    "image_id": str(image_id),
                    "status": ImageStatus.REJECTED,
                    "reason": "Image not found",
                }

        # If upload-time checks already decided this image is unusable (e.g., invalid GPS),
        # don't run the rest of classification. Preserve the existing status + reason.
        if image.get("status") in [
            ImageStatus.REJECTED.value,
            ImageStatus.INVALID_EXIF.value,
        ]:
            existing_reason = image.get("rejection_reason") or "Previously rejected"
            existing_status = ImageStatus(image.get("status"))
            log.info(
                f"Skipping classification for pre-rejected image: "
                f"image_id={image_id} status={existing_status.value} reason={existing_reason}"
            )
            return {
                "image_id": str(image_id),
                "status": existing_status,  # Return original status
                "reason": existing_reason,
            }

        issues = []
        exif_data = image.get("exif") or {}
        s3_key = image.get("s3_key")
        sharpness_score = None

        # M3T-family drones also save visible photos; thermal processing drops them.
        if is_thermal and not DJI_THERMAL_PHOTO.search(s3_key or ""):
            issues.append("Not a thermal photo. Thermal projects use only *_T.JPG.")

        # Check EXIF data FIRST before downloading image
        if not exif_data:
            issues.append("Image is missing camera information (EXIF data)")
            log.debug(f"EXIF check FAILED: image_id={image_id} no exif")
        else:
            log.debug(f"EXIF check passed: image_id={image_id}")

        # Extract GPS coordinates from stored EXIF data
        latitude = image.get("lat")
        longitude = image.get("lon")

        # Fallback: parse from EXIF strings (e.g. "8 deg 17' 58.73\" S")
        if latitude is None or longitude is None:
            latitude = ImageClassifier._parse_gps(exif_data.get("GPSLatitude"))
            longitude = ImageClassifier._parse_gps(exif_data.get("GPSLongitude"))

        # Validate numeric ranges
        if (
            latitude is not None
            and longitude is not None
            and (abs(float(latitude)) > 90 or abs(float(longitude)) > 180)
        ):
            issues.append(
                f"Invalid GPS coordinates (out of range): lat={latitude}, lon={longitude}"
            )
            log.debug(
                f"GPS check FAILED (out of range): image_id={image_id} lat={latitude} lon={longitude}"
            )
            latitude = None
            longitude = None

        if latitude is None or longitude is None:
            issues.append("Image is missing GPS location data")
            log.debug(f"GPS check FAILED: image_id={image_id} no coordinates")
        else:
            log.debug(
                f"GPS check passed: image_id={image_id} lat={latitude:.6f} lon={longitude:.6f}"
            )

            # Low-sun-angle check.  Only runs when we can build an
            # unambiguous UTC datetime from EXIF (GPSDateTime, GPS
            # date+time stamps, or DateTimeOriginal with an explicit
            # OffsetTimeOriginal). Silently skipped otherwise - we never
            # guess the timezone, since a wrong guess would reject good
            # imagery captured in the middle of the day.
            try:
                # Thermal surveys are flown at dawn and at night on purpose.
                utc_dt = (
                    None if is_thermal else derive_utc_datetime_from_exif(exif_data)
                )
                if utc_dt is not None:
                    elevation = solar_elevation_deg(
                        float(latitude), float(longitude), utc_dt
                    )
                    log.debug(
                        f"Solar elevation: image_id={image_id} "
                        f"elevation={elevation:.1f}° utc={utc_dt.isoformat()}"
                    )
                    if elevation < Q.min_sun_elevation_deg:
                        issues.append(
                            f"Sun too low at capture time (elevation: {elevation:.1f}°, "
                            f"min: {Q.min_sun_elevation_deg:.0f}°). Long shadows can "
                            f"degrade image matching during stitching."
                        )
                        log.debug(
                            f"Solar elevation check FAILED: image_id={image_id} "
                            f"elevation={elevation:.1f}° min={Q.min_sun_elevation_deg:.0f}°"
                        )
                else:
                    log.debug(
                        f"Solar elevation check skipped: image_id={image_id} "
                        f"thermal project or no unambiguous UTC datetime in EXIF"
                    )
            except Exception as e:
                # Never let a bad EXIF field block classification.
                log.warning(
                    f"Solar elevation check errored, skipping: image_id={image_id} err={e}"
                )

        # Drone telemetry (pitch, yaw, etc.) overrides the plain EXIF tags.
        quality_check_data = {**exif_data, **drone_metadata(exif_data)}

        gimbal_angle_raw = resolve_gimbal_pitch(quality_check_data)
        gimbal_angle = to_float(gimbal_angle_raw)
        if gimbal_angle_raw is not None and gimbal_angle is None:
            log.debug(
                f"Unparsable gimbal pitch: image_id={image_id} value={gimbal_angle_raw!r}"
            )
        elif gimbal_angle is not None and gimbal_angle > Q.max_gimbal_pitch_deg:
            issues.append(
                f"Camera must point down (gimbal pitch {Q.max_gimbal_pitch_deg:.0f}°"
                f" from horizon), got {gimbal_angle:.0f}°"
            )
            log.debug(
                f"Gimbal check FAILED: image_id={image_id} angle={gimbal_angle:.1f} max={Q.max_gimbal_pitch_deg:.0f}"
            )
        elif gimbal_angle is not None:
            log.debug(
                f"Gimbal check passed: image_id={image_id} angle={gimbal_angle:.1f}"
            )

        zoom_raw = quality_check_data.get("DigitalZoomRatio")
        zoom_ratio = to_float(zoom_raw)
        if zoom_raw is not None and zoom_ratio is None:
            log.debug(
                f"Unparsable digital zoom ratio: image_id={image_id} value={zoom_raw!r}"
            )
        elif zoom_ratio is not None and zoom_ratio > Q.max_digital_zoom_ratio:
            issues.append(
                f"Photo seems to be zoomed in ({zoom_ratio:g}x digital zoom). Did you "
                "accidentally touch the zoom wheel on the controller? Reshoot at 1x."
            )
            log.debug(
                f"Digital zoom check FAILED: image_id={image_id} ratio={zoom_ratio:g} "
                f"max={Q.max_digital_zoom_ratio:g}"
            )

        # Only download image if we haven't already found critical issues (EXIF/GPS)
        # Blur and exposure thresholds are tuned for RGB, so skip them for thermal.
        image_bytes = None
        if not issues and not is_thermal:
            try:
                log.info(f"Downloading image from S3: {s3_key}")
                file_obj = await run_in_threadpool(
                    get_obj_from_bucket, settings.S3_BUCKET_NAME, s3_key
                )
                image_bytes = file_obj.read()
                log.debug(
                    f"Image download ok: image_id={image_id} size_mb={len(image_bytes) / 1024 / 1024:.2f}"
                )
            except Exception as e:
                log.error(f"Failed to download image from S3: {e}", exc_info=True)
                issues.append(f"Failed to download image: {str(e)[:100]}")

        # Check sharpness and exposure if image bytes available
        if image_bytes:
            try:
                grid_result = ImageClassifier.calculate_sharpness_grid(image_bytes)
                sharpness_score = grid_result["sharpness"]
                terrain_type = grid_result["terrain_type"]

                # Low-texture natural terrain (water, snow, sand, bare soil)
                # inherently has low Laplacian variance - that does not mean the
                # camera was out of focus.  Only flag as blurry when enough
                # textured cells exist to make a meaningful measurement.
                low_texture_terrain = (
                    terrain_type in ImageClassifier.LOW_TEXTURE_TERRAINS
                )

                if sharpness_score < Q.min_sharpness and not low_texture_terrain:
                    issues.append(
                        f"Blurry (sharpness: {sharpness_score:.1f}, min: {Q.min_sharpness})"
                    )
                    log.debug(
                        f"Sharpness check FAILED: image_id={image_id} score={sharpness_score:.1f} "
                        f"min={Q.min_sharpness} terrain={terrain_type}"
                    )
                elif sharpness_score < Q.min_sharpness and low_texture_terrain:
                    log.info(
                        f"Sharpness below threshold but low-texture terrain detected, "
                        f"skipping blur rejection: image_id={image_id} "
                        f"score={sharpness_score:.1f} terrain={terrain_type}"
                    )
                else:
                    log.debug(
                        f"Sharpness check passed: image_id={image_id} score={sharpness_score:.1f} "
                        f"terrain={terrain_type}"
                    )

                # Check exposure issues
                gray = ImageClassifier._decode_gray(image_bytes)
                exposure_issues, exposure_metrics = ImageClassifier._exposure_issues(
                    gray
                )

                # Debug-only: emit the raw metrics to logs for tuning.
                log.debug(
                    "Image quality metrics | "
                    f"id={image_id} file={s3_key} "
                    f"sharpness={sharpness_score:.1f} "
                    f"mean={exposure_metrics['mean']:.1f} std={exposure_metrics['std']:.1f} "
                    f"range(p95-p5)={exposure_metrics['dynamic_range']:.0f} "
                    f"black={exposure_metrics['black_ratio']:.0%} "
                    f"white={exposure_metrics['white_ratio']:.0%}"
                )

                # Add exposure issues (which now include metrics in the message)
                for issue in exposure_issues:
                    issues.append(issue)
                    log.debug(
                        f"Exposure check FAILED: image_id={image_id} issue={issue}"
                    )
            except Exception as e:
                log.warning(f"Could not calculate quality metrics: {e}")
                issues.append(f"Quality analysis failed: {str(e)[:100]}")

        # If there are any issues, reject the image with all reasons
        if issues:
            # Determine the primary status based on issue types
            has_exif_issue = any(
                "camera information" in issue.lower() or "gps" in issue.lower()
                for issue in issues
            )
            rejection_reason = "; ".join(issues)

            status = (
                ImageStatus.INVALID_EXIF if has_exif_issue else ImageStatus.REJECTED
            )

            await ImageClassifier._update_image_status(
                db, image_id, status, rejection_reason, sharpness_score
            )
            log.info(
                f"Image rejected: image_id={image_id} status={status.value} reason={rejection_reason}"
            )
            return {
                "image_id": str(image_id),
                "status": status,
                "reason": rejection_reason,
                "sharpness_score": sharpness_score,
            }

        # Quality checks intentionally run before spatial matching. This keeps
        # the most useful rejection reason (for example bad gimbal pitch or
        # blur) from being replaced by "outside task area", and keeps those
        # images out of the unmatched/manual-assignment workflow.
        quality_details = (
            f"Gimbal: {gimbal_angle:.1f}°"
            if gimbal_angle is not None
            else "Gimbal: N/A"
        )
        if sharpness_score is not None:
            quality_details += f", Sharpness: {sharpness_score:.1f}"
        quality_details += " - All checks passed"
        log.debug(f"Quality check passed: image_id={image_id} {quality_details}")

        task_id = await ImageClassifier.find_matching_task(
            db, project_id, latitude, longitude
        )

        if not task_id:
            # Fallback: try peripheral tasks with outward buffer for near-boundary images
            task_id = await ImageClassifier.find_matching_peripheral_task(
                db,
                project_id,
                latitude,
                longitude,
                buffer_meters=Q.peripheral_buffer_meters,
            )
            if task_id:
                log.info(
                    f"Image matched via peripheral buffer: image_id={image_id} task_id={task_id}"
                )

        if not task_id:
            rejection_reason = "Image location is outside of all task areas"
            if project_centroid is not None:
                c_lat, c_lon = project_centroid
                km_approx = ImageClassifier._rough_distance_km(
                    c_lat, c_lon, latitude, longitude
                )
                if km_approx > Q.far_from_project_km:
                    rejection_reason = f"Image {km_approx:.0f}km from project center (likely wrong project)"
                log.debug(
                    f"AOI sanity: image_id={image_id} approx_dist_km={km_approx:.0f}"
                )
            await ImageClassifier._update_image_status(
                db,
                image_id,
                ImageStatus.UNMATCHED,
                rejection_reason,
            )
            log.info(f"Image unmatched: image_id={image_id} reason={rejection_reason}")
            return {
                "image_id": str(image_id),
                "status": ImageStatus.UNMATCHED,
            }

        await ImageClassifier._assign_image_to_task(
            db, image_id, task_id, sharpness_score
        )
        log.info(f"Image assigned: image_id={image_id} task_id={task_id}")

        return {
            "image_id": str(image_id),
            "status": ImageStatus.ASSIGNED,
            "task_id": str(task_id),
            "sharpness_score": sharpness_score,
        }

    @staticmethod
    async def _update_image_status(
        db: Connection,
        image_id: uuid.UUID,
        status: ImageStatus,
        rejection_reason: str | None = None,
        sharpness_score: float | None = None,
    ) -> None:
        query = """
            UPDATE project_images
            SET status = %(status)s,
                rejection_reason = %(rejection_reason)s,
                sharpness_score = %(sharpness_score)s,
                classified_at = %(classified_at)s
            WHERE id = %(image_id)s
        """

        async with db.cursor() as cur:
            await cur.execute(
                query,
                {
                    "image_id": str(image_id),
                    "status": status.value,
                    "rejection_reason": rejection_reason,
                    "sharpness_score": sharpness_score,
                    "classified_at": datetime.now(UTC),
                },
            )

    @staticmethod
    async def _assign_image_to_task(
        db: Connection,
        image_id: uuid.UUID,
        task_id: uuid.UUID,
        sharpness_score: float | None = None,
    ) -> None:
        query = """
            UPDATE project_images
            SET status = %(status)s,
                task_id = %(task_id)s,
                sharpness_score = %(sharpness_score)s,
                classified_at = %(classified_at)s,
                rejection_reason = NULL
            WHERE id = %(image_id)s
        """

        async with db.cursor() as cur:
            await cur.execute(
                query,
                {
                    "image_id": str(image_id),
                    "status": ImageStatus.ASSIGNED.value,
                    "task_id": str(task_id),
                    "sharpness_score": sharpness_score,
                    "classified_at": datetime.now(UTC),
                },
            )
            # Cleanup may have deleted the row while this update waited on its lock.
            if cur.rowcount == 0:
                raise ValueError(f"Image {image_id} no longer exists")

    @staticmethod
    async def classify_project(
        db_pool: AsyncConnectionPool, project_id: uuid.UUID
    ) -> dict[str, Any]:
        """Classify all staged/uploaded images in a project (across all batches)."""
        # Atomically claim pending rows and stale classifying rows.
        # - staged/uploaded: new work.
        # - classifying with classified_at older than the stale threshold: rows
        #   claimed by a previous job that crashed before finishing. We use
        #   classified_at as the claim timestamp (set to NOW() below, overwritten
        #   with the real finish time by classify_single_image).
        # - FOR UPDATE SKIP LOCKED: a live concurrent job still holds row locks
        #   during its claim transaction, so those rows are skipped - only truly
        #   abandoned rows (no lock holder) are reclaimed.
        stale_minutes = 10  # well beyond CLASSIFICATION_PER_IMAGE_TIMEOUT_SECONDS
        async with db_pool.connection() as db:
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    UPDATE project_images
                    SET status = %(classifying)s,
                        classified_at = NOW()
                    WHERE id IN (
                        SELECT id
                        FROM project_images
                        WHERE project_id = %(project_id)s
                        AND (
                            status IN (%(staged)s, %(uploaded)s)
                            OR (
                                status = %(classifying)s
                                AND classified_at < NOW() - make_interval(mins => %(stale_minutes)s)
                            )
                        )
                        ORDER BY uploaded_at
                        FOR UPDATE SKIP LOCKED
                    )
                    RETURNING id
                    """,
                    {
                        "project_id": str(project_id),
                        "staged": ImageStatus.STAGED.value,
                        "uploaded": ImageStatus.UPLOADED.value,
                        "classifying": ImageStatus.CLASSIFYING.value,
                        "stale_minutes": stale_minutes,
                    },
                )
                images = await cur.fetchall()
            await db.commit()

        if not images:
            return {
                "project_id": str(project_id),
                "message": "No images to classify",
                "total": 0,
                "assigned": 0,
                "rejected": 0,
                "unmatched": 0,
                "invalid": 0,
                "images": [],
            }

        results: dict[str, Any] = {
            "project_id": str(project_id),
            "total": len(images),
            "assigned": 0,
            "rejected": 0,
            "unmatched": 0,
            "invalid": 0,
            "images": [],
        }

        # Fetch project centroid once for cheap sanity checks.
        project_centroid: tuple[float, float] | None = None
        async with db_pool.connection() as db:
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT
                        ST_Y(centroid::geometry) AS lat,
                        ST_X(centroid::geometry) AS lon,
                        final_output::text[] AS final_output
                    FROM projects
                    WHERE id = %(project_id)s;
                    """,
                    {"project_id": str(project_id)},
                )
                row = await cur.fetchone()
        if row and row.get("lat") is not None and row.get("lon") is not None:
            try:
                project_centroid = (float(row["lat"]), float(row["lon"]))
            except Exception:
                project_centroid = None
        thermal = bool(row) and is_thermal(row["final_output"])

        # Use a semaphore to limit concurrency
        semaphore = asyncio.Semaphore(CLASSIFICATION_CONCURRENCY)
        # Lock for thread-safe counter updates
        results_lock = asyncio.Lock()

        def _format_classification_failure_reason(exc: BaseException) -> str:
            """Return a user-facing rejection_reason for unexpected classification failures."""
            # Prefer a generic message; include details only if we have something meaningful.
            msg = str(exc).strip()
            if not msg:
                return "Classification failed"
            # Avoid dumping huge stack-like content into the UI.
            # Truncate at word boundary if too long
            if len(msg) > 240:
                msg = msg[:240].rsplit(" ", 1)[0] + "..."
            return f"Classification failed: {msg}"

        async def classify_with_commit(image_record: dict[str, Any]) -> dict[str, Any]:
            """Classify a single image with its own connection for proper isolation."""
            async with semaphore:
                image_id = (
                    image_record["id"]
                    if isinstance(image_record["id"], uuid.UUID)
                    else uuid.UUID(image_record["id"])
                )

                # Each worker gets its own connection from the pool
                # (rows are already marked CLASSIFYING by the bulk claim above)
                async with db_pool.connection() as conn:
                    try:
                        # Perform classification with timeout
                        result = await asyncio.wait_for(
                            ImageClassifier.classify_single_image(
                                conn, image_id, project_id, project_centroid, thermal
                            ),
                            timeout=CLASSIFICATION_PER_IMAGE_TIMEOUT_SECONDS,
                        )
                        # Commit the classification result immediately
                        await conn.commit()

                    except TimeoutError:
                        # Never leave an image stuck in CLASSIFYING.
                        log.warning(
                            f"Classification timed out for image {image_id} after "
                            f"{CLASSIFICATION_PER_IMAGE_TIMEOUT_SECONDS}s"
                        )
                        reason = "Classification failed (timed out)"
                        try:
                            await ImageClassifier._update_image_status(
                                conn,
                                image_id,
                                ImageStatus.REJECTED,
                                reason,
                            )
                            await conn.commit()
                        except Exception as rollback_err:
                            log.error(
                                f"Failed to update status after timeout for {image_id}: {rollback_err}"
                            )
                            await conn.rollback()

                        result = {
                            "image_id": str(image_id),
                            "status": ImageStatus.REJECTED,
                            "reason": reason,
                        }

                    except Exception as e:
                        # Never leave an image stuck in CLASSIFYING.
                        log.error(
                            f"Classification crashed for image {image_id}: {e}",
                            exc_info=True,
                        )
                        reason = _format_classification_failure_reason(e)
                        try:
                            await ImageClassifier._update_image_status(
                                conn,
                                image_id,
                                ImageStatus.REJECTED,
                                reason,
                            )
                            await conn.commit()
                        except Exception as rollback_err:
                            log.error(
                                f"Failed to update status after crash for {image_id}: {rollback_err}"
                            )
                            await conn.rollback()

                        result = {
                            "image_id": str(image_id),
                            "status": ImageStatus.REJECTED,
                            "reason": reason,
                        }

                # Update counters thread-safely
                async with results_lock:
                    if result["status"] == ImageStatus.ASSIGNED:
                        results["assigned"] += 1
                    elif result["status"] == ImageStatus.REJECTED:
                        results["rejected"] += 1
                    elif result["status"] == ImageStatus.UNMATCHED:
                        results["unmatched"] += 1
                    elif result["status"] == ImageStatus.INVALID_EXIF:
                        results["invalid"] += 1
                    results["images"].append(result)

                return result

        tasks = [classify_with_commit(image) for image in images]
        gather_results = await asyncio.gather(*tasks, return_exceptions=True)

        for image_record, result_or_exc in zip(images, gather_results):
            if isinstance(result_or_exc, BaseException):
                image_id = image_record["id"]
                log.error(
                    f"Classification worker failed for image {image_id} "
                    f"(project {project_id}): {result_or_exc!r}"
                )
                # Best-effort: mark the image as rejected so it isn't stuck
                try:
                    async with db_pool.connection() as err_conn:
                        await ImageClassifier._update_image_status(
                            err_conn,
                            image_id
                            if isinstance(image_id, uuid.UUID)
                            else uuid.UUID(image_id),
                            ImageStatus.REJECTED,
                            _format_classification_failure_reason(result_or_exc),
                        )
                        await err_conn.commit()
                    async with results_lock:
                        results["rejected"] += 1
                except Exception as cleanup_err:
                    log.error(
                        f"Failed to mark image {image_id} as rejected after worker error: {cleanup_err}"
                    )

        log.info(
            f"Parallel classification complete for project {project_id}: "
            f"{results['assigned']} assigned, {results['rejected']} rejected, "
            f"{results['unmatched']} unmatched, {results['invalid']} invalid"
        )

        # Auto-transition tasks that received images to HAS_IMAGERY
        newly_assigned_ids = [
            img["image_id"]
            for img in results["images"]
            if img.get("status") == ImageStatus.ASSIGNED
        ]
        if newly_assigned_ids:
            try:
                async with db_pool.connection() as db:
                    async with db.cursor(row_factory=dict_row) as cur:
                        await cur.execute(
                            """
                            WITH affected_tasks AS (
                                SELECT DISTINCT pi.task_id
                                FROM project_images pi
                                WHERE pi.project_id = %(project_id)s
                                AND pi.id = ANY(%(image_ids)s)
                                AND pi.status = 'assigned'
                                AND pi.task_id IS NOT NULL
                            ),
                            current_states AS (
                                SELECT DISTINCT ON (te.task_id) te.task_id, te.state, te.user_id
                                FROM task_events te
                                WHERE te.task_id IN (SELECT task_id FROM affected_tasks)
                                ORDER BY te.task_id, te.created_at DESC
                            )
                            SELECT
                                at.task_id,
                                COALESCE(cs.user_id, p.author_id) AS user_id
                            FROM affected_tasks at
                            LEFT JOIN current_states cs ON cs.task_id = at.task_id
                            JOIN projects p ON p.id = %(project_id)s::uuid
                            WHERE cs.state IS NULL
                               OR cs.state::text IN ('UNLOCKED', 'LOCKED', 'FULLY_FLOWN')
                            """,
                            {
                                "project_id": str(project_id),
                                "image_ids": newly_assigned_ids,
                            },
                        )
                        tasks_to_update = await cur.fetchall()

                    for task_row in tasks_to_update:
                        async with db.cursor() as cur:
                            await cur.execute(
                                """
                                INSERT INTO task_events (event_id, project_id, task_id, user_id, state, comment, updated_at, created_at)
                                VALUES (gen_random_uuid(), %(project_id)s, %(task_id)s, %(user_id)s, 'HAS_IMAGERY', 'Images matched to task area', NOW(), NOW())
                                """,
                                {
                                    "project_id": str(project_id),
                                    "task_id": str(task_row["task_id"]),
                                    "user_id": str(task_row["user_id"]),
                                },
                            )
                        log.info(
                            f"Auto-transitioned task {task_row['task_id']} to HAS_IMAGERY"
                        )
                    # Commit all task transitions atomically so we don't end
                    # up with some tasks at HAS_IMAGERY and others not.
                    await db.commit()
            except Exception as e:
                log.error(f"Failed to auto-transition tasks to HAS_IMAGERY: {e}")

        return results

    @staticmethod
    async def get_project_images(
        db: Connection,
        project_id: uuid.UUID,
        last_timestamp: datetime | None = None,
        status_filter: list[str] | None = None,
    ) -> list[dict]:
        """Get images for a project (across all batches).

        Supports incremental polling via last_timestamp and optional status filtering.
        """
        query = """
            SELECT
                id,
                filename,
                s3_key,
                thumbnail_url,
                status,
                rejection_reason,
                task_id,
                classified_at,
                uploaded_at,
                exif,
                ST_X(location::geometry) as longitude,
                ST_Y(location::geometry) as latitude
            FROM project_images
            WHERE project_id = %(project_id)s
        """

        params: dict[str, Any] = {"project_id": str(project_id)}

        if status_filter:
            query += " AND status = ANY(%(statuses)s)"
            params["statuses"] = status_filter

        if last_timestamp:
            query += " AND classified_at > %(last_timestamp)s"
            params["last_timestamp"] = last_timestamp

        query += " ORDER BY uploaded_at"

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(query, params)
            images = await cur.fetchall()

        for image in images:
            image["has_gps"] = (
                image.get("latitude") is not None and image.get("longitude") is not None
            )

        return images

    @staticmethod
    async def _maybe_transition_task_to_has_imagery(
        db: Connection,
        task_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> None:
        """Insert a HAS_IMAGERY event for the task if it hasn't reached that state yet."""
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT te.state, te.user_id
                FROM task_events te
                WHERE te.task_id = %(task_id)s
                ORDER BY te.created_at DESC
                LIMIT 1
                """,
                {"task_id": str(task_id)},
            )
            row = await cur.fetchone()

        current_state = row["state"] if row else None
        # Only transition if task hasn't already progressed past HAS_IMAGERY
        if current_state in (None, "UNLOCKED", "LOCKED", "FULLY_FLOWN"):
            # Get a user_id for the event (prefer existing, fall back to project author)
            user_id = row["user_id"] if row else None
            if not user_id:
                async with db.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        "SELECT author_id FROM projects WHERE id = %(pid)s",
                        {"pid": str(project_id)},
                    )
                    proj = await cur.fetchone()
                    user_id = proj["author_id"] if proj else None

            if user_id:
                async with db.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO task_events
                            (event_id, project_id, task_id, user_id, state, comment, updated_at, created_at)
                        VALUES
                            (gen_random_uuid(), %(project_id)s, %(task_id)s, %(user_id)s,
                             'HAS_IMAGERY', 'Images matched to task area', NOW(), NOW())
                        """,
                        {
                            "project_id": str(project_id),
                            "task_id": str(task_id),
                            "user_id": str(user_id),
                        },
                    )
                log.info(f"Transitioned task {task_id} to HAS_IMAGERY")

    @staticmethod
    async def accept_image(
        db: Connection,
        image_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> dict:
        # Get image location
        query = """
            SELECT
                ST_X(location::geometry) as longitude,
                ST_Y(location::geometry) as latitude
            FROM project_images
            WHERE id = %(image_id)s
            AND project_id = %(project_id)s
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query, {"image_id": str(image_id), "project_id": str(project_id)}
            )
            result = await cur.fetchone()

        if not result:
            raise ValueError("Image not found")

        latitude = result.get("latitude")
        longitude = result.get("longitude")

        if latitude is None or longitude is None:
            raise ValueError("Image has no GPS coordinates")

        # Find matching task
        task_id = await ImageClassifier.find_matching_task(
            db, project_id, latitude, longitude
        )

        if not task_id:
            # Update status to unmatched instead of throwing an error
            await ImageClassifier._update_image_status(
                db,
                image_id,
                ImageStatus.UNMATCHED,
                "Image location is outside of all task areas",
            )
            return {
                "message": "Image does not fall within any task boundary",
                "image_id": str(image_id),
                "status": "unmatched",
                "task_id": None,
            }

        # Update image status to assigned
        await ImageClassifier._assign_image_to_task(db, image_id, task_id)
        await ImageClassifier._maybe_transition_task_to_has_imagery(
            db, task_id, project_id
        )

        return {
            "message": "Image accepted successfully",
            "image_id": str(image_id),
            "status": "assigned",
            "task_id": str(task_id),
        }

    @staticmethod
    async def reject_image(
        db: Connection,
        image_id: uuid.UUID,
        project_id: uuid.UUID,
        reason: str = "Manually rejected by project manager",
    ) -> dict:
        """Manually reject an assigned image so it is excluded from task acceptance."""
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT id, status FROM project_images
                   WHERE id = %(image_id)s AND project_id = %(project_id)s""",
                {"image_id": str(image_id), "project_id": str(project_id)},
            )
            image = await cur.fetchone()

        if not image:
            raise ValueError(f"Image {image_id} not found in project {project_id}")

        if image["status"] != ImageStatus.ASSIGNED.value:
            raise ValueError("Only assigned images can be manually rejected")

        await ImageClassifier._update_image_status(
            db, image_id, ImageStatus.REJECTED, rejection_reason=reason
        )

        return {
            "message": "Image rejected successfully",
            "image_id": str(image_id),
            "status": "rejected",
        }

    @staticmethod
    async def manual_assign_to_task(
        db: Connection,
        image_id: uuid.UUID,
        task_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> dict:
        """Manually assign an image to a task, bypassing GPS matching."""
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT id, status FROM project_images
                   WHERE id = %(image_id)s AND project_id = %(project_id)s""",
                {"image_id": str(image_id), "project_id": str(project_id)},
            )
            image = await cur.fetchone()

        if not image:
            raise ValueError(f"Image {image_id} not found in project {project_id}")

        if image["status"] == "assigned":
            raise ValueError("Image is already assigned to a task")
        if image["status"] != "unmatched":
            raise ValueError("Only unmatched images can be manually assigned to a task")

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT id FROM tasks
                   WHERE id = %(task_id)s AND project_id = %(project_id)s""",
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            task = await cur.fetchone()

        if not task:
            raise ValueError(f"Task {task_id} not found in project {project_id}")

        await ImageClassifier._assign_image_to_task(db, image_id, task_id)
        await ImageClassifier._maybe_transition_task_to_has_imagery(
            db, task_id, project_id
        )

        return {
            "message": "Image manually assigned to task",
            "image_id": str(image_id),
            "status": "assigned",
            "task_id": str(task_id),
        }

    @staticmethod
    async def _delete_images(db: Connection, rows: list[dict]) -> tuple[int, int, int]:
        """Batch delete image S3 objects, then the rows whose storage is gone.

        Returns (deleted images, images kept due to S3 failures, deleted S3 objects).
        """
        keys_by_image: dict[Any, list[str]] = {}
        for row in rows:
            # Duplicates share the original's S3 key, so only their DB row goes.
            if row["status"] == ImageStatus.DUPLICATE.value:
                keys_by_image[row["id"]] = []
                continue
            keys_by_image[row["id"]] = list(
                dict.fromkeys(
                    str(key).lstrip("/")
                    for key in (row["s3_key"], row["thumbnail_url"])
                    if key
                )
            )

        keys = list(dict.fromkeys(k for keys in keys_by_image.values() for k in keys))
        failed_keys = await run_in_threadpool(
            delete_objects, settings.S3_BUCKET_NAME, keys
        )

        deleted_ids = [
            image_id
            for image_id, image_keys in keys_by_image.items()
            if failed_keys.isdisjoint(image_keys)
        ]

        if deleted_ids:
            async with db.cursor() as cur:
                await cur.execute(
                    "DELETE FROM project_images WHERE id = ANY(%(ids)s)",
                    {"ids": deleted_ids},
                )
        await db.commit()

        return (
            len(deleted_ids),
            len(rows) - len(deleted_ids),
            len(keys) - len(failed_keys),
        )

    @staticmethod
    async def delete_batch(
        db: Connection,
        batch_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> dict:
        keys_query = """
            SELECT id, s3_key, thumbnail_url, status
            FROM project_images
            WHERE batch_id = %(batch_id)s
            AND project_id = %(project_id)s
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                keys_query,
                {"batch_id": str(batch_id), "project_id": str(project_id)},
            )
            rows = await cur.fetchall()

        (
            deleted_count,
            failed_count,
            deleted_s3_count,
        ) = await ImageClassifier._delete_images(db, rows)

        log.info(
            f"Deleted {deleted_count} images and {deleted_s3_count} S3 objects "
            f"from batch {batch_id} in project {project_id}"
        )
        if failed_count:
            log.error(
                f"Batch {batch_id}: {failed_count} image(s) kept due to S3 failures"
            )

        return {
            "message": "Batch deleted successfully",
            "batch_id": str(batch_id),
            "deleted_count": deleted_count,
            "deleted_s3_count": deleted_s3_count,
            "failed_count": failed_count,
        }

    @staticmethod
    async def delete_task_imagery(
        db: Connection,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
        actor_user_id: str,
        actor_name: str,
    ) -> dict:
        """Delete all imagery and ODM outputs for one task and reset it.

        The task returns to FULLY_FLOWN so imagery can be uploaded again
        from scratch. Deletion is deliberately not blocked while ODM
        processing is running: removing the inputs/outputs makes that job
        fail, which is preferable to keeping imagery the project creator
        asked to discard. Cancelling the ScaleODM job itself is a follow-up.

        If any image object cannot be deleted, its row is kept and the
        task state / ODM outputs are left untouched so the caller can retry.
        """
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, odm_task_uuid
                FROM tasks
                WHERE id = %(task_id)s AND project_id = %(project_id)s
                """,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            task = await cur.fetchone()
            if not task:
                raise ValueError(f"Task {task_id} not found in project {project_id}")

            await cur.execute(
                """
                SELECT state
                FROM task_events
                WHERE project_id = %(project_id)s AND task_id = %(task_id)s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            latest_event = await cur.fetchone()

            # Duplicates of this task's images go too: upload dedup matches any
            # row with the same hash, so a leftover duplicate would block the
            # same photos from being uploaded again.
            await cur.execute(
                """
                SELECT id, s3_key, thumbnail_url, status
                FROM project_images
                WHERE project_id = %(project_id)s
                AND (
                    task_id = %(task_id)s
                    OR (
                        status = %(duplicate)s
                        AND hash_md5 IN (
                            SELECT hash_md5
                            FROM project_images
                            WHERE project_id = %(project_id)s
                            AND task_id = %(task_id)s
                        )
                    )
                )
                """,
                {
                    "task_id": str(task_id),
                    "project_id": str(project_id),
                    "duplicate": ImageStatus.DUPLICATE.value,
                },
            )
            rows = await cur.fetchall()

        (
            deleted_count,
            failed_count,
            deleted_s3_count,
        ) = await ImageClassifier._delete_images(db, rows)
        if failed_count:
            raise RuntimeError(
                f"Failed to delete storage objects for {failed_count} "
                f"image(s) in task {task_id}; task state was not reset"
            )

        odm_prefix = f"projects/{project_id}/{task_id}/odm/"
        deleted_odm_count = await run_in_threadpool(
            delete_objects_by_prefix, settings.S3_BUCKET_NAME, odm_prefix
        )
        # Processing copies left in the task folder without a row of their own.
        await run_in_threadpool(
            delete_objects_by_prefix,
            settings.S3_BUCKET_NAME,
            f"projects/{project_id}/{task_id}/images/",
        )
        # A queued ODM import for this task is also an output-side artefact
        # that would resurrect deleted results if it ran after the reset.
        failed_import_keys = await run_in_threadpool(
            delete_objects,
            settings.S3_BUCKET_NAME,
            [f"projects/{project_id}/{task_id}/odm_import.zip"],
        )
        if failed_import_keys:
            raise RuntimeError(
                f"Failed to delete ODM import for task {task_id}; "
                "task state was not reset"
            )

        previous_state = latest_event["state"] if latest_event else None
        async with db.cursor() as cur:
            await cur.execute(
                """
                UPDATE tasks
                SET total_image_uploaded = 0,
                    assets_url = NULL,
                    odm_task_uuid = NULL,
                    odm_endpoint_used = NULL
                WHERE id = %(task_id)s AND project_id = %(project_id)s
                """,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            if previous_state != State.FULLY_FLOWN.name:
                await cur.execute(
                    """
                    INSERT INTO task_events
                        (event_id, project_id, task_id, user_id, state,
                         comment, updated_at, created_at)
                    VALUES
                        (gen_random_uuid(), %(project_id)s, %(task_id)s,
                         %(user_id)s, %(state)s, %(comment)s, now(), now())
                    """,
                    {
                        "project_id": str(project_id),
                        "task_id": str(task_id),
                        "user_id": str(actor_user_id),
                        "state": State.FULLY_FLOWN.name,
                        "comment": (
                            "Task imagery and ODM outputs deleted by "
                            f"{actor_name}; task reset to FULLY_FLOWN "
                            "to start from scratch."
                        ),
                    },
                )
        await db.commit()

        log.info(
            f"Deleted {deleted_count} images, {deleted_s3_count} image "
            f"S3 objects and {deleted_odm_count} ODM objects for task "
            f"{task_id} in project {project_id}"
        )
        return {
            "message": "Task imagery deleted successfully",
            "project_id": str(project_id),
            "task_id": str(task_id),
            "deleted_count": deleted_count,
            "deleted_s3_count": deleted_s3_count,
            "deleted_odm_count": deleted_odm_count,
            "failed_count": 0,
            "previous_state": previous_state,
            "state": State.FULLY_FLOWN.name,
        }

    @staticmethod
    async def delete_image(
        db: Connection,
        image_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> dict:
        """Delete one image from S3 before removing its database row."""
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, filename, s3_key, thumbnail_url, status
                FROM project_images
                WHERE id = %(image_id)s AND project_id = %(project_id)s
                """,
                {"image_id": str(image_id), "project_id": str(project_id)},
            )
            image = await cur.fetchone()

        if not image:
            raise ValueError(f"Image {image_id} not found in project {project_id}")

        _, failed_count, deleted_s3_count = await ImageClassifier._delete_images(
            db, [image]
        )
        if failed_count:
            raise RuntimeError(f"Failed to delete storage objects for image {image_id}")

        log.info(
            f"Deleted image {image_id} from project {project_id}; "
            f"deleted_s3_count={deleted_s3_count}"
        )

        return {
            "message": "Image deleted successfully",
            "image_id": str(image_id),
            "deleted_s3_count": deleted_s3_count,
        }

    @staticmethod
    async def delete_invalid_images(
        db: Connection,
        project_id: uuid.UUID,
    ) -> dict:
        """Delete unassigned invalid/unmatched images for a project from DB and S3.

        Only targets images that are NOT linked to a task (task_id IS NULL),
        matching the "Unassigned Images" section shown in the review UI.
        Task-linked rejected images (e.g. from flight-tail detection) are
        intentionally preserved.

        Targets statuses: rejected, invalid_exif, unmatched, duplicate.
        """
        invalid_statuses = ("rejected", "invalid_exif", "unmatched", "duplicate")

        # FOR UPDATE holds the rows until the delete commits, so an image
        # assigned to a task mid-cleanup is re-checked and left alone.
        keys_query = """
            SELECT id, s3_key, thumbnail_url, status
            FROM project_images
            WHERE project_id = %(project_id)s
            AND task_id IS NULL
            AND status = ANY(%(statuses)s)
            FOR UPDATE
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                keys_query,
                {
                    "project_id": str(project_id),
                    "statuses": list(invalid_statuses),
                },
            )
            rows = await cur.fetchall()

        if not rows:
            return {
                "message": "No invalid images to delete",
                "project_id": str(project_id),
                "deleted_count": 0,
                "deleted_s3_count": 0,
            }

        (
            deleted_count,
            failed_count,
            deleted_s3_count,
        ) = await ImageClassifier._delete_images(db, rows)

        if failed_count:
            log.error(
                f"Partial cleanup for project {project_id}: "
                f"{deleted_count} images fully deleted, "
                f"{failed_count} images kept due to S3 failures"
            )
            return {
                "message": (
                    f"Partially completed: {deleted_count} image(s) deleted, "
                    f"but {failed_count} could not be fully removed from storage. "
                    f"Please retry."
                ),
                "project_id": str(project_id),
                "deleted_count": deleted_count,
                "deleted_s3_count": deleted_s3_count,
                "failed_count": failed_count,
            }

        log.info(
            f"Deleted {deleted_count} invalid images and {deleted_s3_count} S3 objects "
            f"from project {project_id}"
        )

        return {
            "message": "Invalid images deleted successfully",
            "project_id": str(project_id),
            "deleted_count": deleted_count,
            "deleted_s3_count": deleted_s3_count,
        }

    @staticmethod
    async def get_task_pending_transfer_count(
        db: Connection,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
    ) -> int:
        """Count assigned task images that still point to user-uploads staging keys."""
        query = """
            SELECT COUNT(*)
            FROM project_images
            WHERE project_id = %(project_id)s
              AND task_id = %(task_id)s
              AND status = %(status)s
              AND s3_key LIKE '%%user-uploads%%'
        """

        async with db.cursor() as cur:
            await cur.execute(
                query,
                {
                    "project_id": str(project_id),
                    "task_id": str(task_id),
                    "status": ImageStatus.ASSIGNED.value,
                },
            )
            row = await cur.fetchone()

        return int(row[0]) if row else 0

    @staticmethod
    async def move_task_images_to_folder(
        db: Connection,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
    ) -> dict:
        """Move all assigned images for a specific task from staging to the task folder.

        Copies images from user-uploads staging area to:
            projects/{project_id}/{task_id}/images/{filename}

        Each image is committed individually so that DB stays in sync with S3.
        If an S3 move succeeds, the DB update is committed immediately - a later
        failure cannot roll back already-moved images and cause S3/DB divergence.
        """
        query = """
            SELECT
                pi.id,
                pi.filename,
                pi.s3_key,
                pi.thumbnail_url
            FROM project_images pi
            WHERE pi.project_id = %(project_id)s
            AND pi.task_id = %(task_id)s
            AND pi.status = %(status)s
            AND pi.s3_key LIKE '%%user-uploads%%'
            ORDER BY pi.uploaded_at
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {
                    "project_id": str(project_id),
                    "task_id": str(task_id),
                    "status": ImageStatus.ASSIGNED.value,
                },
            )
            images = await cur.fetchall()

        if not images:
            return {"moved_count": 0, "failed_count": 0}

        moved_count = 0
        failed_count = 0
        failed_filenames: list[str] = []

        for image in images:
            filename = image["filename"]
            source_key = image["s3_key"]
            # Use the image's unique DB id as prefix to guarantee no collisions
            # (across batches, within a batch, or from duplicate filenames).
            image_id_prefix = str(image["id"])[:8]
            dest_key = (
                f"projects/{project_id}/{task_id}/images/{image_id_prefix}_{filename}"
            )

            success = await run_in_threadpool(
                move_file_within_bucket,
                settings.S3_BUCKET_NAME,
                source_key,
                dest_key,
            )

            if not success:
                dest_exists = await run_in_threadpool(
                    s3_object_exists,
                    settings.S3_BUCKET_NAME,
                    dest_key,
                )
                if dest_exists:
                    log.warning(
                        "Recovered image move by reconciling DB because destination "
                        f"already exists: {dest_key}"
                    )
                else:
                    failed_count += 1
                    failed_filenames.append(filename)
                    log.error(f"Failed to move image {filename} to task {task_id}")
                    continue

            # Move thumbnail alongside the image so URLs stay valid
            # after user-uploads/ is cleaned up.
            new_thumb_key = None
            old_thumb = image.get("thumbnail_url")
            if old_thumb and "user-uploads" in old_thumb:
                new_thumb_key = (
                    f"projects/{project_id}/{task_id}/images/thumbs/"
                    f"{image_id_prefix}_{filename}"
                )
                thumb_ok = await run_in_threadpool(
                    move_file_within_bucket,
                    settings.S3_BUCKET_NAME,
                    old_thumb,
                    new_thumb_key,
                )
                if not thumb_ok:
                    thumb_dest_exists = await run_in_threadpool(
                        s3_object_exists,
                        settings.S3_BUCKET_NAME,
                        new_thumb_key,
                    )
                    if thumb_dest_exists:
                        log.warning(
                            "Recovered thumbnail move by reconciling DB because destination "
                            f"already exists: {new_thumb_key}"
                        )
                    else:
                        # Non-fatal: image itself moved fine, just log the thumbnail failure.
                        log.warning(
                            f"Thumbnail move failed for {filename} - "
                            f"keeping old thumbnail_url"
                        )
                        new_thumb_key = None

            # Commit per-image so DB stays in sync with S3. If this commit
            # fails the image is already in S3 at dest_key, so we let the
            # exception propagate - the caller will see the partial counts
            # and the next run can recover via the dest_exists reconciliation.
            update_fields = "SET s3_key = %(new_s3_key)s"
            update_params: dict[str, Any] = {
                "new_s3_key": dest_key,
                "image_id": str(image["id"]),
            }
            if new_thumb_key:
                update_fields += ", thumbnail_url = %(new_thumb)s"
                update_params["new_thumb"] = new_thumb_key

            async with db.cursor() as update_cur:
                await update_cur.execute(
                    f"UPDATE project_images {update_fields} WHERE id = %(image_id)s",
                    update_params,
                )
            await db.commit()
            moved_count += 1
            log.info(f"Moved image {filename} to task {task_id}")

        log.info(f"Task {task_id}: Moved {moved_count} images, {failed_count} failed")

        return {
            "moved_count": moved_count,
            "failed_count": failed_count,
            "failed_filenames": failed_filenames,
        }

    @staticmethod
    async def prune_deassigned_task_images(
        db: Connection,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
    ) -> dict:
        """Move de-assigned images back out of a task's ODM input folder.

        ODM reads ``{task_id}/images/`` by path, ignoring DB status. Rejecting an
        already-moved image only flips ``status`` in the DB, so its file lingers
        and still gets processed. This reverses the move for any such image back
        to user-uploads staging (excluded from ODM) and resets ``s3_key`` - fully
        reversible, since re-accepting re-assigns it and the next move pulls it
        back in. Commits per image; failures are logged and skipped (non-fatal).
        """
        query = """
            SELECT id, filename, s3_key, thumbnail_url
            FROM project_images
            WHERE project_id = %(project_id)s
              AND task_id = %(task_id)s
              AND status != %(assigned)s
              AND s3_key LIKE %(taskdir)s
            ORDER BY uploaded_at
        """
        taskdir_prefix = f"projects/{project_id}/{task_id}/images/"

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {
                    "project_id": str(project_id),
                    "task_id": str(task_id),
                    "assigned": ImageStatus.ASSIGNED.value,
                    "taskdir": f"{taskdir_prefix}%",
                },
            )
            images = await cur.fetchall()

        if not images:
            return {"pruned_count": 0, "failed_count": 0}

        pruned_count = 0
        failed_count = 0

        for image in images:
            filename = image["filename"]
            source_key = image["s3_key"]
            basename = source_key.rsplit("/", 1)[-1]
            dest_key = f"projects/{project_id}/user-uploads/{basename}"

            success = await run_in_threadpool(
                move_file_within_bucket,
                settings.S3_BUCKET_NAME,
                source_key,
                dest_key,
            )
            if not success:
                dest_exists = await run_in_threadpool(
                    s3_object_exists,
                    settings.S3_BUCKET_NAME,
                    dest_key,
                )
                if dest_exists:
                    log.warning(
                        "Recovered de-assigned image prune by reconciling DB "
                        f"because destination already exists: {dest_key}"
                    )
                else:
                    failed_count += 1
                    log.warning(
                        f"Failed to prune de-assigned image {filename} out of "
                        f"task {task_id} folder - it may still reach ODM"
                    )
                    continue

            # Move the thumbnail alongside so it isn't left in the task folder.
            new_thumb_key: str | None = None
            old_thumb = image.get("thumbnail_url")
            if old_thumb and old_thumb.startswith(taskdir_prefix):
                thumb_basename = old_thumb.rsplit("/", 1)[-1]
                new_thumb_key = (
                    f"projects/{project_id}/user-uploads/thumbs/{thumb_basename}"
                )
                thumb_ok = await run_in_threadpool(
                    move_file_within_bucket,
                    settings.S3_BUCKET_NAME,
                    old_thumb,
                    new_thumb_key,
                )
                if not thumb_ok:
                    thumb_dest_exists = await run_in_threadpool(
                        s3_object_exists,
                        settings.S3_BUCKET_NAME,
                        new_thumb_key,
                    )
                    if not thumb_dest_exists:
                        # Non-fatal: the image moved, just leave the old thumb ref.
                        new_thumb_key = None

            update_fields = "SET s3_key = %(new_s3_key)s"
            update_params: dict[str, Any] = {
                "new_s3_key": dest_key,
                "image_id": str(image["id"]),
            }
            if new_thumb_key:
                update_fields += ", thumbnail_url = %(new_thumb)s"
                update_params["new_thumb"] = new_thumb_key

            async with db.cursor() as update_cur:
                await update_cur.execute(
                    f"UPDATE project_images {update_fields} WHERE id = %(image_id)s",
                    update_params,
                )
            await db.commit()
            pruned_count += 1
            log.info(f"Pruned de-assigned image {filename} out of task {task_id}")

        log.info(
            f"Task {task_id}: pruned {pruned_count} de-assigned image(s) from the "
            f"ODM input folder, {failed_count} failed"
        )
        return {"pruned_count": pruned_count, "failed_count": failed_count}

    # ─── Project-level (task-centric) methods ─────────────────────────────

    @staticmethod
    async def get_project_task_imagery_summary(
        db: Connection,
        project_id: uuid.UUID,
    ) -> list[dict]:
        """Get per-task imagery summary aggregated across ALL batches.

        Returns one row per task with counts, status breakdown, and task state.
        This is the single source of truth for "what imagery exists for each task".
        """
        query = """
            WITH latest_task_state AS (
                SELECT DISTINCT ON (task_id)
                    task_id,
                    state,
                    comment
                FROM task_events
                WHERE project_id = %(project_id)s
                ORDER BY task_id, created_at DESC
            )
            SELECT
                t.id as task_id,
                t.project_task_index,
                COALESCE(lts.state::text, 'LOCKED') as task_state,
                lts.comment as state_comment,
                COALESCE(img.total, 0) as total_images,
                COALESCE(img.assigned, 0) as assigned_images,
                COALESCE(img.rejected, 0) as rejected_images,
                COALESCE(img.invalid_exif, 0) as invalid_exif_images,
                COALESCE(img.duplicate, 0) as duplicate_images,
                COALESCE(img.unmatched, 0) as unmatched_images,
                COALESCE(img.pending_transfer, 0) as pending_transfer_count,
                img.latest_upload
            FROM tasks t
            LEFT JOIN latest_task_state lts ON t.id = lts.task_id
            LEFT JOIN LATERAL (
                SELECT
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE status = 'assigned') as assigned,
                    COUNT(*) FILTER (WHERE status = 'rejected') as rejected,
                    COUNT(*) FILTER (WHERE status = 'invalid_exif') as invalid_exif,
                    COUNT(*) FILTER (WHERE status = 'duplicate') as duplicate,
                    COUNT(*) FILTER (WHERE status = 'unmatched') as unmatched,
                    COUNT(*) FILTER (
                        WHERE status = 'assigned' AND s3_key LIKE '%%user-uploads%%'
                    ) as pending_transfer,
                    MAX(uploaded_at) as latest_upload
                FROM project_images
                WHERE task_id = t.id AND project_id = %(project_id)s
            ) img ON true
            WHERE t.project_id = %(project_id)s
            ORDER BY t.project_task_index
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(query, {"project_id": str(project_id)})
            rows = await cur.fetchall()

        result = []
        for row in rows:
            has_ready_imagery = (
                row["task_state"] in VERIFIED_TASK_STATES
                and row["assigned_images"] > 0
                and row["pending_transfer_count"] == 0
            )
            result.append(
                {
                    "task_id": str(row["task_id"]),
                    "project_task_index": row["project_task_index"],
                    "task_state": row["task_state"],
                    "total_images": row["total_images"],
                    "assigned_images": row["assigned_images"],
                    "rejected_images": row["rejected_images"],
                    "invalid_exif_images": row["invalid_exif_images"],
                    "duplicate_images": row["duplicate_images"],
                    "unmatched_images": row["unmatched_images"],
                    "latest_upload": (
                        row["latest_upload"].isoformat()
                        if row["latest_upload"]
                        else None
                    ),
                    "pending_transfer_count": row["pending_transfer_count"],
                    "imagery_transfer_pending": row["pending_transfer_count"] > 0,
                    "failure_reason": (
                        row["state_comment"]
                        if row["task_state"] == "IMAGE_PROCESSING_FAILED"
                        else None
                    ),
                    "has_ready_imagery": has_ready_imagery,
                }
            )

        return result

    @staticmethod
    async def get_project_coverage(
        db: Connection,
        project_id: uuid.UUID,
    ) -> dict:
        """Compute spatial imagery coverage for the entire project.

        Uses a single PostGIS query: buffers all assigned image GPS points
        by an altitude-derived radius, unions them, intersects with the
        union of all task outlines, and returns the percentage of the
        project area that is covered.
        """
        # Determine buffer radius from GSD + image dimensions, or altitude + FOV.
        buffer_radius = COVERAGE_BUFFER_METERS_FALLBACK
        try:
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    "SELECT altitude_from_ground, gsd_cm_px FROM projects WHERE id = %(pid)s",
                    {"pid": str(project_id)},
                )
                proj_row = await cur.fetchone()
                altitude = (
                    proj_row["altitude_from_ground"]
                    if proj_row and proj_row.get("altitude_from_ground")
                    else None
                )
                gsd = (
                    proj_row["gsd_cm_px"]
                    if proj_row and proj_row.get("gsd_cm_px")
                    else None
                )

            # Get average image dimensions and fallback altitude from EXIF
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT
                        AVG(COALESCE(
                            (exif->>'ImageWidth')::double precision,
                            (exif->>'ExifImageWidth')::double precision
                        )) AS avg_w,
                        AVG(COALESCE(
                            (exif->>'ImageHeight')::double precision,
                            (exif->>'ExifImageHeight')::double precision
                        )) AS avg_h,
                        AVG(
                            NULLIF(regexp_replace(
                                COALESCE(exif->>'RelativeAltitude',''),
                                '[^0-9+\\-.]+', '', 'g'
                            ), '')::double precision
                        ) AS avg_alt
                    FROM project_images
                    WHERE project_id = %(pid)s
                      AND status = %(status)s
                      AND location IS NOT NULL
                    """,
                    {
                        "pid": str(project_id),
                        "status": ImageStatus.ASSIGNED.value,
                    },
                )
                exif_row = await cur.fetchone()
                avg_w = (
                    float(exif_row["avg_w"])
                    if exif_row and exif_row.get("avg_w")
                    else None
                )
                avg_h = (
                    float(exif_row["avg_h"])
                    if exif_row and exif_row.get("avg_h")
                    else None
                )
                if altitude is None and exif_row and exif_row.get("avg_alt"):
                    altitude = float(exif_row["avg_alt"])

            buffer_radius = _coverage_buffer_radius(gsd, altitude, avg_w, avg_h)
        except Exception as e:
            log.warning(f"Could not determine buffer radius for project coverage: {e}")

        # Single query: union all image buffers, intersect with project area.
        coverage_query = """
            WITH project_area AS (
                SELECT ST_Union(outline) AS geom
                FROM tasks
                WHERE project_id = %(pid)s
            ),
            image_points AS (
                SELECT location
                FROM project_images
                WHERE project_id = %(pid)s
                  AND status = %(status)s
                  AND location IS NOT NULL
            ),
            buffered AS (
                SELECT ST_Union(
                    ST_Buffer(location::geography, %(buffer_radius)s)::geometry
                ) AS geom
                FROM image_points
            )
            SELECT
                (SELECT COUNT(*) FROM tasks WHERE project_id = %(pid)s) AS total_tasks,
                (SELECT COUNT(*) FROM image_points) AS total_images,
                CASE
                    WHEN (SELECT COUNT(*) FROM image_points) = 0 THEN 0
                    ELSE LEAST(100, (
                        ST_Area(
                            ST_Intersection(
                                (SELECT geom FROM buffered),
                                (SELECT geom FROM project_area)
                            )::geography
                        ) /
                        NULLIF(ST_Area(
                            (SELECT geom FROM project_area)::geography
                        ), 0)
                    ) * 100)
                END AS coverage_percentage
        """

        try:
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    coverage_query,
                    {
                        "pid": str(project_id),
                        "status": ImageStatus.ASSIGNED.value,
                        "buffer_radius": buffer_radius,
                    },
                )
                row = await cur.fetchone()

            return {
                "total_tasks": row["total_tasks"] if row else 0,
                "total_images": row["total_images"] if row else 0,
                "coverage_percentage": (
                    round(float(row["coverage_percentage"]), 1)
                    if row and row.get("coverage_percentage")
                    else 0.0
                ),
            }
        except Exception as e:
            log.error(f"Failed to compute project coverage: {e}")
            return {
                "total_tasks": 0,
                "total_images": 0,
                "coverage_percentage": 0.0,
            }

    @staticmethod
    async def get_project_review_data(
        db: Connection,
        project_id: uuid.UUID,
    ) -> dict:
        """Per-task summary across ALL batches: counts + verified flag, no per-image list.

        The frontend joins this summary with /imagery/map-data/ (which already
        carries every image's id, filename, status and rejection_reason) to
        render the sidebar. Shipping per-image rows here too would duplicate
        ~50% of the map-data payload at 30k+ images per project.
        """
        query = """
            WITH latest_task_state AS (
                SELECT DISTINCT ON (task_id)
                    task_id,
                    state
                FROM task_events
                WHERE project_id = %(project_id)s
                ORDER BY task_id, created_at DESC
            )
            SELECT
                pi.task_id,
                t.project_task_index,
                COUNT(*) AS image_count,
                COUNT(*) FILTER (WHERE pi.status = 'assigned') AS assigned_count,
                COUNT(*) FILTER (WHERE pi.status = 'rejected') AS rejected_count,
                COUNT(*) FILTER (WHERE pi.status = 'invalid_exif') AS invalid_exif_count,
                COUNT(*) FILTER (WHERE pi.status = 'duplicate') AS duplicate_count,
                COUNT(*) FILTER (WHERE pi.status = 'unmatched') AS unmatched_count,
                COALESCE(lts.state::text IN ('READY_FOR_PROCESSING', 'IMAGE_PROCESSING_STARTED', 'IMAGE_PROCESSING_FINISHED', 'IMAGE_PROCESSING_FAILED'), false) AS is_verified
            FROM project_images pi
            LEFT JOIN tasks t ON pi.task_id = t.id
            LEFT JOIN latest_task_state lts ON pi.task_id = lts.task_id
            WHERE pi.project_id = %(project_id)s
            AND pi.status IN ('assigned', 'rejected', 'invalid_exif', 'duplicate', 'unmatched')
            GROUP BY pi.task_id, t.project_task_index, lts.state
            ORDER BY t.project_task_index NULLS LAST
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(query, {"project_id": str(project_id)})
            rows = await cur.fetchall()

        task_groups = [
            {
                "task_id": str(row["task_id"]) if row["task_id"] else None,
                "project_task_index": row["project_task_index"],
                "image_count": row["image_count"],
                "is_verified": row["is_verified"],
                "status_counts": {
                    "assigned": row["assigned_count"],
                    "rejected": row["rejected_count"],
                    "invalid_exif": row["invalid_exif_count"],
                    "duplicate": row["duplicate_count"],
                    "unmatched": row["unmatched_count"],
                },
            }
            for row in rows
        ]

        return {
            "project_id": str(project_id),
            "task_groups": task_groups,
            "total_tasks": len(task_groups),
            "total_images": sum(group["image_count"] for group in task_groups),
        }

    @staticmethod
    async def get_project_map_data(
        db: Connection,
        project_id: uuid.UUID,
    ) -> dict:
        """Project-level map data: task geometries + ALL image points across batches.

        TODO: At 30k+ images this loads every image point into one GeoJSON
        payload. Consider server-side spatial filtering, vector tiles, or
        pagination if scale requires it. See also get_project_review_data().
        """
        # Get all tasks for the project (needed for manual task matching)
        tasks_query = """
            SELECT
                t.id,
                t.project_task_index,
                ST_AsGeoJSON(t.outline)::json as geometry,
                EXISTS (
                    SELECT 1 FROM project_images pi
                    WHERE pi.task_id = t.id
                    AND pi.project_id = %(project_id)s
                    AND pi.status = 'assigned'
                ) as has_imagery
            FROM tasks t
            WHERE t.project_id = %(project_id)s
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(tasks_query, {"project_id": str(project_id)})
            tasks = await cur.fetchall()

        tasks_geojson = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": task["geometry"],
                    "properties": {
                        "id": str(task["id"]),
                        "task_index": task["project_task_index"],
                        "has_imagery": task["has_imagery"],
                    },
                }
                for task in tasks
            ],
        }

        # Get all classified images across all batches (metadata only, no URLs)
        images_query = """
            SELECT
                id,
                filename,
                status,
                rejection_reason,
                task_id,
                ST_X(location::geometry) as longitude,
                ST_Y(location::geometry) as latitude
            FROM project_images
            WHERE project_id = %(project_id)s
            AND status IN ('assigned', 'rejected', 'invalid_exif', 'duplicate', 'unmatched')
            ORDER BY uploaded_at DESC
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(images_query, {"project_id": str(project_id)})
            all_images = await cur.fetchall()

        images_features = []
        located_count = 0
        unlocated_count = 0

        for img in all_images:
            properties = {
                "id": str(img["id"]),
                "filename": img["filename"],
                "status": img["status"],
                "task_id": str(img["task_id"]) if img["task_id"] else None,
                "rejection_reason": img["rejection_reason"],
            }

            if img["longitude"] is not None and img["latitude"] is not None:
                feature = {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [img["longitude"], img["latitude"]],
                    },
                    "properties": properties,
                }
                located_count += 1
            else:
                feature = {
                    "type": "Feature",
                    "geometry": None,
                    "properties": properties,
                }
                unlocated_count += 1

            images_features.append(feature)

        return {
            "project_id": str(project_id),
            "tasks": tasks_geojson,
            "images": {
                "type": "FeatureCollection",
                "features": images_features,
            },
            "total_tasks": len(tasks_geojson["features"]),
            "total_images": len(images_features),
            "total_images_with_gps": located_count,
            "total_images_without_gps": unlocated_count,
        }

    @staticmethod
    async def get_task_verification_data_project(
        db: Connection,
        task_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> dict:
        """Project-level task verification: ALL assigned images for this task
        across all batches.
        """
        # Get task geometry and index
        task_query = """
            SELECT
                id,
                project_task_index,
                ST_AsGeoJSON(outline)::json as geometry
            FROM tasks
            WHERE id = %(task_id)s
            AND project_id = %(project_id)s
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                task_query,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            task = await cur.fetchone()

        if not task:
            raise ValueError(f"Task {task_id} not found in project {project_id}")

        # Get ALL assigned images for this task across all batches
        images_query = """
            SELECT
                id,
                filename,
                s3_key,
                thumbnail_url,
                status,
                rejection_reason,
                ST_AsGeoJSON(location)::json as location
            FROM project_images
            WHERE task_id = %(task_id)s
            AND project_id = %(project_id)s
            AND status = %(status)s
            ORDER BY uploaded_at
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                images_query,
                {
                    "task_id": str(task_id),
                    "project_id": str(project_id),
                    "status": ImageStatus.ASSIGNED.value,
                },
            )
            images = await cur.fetchall()

        # Determine buffer radius from GSD + image dimensions, or altitude + FOV.
        buffer_radius = COVERAGE_BUFFER_METERS_FALLBACK
        try:
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT altitude_from_ground, gsd_cm_px FROM projects
                    WHERE id = %(project_id)s
                    """,
                    {"project_id": str(project_id)},
                )
                proj_row = await cur.fetchone()
                altitude = (
                    proj_row["altitude_from_ground"]
                    if proj_row and proj_row.get("altitude_from_ground")
                    else None
                )
                gsd = (
                    proj_row["gsd_cm_px"]
                    if proj_row and proj_row.get("gsd_cm_px")
                    else None
                )

            # Get average image dimensions from EXIF for this task
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT
                        AVG(COALESCE(
                            (exif->>'ImageWidth')::double precision,
                            (exif->>'ExifImageWidth')::double precision
                        )) AS avg_w,
                        AVG(COALESCE(
                            (exif->>'ImageHeight')::double precision,
                            (exif->>'ExifImageHeight')::double precision
                        )) AS avg_h
                    FROM project_images
                    WHERE task_id = %(task_id)s
                      AND project_id = %(project_id)s
                      AND status = %(status)s
                      AND location IS NOT NULL
                    """,
                    {
                        "task_id": str(task_id),
                        "project_id": str(project_id),
                        "status": ImageStatus.ASSIGNED.value,
                    },
                )
                dim_row = await cur.fetchone()
                avg_w = (
                    float(dim_row["avg_w"])
                    if dim_row and dim_row.get("avg_w")
                    else None
                )
                avg_h = (
                    float(dim_row["avg_h"])
                    if dim_row and dim_row.get("avg_h")
                    else None
                )

            if altitude is None:
                async with db.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """
                        SELECT AVG(
                            NULLIF(regexp_replace(
                                COALESCE(exif->>'RelativeAltitude',''),
                                '[^0-9+\\-.]+', '', 'g'
                            ), '')::double precision
                        ) AS avg_alt
                        FROM project_images
                        WHERE task_id = %(task_id)s
                          AND project_id = %(project_id)s
                          AND status = %(status)s
                          AND location IS NOT NULL
                        """,
                        {
                            "task_id": str(task_id),
                            "project_id": str(project_id),
                            "status": ImageStatus.ASSIGNED.value,
                        },
                    )
                    alt_row = await cur.fetchone()
                    if alt_row and alt_row.get("avg_alt"):
                        altitude = float(alt_row["avg_alt"])

            buffer_radius = _coverage_buffer_radius(gsd, altitude, avg_w, avg_h)
        except Exception as e:
            log.warning(f"Could not determine coverage buffer radius: {e}")

        # Calculate coverage using PostGIS with altitude-derived buffer
        coverage_query = """
            WITH image_points AS (
                SELECT location
                FROM project_images
                WHERE task_id = %(task_id)s
                AND project_id = %(project_id)s
                AND status = %(status)s
                AND location IS NOT NULL
            ),
            task_polygon AS (
                SELECT outline
                FROM tasks
                WHERE id = %(task_id)s
            ),
            buffered_points AS (
                SELECT ST_Union(
                    ST_Buffer(location::geography, %(buffer_radius)s)::geometry
                ) as coverage
                FROM image_points
            )
            SELECT
                CASE
                    WHEN (SELECT COUNT(*) FROM image_points) = 0 THEN 0
                    ELSE LEAST(100, (
                        ST_Area(
                            ST_Intersection(
                                (SELECT coverage FROM buffered_points),
                                (SELECT outline FROM task_polygon)
                            )::geography
                        ) /
                        NULLIF(ST_Area((SELECT outline FROM task_polygon)::geography), 0)
                    ) * 100)
                END as coverage_percentage
        """

        coverage_percentage = 0
        try:
            async with db.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    coverage_query,
                    {
                        "task_id": str(task_id),
                        "project_id": str(project_id),
                        "status": ImageStatus.ASSIGNED.value,
                        "buffer_radius": buffer_radius,
                    },
                )
                coverage_result = await cur.fetchone()
                if coverage_result and coverage_result.get("coverage_percentage"):
                    coverage_percentage = float(coverage_result["coverage_percentage"])
        except Exception as e:
            log.warning(f"Could not calculate coverage: {e}")

        # Check if task is verified (any post-verification state counts)
        is_verified = False
        async with db.cursor() as cur:
            await cur.execute(
                """
                SELECT state FROM task_events
                WHERE task_id = %(task_id)s AND project_id = %(project_id)s
                ORDER BY created_at DESC LIMIT 1
                """,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            row = await cur.fetchone()
            if row and row[0] in VERIFIED_TASK_STATES:
                is_verified = True

        return {
            "task_id": str(task_id),
            "project_task_index": task["project_task_index"],
            "image_count": len(images),
            "images": [
                {
                    "id": str(img["id"]),
                    "filename": img["filename"],
                    "s3_key": img["s3_key"],
                    "thumbnail_url": img.get("thumbnail_url"),
                    "url": img.get("url"),
                    "status": img["status"],
                    "rejection_reason": img.get("rejection_reason"),
                    "location": img.get("location"),
                }
                for img in images
            ],
            "task_geometry": {
                "type": "Feature",
                "geometry": task["geometry"],
                "properties": {
                    "id": str(task["id"]),
                    "task_index": task["project_task_index"],
                },
            },
            "coverage_percentage": coverage_percentage,
            "is_verified": is_verified,
        }

    @staticmethod
    def _presign_row(row: dict, variant: ImageUrlVariant = "thumb") -> dict:
        """Presign a row's S3 keys based on variant (thumb|full|both)."""
        result: dict = {"id": str(row["id"])}
        if variant in ("thumb", "both"):
            result["thumbnail_url"] = (
                maybe_presign_s3_key(row["thumbnail_url"], expires_hours=1)
                if row.get("thumbnail_url")
                else None
            )
        if variant in ("full", "both"):
            result["url"] = (
                maybe_presign_s3_key(row["s3_key"], expires_hours=1)
                if row.get("s3_key")
                else None
            )
        return result

    @staticmethod
    async def get_task_image_urls(
        db: Connection,
        task_id: uuid.UUID,
        project_id: uuid.UUID,
        variant: ImageUrlVariant = "thumb",
    ) -> list[dict]:
        """Return presigned URLs for all images in a task.

        Called on-demand when a user opens a task accordion or verification modal.
        variant: 'thumb' for grid display, 'full' for inspect, 'both' for all.
        """
        query = """
            SELECT id, s3_key, thumbnail_url
            FROM project_images
            WHERE task_id = %(task_id)s
            AND project_id = %(project_id)s
            AND status IN ('assigned', 'rejected', 'invalid_exif', 'duplicate', 'unmatched')
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            rows = await cur.fetchall()

        return [ImageClassifier._presign_row(row, variant) for row in rows]

    @staticmethod
    async def get_bulk_image_urls(
        db: Connection,
        image_ids: list[uuid.UUID],
        project_id: uuid.UUID,
        variant: ImageUrlVariant = "thumb",
    ) -> list[dict]:
        """Return presigned URLs for a list of image IDs (for unassigned images)."""
        if not image_ids:
            return []

        query = """
            SELECT id, s3_key, thumbnail_url
            FROM project_images
            WHERE id = ANY(%(image_ids)s)
            AND project_id = %(project_id)s
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {
                    "image_ids": [str(i) for i in image_ids],
                    "project_id": str(project_id),
                },
            )
            rows = await cur.fetchall()

        return [ImageClassifier._presign_row(row, variant) for row in rows]

    @staticmethod
    async def get_single_image_url(
        db: Connection,
        image_id: uuid.UUID,
        project_id: uuid.UUID,
        variant: ImageUrlVariant = "both",
    ) -> dict:
        """Return presigned URLs for a single image (for map popup on-click)."""
        query = """
            SELECT id, s3_key, thumbnail_url
            FROM project_images
            WHERE id = %(image_id)s AND project_id = %(project_id)s
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {"image_id": str(image_id), "project_id": str(project_id)},
            )
            row = await cur.fetchone()

        if not row:
            raise ValueError(f"Image {image_id} not found in project {project_id}")

        return ImageClassifier._presign_row(row, variant)
