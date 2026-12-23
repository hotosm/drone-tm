import json
import uuid
from datetime import date, datetime
from typing import Annotated
from urllib.parse import urlparse

import geojson
from app.config import settings
from app.db.enums import (
    DEMSource,
    FinalOutput,
    HTTPStatus,
    IntEnum,
    ProjectCompletionStatus,
    ProjectStatus,
    ProjectVisibility,
    RegulatorApprovalStatus,
    State,
    StrEnum,
    is_thermal,
)
from app.projects.s3_paths import (
    cloudnative_3d_tileset_browser_url,
    cloudnative_orthophoto_cog_browser_url,
)
from app.s3 import (
    check_file_exists,
    get_dsm_url_for_project,
    get_dtm_url_for_project,
    get_mesh_glb_url_for_project,
    get_orthophoto_url_for_project,
    get_pointcloud_url_for_project,
    maybe_presign_s3_key,
    mesh_source_available_for_project,
    s3_client,
)
from app.utils import (
    merge_multipolygon,
)
from fastapi import HTTPException
from geojson_pydantic import Feature, FeatureCollection, MultiPolygon, Point, Polygon
from loguru import logger as log
from psycopg import Connection
from psycopg.rows import class_row, dict_row
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic.functional_serializers import PlainSerializer
from pydantic.functional_validators import AfterValidator
from slugify import slugify


class CentroidOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    centroid: dict
    total_task_count: int
    ongoing_task_count: int
    completed_task_count: int
    status: str = None

    @model_validator(mode="after")
    def calculate_status(cls, values):
        """Set the project status based on task counts."""
        ongoing_task_count = values.ongoing_task_count
        completed_task_count = values.completed_task_count
        total_task_count = values.total_task_count

        if completed_task_count == 0 and ongoing_task_count == 0:
            values.status = "not-started"
        elif completed_task_count == total_task_count:
            values.status = "completed"
        else:
            values.status = "ongoing"

        return values


class AssetsInfo(BaseModel):
    project_id: str
    task_id: str
    image_count: int
    assets_url: str | None
    orthophoto_url: str | None = None
    orthophoto_archived: bool = False
    state: str | None = None


def validate_geojson(
    value: FeatureCollection | Feature | Polygon,
) -> geojson.FeatureCollection:
    """Convert the upload GeoJSON to standardised FeatureCollection."""
    if value:
        return merge_multipolygon(value.model_dump())
    else:
        return None


def enum_to_str(value: IntEnum | StrEnum | str) -> str:
    """Get the string value of the enum for db insert.
    Handles IntEnum and StrEnum objects, and string values.
    """
    # StrEnum is also a str, so handle enum members first.
    if isinstance(value, (IntEnum, StrEnum)):
        return value.name
    if isinstance(value, str):
        return value
    return value


class ProjectFromImageryExifIn(BaseModel):
    """Request body for creating a project by scanning EXIF GPS from a remote S3 path.

    The endpoint, bucket, and path are kept as separate params so we work
    against any S3-compatible provider (AWS S3, Wasabi, MinIO, B2, etc).
    """

    endpoint: str = Field(
        ...,
        description=(
            "S3-compatible host, e.g. 's3.amazonaws.com', "
            "'s3.us-west-1.wasabisys.com'. May include scheme; defaults to https."
        ),
    )
    bucket_name: str = Field(..., description="Bucket containing the imagery")
    path: str = Field(
        "",
        description=(
            "Prefix within the bucket. Subdirectories are scanned up to 3 "
            "levels deep from this prefix."
        ),
    )
    project_name: str = Field(..., min_length=1, description="Project name")


class ProjectIn(BaseModel):
    """Upload new project."""

    name: str
    description: str | None = None
    per_task_instructions: str | None = None
    task_split_dimension: int | None = None
    gsd_cm_px: float | None = None
    altitude_from_ground: float | None = None
    front_overlap: float | None = None
    side_overlap: float | None = None
    gimble_angles_degrees: list[int] | None = None
    is_terrain_follow: bool = True
    dem_source: Annotated[DEMSource, PlainSerializer(enum_to_str)] = DEMSource.GLO30
    outline: Annotated[
        FeatureCollection | Feature | Polygon, AfterValidator(validate_geojson)
    ]
    no_fly_zones: Annotated[
        FeatureCollection | Feature | Polygon | None,
        AfterValidator(validate_geojson),
    ] = None
    output_orthophoto_url: str | None = None
    output_dem_url: str | None = None
    output_pointcloud_url: str | None = None
    output_odm_assets_url: str | None = None
    deadline_at: date | None = None
    visibility: Annotated[ProjectVisibility | str, PlainSerializer(enum_to_str)] = (
        ProjectVisibility.PUBLIC
    )
    status: Annotated[ProjectStatus | str, PlainSerializer(enum_to_str)] = (
        ProjectStatus.PUBLISHED
    )
    final_output: list[FinalOutput] = Field(
        ...,
        json_schema_extra=[
            "ORTHOPHOTO_2D",
            "DIGITAL_TERRAIN_MODEL",
            "DIGITAL_SURFACE_MODEL",
            "POINT_CLOUD",
            "THERMAL_ORTHOPHOTO",
        ],
    )
    requires_approval_from_manager_for_locking: bool | None = False
    requires_approval_from_regulator: bool | None = False
    regulator_emails: list[EmailStr] | None = None

    @computed_field
    @property
    def slug(self) -> str:
        """Generate a URL-friendly slug from the project name.

        Since project names are enforced as unique, the slug is simply the
        slugified name without any timestamp suffix.
        """
        try:
            return slugify(self.name)
        except Exception as e:
            log.error(f"An error occurred while generating the slug: {e}")
        return ""

    @field_validator("final_output")
    @classmethod
    def thermal_output_is_exclusive(cls, value: list[FinalOutput]):
        if is_thermal(value) and len(value) > 1:
            raise ValueError("THERMAL_ORTHOPHOTO cannot be combined with other outputs")
        return value

    @model_validator(mode="before")
    @classmethod
    def validate_to_json(cls, value):
        if isinstance(value, str):
            return cls(**json.loads(value))
        return value


class AssetsInfoData(BaseModel):
    project_id: int


class TaskOut(BaseModel):
    """Base project model."""

    id: uuid.UUID
    project_id: uuid.UUID
    project_task_index: int
    outline: Polygon | Feature | FeatureCollection | None = None
    state: str | None = None
    user_id: str | None = None
    name: str | None = None
    comment: str | None = None
    image_count: int | None = None
    assets_url: str | None = None
    total_area_sqkm: float | None = None
    flight_time_minutes: float | None = None
    flight_distance_km: float | None = None
    total_image_uploaded: int | None = None

    @model_validator(mode="after")
    def set_assets_url(cls, values):
        """Set assets_url to a browser-usable URL."""
        assets_url = values.assets_url
        if assets_url:
            # New ODM layout stores an S3 prefix ending in odm/ - convert to
            # the streaming export endpoint URL.
            if assets_url.startswith("projects/") and assets_url.endswith("/odm/"):
                parts = assets_url.split("/")
                if len(parts) >= 4:
                    values.assets_url = f"{settings.API_PREFIX}/projects/odm/export/{parts[1]}/{parts[2]}/"
            elif not assets_url.startswith("http"):
                values.assets_url = maybe_presign_s3_key(assets_url, 2)

        return values


class DbProject(BaseModel):
    """Project model for extracting from database."""

    id: uuid.UUID
    name: str
    slug: str | None = None
    short_description: str | None = None
    description: str | None = None
    per_task_instructions: str | None = None
    organisation_id: int | None = None
    outline: Polygon | MultiPolygon | Feature | FeatureCollection | None
    centroid: Point | Feature | Polygon | None = None
    no_fly_zones: dict | None = None
    total_task_count: int = 0
    tasks: list[TaskOut] | None = []
    requires_approval_from_manager_for_locking: bool | None = None
    requires_approval_from_regulator: bool | None = False
    regulator_emails: list[EmailStr] | None = None
    regulator_approval_status: str | None = None
    image_processing_status: str | None = None
    oam_upload_status: str | None = None
    oam_item_id: str | None = None
    cloud_ortho_ready: bool = False
    cloud_mesh_ready: bool = False
    cloud_ortho_generating: bool = False
    cloud_mesh_generating: bool = False
    # Direct browser URLs to the cloudnative outputs under publicuploads/.
    # Populated by validators only when the corresponding *_ready flag is true,
    # so the frontend can pick the right viewer without an extra round-trip
    # to find out whether the data exists.
    cloud_ortho_cog_url: str | None = None
    cloud_mesh_tileset_url: str | None = None
    # True when the textured-mesh source (odm_texturing/...obj) is present
    # in S3, regardless of the final_output project selection. Drives the 3D
    # Convert button so a project that *does* have a mesh shows the option
    # even if TEXTURED_MODEL_3D wasn't ticked at create time (it's redundant
    # anyway - ODM always generates the mesh).
    mesh_source_available: bool = False
    odm_task_uuid: str | None = None
    odm_endpoint_used: str | None = None
    assets_url: str | None = None
    orthophoto_url: str | None = None
    # DEM is split: DSM = top-of-canopy surface, DTM = bare ground. Different
    # files, different products. Single "dem_url" lumped them confusingly.
    dsm_url: str | None = None
    dtm_url: str | None = None
    pointcloud_url: str | None = None
    output_orthophoto_url: str | None = None
    output_pointcloud_url: str | None = None
    output_odm_assets_url: str | None = None
    regulator_comment: str | None = None
    commenting_regulator_id: str | None = None
    author_id: str | None = None
    author_name: str | None = None
    project_area: float | None = None
    task_split_dimension: int | None = None
    front_overlap: float | None = None
    side_overlap: float | None = None
    gsd_cm_px: float | None = None
    altitude_from_ground: float | None = None
    gimble_angles_degrees: list[int] | None = None
    is_terrain_follow: bool = False
    dem_source: DEMSource | None = None
    final_output: list[FinalOutput] | None = None
    image_url: str | None = None
    created_at: datetime

    @field_validator("final_output", mode="before")
    @classmethod
    def parse_pg_enum_array(cls, v):
        # psycopg3 returns unregistered PostgreSQL enum arrays as a raw string
        # like '{ORTHOPHOTO_2D,DIGITAL_TERRAIN_MODEL}' rather than a Python list.
        if isinstance(v, str):
            stripped = v.strip("{}")
            return [item.strip() for item in stripped.split(",")] if stripped else []
        return v

    async def one(db: Connection, project_id: uuid.UUID):
        """Get a single project &  all associated tasks by ID."""
        async with db.cursor(row_factory=class_row(DbProject)) as cur:
            await cur.execute(
                """
                SELECT
                    projects.*,
                    jsonb_build_object(
                        'type', 'Feature',
                        'geometry', ST_AsGeoJSON(projects.outline)::jsonb,
                        'properties', jsonb_build_object(
                            'id', projects.id,
                            'bbox', jsonb_build_array(
                                ST_XMin(ST_Envelope(projects.outline)),
                                ST_YMin(ST_Envelope(projects.outline)),
                                ST_XMax(ST_Envelope(projects.outline)),
                                ST_YMax(ST_Envelope(projects.outline))
                            )
                        ),
                        'id', projects.id
                    ) AS outline,
                    CASE
                        WHEN projects.no_fly_zones IS NOT NULL THEN
                            jsonb_build_object(
                                'type', 'Feature',
                                'geometry', ST_AsGeoJSON(projects.no_fly_zones)::jsonb,
                                'properties', jsonb_build_object(
                                    'id', projects.id,
                                    'bbox', jsonb_build_array(
                                        ST_XMin(ST_Envelope(projects.no_fly_zones)),
                                        ST_YMin(ST_Envelope(projects.no_fly_zones)),
                                        ST_XMax(ST_Envelope(projects.no_fly_zones)),
                                        ST_YMax(ST_Envelope(projects.no_fly_zones))
                                    )
                                ),
                                'id', projects.id
                            )
                        ELSE NULL
                    END AS no_fly_zones,
                    ST_AsGeoJSON(projects.centroid)::jsonb AS centroid,
                    users.name as author_name,
                    COALESCE(SUM(ST_Area(tasks.outline::geography)) / 1000000, 0) AS project_area

                FROM
                    projects
                LEFT JOIN
                    users ON projects.author_id = users.id
                LEFT JOIN
                    tasks ON projects.id = tasks.project_id
                WHERE
                    projects.id = %(project_id)s
                GROUP BY
                    projects.id, users.name
                LIMIT 1;
            """,
                {"project_id": project_id},
            )
            project_record = await cur.fetchone()

        if not project_record:
            raise HTTPException(
                status_code=HTTPStatus.FORBIDDEN,
                detail=f"Project with ID {project_id} not found.",
            )

        async with db.cursor(row_factory=class_row(TaskOut)) as cur:
            await cur.execute(
                """
                WITH TaskStateCalculation AS (
                    SELECT DISTINCT ON (te.task_id)
                        te.task_id,
                        te.user_id,
                        te.state,
                        te.comment
                    FROM
                        task_events te
                    ORDER BY
                        te.task_id, te.created_at DESC
                ),
                TaskGeoJSON AS (
                    SELECT
                        t.id,
                        t.project_task_index,
                        t.project_id,
                        t.total_area_sqkm,
                        t.flight_time_minutes,
                        t.flight_distance_km,
                        t.assets_url,
                        t.total_image_uploaded,
                        ST_AsGeoJSON(t.outline)::jsonb -> 'coordinates' AS coordinates,
                        ST_AsGeoJSON(t.outline)::jsonb -> 'type' AS type,
                        ST_XMin(ST_Envelope(t.outline)) AS xmin,
                        ST_YMin(ST_Envelope(t.outline)) AS ymin,
                        ST_XMax(ST_Envelope(t.outline)) AS xmax,
                        ST_YMax(ST_Envelope(t.outline)) AS ymax,
                        tsc.state AS state,
                        tsc.user_id,
                        tsc.comment,
                        u.name
                    FROM
                        tasks t
                    LEFT JOIN
                        TaskStateCalculation tsc ON t.id = tsc.task_id
                    LEFT JOIN
                        users u ON tsc.user_id = u.id
                    WHERE
                        t.project_id = %(project_id)s
                )
                SELECT
                    id,
                    project_task_index,
                    state,
                    user_id,
                    name,
                    comment,
                    project_id,
                    total_area_sqkm,
                    flight_distance_km,
                    flight_time_minutes,
                    total_image_uploaded,
                    assets_url,
                    jsonb_build_object(
                        'type', 'Feature',
                        'geometry', jsonb_build_object(
                            'type', type,
                            'coordinates', coordinates
                        ),
                        'properties', jsonb_build_object(
                            'id', id,
                            'bbox', jsonb_build_array(xmin, ymin, xmax, ymax)
                        ),
                        'id', id
                    ) AS outline
                FROM
                    TaskGeoJSON;
                """,
                {"project_id": project_id},
            )

            task_records = await cur.fetchall()
            project_record.tasks = task_records if task_records is not None else []
            project_record.total_task_count = len(task_records)
            return project_record

    @staticmethod
    async def one_by_slug(db: Connection, slug: str):
        """Get a single project & all associated tasks by slug."""
        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id FROM projects WHERE slug = %(slug)s",
                {"slug": slug},
            )
            row = await cur.fetchone()
        if not row:
            raise KeyError(f"Project with slug {slug} not found.")
        return await DbProject.one(db, row["id"])

    async def all(
        db: Connection,
        user_id: str | None = None,
        author: str | None = None,
        search: str | None = None,
        status: ProjectCompletionStatus | None = None,
        has_imagery: bool = False,
        skip: int = 0,
        limit: int = 100,
    ):
        """Get all projects, count total tasks and task states (ongoing, completed, etc.).

        Optional filters:
            user_id: only projects created by this user id (the logged in user).
            author: only projects whose creator's name matches (partial, case
                insensitive). Resolved against the same author_id column as
                ``user_id``, so both share one code path.
            search: partial, case insensitive match on the project name.
            status: derived completion status (not-started / ongoing / completed).
            has_imagery: only projects where at least one task has imagery
                uploaded (see ``State.imagery_present_states``).
        """
        search_term = f"%{search}%" if search else "%"
        author_term = f"%{author}%" if author else None
        status_value = status.value if status else None
        imagery_states = [state.name for state in State.imagery_present_states()]

        # NOTE the total count comes back via COUNT(*) OVER () rather than a
        # second query, so the (expensive) task aggregation only runs once.
        query = """
            WITH filtered_projects AS (
                SELECT
                    p.id,
                    p.slug,
                    p.name,
                    p.description,
                    p.per_task_instructions,
                    p.created_at,
                    p.author_id,
                    p.outline,
                    p.requires_approval_from_manager_for_locking,
                    u.name AS author_name
                FROM projects p
                LEFT JOIN users u ON u.id = p.author_id
                WHERE p.author_id = COALESCE(%(user_id)s, p.author_id)
                    AND p.name ILIKE %(search)s
                    AND (
                        CAST(%(author)s AS text) IS NULL
                        OR u.name ILIKE %(author)s
                    )
            ),
            -- Latest event per task, restricted to the projects that survived
            -- the filters above so we never scan the whole task_events table.
            latest_task_state AS (
                SELECT DISTINCT ON (te.task_id)
                    te.task_id,
                    te.state::text AS state
                FROM task_events te
                WHERE te.project_id IN (SELECT id FROM filtered_projects)
                ORDER BY te.task_id, te.created_at DESC
            ),
            project_stats AS (
                SELECT
                    fp.id,
                    fp.slug,
                    fp.name,
                    fp.description,
                    fp.per_task_instructions,
                    fp.created_at,
                    fp.author_id,
                    fp.outline,
                    fp.requires_approval_from_manager_for_locking,
                    fp.author_name,
                    COUNT(t.id) AS total_task_count,
                    COUNT(CASE WHEN lts.state IN ('LOCKED', 'AWAITING_APPROVAL', 'READY_FOR_PROCESSING', 'HAS_ISSUES') THEN 1 END) AS ongoing_task_count,
                    COUNT(CASE WHEN lts.state = 'IMAGE_PROCESSING_FINISHED' THEN 1 END) AS completed_task_count,
                    COUNT(CASE WHEN lts.state = ANY(%(imagery_states)s) THEN 1 END) AS imagery_task_count,
                    CASE
                        WHEN COUNT(CASE WHEN lts.state = 'IMAGE_PROCESSING_FINISHED' THEN 1 END) = COUNT(t.id) THEN 'completed'
                        WHEN COUNT(CASE WHEN lts.state IN ('LOCKED', 'AWAITING_APPROVAL', 'READY_FOR_PROCESSING', 'HAS_ISSUES') THEN 1 END) = 0
                            AND COUNT(CASE WHEN lts.state = 'IMAGE_PROCESSING_FINISHED' THEN 1 END) = 0 THEN 'not-started'
                        ELSE 'ongoing'
                    END AS calculated_status
                FROM filtered_projects fp
                LEFT JOIN tasks t ON t.project_id = fp.id
                LEFT JOIN latest_task_state lts ON lts.task_id = t.id
                GROUP BY fp.id, fp.slug, fp.name, fp.description, fp.per_task_instructions,
                    fp.created_at, fp.author_id, fp.outline,
                    fp.requires_approval_from_manager_for_locking, fp.author_name
            ),
            matching AS (
                SELECT *
                FROM project_stats
                WHERE (
                        CAST(%(status)s AS text) IS NULL
                        OR calculated_status = CAST(%(status)s AS text)
                    )
                    AND (NOT %(has_imagery)s OR imagery_task_count > 0)
            ),
            total AS (
                SELECT COUNT(*) AS total_count FROM matching
            ),
            page AS (
                SELECT *
                FROM matching
                ORDER BY created_at DESC
                OFFSET %(skip)s
                LIMIT %(limit)s
            )
            -- LEFT JOIN from the single-row total so the count still comes back
            -- when the requested page is past the last result. Serialise the
            -- outline here, for the page only, not for every project matched.
            SELECT
                total.total_count,
                page.id,
                page.slug,
                page.name,
                page.description,
                page.per_task_instructions,
                page.created_at,
                page.author_id,
                page.author_name,
                page.requires_approval_from_manager_for_locking,
                page.total_task_count,
                page.ongoing_task_count,
                page.completed_task_count,
                page.imagery_task_count,
                page.calculated_status,
                ST_AsGeoJSON(page.outline)::jsonb AS outline
            FROM total
            LEFT JOIN page ON TRUE
            ORDER BY page.created_at DESC
        """

        async with db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                query,
                {
                    "skip": skip,
                    "limit": limit,
                    "user_id": user_id,
                    "author": author_term,
                    "search": search_term,
                    "status": status_value,
                    "has_imagery": has_imagery,
                    "imagery_states": imagery_states,
                },
            )
            rows = await cur.fetchall()

        # `total` always yields exactly one row, so the count survives even when
        # the page is empty - in which case that row carries no project.
        total_count = rows[0]["total_count"] if rows else 0
        db_projects = [row for row in rows if row["id"] is not None]
        return db_projects, total_count

    @staticmethod
    async def create(db: Connection, project: ProjectIn, user_id: str) -> uuid.UUID:
        """Create a single project."""
        # NOTE we first check if a project with this name exists
        # It is easier to do this than complex upsert logic
        async with db.cursor() as cur:
            sql = """
                SELECT EXISTS (
                    SELECT 1
                    FROM projects
                    WHERE LOWER(name) = %(name)s
                )
            """
            await cur.execute(sql, {"name": project.name.lower()})
            project_exists = await cur.fetchone()
            if project_exists[0]:
                msg = f"Project name ({project.name}) already exists!"
                log.warning(f"User ({user_id}) failed project creation: {msg}")
                raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=msg)
        # NOTE exclude_none is used over exclude_unset, or default value are not included
        model_dump = project.model_dump(
            exclude_none=True, exclude=["outline", "centroid"]
        )
        # NOTE to change the approach here to pass the value
        if "regulator_emails" in model_dump:
            model_dump["regulator_approval_status"] = (
                RegulatorApprovalStatus.PENDING.name
            )
        columns = ", ".join(model_dump.keys())
        value_placeholders = ", ".join(f"%({key})s" for key in model_dump)
        sql = f"""
            INSERT INTO projects (
                id, author_id, outline, centroid, created_at, {columns}
            )
            VALUES (
                gen_random_uuid(),
                %(author_id)s,
                ST_Multi(ST_GeomFromGeoJSON(%(outline)s)),
                ST_Centroid(ST_GeomFromGeoJSON(%(outline)s)),
                NOW(),
                {value_placeholders}
            )
            RETURNING id;
        """
        # validate_geojson unions this to one Polygon or MultiPolygon
        outline_geometry = json.dumps(project.outline["features"][0]["geometry"])
        # Add required author_id and outline as json
        model_dump.update(
            {
                "author_id": user_id,
                "outline": outline_geometry,
            }
        )
        # Append no fly zones if they are present
        if project.no_fly_zones:
            no_fly_geoms = json.dumps(project.no_fly_zones["features"][0]["geometry"])
            model_dump.update(
                {
                    "no_fly_zones": no_fly_geoms,
                }
            )

        async with db.cursor() as cur:
            await cur.execute(sql, model_dump)
            new_project_id = await cur.fetchone()

            if not new_project_id:
                msg = f"Unknown SQL error for data: {model_dump}"
                log.warning(f"User ({user_id}) failed project creation: {msg}")
                raise HTTPException(
                    status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=msg
                )

            return new_project_id[0]

    @staticmethod
    async def delete(db: Connection, project_id: uuid.UUID) -> uuid.UUID:
        """Delete a single project if the user is the author or a superuser."""
        # Order matters: child rows first, then tasks, then project. We use a
        # single CTE so the whole cleanup happens atomically in one statement.
        # `project_images` cascades from `projects`, so it's not listed here.
        sql = """
        WITH deleted_drone_flights AS (
            DELETE FROM drone_flights
            WHERE task_id IN (
                SELECT id FROM tasks WHERE project_id = %(project_id)s
            )
            RETURNING task_id
        ), deleted_gcps AS (
            DELETE FROM ground_control_points
            WHERE project_id = %(project_id)s
            RETURNING project_id
        ), deleted_task_events AS (
            DELETE FROM task_events
            WHERE project_id = %(project_id)s
            RETURNING project_id
        ), deleted_tasks AS (
            DELETE FROM tasks
            WHERE project_id = %(project_id)s
            RETURNING project_id
        ), deleted_project AS (
            DELETE FROM projects
            WHERE id = %(project_id)s
            RETURNING id
        )
        SELECT id FROM deleted_project
        """

        async with db.cursor() as cur:
            await cur.execute(sql, {"project_id": project_id})
            deleted_project_id = await cur.fetchone()

            if not deleted_project_id:
                log.warning(f"Failed to delete project ({project_id})")
                raise HTTPException(
                    status_code=HTTPStatus.FORBIDDEN,
                    detail="User not authorized to delete it.",
                )
            return deleted_project_id[0]


class Pagination(BaseModel):
    has_next: bool
    has_prev: bool
    next_num: int | None
    prev_num: int | None
    page: int
    per_page: int
    total: int

    @model_validator(mode="before")
    def calculate_pagination(cls, values):
        page = values.get("page", 1)
        total = values.get("total", 1)

        values["has_next"] = page < total
        values["has_prev"] = page > 1
        values["next_num"] = page + 1 if values["has_next"] else None
        values["prev_num"] = page - 1 if values["has_prev"] else None

        return values


def safe_url(callable_fn, *, label: str):
    """
    Check if a URL is valid & also avoid error if S3 pre-sign fails.
    """
    try:
        url = callable_fn()
        if not url:
            return None

        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"Invalid URL scheme: {url}")

        return url
    except Exception as e:
        log.warning(f"Failed to generate {label} URL: {e}")
        return None


class ProjectInfo(BaseModel):
    """Out model for the project endpoint."""

    id: uuid.UUID
    slug: str | None = None
    name: str
    description: str | None = None
    per_task_instructions: str | None = None
    requires_approval_from_manager_for_locking: bool | None = None
    outline: Polygon | MultiPolygon | Feature | FeatureCollection | None
    no_fly_zones: Polygon | Feature | FeatureCollection | MultiPolygon | None = None
    requires_approval_from_regulator: bool | None = False
    regulator_emails: list[EmailStr] | None = None
    regulator_approval_status: str | None = None
    image_processing_status: str | None = None
    oam_upload_status: str | None = None
    oam_item_id: str | None = None
    # Public OAM catalogue page for the published item, so anyone viewing the
    # project (not only its author) can find where the imagery was published.
    oam_browser_url: str | None = None
    cloud_ortho_ready: bool = False
    cloud_mesh_ready: bool = False
    cloud_ortho_generating: bool = False
    cloud_mesh_generating: bool = False
    cloud_ortho_cog_url: str | None = None
    cloud_mesh_tileset_url: str | None = None
    # Presigned URL to the ODM GLB, loaded by the drone-mesh viewer. Null if
    # the project predates ODM --gltf.
    mesh_glb_url: str | None = None
    mesh_source_available: bool = False
    odm_task_uuid: str | None = None
    assets_url: str | None = None
    orthophoto_url: str | None = None
    # Split from the old single dem_url - DSM and DTM are distinct ODM
    # products and shouldn't be lumped under one button.
    dsm_url: str | None = None
    dtm_url: str | None = None
    pointcloud_url: str | None = None
    output_orthophoto_url: str | None = None
    output_pointcloud_url: str | None = None
    output_odm_assets_url: str | None = None
    has_gcp: bool = False
    regulator_comment: str | None = None
    commenting_regulator_id: str | None = None
    author_name: str | None = None
    project_area: float | None = None
    task_split_dimension: int | None = None
    final_output: list[FinalOutput] | None = None
    front_overlap: float | None = None
    side_overlap: float | None = None
    gsd_cm_px: float | None = None
    altitude_from_ground: float | None = None
    total_task_count: int = 0
    tasks: list[TaskOut] | None = []
    image_url: str | None = None
    ongoing_task_count: int | None = 0
    completed_task_count: int | None = 0
    status: str | None = "not-started"
    created_at: datetime
    author_id: str
    is_terrain_follow: bool = False

    @model_validator(mode="after")
    def set_image_url(cls, values):
        project_id = values.id
        if not project_id:
            return values

        image_dir = f"projects/{project_id}/map_screenshot.png"

        values.image_url = safe_url(
            lambda: maybe_presign_s3_key(image_dir, 5),
            label="image_url",
        )

        return values

    @model_validator(mode="after")
    def set_assets_url(cls, values):
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.assets_url = None
            return values

        # Prefer DB-stored URL (set when processing completes) to avoid an S3
        # probe on every project detail fetch.
        if values.output_odm_assets_url:
            values.assets_url = values.output_odm_assets_url
            return values

        # Fallback: probe S3 for the project-level ODM prefix.
        odm_prefix = f"projects/{project_id}/odm/"
        try:
            probe = next(
                s3_client().list_objects(
                    settings.S3_BUCKET_NAME, prefix=odm_prefix, recursive=True
                ),
                None,
            )
            values.assets_url = (
                f"{settings.API_PREFIX}/projects/odm/export/{project_id}/"
                if probe is not None
                else None
            )
        except Exception:
            values.assets_url = None

        return values

    @model_validator(mode="after")
    def set_orthophoto_url(cls, values):
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.orthophoto_url = None
            return values

        if values.output_orthophoto_url:
            values.orthophoto_url = values.output_orthophoto_url
            return values

        values.orthophoto_url = safe_url(
            lambda: get_orthophoto_url_for_project(project_id),
            label="orthophoto_url",
        )

        return values

    @model_validator(mode="after")
    def set_dsm_url(cls, values):
        """DSM (Digital Surface Model) probe - top-of-canopy raster."""
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.dsm_url = None
            return values
        values.dsm_url = safe_url(
            lambda: get_dsm_url_for_project(project_id), label="dsm_url"
        )
        return values

    @model_validator(mode="after")
    def set_dtm_url(cls, values):
        """DTM (Digital Terrain Model) probe - bare-ground raster."""
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.dtm_url = None
            return values
        values.dtm_url = safe_url(
            lambda: get_dtm_url_for_project(project_id), label="dtm_url"
        )
        return values

    @model_validator(mode="after")
    def set_mesh_source_available(cls, values):
        """Probe S3 for the textured-mesh OBJ; drives the 3D Convert button."""
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.mesh_source_available = False
            return values
        try:
            values.mesh_source_available = mesh_source_available_for_project(project_id)
        except Exception as e:
            log.warning("Failed to probe mesh source for project {}: {}", project_id, e)
            values.mesh_source_available = False
        return values

    @model_validator(mode="after")
    def set_pointcloud_url(cls, values):
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.pointcloud_url = None
            return values

        if values.output_pointcloud_url:
            values.pointcloud_url = values.output_pointcloud_url
            return values

        values.pointcloud_url = safe_url(
            lambda: get_pointcloud_url_for_project(project_id),
            label="pointcloud_url",
        )

        return values

    @model_validator(mode="after")
    def set_mesh_glb_url(cls, values):
        """Presigned URL to the ODM GLB for the drone-mesh viewer."""
        project_id = values.id
        if not project_id or values.image_processing_status != "SUCCESS":
            values.mesh_glb_url = None
            return values

        values.mesh_glb_url = safe_url(
            lambda: get_mesh_glb_url_for_project(project_id),
            label="mesh_glb_url",
        )

        return values

    @model_validator(mode="after")
    def set_oam_browser_url(cls, values):
        """Link to the published OAM item, once one is recorded."""
        if not values.oam_item_id:
            values.oam_browser_url = None
            return values

        # Imported here: app.projects.oam imports project_logic, which
        # imports this module.
        from app.projects.oam import item_links

        values.oam_browser_url = item_links(values.oam_item_id).browser_url
        return values

    @model_validator(mode="after")
    def set_cloudnative_urls(cls, values):
        """Expose direct-S3 URLs for the cloudnative outputs.

        Both objects live under ``publicuploads/cloudnative/{project_id}/...``
        so the URL works without presigning. URLs are emitted only when the
        matching *_ready flag is true.
        """
        project_id = values.id
        if not project_id:
            values.cloud_ortho_cog_url = None
            values.cloud_mesh_tileset_url = None
            return values

        values.cloud_ortho_cog_url = (
            safe_url(
                lambda: cloudnative_orthophoto_cog_browser_url(project_id),
                label="cloud_ortho_cog_url",
            )
            if values.cloud_ortho_ready
            else None
        )
        values.cloud_mesh_tileset_url = (
            safe_url(
                lambda: cloudnative_3d_tileset_browser_url(project_id),
                label="cloud_mesh_tileset_url",
            )
            if values.cloud_mesh_ready
            else None
        )
        return values

    @model_validator(mode="after")
    def set_has_gcp(cls, values):
        project_id = values.id
        if not project_id:
            values.has_gcp = False
            return values

        try:
            values.has_gcp = check_file_exists(
                settings.S3_BUCKET_NAME,
                f"projects/{project_id}/gcp.txt",
            )
        except Exception as e:
            log.warning(f"Failed to determine has_gcp for project {project_id}: {e}")
            values.has_gcp = False

        return values

    @model_validator(mode="after")
    def calculate_status(cls, values):
        """Set the project status based on task counts."""
        ongoing_task_count = values.ongoing_task_count
        completed_task_count = values.completed_task_count
        total_task_count = values.total_task_count

        if completed_task_count == 0 and ongoing_task_count == 0:
            values.status = ProjectCompletionStatus.NOT_STARTED
        elif completed_task_count == total_task_count:
            values.status = ProjectCompletionStatus.COMPLETED
        else:
            values.status = ProjectCompletionStatus.ON_GOING

        return values


class ProjectOut(BaseModel):
    """Base project model."""

    results: list[ProjectInfo] | None = []
    pagination: Pagination | None = {}


class MultipartUploadRequest(BaseModel):
    project_id: uuid.UUID
    task_id: uuid.UUID | None = None
    file_name: str
    staging: bool = False  # If True, upload to user-uploads staging directory
    purpose: str = "image"  # "image" or "odm_import"


class SignPartUploadRequest(BaseModel):
    upload_id: str
    file_key: str
    part_number: int
    expiry: int = 2  # Expiry time in hours


class CompleteMultipartUploadRequest(BaseModel):
    upload_id: str
    file_key: str
    parts: list[dict]  # List of {"PartNumber": int, "ETag": str}
    project_id: uuid.UUID
    filename: str
    batch_id: uuid.UUID | None = None  # Optional batch ID for grouping uploads
    purpose: str = "image"  # "image" or "odm_import"
    task_id: uuid.UUID | None = None  # Required when purpose="odm_import"


class AbortMultipartUploadRequest(BaseModel):
    upload_id: str
    file_key: str
