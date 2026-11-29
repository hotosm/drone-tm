import os
import tempfile
import uuid
import zipfile

import geojson
import pytest
from app.projects import classification_routes
from app.waypoints.flightplan_output import flightplan_download_response
from drone_flightplan.drone_type import DRONE_PARAMS, DroneType
from drone_flightplan.output.dji import create_wpml
from drone_flightplan.output.litchi import create_litchi_csv
from drone_flightplan.output.output_paths import resolve_output_path
from drone_flightplan.output.qgroundcontrol import create_qgroundcontrol_plan

WRITERS = [
    create_wpml,
    create_litchi_csv,
    create_qgroundcontrol_plan,
]


@pytest.fixture
def placemarks():
    """A minimal three waypoint mission, valid for every output format."""
    coordinates = [
        (20.306835, 51.4583672, 80),
        (20.307056, 51.4583026, 90),
        (20.3065566, 51.4583901, 80),
    ]
    return geojson.FeatureCollection(
        [
            geojson.Feature(
                geometry=geojson.Point(coordinate),
                properties={
                    "index": index,
                    "altitude": coordinate[2],
                    "elevation": 0,
                    "speed": 10.0,
                    "gimbal_angle": -90,
                    "heading": 0,
                    "take_photo": True,
                },
            )
            for index, coordinate in enumerate(coordinates)
        ]
    )


@pytest.fixture
def isolated_tmpdir(monkeypatch, tmp_path):
    """Point the tempfile module at an empty dir, so leftovers are visible."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("writer", WRITERS)
def test_writer_without_output_path_uses_managed_tempfile(
    writer, placemarks, isolated_tmpdir
):
    outpath = writer(placemarks)

    assert os.path.isfile(outpath)
    assert os.path.getsize(outpath) > 0
    # Written under the temp dir, not to a hardcoded /tmp/mission.* path
    assert os.path.dirname(outpath) == str(isolated_tmpdir)


@pytest.mark.parametrize("writer", WRITERS)
def test_writer_generates_a_unique_path_per_call(writer, placemarks, isolated_tmpdir):
    # Concurrent missions used to overwrite each other's output file
    assert writer(placemarks) != writer(placemarks)


@pytest.mark.parametrize("writer", WRITERS)
def test_writer_honours_explicit_output_path(writer, placemarks, tmp_path):
    target = str(tmp_path / "nested" / "mission")

    outpath = writer(placemarks, target)

    assert outpath == target
    assert os.path.isfile(outpath)


def test_dji_leaves_no_scratch_files_behind(placemarks, isolated_tmpdir):
    kmz_path = create_wpml(placemarks)

    # The waylines.wpml / wpmz tree is scratch space and must not survive
    assert [entry.name for entry in isolated_tmpdir.iterdir()] == [
        os.path.basename(kmz_path)
    ]
    assert zipfile.ZipFile(kmz_path).namelist() == ["wpmz/waylines.wpml"]


def test_dji_still_accepts_a_directory_as_output_path(placemarks, tmp_path):
    outpath = create_wpml(placemarks, str(tmp_path))

    assert outpath == str(tmp_path / "output.kmz")
    assert zipfile.ZipFile(outpath).namelist() == ["wpmz/waylines.wpml"]


def test_every_drone_has_a_max_ground_speed():
    assert all(params["MAX_GROUND_SPEED"] > 0 for params in DRONE_PARAMS.values())


def test_resolve_output_path_creates_missing_parent_directories(tmp_path):
    target = str(tmp_path / "does" / "not" / "exist" / "mission.csv")

    assert resolve_output_path(target, suffix=".csv") == target
    assert os.path.isdir(os.path.dirname(target))


def _write_kmz(outfile):
    with open(outfile, "wb") as f:
        f.write(b"kmz")
    return outfile


def test_download_response_removes_the_temporary_directory(isolated_tmpdir):
    response = flightplan_download_response(
        _write_kmz, drone_type=DroneType.DJI_MINI_4_PRO, filename_stem="task-1"
    )

    assert os.path.dirname(response.path).startswith(str(isolated_tmpdir))
    response.background.func(*response.background.args, **response.background.kwargs)
    assert list(isolated_tmpdir.iterdir()) == []


def test_download_response_removes_the_temporary_directory_on_error(isolated_tmpdir):
    def failing_writer(outfile):
        _write_kmz(outfile)
        raise RuntimeError("writer failed")

    with pytest.raises(RuntimeError):
        flightplan_download_response(
            failing_writer, drone_type=DroneType.DJI_MINI_4_PRO, filename_stem="task-1"
        )

    assert list(isolated_tmpdir.iterdir()) == []


@pytest.mark.asyncio
async def test_reflight_downloads_use_a_temp_dir_per_request(
    client, monkeypatch, tmp_path
):
    # Downloads for the same task used to share one fixed file name, so a
    # concurrent request could overwrite or delete the file being served
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    async def fake_identify_flight_gaps(*_args, **_kwargs):
        return {"kmz_bytes": b"reflight-kmz"}

    served_paths = []

    def spy_download_response(write_file, **kwargs):
        def recording_writer(outfile):
            served_paths.append(outfile)
            return write_file(outfile)

        return flightplan_download_response(recording_writer, **kwargs)

    monkeypatch.setattr(
        classification_routes, "identify_flight_gaps", fake_identify_flight_gaps
    )
    monkeypatch.setattr(
        classification_routes,
        "flightplan_download_response",
        spy_download_response,
    )

    url = (
        f"/api/projects/{uuid.uuid4()}/imagery/task/{uuid.uuid4()}/generate-flightplan/"
    )
    body = {"drone_type": DroneType.DJI_MINI_4_PRO.value}
    first = await client.post(url, json=body)
    second = await client.post(url, json=body)

    assert first.status_code == second.status_code == 200
    assert first.content == second.content == b"reflight-kmz"
    assert os.path.dirname(served_paths[0]) != os.path.dirname(served_paths[1])
    # Both temp dirs are removed once their response has been sent
    assert list(tmp_path.iterdir()) == []
