import sys, os, json
sys.path.insert(0, '/sam/repos/drone-tm/src/backend/packages/drone-flightplan')
from drone_flightplan.waypoints import create_waypoint
from drone_flightplan.drone_type import DroneType
from drone_flightplan.enums import FlightMode

doc = json.load(open(sys.argv[1]))
out = {}
for name, rot, auto, mode, drone in [
    ("auto-waylines", None, True, FlightMode.WAYLINES, DroneType.DJI_MINI_4_PRO),
    ("rot45-waylines", 315.0, False, FlightMode.WAYLINES, DroneType.DJI_MINI_4_PRO),
    ("auto-waypoints", None, True, FlightMode.WAYPOINTS, DroneType.DJI_MINI_4_PRO),
    ("pilot2-waylines", None, True, FlightMode.WAYLINES, DroneType.DJI_MAVIC_3TA),
]:
    r = create_waypoint(project_area=doc, agl=None, gsd=3.5, forward_overlap=75,
                        side_overlap=75, rotation_angle=rot, generate_3d=False,
                        take_off_point=None, mode=mode,
                        drone_type=drone, auto_rotation=auto)
    g = json.loads(r["geojson"])
    first = g["features"][0]["properties"]
    out[name] = {
        "count": len(g["features"]),
        "props": {key: first.get(key) for key in ("gimbal_angle", "photo_spacing")},
        "time": r["estimated_flight_time_minutes"],
        "battery": r["battery_warning"],
        "pts": [[round(f["geometry"]["coordinates"][0], 7),
                 round(f["geometry"]["coordinates"][1], 7),
                 f["properties"]["heading"],
                 bool(f["properties"]["take_photo"])] for f in g["features"]],
    }
print(json.dumps(out))
