from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from app.arq.tasks import (
    MoveEnqueue,
    MoveEnqueueResult,
    _enqueue_task_move,
    get_redis_pool,
    validate_s3_access,
)
from app.db import database
from app.db.enums import HTTPStatus, State, is_thermal
from app.images import thermal_conditions
from app.images.flight_gap_identification import identify_flight_gaps
from app.images.image_classification import ImageClassifier
from app.images.image_logic import get_project_upload_fingerprints
from app.images.image_schemas import (
    FlightConditionsSuggestion,
    ThermalFlightConditionsIn,
    ThermalFlightConditionsOut,
)
from app.projects import project_deps, project_schemas
from app.users.permissions import IsProjectCreator, IsSuperUser, check_permissions
from app.users.user_deps import login_required
from app.users.user_schemas import AuthUser
from app.waypoints.flightplan_output import flightplan_download_response
from arq import ArqRedis
from arq.constants import result_key_prefix
from drone_flightplan.drone_type import DroneType
from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger as log
from psycopg import Connection
from pydantic import BaseModel

router = APIRouter(
    prefix="/projects",
    responses={404: {"description": "Not found"}},
)

ImageUrlVariant = Literal["thumb", "full", "both"]


class ClassifyProjectRequest(BaseModel):
    disable_flight_tail_detection: bool = False
    disable_gimbal_deviation_rejection: bool = False


class FlightGapDetectionRequest(BaseModel):
    manual_gap_polygons: dict | None = None
    drone_type: DroneType | None = None


class FlightGapDownloadPlanRequest(BaseModel):
    manual_gap_polygons: dict | None = None
    gap_type: str | None = None
    drone_type: DroneType | None = None
    altitude: float | None = None
    rotation: float | None = None
    overlap: float | None = None


@router.post("/{project_id}/classify/reset-stale/", tags=["Image Classification"])
async def reset_stale_classification(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Reset all images in 'classifying' state back to 'uploaded'.

    Unblocks the classification pipeline when images are stuck due to a
    crashed worker, timeout, or any other reason.
    """
    async with db.cursor() as cur:
        await cur.execute(
            """
            UPDATE project_images
            SET status = 'uploaded', classified_at = NULL
            WHERE project_id = %(project_id)s
              AND status = 'classifying'
            RETURNING id
            """,
            {"project_id": str(project_id)},
        )
        reset_rows = await cur.fetchall()

    await db.commit()
    reset_count = len(reset_rows)

    if reset_count > 0:
        log.info(
            f"Reset {reset_count} classifying image(s) to uploaded "
            f"for project {project_id}"
        )
    else:
        log.info(f"No classifying images found for project {project_id}")

    return {
        "message": (
            f"Reset {reset_count} stuck image(s)"
            if reset_count > 0
            else "No stuck images found. Try starting classification again."
        ),
        "project_id": str(project_id),
        "reset_count": reset_count,
    }


@router.post("/{project_id}/classify/", tags=["Image Classification"])
async def start_project_classification(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    redis: Annotated[ArqRedis, Depends(get_redis_pool)],
    user: Annotated[AuthUser, Depends(login_required)],
    body: ClassifyProjectRequest | None = None,
):
    """Classify all staged/uploaded images in a project (across all batches).

    Also reclaims 'classifying' rows stranded by a crashed worker (stale > 10 min).
    """
    log.info(f"Received project classification request: project_id={project_id}")
    disable_flight_tail_detection = bool(body and body.disable_flight_tail_detection)
    disable_gimbal_deviation_rejection = bool(
        body and body.disable_gimbal_deviation_rejection
    )

    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT COUNT(*) as count
            FROM project_images
            WHERE project_id = %(project_id)s
            AND (
                status IN ('staged', 'uploaded')
                OR (
                    status = 'classifying'
                    AND classified_at < NOW() - interval '10 minutes'
                )
            )
            """,
            {"project_id": str(project_id)},
        )
        result = await cur.fetchone()
        image_count = result[0] if result else 0

    log.info(f"Found {image_count} classifiable images for project_id={project_id}")

    if image_count == 0:
        return {
            "message": "No images available for classification",
            "project_id": str(project_id),
            "image_count": 0,
        }

    job = await redis.enqueue_job(
        "classify_project_images",
        str(project_id),
        disable_flight_tail_detection=disable_flight_tail_detection,
        disable_gimbal_deviation_rejection=disable_gimbal_deviation_rejection,
        _queue_name="default_queue",
    )

    log.info(
        f"Queued project classification job: {job.job_id} for project: {project_id} ({image_count} images)"
    )

    return {
        "message": "Project classification started",
        "job_id": job.job_id,
        "project_id": str(project_id),
        "image_count": image_count,
    }


@router.post("/{project_id}/ingest-uploads/", tags=["Image Classification"])
async def ingest_existing_uploads(
    project_id: UUID,
    redis: Annotated[ArqRedis, Depends(get_redis_pool)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Enqueue a background job to scan user-uploads/ and ingest untracked files.

    The actual S3 scan and per-file enqueue happens in an ARQ worker so the
    request returns immediately regardless of how many objects exist.

    Uses a stable _job_id so ARQ deduplicates concurrent/retry requests for
    the same project - a second call while the first is queued or running is
    a no-op.
    """
    import uuid as _uuid

    batch_id = str(_uuid.uuid4())
    stable_job_id = f"ingest-uploads:{project_id}"
    job = await redis.enqueue_job(
        "ingest_existing_uploads",
        str(project_id),
        user.id,
        batch_id,
        _queue_name="default_queue",
        _job_id=stable_job_id,
    )

    if job is None:
        log.info(
            f"Ingest-uploads: job already queued/running for project {project_id} "
            f"(job_id {stable_job_id})"
        )
        return {
            "message": "Ingestion job already queued",
            "job_id": stable_job_id,
            "project_id": str(project_id),
            "batch_id": batch_id,
        }

    log.info(
        f"Ingest-uploads: queued job {job.job_id} for project {project_id} "
        f"(batch {batch_id})"
    )
    return {
        "message": "Ingestion job queued",
        "job_id": job.job_id,
        "project_id": str(project_id),
        "batch_id": batch_id,
    }


@router.post("/project-from-imagery-exif/", tags=["Image Classification"])
async def create_project_from_imagery_exif(
    body: project_schemas.ProjectFromImageryExifIn,
    redis: Annotated[ArqRedis, Depends(get_redis_pool)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Create a drone-tm project by scanning EXIF GPS from a remote S3 path.

    Lists JPEG files (depth <=3 from the given prefix) in a public S3-compatible
    bucket, extracts GPS via exiftool on the first ~128KB of each, builds a
    100m-buffered convex hull as the AOI, then creates the project with a 600m
    task split. Imagery transfer and ingestion are run separately afterwards
    (existing justfile + ingest endpoint).
    """
    try:
        await validate_s3_access(body.endpoint, body.bucket_name, body.path)
    except ValueError as e:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(e))

    job = await redis.enqueue_job(
        "create_project_from_imagery_exif",
        user.id,
        body.endpoint,
        body.bucket_name,
        body.path,
        body.project_name,
        _queue_name="default_queue",
    )

    if job is None:
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to enqueue project creation job",
        )

    log.info(
        f"create_project_from_imagery_exif: queued job {job.job_id} "
        f"for user {user.id} ({body.bucket_name}/{body.path})"
    )

    return {
        "message": (
            "Please be patient while the project is created in the background. "
            "For many images, this may take several hours."
        ),
    }


@router.get("/{project_id}/imagery/status/", tags=["Image Classification"])
async def get_project_imagery_status(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Get imagery status summary for a project across all batches."""
    try:
        query = """
            SELECT
                status,
                COUNT(*) as count
            FROM project_images
            WHERE project_id = %(project_id)s
            GROUP BY status
        """

        async with db.cursor() as cur:
            await cur.execute(query, {"project_id": str(project_id)})
            results = await cur.fetchall()

        status_counts = {status: count for status, count in results}

        return {
            "project_id": str(project_id),
            "total": sum(status_counts.values()),
            "staged": status_counts.get("staged", 0),
            "uploaded": status_counts.get("uploaded", 0),
            "classifying": status_counts.get("classifying", 0),
            "assigned": status_counts.get("assigned", 0),
            "rejected": status_counts.get("rejected", 0),
            "unmatched": status_counts.get("unmatched", 0),
            "invalid_exif": status_counts.get("invalid_exif", 0),
            "duplicate": status_counts.get("duplicate", 0),
        }

    except Exception as e:
        log.error(f"Failed to get project imagery status: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve project imagery status: {e}",
        )


@router.get("/{project_id}/imagery/images/", tags=["Image Classification"])
async def get_project_images(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
    last_timestamp: str | None = Query(
        None, description="ISO 8601 timestamp to get updates since"
    ),
    status: list[str] | None = Query(
        None, description="Filter by status(es), e.g. ?status=staged&status=uploaded"
    ),
):
    """Get images for a project across all batches, with optional status filter."""
    try:
        timestamp = datetime.fromisoformat(last_timestamp) if last_timestamp else None

        images = await ImageClassifier.get_project_images(
            db, project_id, timestamp, status_filter=status
        )

        return {"project_id": str(project_id), "images": images, "count": len(images)}

    except Exception as e:
        log.error(f"Failed to get project images: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve project images: {e}",
        )


@router.get("/{project_id}/imagery/fingerprints/", tags=["Image Upload"])
async def get_project_imagery_fingerprints(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
) -> list[str]:
    """Fingerprints of images already in the project, so the browser can skip them."""
    return await get_project_upload_fingerprints(db, project_id)


@router.post("/{project_id}/images/{image_id}/accept/", tags=["Image Classification"])
async def accept_image(
    project_id: UUID,
    image_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    try:
        result = await ImageClassifier.accept_image(db, image_id, project_id)
        await db.commit()
        return result

    except ValueError as e:
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        log.error(f"Failed to accept image: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to accept image: {e}",
        )


@router.post("/{project_id}/images/{image_id}/reject/", tags=["Image Classification"])
async def reject_image(
    project_id: UUID,
    image_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Manually reject an assigned image so it is excluded from task acceptance."""
    try:
        result = await ImageClassifier.reject_image(db, image_id, project_id)
        await db.commit()
        return result

    except ValueError as e:
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        log.error(f"Failed to reject image: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to reject image: {e}",
        )


class ManualTaskAssignRequest(BaseModel):
    task_id: UUID


@router.post(
    "/{project_id}/images/{image_id}/assign-task/",
    tags=["Image Classification"],
)
async def assign_image_to_task(
    project_id: UUID,
    image_id: UUID,
    body: ManualTaskAssignRequest,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Manually assign an image to a task, bypassing GPS-based matching."""
    try:
        result = await ImageClassifier.manual_assign_to_task(
            db, image_id, body.task_id, project_id
        )
        await db.commit()
        return result
    except ValueError as e:
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        log.error(f"Failed to manually assign image to task: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to assign image to task: {e}",
        )


@router.delete("/{project_id}/batch/{batch_id}/", tags=["Image Classification"])
async def delete_batch(
    project_id: UUID,
    batch_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    redis: Annotated[ArqRedis, Depends(get_redis_pool)],
    user: Annotated[AuthUser, Depends(login_required)],
    wait_for_cleanup: bool = Query(
        False,
        description="Delete immediately instead of enqueueing a background job",
    ),
):
    try:
        if wait_for_cleanup:
            return await ImageClassifier.delete_batch(db, batch_id, project_id)

        # Enqueue the deletion job to run in background
        job = await redis.enqueue_job(
            "delete_batch_images",
            str(project_id),
            str(batch_id),
            _queue_name="default_queue",
        )

        log.info(f"Queued batch deletion job: {job.job_id} for batch: {batch_id}")

        return {
            "message": "Batch deletion started",
            "job_id": job.job_id,
            "batch_id": str(batch_id),
        }

    except Exception as e:
        log.error(f"Failed to queue batch deletion: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to delete batch: {e}",
        )


async def get_thermal_project(
    project: Annotated[
        project_schemas.DbProject,
        Depends(
            check_permissions(
                IsSuperUser() | IsProjectCreator(),
                get_obj=project_deps.get_project_by_id,
            )
        ),
    ],
) -> project_schemas.DbProject:
    """Flight conditions only apply to thermal projects, and only its creator sets them."""
    if not is_thermal(project.final_output):
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND,
            detail="Flight conditions are only used by thermal projects.",
        )
    return project


@router.get(
    "/{project_id}/batch/{batch_id}/flight-conditions/suggestion/",
    tags=["Image Upload"],
)
async def suggest_batch_flight_conditions(
    project: Annotated[project_schemas.DbProject, Depends(get_thermal_project)],
    batch_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
) -> FlightConditionsSuggestion:
    """Suggest a thermal batch's air conditions from Open-Meteo, empty if unavailable."""
    return await thermal_conditions.suggest_flight_conditions(db, project.id, batch_id)


@router.put("/{project_id}/batch/{batch_id}/flight-conditions/", tags=["Image Upload"])
async def save_batch_flight_conditions(
    project: Annotated[project_schemas.DbProject, Depends(get_thermal_project)],
    batch_id: UUID,
    conditions: ThermalFlightConditionsIn,
    db: Annotated[Connection, Depends(database.get_db)],
) -> ThermalFlightConditionsOut:
    """Save the flight conditions the user confirmed for a thermal batch."""
    saved = await thermal_conditions.save_flight_conditions(
        db, project.id, batch_id, conditions
    )
    if saved is None:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND,
            detail="This upload batch has no photos in this project yet.",
        )
    await db.commit()
    return saved


@router.delete("/{project_id}/images/{image_id}/", tags=["Image Classification"])
async def delete_image(
    project_id: UUID,
    image_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Delete a single image from a project."""
    try:
        return await ImageClassifier.delete_image(db, image_id, project_id)
    except ValueError as e:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND,
            detail=str(e),
        )
    except Exception as e:
        log.error(f"Failed to delete image: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to delete image: {e}",
        )


@router.delete(
    "/{project_id}/imagery/invalid/",
    tags=["Image Classification"],
    status_code=HTTPStatus.ACCEPTED,
)
async def delete_invalid_images(
    redis: Annotated[ArqRedis, Depends(get_redis_pool)],
    project: Annotated[
        project_schemas.DbProject,
        Depends(
            check_permissions(
                IsSuperUser() | IsProjectCreator(),
                get_obj=project_deps.get_project_by_id,
            )
        ),
    ],
):
    """Queue deletion of all invalid/unmatched images for a project.

    Targets rejected, invalid_exif, unmatched and duplicate images. The stable
    job id means a second request while one is queued or running is rejected.
    """
    job_id = f"cleanup-invalid:{project.id}"

    async def enqueue():
        return await redis.enqueue_job(
            "delete_invalid_images",
            str(project.id),
            _queue_name="default_queue",
            _job_id=job_id,
        )

    job = await enqueue()
    if job is None:
        # A finished run lingers only as a result key, so clear it and retry.
        await redis.delete(result_key_prefix + job_id)
        job = await enqueue()

    if job is None:
        raise HTTPException(
            status_code=HTTPStatus.CONFLICT,
            detail="Invalid imagery cleanup is already running for this project",
        )

    log.info(
        f"Queued invalid imagery cleanup job: {job.job_id} for project: {project.id}"
    )

    return {
        "message": "Invalid imagery cleanup started",
        "job_id": job.job_id,
        "project_id": str(project.id),
    }


# ─── Project-level (task-centric) endpoints ──────────────────────────────────


@router.get("/{project_id}/imagery/tasks/", tags=["Image Classification"])
async def get_project_task_imagery_summary(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Per-task imagery summary aggregated across all batches.

    Single source of truth for task readiness, image counts, and processability.
    """
    try:
        return await ImageClassifier.get_project_task_imagery_summary(db, project_id)
    except Exception as e:
        log.error(f"Failed to get project task imagery summary: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve task imagery summary: {e}",
        )


@router.get("/{project_id}/imagery/coverage/", tags=["Image Classification"])
async def get_project_coverage(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Spatial imagery coverage percentage for the entire project.

    Uses PostGIS to compute what fraction of the project area is covered
    by buffered image GPS points.
    """
    try:
        return await ImageClassifier.get_project_coverage(db, project_id)
    except Exception as e:
        log.error(f"Failed to get project coverage: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to compute project coverage: {e}",
        )


@router.get("/{project_id}/imagery/review/", tags=["Image Classification"])
async def get_project_review(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Project-level review data: images grouped by task across all batches."""
    try:
        return await ImageClassifier.get_project_review_data(db, project_id)
    except Exception as e:
        log.error(f"Failed to get project review data: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve project review data: {e}",
        )


@router.get("/{project_id}/imagery/map-data/", tags=["Image Classification"])
async def get_project_map_data(
    project_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Project-level map data: task geometries + all image points across batches."""
    try:
        return await ImageClassifier.get_project_map_data(db, project_id)
    except Exception as e:
        log.error(f"Failed to get project map data: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve project map data: {e}",
        )


@router.get(
    "/{project_id}/imagery/task/{task_id}/image-urls/",
    tags=["Image Classification"],
)
async def get_task_image_urls(
    project_id: UUID,
    task_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
    variant: ImageUrlVariant = Query("thumb"),
):
    """Get presigned URLs for all images in a task.

    variant: 'thumb' for grid thumbnails, 'full' for inspect, 'both' for all.
    """
    try:
        urls = await ImageClassifier.get_task_image_urls(
            db, task_id, project_id, variant=variant
        )
        return {"task_id": str(task_id), "images": urls}
    except Exception as e:
        log.error(f"Failed to get task image URLs: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve task image URLs: {e}",
        )


@router.get(
    "/{project_id}/images/{image_id}/url/",
    tags=["Image Classification"],
)
async def get_image_url(
    project_id: UUID,
    image_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Get presigned URLs for a single image (for map popup on-click)."""
    try:
        return await ImageClassifier.get_single_image_url(db, image_id, project_id)
    except ValueError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except Exception as e:
        log.error(f"Failed to get image URL: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve image URL: {e}",
        )


class BulkImageUrlsRequest(BaseModel):
    image_ids: list[UUID]
    variant: ImageUrlVariant = "thumb"


@router.post(
    "/{project_id}/imagery/image-urls/",
    tags=["Image Classification"],
)
async def get_bulk_image_urls(
    project_id: UUID,
    request: BulkImageUrlsRequest,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Get presigned URLs for a list of image IDs (for unassigned images)."""
    try:
        urls = await ImageClassifier.get_bulk_image_urls(
            db, request.image_ids, project_id, variant=request.variant
        )
        return {"images": urls}
    except Exception as e:
        log.error(f"Failed to get bulk image URLs: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve image URLs: {e}",
        )


@router.get(
    "/{project_id}/imagery/task/{task_id}/verification/",
    tags=["Image Classification"],
)
async def get_project_task_verification(
    project_id: UUID,
    task_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Task verification data aggregated across all batches."""
    try:
        return await ImageClassifier.get_task_verification_data_project(
            db, task_id, project_id
        )
    except ValueError as e:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except Exception as e:
        log.error(f"Failed to get task verification data: {e}")
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to retrieve task verification data: {e}",
        )


@router.post(
    "/{project_id}/tasks/{task_id}/mark-verified/", tags=["Image Classification"]
)
async def mark_task_verified(
    project_id: UUID,
    task_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    redis_pool: Annotated[ArqRedis, Depends(get_redis_pool)],
    user: Annotated[AuthUser, Depends(login_required)],
):
    """Mark a task as verified/fully flown after visual inspection.

    This inserts a new task event with READY_FOR_PROCESSING state, indicating that
    the user has verified that all required images are present and the task
    is ready for processing. Image transfer into the task folder is queued
    asynchronously in ARQ.
    """
    try:
        async with db.cursor() as cur:
            # Verify the task exists and belongs to this project
            await cur.execute(
                """
                SELECT id FROM tasks
                WHERE id = %(task_id)s AND project_id = %(project_id)s
                """,
                {"task_id": str(task_id), "project_id": str(project_id)},
            )
            task = await cur.fetchone()

            if not task:
                raise HTTPException(
                    status_code=HTTPStatus.NOT_FOUND,
                    detail="Task not found in this project",
                )

            # Insert a new task event to mark the task as READY_FOR_PROCESSING
            await cur.execute(
                """
                INSERT INTO task_events (
                    event_id, project_id, task_id, user_id, state, comment, updated_at, created_at
                )
                VALUES (
                    gen_random_uuid(),
                    %(project_id)s,
                    %(task_id)s,
                    %(user_id)s,
                    %(state)s,
                    %(comment)s,
                    NOW(),
                    NOW()
                )
                RETURNING event_id
                """,
                {
                    "project_id": str(project_id),
                    "task_id": str(task_id),
                    "user_id": str(user.id),
                    "state": State.READY_FOR_PROCESSING.name,
                    "comment": "Images verified and task ready for processing",
                },
            )
            inserted_event = await cur.fetchone()
            ready_event_id = inserted_event[0]

        await db.commit()

        async def _rollback_ready_event() -> None:
            async with db.cursor() as cur:
                await cur.execute(
                    "DELETE FROM task_events WHERE event_id = %(event_id)s",
                    {"event_id": str(ready_event_id)},
                )
            await db.commit()

        try:
            move = await _enqueue_task_move(redis_pool, str(project_id), str(task_id))
        except Exception as enqueue_error:
            move = MoveEnqueueResult(MoveEnqueue.FAILED, None)
            log.error(
                f"Failed to queue image transfer for task {task_id}: {enqueue_error}"
            )
        if move.status == MoveEnqueue.FAILED:
            await _rollback_ready_event()
            raise HTTPException(
                status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                detail=(
                    "Task verification could not be completed because imagery transfer "
                    "could not be queued. Please retry."
                ),
            )

        move_already_queued = move.status == MoveEnqueue.ALREADY_RUNNING
        log.info(
            f"Task {task_id} marked as verified (READY_FOR_PROCESSING) by user {user.id}; "
            f"image transfer job {move.job_id} "
            f"({'already queued' if move_already_queued else 'queued'})"
        )

        return {
            "message": "Task marked as fully flown",
            "task_id": str(task_id),
            "state": State.READY_FOR_PROCESSING.name,
            "image_move_job_id": move.job_id,
            "image_move_already_queued": move_already_queued,
        }

    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Failed to mark task as verified: {e}")
        await db.rollback()
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail=f"Failed to mark task as verified: {e}",
        )


@router.post(
    "/{project_id}/imagery/task/{task_id}/find-gaps/",
    tags=["Image Classification"],
)
async def detect_task_flight_gaps(
    project_id: UUID,
    task_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    user: Annotated[AuthUser, Depends(login_required)],
    request: FlightGapDetectionRequest | None = None,
):
    """Conduct flight gap analysis across all uploaded imagery for a task."""
    drone_type_override = request.drone_type if request else None
    result = await identify_flight_gaps(
        db,
        project_id,
        task_id,
        drone_type_override=drone_type_override,
    )

    if not result:
        raise HTTPException(
            status_code=404,
            detail="Could not perform flight gap analysis for this task.",
        )

    drone_type = result.get("drone_type")
    drone_type_value = drone_type.value if isinstance(drone_type, DroneType) else None

    return {
        "task_id": str(task_id),
        "message": result.get("message"),
        "task_geometry": result.get("task_geometry"),
        "gap_polygons": result.get("gap_polygons"),
        "gap_type": result.get("gap_type"),
        "drone_type": drone_type_value,
        "images": result.get("images"),
        "altitude": result.get("altitude"),
        "rotation": result.get("rotation"),
        "overlap": result.get("overlap"),
    }


@router.post(
    "/{project_id}/imagery/task/{task_id}/generate-flightplan/",
    tags=["Image Classification"],
)
async def download_reflight_plan(
    project_id: UUID,
    task_id: UUID,
    db: Annotated[Connection, Depends(database.get_db)],
    request: FlightGapDownloadPlanRequest | None = None,
):
    """Download a reconstructed flight plan based on identified flight gaps."""
    manual_gap_polygons = request.manual_gap_polygons if request else None
    gap_type = request.gap_type
    drone_type_override = request.drone_type
    altitude_override = request.altitude
    rotation_override = request.rotation
    overlap_override = request.overlap

    if not drone_type_override:
        raise HTTPException(
            status_code=400, detail="Drone type is required to generate a flightplan."
        )
    flight_drone_type = drone_type_override

    result = await identify_flight_gaps(
        db,
        project_id,
        task_id,
        manual_gap_polygons,
        gap_type=gap_type,
        drone_type_override=drone_type_override,
        altitude_override=altitude_override,
        rotation_override=rotation_override,
        overlap_override=overlap_override,
    )

    if not result:
        raise HTTPException(
            status_code=400,
            detail="Could not generate a flightplan with the provided parameters.",
        )

    kmz_bytes = result.get("kmz_bytes")

    if not kmz_bytes:
        raise HTTPException(
            status_code=400,
            detail="The flightplan generator could not produce a file with the provided data.",
        )

    def write_kmz(outfile: str) -> str:
        with open(outfile, "wb") as f:
            f.write(kmz_bytes)
        return outfile

    return flightplan_download_response(
        write_kmz,
        drone_type=flight_drone_type,
        filename_stem=f"reflight_task_{task_id}_{flight_drone_type}_project_{project_id}",
    )
