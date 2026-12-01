import os
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from itertools import pairwise

import geojson
import pytest
from app.projects import classification_routes
from app.waypoints.flightplan_output import flightplan_download_response
from drone_flightplan.calculate_parameters import calculate_parameters
from drone_flightplan.create_flightplan import build_placemarks, write_flightplan_file
from drone_flightplan.drone_type import DRONE_PARAMS, PILOT_2_DRONES, DroneType
from drone_flightplan.enums import DjiApp, FlightMode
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


def _read_wpml(kmz_path: str) -> str:
    with zipfile.ZipFile(kmz_path) as kmz:
        return kmz.read("wpmz/waylines.wpml").decode()


@pytest.mark.parametrize(
    "drone_type",
    [
        drone
        for drone, params in DRONE_PARAMS.items()
        if params["OUTPUT_FORMAT"] == "DJI_WMPL"
    ],
)
def test_every_dji_drone_names_its_app_and_identifiers(drone_type):
    params = DRONE_PARAMS[drone_type]

    assert isinstance(params["DJI_APP"], DjiApp)
    if drone_type in PILOT_2_DRONES:
        assert len(params["DJI_ENUM_VALUES"]) == 4
        assert params["DJI_LENS_INDEX"]


def test_every_drone_has_a_max_ground_speed():
    assert all(params["MAX_GROUND_SPEED"] > 0 for params in DRONE_PARAMS.values())


def test_dji_fly_plans_keep_the_mini_4_pro_identifiers(placemarks, tmp_path):
    wpml = _read_wpml(create_wpml(placemarks, str(tmp_path / "plan.kmz")))

    assert "<wpml:droneEnumValue>68</wpml:droneEnumValue>" in wpml
    assert "<wpml:payloadInfo>" not in wpml
    assert "payloadLensIndex" not in wpml


@pytest.mark.parametrize(
    ("drone_type", "drone_sub_enum", "payload_enum", "payload_sub_enum", "lenses"),
    [
        (DroneType.DJI_MAVIC_3T, 1, 67, None, "ir"),
        (DroneType.DJI_MAVIC_3TA, 0, 129, 2, "ir"),
    ],
)
def test_dji_mavic_3t_plans_name_the_drone_and_payload(
    placemarks,
    tmp_path,
    drone_type,
    drone_sub_enum,
    payload_enum,
    payload_sub_enum,
    lenses,
):
    kmz_path = create_wpml(placemarks, str(tmp_path / "plan.kmz"), drone_type)
    wpml = _read_wpml(kmz_path)

    assert "<wpml:droneEnumValue>77</wpml:droneEnumValue>" in wpml
    assert f"<wpml:droneSubEnumValue>{drone_sub_enum}</wpml:droneSubEnumValue>" in wpml
    assert f"<wpml:payloadEnumValue>{payload_enum}</wpml:payloadEnumValue>" in wpml
    assert (
        f"<wpml:payloadSubEnumValue>{payload_sub_enum}</wpml:payloadSubEnumValue>"
        in wpml
    ) == (payload_sub_enum is not None)
    assert wpml.count(f"<wpml:payloadLensIndex>{lenses}</wpml:payloadLensIndex>") == 3
    assert "<wpml:useGlobalPayloadLensIndex>0</wpml:useGlobalPayloadLensIndex>" in wpml

    with zipfile.ZipFile(kmz_path) as kmz:
        template = ET.fromstring(kmz.read("wpmz/template.kml"))
    # Pilot 2 builds the route from the template, so this picks the lenses
    assert _texts(template, ".//wpml:payloadParam/wpml:imageFormat") == [lenses]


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


WPML_NS = {
    "kml": "http://www.opengis.net/kml/2.2",
    "wpml": "http://www.dji.com/wpmz/1.0.2",
}

# Freetown, Sierra Leone: the area of a reference DJI Pilot 2 export
FREETOWN_AOI = {
    "type": "Polygon",
    "coordinates": [
        [
            [-13.286938, 8.490072],
            [-13.286938, 8.486101],
            [-13.289402, 8.486101],
            [-13.289571, 8.486481],
            [-13.290302, 8.487765],
            [-13.290794, 8.488557],
            [-13.290953, 8.488802],
            [-13.29178, 8.490072],
            [-13.290953, 8.490072],
            [-13.286938, 8.490072],
        ]
    ],
}


def _plan_wpml(drone_type, flight_mode, tmp_path):
    placemarks, _ = build_placemarks(
        aoi=FREETOWN_AOI,
        forward_overlap=75,
        side_overlap=75,
        agl=100,
        flight_mode=flight_mode,
        take_off_point=[-13.2885, 8.4885],
        drone_type=drone_type,
    )
    kmz_path = write_flightplan_file(
        placemarks, drone_type, str(tmp_path / "plan.kmz"), flight_mode
    )
    return ET.fromstring(_read_wpml(kmz_path))


def _texts(element, path):
    return [el.text for el in element.iterfind(path, WPML_NS)]


def _action_groups(wpml, func):
    return [
        group
        for group in wpml.iterfind(".//wpml:actionGroup", WPML_NS)
        if func in _texts(group, "wpml:action/wpml:actionActuatorFunc")
    ]


def test_pilot_2_waylines_shoot_continuously_by_distance(tmp_path):
    wpml = _plan_wpml(DroneType.DJI_MAVIC_3TA, FlightMode.WAYLINES, tmp_path)
    final_index = str(len(wpml.findall(".//kml:Placemark", WPML_NS)) - 1)
    forward_spacing = calculate_parameters(
        75, 75, 100, None, 2, DroneType.DJI_MAVIC_3TA
    )["forward_spacing"]

    assert _texts(wpml, ".//wpml:autoFlightSpeed") == ["7.0"]
    assert set(_texts(wpml, ".//wpml:waypointSpeed")) == {"7.0"}
    assert _texts(
        wpml, ".//wpml:startActionGroup/wpml:action/wpml:actionActuatorFunc"
    ) == [
        "gimbalRotate",
        "hover",
    ]
    assert set(_texts(wpml, ".//wpml:gimbalPitchRotateAngle")) == {"-90"}
    assert _texts(wpml, ".//wpml:actionActuatorFunc").count("takePhoto") == 0

    headings = _texts(wpml, ".//wpml:waypointHeadingAngle")
    starts = _action_groups(wpml, "startContinuousShooting")
    stops = _action_groups(wpml, "stopContinuousShooting")
    lines = [
        (
            int(_texts(start, "wpml:actionGroupStartIndex")[0]),
            int(_texts(start, "wpml:actionGroupEndIndex")[0]),
        )
        for start in starts
    ]
    # Index 0 is the take-off point
    assert lines[0][0] == 1
    assert lines[-1][1] == int(final_index)
    assert len(stops) == len(lines) > 1
    for (start, end), stop in zip(lines, stops, strict=True):
        assert end > start
        assert set(headings[start : end + 1]) == {headings[start]}
        assert _texts(stop, "wpml:actionGroupStartIndex") == [str(end)]
    # Each turn, from one line's end to the next line's start, is not shot
    assert all(end + 1 == start for (_, end), (start, _) in pairwise(lines))
    assert set(_texts(wpml, ".//wpml:actionTriggerType")) == {
        "multipleDistance",
        "reachPoint",
    }
    assert set(_texts(wpml, ".//wpml:actionTriggerParam")) == {str(forward_spacing)}
    assert set(_texts(wpml, ".//wpml:payloadLensIndex")) == {"ir"}

    [distance] = _texts(wpml, "kml:Document/kml:Folder/wpml:distance")
    [duration] = _texts(wpml, "kml:Document/kml:Folder/wpml:duration")
    assert float(distance) > 0
    assert float(duration) == pytest.approx(float(distance) / 7, abs=0.01)

    turn_modes = _texts(wpml, ".//wpml:waypointTurnMode")
    stop_turn = "toPointAndStopWithDiscontinuityCurvature"
    assert turn_modes[0] == turn_modes[-1] == stop_turn
    assert set(turn_modes[1:-1]) == {"coordinateTurn"}
    dampings = [float(d) for d in _texts(wpml, ".//wpml:waypointTurnDampingDist")]
    assert dampings[0] == dampings[-1] == 0
    assert all(0 < damping <= 10 for damping in dampings[1:-1])


def test_pilot_2_waypoints_still_photograph_each_waypoint(tmp_path):
    wpml = _plan_wpml(DroneType.DJI_MAVIC_3TA, FlightMode.WAYPOINTS, tmp_path)

    assert _texts(wpml, ".//wpml:autoFlightSpeed") == ["2.5"]
    assert not _action_groups(wpml, "startContinuousShooting")
    assert "coordinateTurn" not in _texts(wpml, ".//wpml:waypointTurnMode")
    assert _texts(wpml, ".//wpml:actionActuatorFunc").count("takePhoto") > 0


def test_dji_fly_waylines_keep_the_manual_photo_timer(tmp_path):
    wpml = _plan_wpml(DroneType.DJI_MINI_4_PRO, FlightMode.WAYLINES, tmp_path)

    assert _texts(wpml, ".//wpml:autoFlightSpeed") == ["2.5"]
    assert wpml.find(".//wpml:startActionGroup", WPML_NS) is None
    assert not _action_groups(wpml, "startContinuousShooting")
    assert "takePhoto" not in _texts(wpml, ".//wpml:actionActuatorFunc")
    assert set(_texts(wpml, ".//wpml:waypointTurnMode")) == {
        "toPointAndStopWithDiscontinuityCurvature"
    }
    assert set(_texts(wpml, ".//wpml:waypointTurnDampingDist")) == {"0"}
    assert set(_texts(wpml, ".//wpml:gimbalPitchRotateAngle")) == {"-80"}


def test_pilot_2_kmz_carries_a_waypoint_template_of_the_route(tmp_path):
    placemarks, _ = build_placemarks(
        aoi=FREETOWN_AOI,
        forward_overlap=75,
        side_overlap=75,
        agl=100,
        flight_mode=FlightMode.WAYLINES,
        drone_type=DroneType.DJI_MAVIC_3TA,
    )
    kmz_path = create_wpml(
        placemarks, str(tmp_path / "plan.kmz"), DroneType.DJI_MAVIC_3TA
    )
    with zipfile.ZipFile(kmz_path) as kmz:
        assert kmz.namelist() == ["wpmz/template.kml", "wpmz/waylines.wpml"]
        template = ET.fromstring(kmz.read("wpmz/template.kml"))
    wpml = ET.fromstring(_read_wpml(kmz_path))

    assert _texts(template, ".//wpml:templateType") == ["waypoint"]
    assert _texts(template, ".//wpml:heightMode") == ["relativeToStartPoint"]
    assert _texts(template, ".//wpml:height") == _texts(wpml, ".//wpml:executeHeight")
    assert _texts(template, ".//kml:coordinates") == _texts(wpml, ".//kml:coordinates")
    assert _action_groups(template, "startContinuousShooting")
