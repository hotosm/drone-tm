import json
import tempfile
import uuid

import pytest
from app.waypoints import flightplan_output, waypoint_routes
from fastapi import HTTPException


async def _setup_terrain_follow_task(db, project_id: str) -> str:
    task_id = str(uuid.uuid4())
    outline = {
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

    async with db.cursor() as cur:
        await cur.execute(
            """
            UPDATE projects
            SET is_terrain_follow = TRUE
            WHERE id = %s
            """,
            (project_id,),
        )
        await cur.execute(
            """
            INSERT INTO tasks (id, project_id, outline, project_task_index)
            VALUES (%s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), %s)
            """,
            (task_id, project_id, json.dumps(outline), 1),
        )
    await db.commit()
    return task_id


@pytest.mark.asyncio
async def test_terrain_follow_missing_dem_returns_409(
    client, db, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _setup_terrain_follow_task(db, project_id)

    monkeypatch.setattr(waypoint_routes, "check_file_exists", lambda *args: False)

    response = await client.post(
        f"/api/waypoint/task/{task_id}/?project_id={project_id}&download=true"
    )

    assert response.status_code == 409
    payload = response.json()
    assert payload["detail"]["code"] == "MISSING_TERRAIN_DEM"


@pytest.mark.asyncio
async def test_terrain_follow_missing_dem_can_override(
    client, db, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _setup_terrain_follow_task(db, project_id)

    monkeypatch.setattr(waypoint_routes, "check_file_exists", lambda *args: False)

    captured = {}

    def fake_build_placemarks(**kwargs):
        captured["dem"] = kwargs.get("dem")
        return {"type": "FeatureCollection", "features": []}, {
            "rotation_angle": 0,
            "battery_warning": False,
            "no_fly_return_warning": False,
            "estimated_flight_time_minutes": 0,
        }

    def fake_write_flightplan_file(_placemarks, _drone_type, outfile, _mode):
        output_path = f"{outfile}.kmz"
        with open(output_path, "wb") as output_file:
            output_file.write(b"dummy-kmz")
        return output_path

    monkeypatch.setattr(waypoint_routes, "build_placemarks", fake_build_placemarks)
    monkeypatch.setattr(
        waypoint_routes, "write_flightplan_file", fake_write_flightplan_file
    )

    response = await client.post(
        f"/api/waypoint/task/{task_id}/?project_id={project_id}&download=true&allow_missing_dem=true"
    )

    assert response.status_code == 200
    assert response.content == b"dummy-kmz"
    # Override path skips the DEM, so build_placemarks must receive dem=None
    assert captured["dem"] is None


@pytest.mark.asyncio
async def test_terrain_follow_dem_present_in_s3_downloads_before_generation(
    client, db, create_test_project, monkeypatch
):
    project_id = create_test_project
    task_id = await _setup_terrain_follow_task(db, project_id)

    monkeypatch.setattr(waypoint_routes, "check_file_exists", lambda *args: True)

    def fake_get_file_from_bucket(_bucket, _key, file_path):
        with open(file_path, "wb") as dem_file:
            dem_file.write(b"dem-bytes")

    monkeypatch.setattr(
        waypoint_routes, "get_file_from_bucket", fake_get_file_from_bucket
    )

    captured = {}

    def fake_build_placemarks(**kwargs):
        captured["dem"] = kwargs["dem"]
        return {"type": "FeatureCollection", "features": []}, {
            "rotation_angle": 0,
            "battery_warning": False,
            "no_fly_return_warning": False,
            "estimated_flight_time_minutes": 0,
        }

    def fake_write_flightplan_file(_placemarks, _drone_type, outfile, _mode):
        output_path = f"{outfile}.kmz"
        with open(output_path, "wb") as output_file:
            output_file.write(b"dummy-kmz")
        return output_path

    monkeypatch.setattr(waypoint_routes, "build_placemarks", fake_build_placemarks)
    monkeypatch.setattr(
        waypoint_routes, "write_flightplan_file", fake_write_flightplan_file
    )

    response = await client.post(
        f"/api/waypoint/task/{task_id}/?project_id={project_id}&download=true"
    )

    assert response.status_code == 200
    assert response.content == b"dummy-kmz"
    assert captured["dem"]


@pytest.mark.asyncio
async def test_terrain_follow_preview_passes_dem_to_placemarks(
    client, db, create_test_project, monkeypatch
):
    """The preview (download=false) path must apply terrain following too.

    Regression for the bug where the JSON preview returned constant-AGL
    waypoints because the DEM was downloaded but never passed to placemark
    generation.
    """
    project_id = create_test_project
    task_id = await _setup_terrain_follow_task(db, project_id)

    monkeypatch.setattr(waypoint_routes, "check_file_exists", lambda *args: True)

    def fake_get_file_from_bucket(_bucket, _key, file_path):
        with open(file_path, "wb") as dem_file:
            dem_file.write(b"dem-bytes")

    monkeypatch.setattr(
        waypoint_routes, "get_file_from_bucket", fake_get_file_from_bucket
    )

    captured = {}

    def fake_build_placemarks(**kwargs):
        captured["dem"] = kwargs["dem"]
        return {"type": "FeatureCollection", "features": []}, {
            "rotation_angle": 0,
            "battery_warning": False,
            "no_fly_return_warning": False,
            "estimated_flight_time_minutes": 0,
        }

    monkeypatch.setattr(waypoint_routes, "build_placemarks", fake_build_placemarks)

    response = await client.post(
        f"/api/waypoint/task/{task_id}/?project_id={project_id}&download=false"
    )

    assert response.status_code == 200
    assert captured["dem"], "preview path must receive the DEM file path"


def _unsupported_output_config(*_args, **_kwargs):
    # e.g. an output format without a download mapping
    raise HTTPException(status_code=400, detail="Unsupported output format")


@pytest.mark.asyncio
async def test_task_flightplan_download_cleans_up_when_response_fails(
    client, db, create_test_project, monkeypatch, tmp_path
):
    """The per-request temp dir must not outlive a failed download."""
    project_id = create_test_project
    task_id = await _setup_terrain_follow_task(db, project_id)

    monkeypatch.setattr(waypoint_routes, "check_file_exists", lambda *args: False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def fake_build_placemarks(**kwargs):
        return {"type": "FeatureCollection", "features": []}, {
            "rotation_angle": 0,
            "battery_warning": False,
            "no_fly_return_warning": False,
            "estimated_flight_time_minutes": 0,
        }

    def fake_write_flightplan_file(_placemarks, _drone_type, outfile, _mode):
        with open(outfile, "wb") as output_file:
            output_file.write(b"dummy-kmz")
        return outfile

    monkeypatch.setattr(waypoint_routes, "build_placemarks", fake_build_placemarks)
    monkeypatch.setattr(
        waypoint_routes, "write_flightplan_file", fake_write_flightplan_file
    )
    monkeypatch.setattr(
        flightplan_output,
        "get_flightplan_output_config",
        _unsupported_output_config,
    )

    response = await client.post(
        f"/api/waypoint/task/{task_id}/?project_id={project_id}&download=true&allow_missing_dem=true"
    )

    assert response.status_code == 400
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_standalone_flightplan_download_cleans_up_when_response_fails(
    client, monkeypatch, tmp_path
):
    """Neither the uploaded DEM nor the temp dir may outlive a failed download."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def fake_create_flightplan(**kwargs):
        with open(kwargs["outfile"], "wb") as output_file:
            output_file.write(b"dummy-kmz")
        return kwargs["outfile"]

    monkeypatch.setattr(waypoint_routes, "create_flightplan", fake_create_flightplan)
    monkeypatch.setattr(
        flightplan_output,
        "get_flightplan_output_config",
        _unsupported_output_config,
    )

    coordinates = [
        [-69.49779538720068, 18.629654277305633],
        [-69.48497355306813, 18.616997544638636],
        [-69.54053483430786, 18.608390428368665],
        [-69.5410690773959, 18.614466085056165],
        [-69.49779538720068, 18.629654277305633],
    ]
    project_geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {},
                "geometry": {"type": "Polygon", "coordinates": [coordinates]},
            }
        ],
    }
    take_off_point = {"longitude": coordinates[0][0], "latitude": coordinates[0][1]}

    response = await client.post(
        "/api/waypoint/",
        files={
            "project_geojson": (
                "project.geojson",
                json.dumps(project_geojson),
                "application/geo+json",
            ),
            "dem": ("dem.tif", b"dem-bytes", "image/tiff"),
        },
        data={
            "altitude": "100",
            "terrain_follow": "true",
            "take_off_point": json.dumps(take_off_point),
        },
    )

    assert response.status_code == 400
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_generate_kmz_passes_drone_type(client, monkeypatch):
    captured = {}

    def fake_create_wpml(_placemarks, outfile, drone_type):
        captured["drone_type"] = drone_type
        with open(outfile, "wb") as output_file:
            output_file.write(b"dummy-kmz")
        return outfile

    monkeypatch.setattr(waypoint_routes, "create_wpml", fake_create_wpml)

    placemarks = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [85.3, 27.7, 100]},
                "properties": {
                    "altitude": 100,
                    "gimbal_angle": "-90",
                    "heading": 0,
                    "index": 0,
                    "speed": 10,
                    "take_photo": True,
                },
            }
        ],
    }

    response = await client.post(
        f"/api/waypoint/{uuid.uuid4()}/generate-kmz/?drone_type=DJI_MAVIC_3T",
        json=placemarks,
    )

    assert response.status_code == 200
    assert captured["drone_type"] == waypoint_routes.DroneType.DJI_MAVIC_3T


@pytest.mark.asyncio
async def test_generate_kmz_rejects_drones_without_dji_flightplans(client):
    response = await client.post(
        f"/api/waypoint/{uuid.uuid4()}/generate-kmz/?drone_type=POTENSIC_ATOM_2",
        json={"type": "FeatureCollection", "features": []},
    )

    assert response.status_code == 400
