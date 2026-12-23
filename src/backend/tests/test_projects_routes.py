import json
import uuid
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest
from app.arq.tasks import get_redis_pool
from app.db.enums import State, UserRole
from app.projects import (
    oam,
    project_deps,
    project_logic,
    project_routes,
    project_schemas,
)
from app.users.user_deps import login_required
from app.users.user_schemas import AuthUser
from fastapi import BackgroundTasks, HTTPException
from httpx import ASGITransport, AsyncClient
from loguru import logger as log
from minio.error import S3Error


@pytest.mark.asyncio
async def test_create_project_with_files(
    client,
    project_info,
):
    """Test to verify the project creation API with file upload (image as binary data)."""
    project_info_json = json.dumps(project_info.model_dump())
    files = {
        "project_info": (None, project_info_json, "application/json"),
        "dem": None,
        "image": None,
    }

    files = {k: v for k, v in files.items() if v is not None}
    response = await client.post("/api/projects/", files=files)
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
async def test_create_project_commits_before_return(monkeypatch, project_info):
    """Create should commit before returning the id used by task-boundary upload."""
    project_id = uuid.uuid4()

    class FakeDb:
        committed = False

        async def commit(self):
            self.committed = True

    db = FakeDb()

    async def fake_create(_db, _project_info, _user_id):
        return project_id

    monkeypatch.setattr(project_schemas.DbProject, "create", fake_create)

    response = await project_routes.create_project(
        project_info=project_info,
        db=db,
        background_tasks=BackgroundTasks(),
        user_data=SimpleNamespace(
            id="101039844375937810000",
            email="admin@hotosm.org",
            name="admin",
        ),
        dem=None,
        image=None,
    )

    assert db.committed is True
    assert response["project_id"] == project_id


@pytest.mark.asyncio
async def test_upload_project_task_boundaries(client, create_test_project):
    """Test to verify the upload of task boundaries."""
    project_id = create_test_project
    log.debug(f"Testing project ID: {project_id}")
    task_geojson = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "coordinates": [
                            [
                                [85.32002733312942, 27.706336826417214],
                                [85.31945017091391, 27.705465823954995],
                                [85.32117509889912, 27.704809664174988],
                                [85.32135218276034, 27.70612197978899],
                                [85.32002733312942, 27.706336826417214],
                            ]
                        ],
                        "type": "Polygon",
                    },
                }
            ],
        }
    ).encode("utf-8")

    geojson_files = {
        "geojson": ("file.geojson", BytesIO(task_geojson), "application/geo+json")
    }
    response = await client.post(
        f"/api/projects/{project_id}/upload-task-boundaries", files=geojson_files
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
async def test_read_projects(client):
    """Test reading all projects."""
    response = await client.get("/api/projects/")
    assert response.status_code == 200
    assert "results" in response.json()


@pytest.mark.asyncio
async def test_read_projects_filter_by_author_username(
    client, db, auth_user, create_test_project
):
    """The author filter matches the project creator's username."""
    project_id = create_test_project

    response = await client.get("/api/projects/", params={"author": auth_user.name})
    assert response.status_code == 200
    results = response.json()["results"]
    assert project_id in [project["id"] for project in results]
    assert all(project["author_name"] == auth_user.name for project in results)

    response = await client.get("/api/projects/", params={"author": "nobody-by-name"})
    assert response.status_code == 200
    assert response.json()["results"] == []
    assert response.json()["pagination"]["total"] == 0


@pytest.mark.asyncio
async def test_read_projects_author_filter_is_partial_and_case_insensitive(
    client, auth_user, create_test_project
):
    """A partial, differently cased username still matches."""
    partial = auth_user.name[:3].upper()

    response = await client.get("/api/projects/", params={"author": partial})

    assert response.status_code == 200
    assert create_test_project in [
        project["id"] for project in response.json()["results"]
    ]


@pytest.mark.asyncio
async def test_read_projects_filter_by_owner_wins_over_author(
    client, auth_user, create_test_project
):
    """filter_by_owner is the logged in user, so a foreign author is ignored."""
    response = await client.get(
        "/api/projects/",
        params={"filter_by_owner": True, "author": "somebody-else"},
    )

    assert response.status_code == 200
    assert create_test_project in [
        project["id"] for project in response.json()["results"]
    ]


@pytest.mark.asyncio
async def test_read_projects_has_imagery_excludes_projects_without_imagery(
    client, db, auth_user, create_test_project
):
    """A project whose tasks are all pre-imagery is filtered out."""
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=State.LOCKED,
    )

    response = await client.get("/api/projects/", params={"has_imagery": True})

    assert response.status_code == 200
    assert project_id not in [project["id"] for project in response.json()["results"]]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        State.HAS_IMAGERY,
        State.READY_FOR_PROCESSING,
        State.IMAGE_PROCESSING_STARTED,
        State.IMAGE_PROCESSING_FAILED,
        State.IMAGE_PROCESSING_FINISHED,
    ],
)
async def test_read_projects_has_imagery_includes_every_imagery_state(
    client, db, auth_user, create_test_project, state
):
    """One task in any imagery-bearing state is enough to keep the project."""
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=state,
    )

    response = await client.get("/api/projects/", params={"has_imagery": True})

    assert response.status_code == 200
    assert project_id in [project["id"] for project in response.json()["results"]]


@pytest.mark.asyncio
async def test_read_projects_has_imagery_ignores_has_issues(
    client, db, auth_user, create_test_project
):
    """HAS_ISSUES sorts above HAS_IMAGERY but says nothing about imagery."""
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=State.HAS_ISSUES,
    )

    response = await client.get("/api/projects/", params={"has_imagery": True})

    assert response.status_code == 200
    assert project_id not in [project["id"] for project in response.json()["results"]]


@pytest.mark.asyncio
async def test_read_projects_has_imagery_uses_only_the_latest_task_state(
    client, db, auth_user, create_test_project
):
    """Imagery uploaded then reverted should not keep the project in results."""
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=State.HAS_IMAGERY,
    )
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=State.UNLOCKED,
    )

    response = await client.get("/api/projects/", params={"has_imagery": True})

    assert response.status_code == 200
    assert project_id not in [project["id"] for project in response.json()["results"]]


@pytest.mark.asyncio
async def test_read_projects_pagination_total_counts_all_matches(
    client, db, auth_user, project_info
):
    """The paginated total reflects every match, not just the page."""
    created = []
    for index in range(3):
        info = project_info.model_copy(
            update={"name": f"{project_info.name}_PAGE_{index}"}
        )
        created.append(
            str(await project_schemas.DbProject.create(db, info, auth_user.id))
        )
    await db.commit()

    response = await client.get(
        "/api/projects/",
        params={"search": "_PAGE_", "results_per_page": 2, "page": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body["results"]) == 2
    assert body["pagination"]["total"] == len(created)


@pytest.mark.asyncio
async def test_read_projects_total_survives_an_out_of_range_page(
    client, db, auth_user, project_info
):
    """A page past the last result still reports the real total."""
    created = []
    for index in range(3):
        info = project_info.model_copy(
            update={"name": f"{project_info.name}_OOR_{index}"}
        )
        created.append(
            str(await project_schemas.DbProject.create(db, info, auth_user.id))
        )
    await db.commit()

    response = await client.get(
        "/api/projects/",
        params={"search": "_OOR_", "results_per_page": 2, "page": 99},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["results"] == []
    assert body["pagination"]["total"] == len(created)


@pytest.mark.asyncio
async def test_read_projects_total_is_zero_when_nothing_matches(client):
    """A filter that matches nothing reports a zero total, not a stale one."""
    response = await client.get(
        "/api/projects/", params={"search": "NO_SUCH_PROJECT_NAME_EXISTS"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["results"] == []
    assert body["pagination"]["total"] == 0


@pytest.mark.asyncio
async def test_read_project(client, create_test_project):
    """Test reading a single project."""
    project_id = create_test_project
    response = await client.get(f"/api/projects/{project_id}")
    assert response.status_code == 200
    assert response.json()["id"] == project_id


@pytest.mark.asyncio
async def test_read_project_by_slug(client, db, create_test_project):
    """Project detail endpoint should accept the stored slug."""
    project = await project_schemas.DbProject.one(db, create_test_project)

    response = await client.get(f"/api/projects/{project.slug}")

    assert response.status_code == 200
    assert response.json()["id"] == create_test_project


@pytest.mark.asyncio
async def test_project_slug_uses_name_without_timestamp():
    """New project slugs should be clean slugified names."""
    project = project_schemas.ProjectIn(
        name="My Project",
        description="",
        outline={
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [-69.49779538720068, 18.629654277305633],
                                [-69.48497355306813, 18.616997544638636],
                                [-69.54053483430786, 18.608390428368665],
                                [-69.5410690773959, 18.614466085056165],
                                [-69.49779538720068, 18.629654277305633],
                            ]
                        ],
                    },
                }
            ],
        },
        final_output=["ORTHOPHOTO_2D"],
    )

    assert project.slug == "my-project"


def test_project_info_serializes_project_planning_metadata(monkeypatch):
    """Project detail response model should preserve creation and planning fields."""
    monkeypatch.setattr(
        project_schemas, "maybe_presign_s3_key", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        project_schemas, "check_file_exists", lambda *_args, **_kwargs: False
    )

    project = project_schemas.ProjectInfo(
        id=uuid.uuid4(),
        name="Planning Metadata",
        description="",
        requires_approval_from_manager_for_locking=False,
        outline=None,
        author_id="101039844375937810000",
        created_at=datetime(2026, 5, 7, tzinfo=timezone.utc),
        final_output=["ORTHOPHOTO_2D", "DIGITAL_TERRAIN_MODEL"],
        gsd_cm_px=2.5,
        altitude_from_ground=74.25,
        task_split_dimension=400,
    )

    data = project.model_dump(mode="json")

    assert data["created_at"] == "2026-05-07T00:00:00Z"
    assert data["final_output"] == ["ORTHOPHOTO_2D", "DIGITAL_TERRAIN_MODEL"]
    assert data["gsd_cm_px"] == 2.5
    assert data["altitude_from_ground"] == 74.25
    assert data["task_split_dimension"] == 400


def _project_info_with_oam(monkeypatch, **overrides):
    monkeypatch.setattr(
        project_schemas, "maybe_presign_s3_key", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        project_schemas, "check_file_exists", lambda *_args, **_kwargs: False
    )
    return project_schemas.ProjectInfo(
        id=uuid.uuid4(),
        name="OAM Link",
        outline=None,
        author_id="101039844375937810000",
        created_at=datetime(2026, 5, 7, tzinfo=timezone.utc),
        **overrides,
    )


def test_project_info_exposes_oam_link_for_published_item(monkeypatch):
    """Anyone viewing a published project gets the OAM catalogue link."""
    project = _project_info_with_oam(
        monkeypatch, oam_upload_status="UPLOADED", oam_item_id="abc123"
    )

    assert project.oam_browser_url == oam.item_links("abc123").browser_url
    assert project.model_dump(mode="json")["oam_browser_url"].endswith("/abc123")


def test_project_info_has_no_oam_link_without_item(monkeypatch):
    project = _project_info_with_oam(monkeypatch, oam_upload_status="UPLOADING")

    assert project.oam_browser_url is None


@pytest.mark.asyncio
async def test_read_project_includes_has_gcp_flag(
    client, create_test_project, monkeypatch
):
    project_id = create_test_project
    monkeypatch.setattr(project_schemas, "check_file_exists", lambda *_args: True)

    response = await client.get(f"/api/projects/{project_id}")

    assert response.status_code == 200
    assert response.json()["has_gcp"] is True


@pytest.mark.asyncio
async def test_read_project_includes_project_planning_metadata(
    client, create_test_project
):
    project_id = create_test_project

    response = await client.get(f"/api/projects/{project_id}")

    assert response.status_code == 200
    data = response.json()
    assert data["created_at"]
    assert data["final_output"] == ["ORTHOPHOTO_2D"]
    assert data["gsd_cm_px"] == 1
    assert data["altitude_from_ground"] is None
    assert data["task_split_dimension"] == 400


@pytest.mark.asyncio
async def test_head_project_odm_assets_returns_available(app, monkeypatch):
    project_id = uuid.uuid4()
    s3_object = SimpleNamespace(
        object_name=f"projects/{project_id}/odm/odm_orthophoto/odm_orthophoto.tif",
        size=project_routes.MIN_ARCHIVABLE_BYTES,
        is_dir=False,
        last_modified=datetime.now(timezone.utc),
    )

    class FakeS3Client:
        def list_objects(self, bucket_name, prefix, recursive=False):
            assert recursive is True
            assert prefix == f"projects/{project_id}/odm/"
            return (obj for obj in [s3_object] if obj.object_name.startswith(prefix))

        def stat_object(self, bucket_name, object_name):
            return SimpleNamespace(metadata={})

    monkeypatch.setattr(project_routes, "s3_client", lambda: FakeS3Client())
    app.dependency_overrides[project_deps.get_project_by_id] = lambda: SimpleNamespace(
        id=project_id
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            response = await test_client.head(f"/api/projects/odm/export/{project_id}/")
    finally:
        app.dependency_overrides.pop(project_deps.get_project_by_id, None)

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-type"].startswith("application/zip")
    assert (
        response.headers["content-disposition"]
        == f"attachment; filename=odm_assets_{project_id}.zip"
    )


@pytest.mark.asyncio
async def test_head_project_odm_assets_returns_404_when_missing(app, monkeypatch):
    project_id = uuid.uuid4()

    class FakeS3Client:
        def list_objects(self, bucket_name, prefix, recursive=False):
            return iter(())

    monkeypatch.setattr(project_routes, "s3_client", lambda: FakeS3Client())
    app.dependency_overrides[project_deps.get_project_by_id] = lambda: SimpleNamespace(
        id=project_id
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            response = await test_client.head(f"/api/projects/odm/export/{project_id}/")
    finally:
        app.dependency_overrides.pop(project_deps.get_project_by_id, None)

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_project_odm_assets_zip_skips_undistorted_images(app, monkeypatch):
    project_id = uuid.uuid4()
    prefix = f"projects/{project_id}/odm/"
    objects = [
        SimpleNamespace(
            object_name=f"{prefix}odm_orthophoto/odm_orthophoto.tif",
            size=project_routes.MIN_ARCHIVABLE_BYTES,
            is_dir=False,
            last_modified=datetime.now(timezone.utc),
        ),
        SimpleNamespace(
            object_name=f"{prefix}opensfm/undistorted/images/a.JPG.tif",
            size=project_routes.MIN_ARCHIVABLE_BYTES,
            is_dir=False,
            last_modified=datetime.now(timezone.utc),
        ),
    ]

    class FakeS3Client:
        def list_objects(self, bucket_name, prefix, recursive=False):
            return iter(objects)

        def stat_object(self, bucket_name, object_name):
            return SimpleNamespace(metadata={})

        def get_object(self, bucket_name, object_name):
            assert "undistorted" not in object_name
            chunks = iter([b"tif", b""])
            return SimpleNamespace(
                read=lambda size: next(chunks),
                close=lambda: None,
                release_conn=lambda: None,
            )

    monkeypatch.setattr(project_routes, "s3_client", lambda: FakeS3Client())
    app.dependency_overrides[project_deps.get_project_by_id] = lambda: SimpleNamespace(
        id=project_id
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            response = await test_client.get(f"/api/projects/odm/export/{project_id}/")
    finally:
        app.dependency_overrides.pop(project_deps.get_project_by_id, None)

    assert response.status_code == 200
    with zipfile.ZipFile(BytesIO(response.content)) as zf:
        assert zf.namelist() == ["odm_orthophoto/odm_orthophoto.tif"]


@pytest.mark.asyncio
async def test_head_project_odm_assets_reports_archived_imagery(app, monkeypatch):
    project_id = uuid.uuid4()
    # Small files never archive, so the check must look past them.
    small_readable = SimpleNamespace(
        object_name=f"projects/{project_id}/odm/cameras.json", size=1024, is_dir=False
    )
    large_archived = SimpleNamespace(
        object_name=f"projects/{project_id}/odm/odm_georeferencing/model.laz",
        size=project_routes.MIN_ARCHIVABLE_BYTES,
        is_dir=False,
    )

    class FakeS3Client:
        def list_objects(self, bucket_name, prefix, recursive=False):
            return iter([small_readable, large_archived])

        def stat_object(self, bucket_name, object_name):
            assert object_name == large_archived.object_name
            return SimpleNamespace(metadata={"x-amz-archive-status": "ARCHIVE_ACCESS"})

    monkeypatch.setattr(project_routes, "s3_client", lambda: FakeS3Client())
    app.dependency_overrides[project_deps.get_project_by_id] = lambda: SimpleNamespace(
        id=project_id
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            response = await test_client.get(f"/api/projects/odm/export/{project_id}/")
    finally:
        app.dependency_overrides.pop(project_deps.get_project_by_id, None)

    assert response.status_code == 403
    assert response.json()["detail"] == project_routes.ARCHIVED_IMAGERY_DETAIL


@pytest.mark.asyncio
async def test_task_orthophoto_export_reports_archived_imagery(app, monkeypatch):
    project_id = uuid.uuid4()
    task_id = uuid.uuid4()

    class FakeS3Client:
        def stat_object(self, bucket_name, object_name):
            assert object_name == (
                f"projects/{project_id}/{task_id}/odm/odm_orthophoto/odm_orthophoto.tif"
            )
            return SimpleNamespace(metadata={"x-amz-archive-status": "ARCHIVE_ACCESS"})

        def get_object(self, bucket_name, object_name):
            raise AssertionError("archived objects must not be streamed")

    monkeypatch.setattr(project_routes, "s3_client", lambda: FakeS3Client())
    app.dependency_overrides[project_deps.get_project_by_id] = lambda: SimpleNamespace(
        id=project_id
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            response = await test_client.get(
                f"/api/projects/odm/export/{project_id}/{task_id}/orthophoto/"
            )
    finally:
        app.dependency_overrides.pop(project_deps.get_project_by_id, None)

    assert response.status_code == 403
    assert response.json()["detail"] == project_routes.ARCHIVED_IMAGERY_DETAIL


@pytest.mark.asyncio
async def test_read_project_centroids(client):
    """Test reading project centroids."""
    response = await client.get("/api/projects/centroids")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


@pytest.mark.asyncio
async def test_create_terrain_follow_project_succeeds_when_redis_unavailable(
    client, project_info, monkeypatch
):
    project_info.is_terrain_follow = True
    project_info_json = json.dumps(project_info.model_dump())

    async def fake_get_redis_pool():
        raise HTTPException(status_code=500, detail="Background worker unavailable")

    monkeypatch.setattr(project_routes, "get_redis_pool", fake_get_redis_pool)

    response = await client.post(
        "/api/projects/",
        files={"project_info": (None, project_info_json, "application/json")},
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_preview_split_by_square_returns_422_for_invalid_geometry(
    client, monkeypatch
):
    async def fake_preview_split_by_square(_boundary, _meters):
        raise HTTPException(
            status_code=422,
            detail="Invalid geometry for split preview. Please fix AOI or no-fly zone geometry and retry.",
        )

    monkeypatch.setattr(
        project_logic,
        "preview_split_by_square",
        fake_preview_split_by_square,
    )

    valid_featcol = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [85.319, 27.705],
                                [85.320, 27.705],
                                [85.320, 27.706],
                                [85.319, 27.706],
                                [85.319, 27.705],
                            ]
                        ],
                    },
                }
            ],
        }
    ).encode("utf-8")

    response = await client.post(
        "/api/projects/preview-split-by-square/",
        files={
            "project_geojson": (
                "aoi.geojson",
                BytesIO(valid_featcol),
                "application/geo+json",
            )
        },
        data={"dimension": 100},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Invalid geometry for split preview. Please fix AOI or no-fly zone geometry and retry."
    )


@pytest.mark.asyncio
async def test_preview_split_multi_feature(client):
    """Uploading a multi-feature FeatureCollection should not error.

    Regression test for #735 - FeatureCollections exported by QGIS
    contain multiple features and previously only the first was used.
    """
    multi_featcol = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [85.319, 27.705],
                                [85.320, 27.705],
                                [85.320, 27.706],
                                [85.319, 27.706],
                                [85.319, 27.705],
                            ]
                        ],
                    },
                },
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [85.320, 27.705],
                                [85.321, 27.705],
                                [85.321, 27.706],
                                [85.320, 27.706],
                                [85.320, 27.705],
                            ]
                        ],
                    },
                },
            ],
        }
    ).encode("utf-8")

    files = {
        "project_geojson": (
            "aoi.geojson",
            BytesIO(multi_featcol),
            "application/geo+json",
        ),
    }
    response = await client.post(
        "/api/projects/preview-split-by-square/",
        files=files,
        data={"dimension": 100},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert len(body["features"]) > 0


@pytest.mark.asyncio
async def test_normalize_aoi_merges_multi_feature_upload(client):
    """Multipart AOIs should be merged when requested."""
    multi_featcol = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [85.319, 27.705],
                                [85.320, 27.705],
                                [85.320, 27.706],
                                [85.319, 27.706],
                                [85.319, 27.705],
                            ]
                        ],
                    },
                },
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [85.320, 27.705],
                                [85.321, 27.705],
                                [85.321, 27.706],
                                [85.320, 27.706],
                                [85.320, 27.705],
                            ]
                        ],
                    },
                },
            ],
        }
    ).encode("utf-8")

    files = {
        "project_geojson": (
            "aoi.geojson",
            BytesIO(multi_featcol),
            "application/geo+json",
        ),
    }
    response = await client.post(
        "/api/projects/normalize-aoi/", files=files, data={"merge": "true"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert len(body["features"]) == 1
    assert body["features"][0]["geometry"]["type"] == "Polygon"


@pytest.mark.asyncio
async def test_normalize_aoi_splits_disjoint_multipolygon(client):
    """Disjoint areas stay separate, unless a merge is requested."""
    multipolygon = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": [
                            [
                                [
                                    [85.319, 27.705],
                                    [85.320, 27.705],
                                    [85.320, 27.706],
                                    [85.319, 27.706],
                                    [85.319, 27.705],
                                ]
                            ],
                            [
                                [
                                    [85.321, 27.705],
                                    [85.322, 27.705],
                                    [85.322, 27.706],
                                    [85.321, 27.706],
                                    [85.321, 27.705],
                                ]
                            ],
                        ],
                    },
                }
            ],
        }
    ).encode("utf-8")

    files = {
        "project_geojson": (
            "aoi.geojson",
            BytesIO(multipolygon),
            "application/geo+json",
        ),
    }
    response = await client.post("/api/projects/normalize-aoi/", files=files)

    assert response.status_code == 200
    body = response.json()
    assert [f["geometry"]["type"] for f in body["features"]] == ["Polygon", "Polygon"]

    files["project_geojson"] = ("aoi.geojson", BytesIO(multipolygon))
    response = await client.post(
        "/api/projects/normalize-aoi/", files=files, data={"merge": "true"}
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body["features"]) == 1
    assert body["features"][0]["geometry"]["type"] == "Polygon"


@pytest.mark.asyncio
async def test_normalize_aoi_drops_holes(client):
    """Holes are dropped, as no-fly zones are uploaded separately."""
    polygon_with_hole = json.dumps(
        {
            "type": "Polygon",
            "coordinates": [
                [[85.0, 27.0], [85.1, 27.0], [85.1, 27.1], [85.0, 27.1], [85.0, 27.0]],
                [
                    [85.04, 27.04],
                    [85.06, 27.04],
                    [85.06, 27.06],
                    [85.04, 27.06],
                    [85.04, 27.04],
                ],
            ],
        }
    ).encode("utf-8")

    response = await client.post(
        "/api/projects/normalize-aoi/",
        files={"project_geojson": ("aoi.geojson", BytesIO(polygon_with_hole))},
    )

    assert response.status_code == 200
    assert len(response.json()["features"][0]["geometry"]["coordinates"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "detail"),
    [
        (b'{"type": "Feature", "broken', "The file could not be read as GeoJSON."),
        (b"not geojson", "The file could not be read as GeoJSON."),
        (
            json.dumps(
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {"type": "Point", "coordinates": [85.0, 27.0]},
                }
            ).encode("utf-8"),
            "No Polygon geometries found in the AOI.",
        ),
    ],
)
async def test_normalize_aoi_returns_friendly_errors(client, content, detail):
    """Unusable uploads explain the problem, without internal details."""
    response = await client.post(
        "/api/projects/normalize-aoi/",
        files={"project_geojson": ("aoi.geojson", BytesIO(content))},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == detail


@pytest.mark.asyncio
async def test_create_project_keeps_disjoint_outline(db, auth_user, project_info):
    """A project stores every disjoint area of its outline."""
    square = [[0, 0], [0.01, 0], [0.01, 0.01], [0, 0.01], [0, 0]]
    far_square = [[x + 1, y + 1] for x, y in square]
    project_info.outline = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {},
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [[square], [far_square]],
                },
            }
        ],
    }

    project_id = await project_schemas.DbProject.create(db, project_info, auth_user.id)

    async with db.cursor() as cur:
        await cur.execute(
            "SELECT ST_NumGeometries(outline) FROM projects WHERE id = %s",
            (project_id,),
        )
        assert (await cur.fetchone())[0] == 2


@pytest.mark.asyncio
async def test_create_project_returns_no_fly_zones(client, db, auth_user, project_info):
    """Drawn no-fly zones are stored and returned for the project maps."""
    square = [[0, 0], [0.01, 0], [0.01, 0.01], [0, 0.01], [0, 0]]
    far_square = [[x + 1, y + 1] for x, y in square]
    no_fly_zones = {
        "type": "FeatureCollection",
        "features": [
            {
                "id": "drawn-zone",
                "type": "Feature",
                "properties": {},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
            for ring in (square, far_square)
        ],
    }
    # Revalidate, as the merge of zones only runs when ProjectIn is parsed
    project = project_schemas.ProjectIn.model_validate(
        {**project_info.model_dump(), "no_fly_zones": no_fly_zones}
    )

    project_id = await project_schemas.DbProject.create(db, project, auth_user.id)

    response = await client.get(f"/api/projects/{project_id}")
    assert response.status_code == 200
    geometry = response.json()["no_fly_zones"]["geometry"]
    assert geometry["type"] == "MultiPolygon"
    assert len(geometry["coordinates"]) == 2


async def _insert_classification_test_task(
    db, *, project_id: str, task_index: int = 1
) -> str:
    task_id = str(uuid.uuid4())
    outline = json.dumps(
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [-69.49779538720068, 18.629654277305633],
                    [-69.48497355306813, 18.616997544638636],
                    [-69.54053483430786, 18.608390428368665],
                    [-69.5410690773959, 18.614466085056165],
                    [-69.49779538720068, 18.629654277305633],
                ]
            ],
        }
    )

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO tasks (
                id,
                project_id,
                project_task_index,
                outline
            )
            VALUES (
                %s,
                %s,
                %s,
                ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)
            )
            """,
            (task_id, project_id, task_index, outline),
        )

    await db.commit()
    return task_id


async def _insert_classification_test_image(
    db,
    *,
    project_id: str,
    uploaded_by: str,
    status: str,
    task_id: str | None = None,
    s3_key: str | None = None,
) -> str:
    image_id = str(uuid.uuid4())

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO project_images (
                id,
                project_id,
                filename,
                s3_key,
                hash_md5,
                batch_id,
                status,
                uploaded_by,
                task_id
            )
            VALUES (
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s
            )
            """,
            (
                image_id,
                project_id,
                f"{status}.jpg",
                s3_key or f"projects/{project_id}/{image_id}.jpg",
                uuid.uuid4().hex,
                str(uuid.uuid4()),
                status,
                uploaded_by,
                task_id,
            ),
        )

    await db.commit()
    return image_id


async def _insert_task_state(
    db,
    *,
    project_id: str,
    task_id: str,
    user_id: str,
    state: State,
    comment: str = "Test state",
) -> None:
    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO task_events (
                event_id, project_id, task_id, user_id, state, comment, updated_at, created_at
            )
            VALUES (
                gen_random_uuid(), %s, %s, %s, %s, %s, NOW(), NOW()
            )
            """,
            (project_id, task_id, user_id, state.name, comment),
        )
    await db.commit()


async def _get_latest_task_state(db, *, project_id: str, task_id: str) -> str | None:
    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT state::text
            FROM task_events
            WHERE project_id = %s AND task_id = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (project_id, task_id),
        )
        row = await cur.fetchone()
    return row[0] if row else None


@pytest.mark.asyncio
async def test_reconcile_assets_finishes_started_task_when_ortho_exists(
    client, db, auth_user, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=State.IMAGE_PROCESSING_STARTED,
    )

    seen_keys = []

    def fake_get_object_metadata(bucket_name, object_name):
        seen_keys.append((bucket_name, object_name))
        return SimpleNamespace(metadata={})

    monkeypatch.setattr(project_logic, "get_object_metadata", fake_get_object_metadata)

    response = await client.post(f"/api/projects/assets/{project_id}/reconcile")

    assert response.status_code == 200
    body = response.json()
    assert body["checked"] == 1
    assert body["reconciled"] == 1
    assert body["task_ids"] == [task_id]
    # Endpoint also returns the refreshed assets_info payload so the
    # client doesn't have to fire a follow-up GET.
    assert isinstance(body["assets"], list)
    assert seen_keys[0][1] == (
        f"projects/{project_id}/{task_id}/odm/odm_orthophoto/odm_orthophoto.tif"
    )
    assert (
        await _get_latest_task_state(db, project_id=project_id, task_id=task_id)
        == State.IMAGE_PROCESSING_FINISHED.name
    )

    async with db.cursor() as cur:
        await cur.execute("SELECT assets_url FROM tasks WHERE id = %s", (task_id,))
        row = await cur.fetchone()
    assert row[0] == f"projects/{project_id}/{task_id}/odm/"


@pytest.mark.asyncio
async def test_reconcile_assets_leaves_started_task_when_ortho_missing(
    client, db, auth_user, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    await _insert_task_state(
        db,
        project_id=project_id,
        task_id=task_id,
        user_id=auth_user.id,
        state=State.IMAGE_PROCESSING_STARTED,
    )

    def fake_get_object_metadata(bucket_name, object_name):
        raise S3Error(
            "NoSuchKey",
            "Object does not exist",
            object_name,
            "request-id",
            "host-id",
            None,
            bucket_name=bucket_name,
            object_name=object_name,
        )

    monkeypatch.setattr(project_logic, "get_object_metadata", fake_get_object_metadata)

    response = await client.post(f"/api/projects/assets/{project_id}/reconcile")

    assert response.status_code == 200
    body = response.json()
    assert body["checked"] == 1
    assert body["reconciled"] == 0
    assert body["task_ids"] == []
    assert isinstance(body["assets"], list)
    assert (
        await _get_latest_task_state(db, project_id=project_id, task_id=task_id)
        == State.IMAGE_PROCESSING_STARTED.name
    )


@pytest.mark.asyncio
async def test_assign_task_accepts_unmatched_image(
    client, db, auth_user, create_test_project
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    image_id = await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="unmatched",
    )

    response = await client.post(
        f"/api/projects/{project_id}/images/{image_id}/assign-task/",
        json={"task_id": task_id},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "assigned"
    assert response.json()["task_id"] == task_id


@pytest.mark.asyncio
async def test_assign_task_rejects_non_unmatched_image(
    client, db, auth_user, create_test_project
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    image_id = await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="rejected",
    )

    response = await client.post(
        f"/api/projects/{project_id}/images/{image_id}/assign-task/",
        json={"task_id": task_id},
    )

    assert response.status_code == 400
    assert (
        response.json()["detail"]
        == "Only unmatched images can be manually assigned to a task"
    )


@pytest.mark.asyncio
async def test_process_imagery_blocks_while_task_images_transfer(
    client, db, auth_user, create_test_project
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)

    await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="assigned",
        task_id=task_id,
        s3_key=f"projects/{project_id}/user-uploads/{uuid.uuid4()}.jpg",
    )

    response = await client.post(
        f"/api/projects/process_imagery/{project_id}/{task_id}/"
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Imagery for this task is still being transferred. "
        "Please wait and retry processing."
    )


@pytest.mark.asyncio
async def test_process_imagery_enqueues_when_transfer_complete(
    client, app, db, auth_user, create_test_project
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)

    await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="assigned",
        task_id=task_id,
        s3_key=f"projects/{project_id}/{task_id}/images/{uuid.uuid4()}.jpg",
    )

    class FakeJob:
        job_id = "job-process-single"

    class FakeRedis:
        def __init__(self):
            self.jobs = []

        async def enqueue_job(self, *args, **kwargs):
            self.jobs.append((args, kwargs))
            return FakeJob()

    fake_redis = FakeRedis()
    app.dependency_overrides[get_redis_pool] = lambda: fake_redis

    response = await client.post(
        f"/api/projects/process_imagery/{project_id}/{task_id}/"
    )

    assert response.status_code == 200
    assert response.json() == {
        "message": "Processing started",
        "job_id": "job-process-single",
    }
    assert fake_redis.jobs == [
        (
            (
                "process_drone_images",
                uuid.UUID(project_id),
                uuid.UUID(task_id),
                auth_user.id,
                None,
                # No flight conditions for RGB projects.
                None,
            ),
            {"_queue_name": "default_queue"},
        )
    ]


@pytest.mark.asyncio
async def test_process_all_imagery_rejects_project_over_image_limit(
    client, app, db, auth_user, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    monkeypatch.setattr(project_routes.settings, "ODM_MAX_IMAGES", 1)

    for _ in range(2):
        await _insert_classification_test_image(
            db,
            project_id=project_id,
            uploaded_by=auth_user.id,
            status="assigned",
            task_id=task_id,
            s3_key=f"projects/{project_id}/{task_id}/images/{uuid.uuid4()}.jpg",
        )

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO task_events (
                event_id, project_id, task_id, user_id, state, comment, updated_at, created_at
            )
            VALUES (
                gen_random_uuid(), %s, %s, %s, %s, %s, NOW(), NOW()
            )
            """,
            (
                project_id,
                task_id,
                auth_user.id,
                "READY_FOR_PROCESSING",
                "Ready",
            ),
        )
    await db.commit()

    class FakeRedis:
        async def enqueue_job(self, *args, **kwargs):
            pytest.fail("Over-limit project must not be enqueued")

    app.dependency_overrides[get_redis_pool] = lambda: FakeRedis()

    response = await client.post(f"/api/projects/process_all_imagery/{project_id}/")

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "This project has 2 images, above the processing limit of 1. "
        "Process individual tasks instead, or request support at "
        "https://roadmap.hotosm.org/#tech-request."
    )

    async with db.cursor() as cur:
        await cur.execute(
            "SELECT image_processing_status FROM projects WHERE id = %s",
            (project_id,),
        )
        status = (await cur.fetchone())[0]
    assert status != "PROCESSING"


async def _make_thermal(db, project_id):
    async with db.cursor() as cur:
        await cur.execute(
            "UPDATE projects SET final_output = ARRAY['THERMAL_ORTHOPHOTO']::finaloutput[] "
            "WHERE id = %s",
            (project_id,),
        )
    await db.commit()


class _RecordingRedis:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, *args, **kwargs):
        self.jobs.append(args)
        return SimpleNamespace(job_id="job-1")


@pytest.mark.asyncio
async def test_process_thermal_task_requires_flight_conditions(
    client, app, db, create_test_project
):
    project_id = create_test_project
    await _make_thermal(db, project_id)
    redis = _RecordingRedis()
    app.dependency_overrides[get_redis_pool] = lambda: redis
    url = f"/api/projects/process_imagery/{project_id}/{uuid.uuid4()}/"

    missing = await client.post(url)
    submitted = await client.post(url, json={"air_temp_c": 24.5})

    assert missing.status_code == 422
    assert submitted.status_code == 200
    assert redis.jobs[0][-1] == {
        "air_temp_c": 24.5,
        "humidity_pct": None,
        "reflected_temp_c": None,
    }


@pytest.mark.asyncio
async def test_process_thermal_task_forbidden_for_other_users(
    client, app, db, create_test_project
):
    project_id = create_test_project
    await _make_thermal(db, project_id)
    redis = _RecordingRedis()
    app.dependency_overrides[get_redis_pool] = lambda: redis
    app.dependency_overrides[login_required] = lambda: AuthUser(
        id="999000111222333444",
        email="someone.else@hotosm.org",
        name="someone else",
        profile_img="",
        role=UserRole.DRONE_PILOT.name,
        is_superuser=False,
    )

    response = await client.post(
        f"/api/projects/process_imagery/{project_id}/{uuid.uuid4()}/",
        json={"air_temp_c": 24.5},
    )

    assert response.status_code == 403
    assert redis.jobs == []


@pytest.mark.asyncio
async def test_process_all_imagery_rejects_thermal_project(
    client, app, db, create_test_project
):
    project_id = create_test_project
    await _make_thermal(db, project_id)

    class FakeRedis:
        async def enqueue_job(self, *args, **kwargs):
            pytest.fail("Thermal project must not be enqueued")

    app.dependency_overrides[get_redis_pool] = lambda: FakeRedis()

    response = await client.post(f"/api/projects/process_all_imagery/{project_id}/")

    assert response.status_code == 422
    assert "task by task" in response.json()["detail"]


@pytest.mark.asyncio
async def test_process_all_imagery_allows_project_at_image_limit(
    client, app, db, auth_user, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)
    monkeypatch.setattr(project_routes.settings, "ODM_MAX_IMAGES", 1)

    await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="assigned",
        task_id=task_id,
        s3_key=f"projects/{project_id}/{task_id}/images/{uuid.uuid4()}.jpg",
    )

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO task_events (
                event_id, project_id, task_id, user_id, state, comment, updated_at, created_at
            )
            VALUES (
                gen_random_uuid(), %s, %s, %s, %s, %s, NOW(), NOW()
            )
            """,
            (
                project_id,
                task_id,
                auth_user.id,
                "READY_FOR_PROCESSING",
                "Ready",
            ),
        )
    await db.commit()

    class FakeJob:
        job_id = "job-at-limit"

    class FakeRedis:
        async def enqueue_job(self, *args, **kwargs):
            return FakeJob()

    app.dependency_overrides[get_redis_pool] = lambda: FakeRedis()

    response = await client.post(f"/api/projects/process_all_imagery/{project_id}/")

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_process_all_imagery_blocks_when_all_ready_tasks_transferring(
    client, db, auth_user, create_test_project
):
    project_id = create_test_project
    task_id = await _insert_classification_test_task(db, project_id=project_id)

    await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="assigned",
        task_id=task_id,
        s3_key=f"projects/{project_id}/user-uploads/{uuid.uuid4()}.jpg",
    )

    async with db.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO task_events (
                event_id, project_id, task_id, user_id, state, comment, updated_at, created_at
            )
            VALUES (
                gen_random_uuid(), %s, %s, %s, %s, %s, NOW(), NOW()
            )
            """,
            (
                project_id,
                task_id,
                auth_user.id,
                "READY_FOR_PROCESSING",
                "Ready",
            ),
        )
    await db.commit()

    response = await client.post(f"/api/projects/process_all_imagery/{project_id}/")

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Imagery for some tasks is still being transferred. "
        "Please wait and retry processing."
    )


@pytest.mark.asyncio
async def test_process_all_imagery_blocks_when_ready_tasks_are_mixed_transfer_state(
    client, app, db, auth_user, create_test_project
):
    project_id = create_test_project
    task_a = await _insert_classification_test_task(
        db, project_id=project_id, task_index=1
    )
    task_b = await _insert_classification_test_task(
        db, project_id=project_id, task_index=2
    )

    await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="assigned",
        task_id=task_a,
        s3_key=f"projects/{project_id}/{task_a}/images/{uuid.uuid4()}.jpg",
    )
    await _insert_classification_test_image(
        db,
        project_id=project_id,
        uploaded_by=auth_user.id,
        status="assigned",
        task_id=task_b,
        s3_key=f"projects/{project_id}/user-uploads/{uuid.uuid4()}.jpg",
    )

    async with db.cursor() as cur:
        for task_id in (task_a, task_b):
            await cur.execute(
                """
                INSERT INTO task_events (
                    event_id, project_id, task_id, user_id, state, comment, updated_at, created_at
                )
                VALUES (
                    gen_random_uuid(), %s, %s, %s, %s, %s, NOW(), NOW()
                )
                """,
                (
                    project_id,
                    task_id,
                    auth_user.id,
                    "READY_FOR_PROCESSING",
                    "Ready",
                ),
            )
    await db.commit()

    class FakeRedis:
        def __init__(self):
            self.jobs = []

        async def enqueue_job(self, *args, **kwargs):
            self.jobs.append((args, kwargs))

    fake_redis = FakeRedis()
    app.dependency_overrides[get_redis_pool] = lambda: fake_redis

    response = await client.post(f"/api/projects/process_all_imagery/{project_id}/")

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Imagery for some tasks is still being transferred. "
        "Please wait and retry processing."
    )
    assert fake_redis.jobs == []


if __name__ == "__main__":
    """Main func if file invoked directly."""
    pytest.main()


@pytest.mark.asyncio
@pytest.mark.parametrize("dimension", [49, 501, 1000])
async def test_preview_split_by_square_rejects_out_of_range_dimension(
    client, dimension
):
    """Squares over 500m need more than one flight, which breaks processing."""
    aoi = json.dumps(
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [85.319, 27.705],
                    [85.320, 27.705],
                    [85.320, 27.706],
                    [85.319, 27.706],
                    [85.319, 27.705],
                ]
            ],
        }
    ).encode("utf-8")

    response = await client.post(
        "/api/projects/preview-split-by-square/",
        files={"project_geojson": ("aoi.geojson", BytesIO(aoi), "application/json")},
        data={"dimension": dimension},
    )

    assert response.status_code == 422
