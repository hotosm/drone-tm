"""Write python-wpml.json, the Python WPML that wpml-parity.test.ts compares against.

Run from this directory with the backend venv:
    ../../../backend/.venv/bin/python dump_python_wpml.py > python-wpml.json
"""

import json
import os
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../backend/packages/drone-flightplan"))

from drone_flightplan.create_flightplan import build_placemarks  # noqa: E402
from drone_flightplan.drone_type import DroneType  # noqa: E402
from drone_flightplan.enums import FlightMode  # noqa: E402
from drone_flightplan.output.dji import create_wpml  # noqa: E402

# Enough to include turns and the final waypoint
PLACEMARK_LIMIT = 12

# The AOI's first corner, as a take-off point the shooting must skip
TAKE_OFF_POINT = [85.3001, 27.7001]

CASES = [
    ("dji-fly-waylines", DroneType.DJI_MINI_4_PRO, FlightMode.WAYLINES, None),
    ("dji-fly-waypoints", DroneType.DJI_MINI_4_PRO, FlightMode.WAYPOINTS, None),
    ("pilot2-waylines", DroneType.DJI_MAVIC_3TA, FlightMode.WAYLINES, None),
    ("pilot2-waypoints", DroneType.DJI_MAVIC_3TA, FlightMode.WAYPOINTS, None),
    ("pilot2-m3t-waylines", DroneType.DJI_MAVIC_3T, FlightMode.WAYLINES, None),
    (
        "pilot2-waylines-take-off",
        DroneType.DJI_MAVIC_3TA,
        FlightMode.WAYLINES,
        TAKE_OFF_POINT,
    ),
]

with open(os.path.join(HERE, "aoi-small.geojson")) as aoi_file:
    aoi = json.load(aoi_file)

out = {}
for name, drone, mode, take_off in CASES:
    placemarks, _ = build_placemarks(
        aoi=aoi,
        forward_overlap=75,
        side_overlap=75,
        agl=100,
        flight_mode=mode,
        drone_type=drone,
        take_off_point=take_off,
    )
    placemarks = {**placemarks, "features": placemarks["features"][:PLACEMARK_LIMIT]}
    with tempfile.TemporaryDirectory() as tmp:
        kmz_path = create_wpml(placemarks, os.path.join(tmp, "plan.kmz"), drone, mode)
        with zipfile.ZipFile(kmz_path) as kmz:
            wpml = kmz.read("wpmz/waylines.wpml").decode()
            template = (
                kmz.read("wpmz/template.kml").decode()
                if "wpmz/template.kml" in kmz.namelist()
                else None
            )
    out[name] = {
        "droneType": drone.value,
        "flightMode": mode.value,
        "placemarks": placemarks,
        "wpml": wpml,
        "template": template,
    }

print(json.dumps(out))
