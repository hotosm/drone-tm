"""
Create a DJI .kmz file containing .wpml XML flight instructions.

Details: https://developer.dji.com/doc/cloud-api-tutorial/en/api-reference/dji-wpml/overview.html

NOTE as of 21-10-2025, the DJI Waypoint engine built into the DJI Fly app does not
support photo interval capture.
The Waypoint Markup Language spec does actually support this! The problem is the
engine implementation we have in DJI Fly does not.
The Litchi app does support photo interval capture, however.

Quote from Litchi engineer:
'''
Waypoint actions add a lot of code to the WPML data, making the KMZ file much larger.
While the WPML language does support distance intervals, apparently, DJI has not
implemented that function in their waypoint engine. If they did, distance intervals
could be added to the WPML code just as they can be for flights flown with the Litchi
app. For now, we seem to be constrained by the memory limitations of the flying
device and partially supported WPML functions in the DJI waypoint implementation.
'''
"""

import argparse
import logging
import os
import xml.etree.ElementTree as ET
import zipfile
from itertools import groupby, pairwise
from math import asin, cos, radians, sin, sqrt
from xml.etree.ElementTree import Element

import geojson
from geojson import FeatureCollection

from drone_flightplan.drone_type import DRONE_PARAMS, DroneType
from drone_flightplan.enums import DjiApp, FlightMode, RCLostOptions
from drone_flightplan.output.output_paths import resolve_output_path

# Instantiate logger
log = logging.getLogger(__name__)

# Drone, drone sub, payload and payload sub enum values. DJI Fly uses the
# same for every drone.
DJI_FLY_ENUM_VALUES = (68, 0, None, None)
# Pilot 2's own defaults
PILOT_2_TAKEOFF_SECURITY_HEIGHT_M = 20
PILOT_2_TRANSITIONAL_SPEED = 15
EARTH_RADIUS_M = 6371008.8
# As in DJI Pilot 2's own exports
MAX_TURN_DAMPING_M = 10
START_HOVER_SECONDS = 1
# Template waypoints set these themselves rather than use the folder's
TEMPLATE_WAYPOINT_OVERRIDES = (
    "wpml:useGlobalHeight",
    "wpml:useGlobalSpeed",
    "wpml:useGlobalHeadingParam",
    "wpml:useGlobalTurnParam",
)
# As in Pilot 2's own exports, ahead of the imageFormat lenses
PILOT_2_PAYLOAD_PARAMS = (
    ("wpml:payloadPositionIndex", "0"),
    ("wpml:dewarpingEnable", "0"),
    ("wpml:returnMode", "singleReturnFirst"),
    ("wpml:samplingRate", "240000"),
    ("wpml:scanningMode", "nonRepetitive"),
    ("wpml:modelColoringEnable", "0"),
)


def take_photo_action(
    action_group_element: Element, index: str, lens_index: str | None = None
):
    """Add a takePhoto action to an actionGroup."""
    action = ET.SubElement(action_group_element, "wpml:action")
    action_id = ET.SubElement(action, "wpml:actionId")
    action_id.text = str(index)
    action_actuator_func = ET.SubElement(action, "wpml:actionActuatorFunc")
    action_actuator_func.text = "takePhoto"
    action_actuator_func_param = ET.SubElement(action, "wpml:actionActuatorFuncParam")
    payload_position_index = ET.SubElement(
        action_actuator_func_param, "wpml:payloadPositionIndex"
    )
    payload_position_index.text = "0"
    if lens_index is not None:
        payload_lens_index = ET.SubElement(
            action_actuator_func_param, "wpml:payloadLensIndex"
        )
        payload_lens_index.text = lens_index
        use_global_lens_index = ET.SubElement(
            action_actuator_func_param, "wpml:useGlobalPayloadLensIndex"
        )
        use_global_lens_index.text = "0"


def set_gimbal_pitch_and_roll(function_params: Element, gimbal_angle: str):
    """Adjust gimbal pitch and roll angles."""
    gimbal_pitch_rotate_angle = ET.SubElement(
        function_params, "wpml:gimbalPitchRotateAngle"
    )
    gimbal_roll_rotate_enable = ET.SubElement(
        function_params, "wpml:gimbalRollRotateEnable"
    )
    gimbal_roll_rotate_angle = ET.SubElement(
        function_params, "wpml:gimbalRollRotateAngle"
    )

    # If gimbal_angle is -45 oblique, set the pitch to -90 and the roll -45
    # This ensures the gimbal is in the correct position for sideward shots
    # if str(gimbal_angle) == "-45":
    #     gimbal_pitch_rotate_angle.text = "-90"
    #     gimbal_roll_rotate_enable.text = "0"
    #     gimbal_roll_rotate_angle.text = "-45"
    # else:
    # NOTE for now we just adjust pitch, no roll (i.e. straight forward shots)
    # Default is to just adjust the pitch to point downwards
    # With no roll (sidewards movement)
    gimbal_pitch_rotate_angle.text = str(gimbal_angle)
    gimbal_roll_rotate_enable.text = "0"
    gimbal_roll_rotate_angle.text = "0"


def gimbal_rotate_action(
    parent: Element,
    group_id: str,
    gimbal_angle: str,
    smooth: bool = False,
    index: str = "0",
):
    """Create an action (or action group) that rotates the gimbal to a target angle.

    If `smooth` is True, the gimbal moves smoothly using gimbalEvenlyRotate.
    Otherwise, it rotates immediately using gimbalRotate.

    We support both pitch-only and oblique (pitch + roll) cases.
    """
    if smooth:
        # Smooth rotation - wrap in an action group
        group = create_action_group(
            parent,
            group_id=group_id,
            start_index="0",
            end_index="1",
            mode="parallel",
            trigger_type="reachPoint",
        )
        action_parent = group
        func_name = "gimbalEvenlyRotate"
        action_id_value = str(index)
    else:
        # Immediate rotation - add directly to existing group
        action_parent = parent
        func_name = "gimbalRotate"
        action_id_value = str(index)

    # Create the action element
    action = ET.SubElement(action_parent, "wpml:action")
    action_id = ET.SubElement(action, "wpml:actionId")
    action_id.text = action_id_value

    func = ET.SubElement(action, "wpml:actionActuatorFunc")
    func.text = func_name

    params = ET.SubElement(action, "wpml:actionActuatorFuncParam")

    if not smooth:
        # Additional parameters for immediate rotation mode
        gimbal_heading_yaw_base = ET.SubElement(params, "wpml:gimbalHeadingYawBase")
        gimbal_heading_yaw_base.text = "aircraft"

        gimbal_rotate_mode = ET.SubElement(params, "wpml:gimbalRotateMode")
        gimbal_rotate_mode.text = "absoluteAngle"

        gimbal_pitch_rotate_enable = ET.SubElement(
            params, "wpml:gimbalPitchRotateEnable"
        )
        gimbal_pitch_rotate_enable.text = "1"

    # Common pitch + roll setup
    set_gimbal_pitch_and_roll(params, str(gimbal_angle))

    # Always keep yaw + timing disabled unless explicitly needed
    gimbal_yaw_rotate_enable = ET.SubElement(params, "wpml:gimbalYawRotateEnable")
    gimbal_yaw_rotate_enable.text = "0"

    gimbal_yaw_rotate_angle = ET.SubElement(params, "wpml:gimbalYawRotateAngle")
    gimbal_yaw_rotate_angle.text = "0"

    gimbal_rotate_time_enable = ET.SubElement(params, "wpml:gimbalRotateTimeEnable")
    gimbal_rotate_time_enable.text = "0"

    gimbal_rotate_time = ET.SubElement(params, "wpml:gimbalRotateTime")
    gimbal_rotate_time.text = "0"

    payload_position_index = ET.SubElement(params, "wpml:payloadPositionIndex")
    payload_position_index.text = "0"

    return action_parent


def create_action_group(
    parent: Element,
    group_id: str,
    start_index: str,
    end_index: str,
    mode: str,
    trigger_type: str,
    trigger_param: str | None = None,
) -> Element:
    """Utility to create an actionGroup with trigger and return it."""
    action_group = ET.SubElement(parent, "wpml:actionGroup")

    gid = ET.SubElement(action_group, "wpml:actionGroupId")
    gid.text = str(group_id)

    gstart = ET.SubElement(action_group, "wpml:actionGroupStartIndex")
    gstart.text = str(start_index)

    gend = ET.SubElement(action_group, "wpml:actionGroupEndIndex")
    gend.text = str(end_index)

    gmode = ET.SubElement(action_group, "wpml:actionGroupMode")
    gmode.text = mode

    trigger = ET.SubElement(action_group, "wpml:actionTrigger")
    trigger_type_el = ET.SubElement(trigger, "wpml:actionTriggerType")
    trigger_type_el.text = trigger_type

    if trigger_param is not None:
        trigger_param_el = ET.SubElement(trigger, "wpml:actionTriggerParam")
        trigger_param_el.text = str(trigger_param)

    return action_group


def continuous_shooting_action(
    action_group_element: Element, index: str, start: bool, lens_index: str
):
    """Add a start or stop continuous shooting action."""
    action = ET.SubElement(action_group_element, "wpml:action")
    action_id = ET.SubElement(action, "wpml:actionId")
    action_id.text = index
    action_actuator_func = ET.SubElement(action, "wpml:actionActuatorFunc")
    action_actuator_func.text = (
        "startContinuousShooting" if start else "stopContinuousShooting"
    )
    action_actuator_func_param = ET.SubElement(action, "wpml:actionActuatorFuncParam")
    payload_position_index = ET.SubElement(
        action_actuator_func_param, "wpml:payloadPositionIndex"
    )
    payload_position_index.text = "0"
    if start:
        use_global_lens_index = ET.SubElement(
            action_actuator_func_param, "wpml:useGlobalPayloadLensIndex"
        )
        use_global_lens_index.text = "0"
    payload_lens_index = ET.SubElement(
        action_actuator_func_param, "wpml:payloadLensIndex"
    )
    payload_lens_index.text = lens_index


def flight_lines(placemarks) -> list[tuple[int, int]]:
    """First and last index of each run of two or more same-heading waypoints.

    Lone waypoints, such as the take-off point, are not flight lines.
    """
    indexes = range(len(placemarks))
    runs = [
        list(run)
        for _, run in groupby(
            indexes, key=lambda i: placemarks[i]["properties"]["heading"]
        )
    ]
    return [(run[0], run[-1]) for run in runs if len(run) > 1]


def create_continuous_shooting_groups(
    placemark_el: Element,
    index: int,
    lines: list[tuple[int, int]],
    photo_spacing: float,
    gimbal_angle: str,
    lens_index: str,
):
    """Shoot every photo_spacing metres along each flight line, not in turns."""
    for line_number, (start, end) in enumerate(lines):
        if index == start:
            group = create_action_group(
                placemark_el,
                group_id=str(2 * line_number),
                start_index=str(start),
                end_index=str(end),
                mode="sequence",
                trigger_type="multipleDistance",
                trigger_param=str(photo_spacing),
            )
            gimbal_rotate_action(group, "0", gimbal_angle, index="0")
            continuous_shooting_action(group, "1", True, lens_index)
        if index == end:
            group = create_action_group(
                placemark_el,
                group_id=str(2 * line_number + 1),
                start_index=str(end),
                end_index=str(end),
                mode="sequence",
                trigger_type="reachPoint",
            )
            continuous_shooting_action(group, "0", False, lens_index)


def create_start_action_group(folder: Element, gimbal_angle: str):
    """Point the camera before the route starts, then let it settle."""
    group = ET.SubElement(folder, "wpml:startActionGroup")
    gimbal_rotate_action(group, "0", gimbal_angle, index="0")
    action = ET.SubElement(group, "wpml:action")
    action_id = ET.SubElement(action, "wpml:actionId")
    action_id.text = "1"
    action_actuator_func = ET.SubElement(action, "wpml:actionActuatorFunc")
    action_actuator_func.text = "hover"
    action_actuator_func_param = ET.SubElement(action, "wpml:actionActuatorFuncParam")
    hover_time = ET.SubElement(action_actuator_func_param, "wpml:hoverTime")
    hover_time.text = str(START_HOVER_SECONDS)


def ground_distance(a: list[float], b: list[float]) -> float:
    """Great-circle distance in metres between two [lon, lat, ...] positions."""
    lon1, lat1, lon2, lat2 = map(radians, (a[0], a[1], b[0], b[1]))
    lat_term = sin((lat2 - lat1) / 2) ** 2
    lon_term = cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * asin(sqrt(lat_term + lon_term))


def leg_distances(placemarks) -> list[float]:
    """Ground distance in metres from each waypoint to the next."""
    coordinates = [placemark["geometry"]["coordinates"] for placemark in placemarks]
    return [ground_distance(a, b) for a, b in pairwise(coordinates)]


def turn_damping_distances(placemarks) -> list[float]:
    """A third of the shorter neighbouring leg, up to MAX_TURN_DAMPING_M.

    The first and last waypoints get 0, so the drone stops there.
    """
    legs = [0, *leg_distances(placemarks), 0]
    return [
        round(min(before / 3, after / 3, MAX_TURN_DAMPING_M), 2)
        for before, after in pairwise(legs)
    ]


def create_photo_interval_group(
    parent: Element,
    group_id: str,
    index: int,
    interval_sec: int = 2,
    stop: bool = False,
):
    """Create a group that starts or stops the photo interval timer."""
    trigger_type = "multipleTiming"
    trigger_param = (
        interval_sec if not stop else "0"
    )  # NOTE DJI convention: param=0 stops interval

    group = create_action_group(
        parent,
        group_id=group_id,
        start_index=str(index),
        end_index=str(index),
        mode="parallel",
        trigger_type=trigger_type,
        trigger_param=str(trigger_param),
    )

    # Add takePhoto action if starting
    if not stop:
        take_photo_action(group, "1")

    return group


def add_template_waypoint_settings(placemark_el: Element, height: str):
    """Give a template waypoint its own height, speed, heading and turn."""
    for tag in ("wpml:ellipsoidHeight", "wpml:height"):
        ET.SubElement(placemark_el, tag).text = height
    for tag in TEMPLATE_WAYPOINT_OVERRIDES:
        ET.SubElement(placemark_el, tag).text = "0"


def add_template_settings(folder: Element, global_height):
    """The waypoint template header Pilot 2 needs to import a route."""
    coordinate_sys = ET.SubElement(folder, "wpml:waylineCoordinateSysParam")
    ET.SubElement(coordinate_sys, "wpml:coordinateMode").text = "WGS84"
    ET.SubElement(coordinate_sys, "wpml:heightMode").text = "relativeToStartPoint"
    ET.SubElement(folder, "wpml:globalHeight").text = str(global_height)
    ET.SubElement(folder, "wpml:gimbalPitchMode").text = "manual"
    heading = ET.SubElement(folder, "wpml:globalWaypointHeadingParam")
    ET.SubElement(heading, "wpml:waypointHeadingMode").text = "followWayline"


def add_payload_param(folder: Element, lens_index: str):
    """Pilot 2 shoots the template's imageFormat lenses, not each action's."""
    payload_param = ET.SubElement(folder, "wpml:payloadParam")
    for tag, value in PILOT_2_PAYLOAD_PARAMS:
        ET.SubElement(payload_param, tag).text = value
    ET.SubElement(payload_param, "wpml:imageFormat").text = lens_index


def create_placemark(
    placemark,
    lines: list[tuple[int, int]],
    lens_index: str | None,
    photo_spacing: float | None,
    turn_damping: float,
    template: bool = False,
):
    """Build Placemark element with gimbal/photo actions depending on waypoint properties."""
    try:
        index = placemark["properties"]["index"]
        coordinate = placemark["geometry"]["coordinates"]
        coordinates = f"{coordinate[0]},{coordinate[1]}"
        execute_height = str(coordinate[2])
        waypoint_speed = placemark["properties"]["speed"]
        waypoint_heading_angle = placemark["properties"]["heading"]
        gimbal_angle = placemark["properties"]["gimbal_angle"]
        take_photo = placemark["properties"]["take_photo"]
    except IndexError as e:
        raise ValueError(str(e))

    placemark_el = ET.Element("Placemark")

    # Basic waypoint elements
    point = ET.SubElement(placemark_el, "Point")
    coordinates_elem = ET.SubElement(point, "coordinates")
    coordinates_elem.text = coordinates

    wpml_index = ET.SubElement(placemark_el, "wpml:index")
    wpml_index.text = str(index)

    if template:
        add_template_waypoint_settings(placemark_el, execute_height)
    else:
        execute_height_elem = ET.SubElement(placemark_el, "wpml:executeHeight")
        execute_height_elem.text = str(execute_height)

    waypoint_speed_elem = ET.SubElement(placemark_el, "wpml:waypointSpeed")
    waypoint_speed_elem.text = str(waypoint_speed)

    # Set direction the drone is facing (i.e. the heading)
    waypoint_heading_param = ET.SubElement(placemark_el, "wpml:waypointHeadingParam")
    wpml_waypoint_heading_mode = ET.SubElement(
        waypoint_heading_param, "wpml:waypointHeadingMode"
    )
    wpml_waypoint_heading_mode.text = "followWayline"

    wpml_waypoint_heading_angle = ET.SubElement(
        waypoint_heading_param, "wpml:waypointHeadingAngle"
    )
    wpml_waypoint_heading_angle.text = str(waypoint_heading_angle)

    wpml_waypoint_poi_point = ET.SubElement(
        waypoint_heading_param, "wpml:waypointPoiPoint"
    )
    wpml_waypoint_poi_point.text = "0.000000,0.000000,0.000000"

    wpml_waypoint_heading_angle_enable = ET.SubElement(
        waypoint_heading_param, "wpml:waypointHeadingAngleEnable"
    )
    wpml_waypoint_heading_angle_enable.text = "1"
    # wpml_waypoint_heading_angle_enable.text = "0"

    # NOTE if we need swap the heading mode (i.e. for future object tracking etc)
    # wpml_waypoint_heading_path_mode = ET.SubElement(
    #     waypoint_heading_param, "wpml:waypointHeadingPathMode"
    # )
    # wpml_waypoint_heading_path_mode.text = "followBadArc"

    # With no damping distance the drone stops at the waypoint
    wpml_waypoint_turn_param = ET.SubElement(placemark_el, "wpml:waypointTurnParam")
    wpml_waypoint_turn_mode = ET.SubElement(
        wpml_waypoint_turn_param, "wpml:waypointTurnMode"
    )
    wpml_waypoint_turn_mode.text = (
        "coordinateTurn"
        if turn_damping > 0
        else "toPointAndStopWithDiscontinuityCurvature"
    )

    wpml_waypoint_turn_damping_dist = ET.SubElement(
        wpml_waypoint_turn_param, "wpml:waypointTurnDampingDist"
    )
    wpml_waypoint_turn_damping_dist.text = str(turn_damping)

    use_straight_line = ET.SubElement(placemark_el, "wpml:useStraightLine")
    use_straight_line.text = "1"

    # Pilot 2 drones shoot by distance, like Pilot 2's own missions
    if photo_spacing is not None:
        create_continuous_shooting_groups(
            placemark_el, index, lines, photo_spacing, gimbal_angle, lens_index
        )
        return placemark_el

    # Action groups
    action_group1 = create_action_group(
        placemark_el,
        group_id="1",
        start_index=index,
        end_index=index,
        mode="parallel",
        trigger_type="reachPoint",
    )

    if take_photo:
        # Waypoint mode: one photo per waypoint; waypointSpeed controls timing.
        take_photo_action(action_group1, "1", lens_index)
    else:
        # Waylines mode: the operator's manual 2 s timer, so waypointSpeed comes
        # from the overlap-derived ground speed.
        # The in-WPML interval timer (issue #612) is commented out below as it does
        # not work reliably; for now operators must start/stop the timer manually.
        gimbal_rotate_action(action_group1, "1", str(gimbal_angle))

        # FIXME we are trying to enable and disable the photo capture interval
        # FIXME timer, but this implementation doesn't work
        # FIXME see https://github.com/hotosm/drone-tm/issues/612
        #
        # # start photo interval timer on second waypoint
        # # the first waypoint is the takeoff point, so we don't want photos immediately
        # # the second waypoint is the start of the waypoint mission grid
        # if index == 1:
        #     set_shoot_type_timed = ET.SubElement(placemark_el, "wpml:shootType")
        #     set_shoot_type_timed.text = "time"
        #     create_photo_interval_group(
        #         placemark_el, group_id="2", index=index, stop=False
        #     )

        # # stop interval capture on the final waypoint
        # if index == final_index:
        #     set_shoot_type_timed = ET.SubElement(placemark_el, "wpml:shootType")
        #     # NOTE try and disable the shootType=time interval timer
        #     set_shoot_type_timed.text = ""
        #     create_photo_interval_group(
        #         placemark_el, group_id="99", index=index, stop=True
        #     )
        #     take_photo_action(action_group1, "1")

    # Final action group = smoothly rotate the gimbal toward the target angle
    gimbal_rotate_action(
        placemark_el, group_id="3", gimbal_angle=str(gimbal_angle), smooth=True
    )

    return placemark_el


def create_mission_config(global_height, drone_type: DroneType):
    params = DRONE_PARAMS[drone_type]
    enum_values = (
        DJI_FLY_ENUM_VALUES
        if params["DJI_APP"] == DjiApp.FLY
        else params["DJI_ENUM_VALUES"]
    )
    drone_enum, drone_sub_enum, payload_enum, payload_sub_enum = enum_values
    mission_config = ET.Element("wpml:missionConfig")

    fly_to_wayline_mode = ET.SubElement(mission_config, "wpml:flyToWaylineMode")
    fly_to_wayline_mode.text = "safely"

    finish_action = ET.SubElement(mission_config, "wpml:finishAction")
    # NOTE options:
    # goHome: Return to home / take off point.
    # noAction: Hover in place.
    # autoLand: Lands at the current location.
    # gotoFirstWaypoint: Fly back to the starting point, then hover.
    finish_action.text = "goHome"

    # # NOTE ensure the flight continues if signal lost
    execute_exit_on_rc_lost = ET.SubElement(mission_config, "wpml:exitOnRCLost")
    execute_exit_on_rc_lost.text = str(RCLostOptions.CONTINUE.value)
    # NOTE for now we don't need a configurable lost action, as want to ensure
    # the flight continues every time (especially in hilly terrain)
    # execute_exit_on_rc_lost.text = str(RCLostOptions.EXECUTE_LOST_ACTION.value)
    # execute_rc_lost_action = ET.SubElement(mission_config, "wpml:executeRCLostAction")
    # execute_rc_lost_action.text = str(RCLostAction.GO_BACK.value)

    transitional_speed = 2.5
    if params["DJI_APP"] == DjiApp.PILOT_2:
        takeoff_security_height = ET.SubElement(
            mission_config, "wpml:takeOffSecurityHeight"
        )
        takeoff_security_height.text = str(PILOT_2_TAKEOFF_SECURITY_HEIGHT_M)
        transitional_speed = PILOT_2_TRANSITIONAL_SPEED

    global_transitional_speed = ET.SubElement(
        mission_config, "wpml:globalTransitionalSpeed"
    )
    global_transitional_speed.text = str(transitional_speed)

    global_rth_height = ET.SubElement(mission_config, "wpml:globalRTHHeight")
    global_rth_height.text = str(global_height)

    drone_info = ET.SubElement(mission_config, "wpml:droneInfo")
    drone_enum_value = ET.SubElement(drone_info, "wpml:droneEnumValue")
    drone_enum_value.text = str(drone_enum)
    drone_sub_enum_value = ET.SubElement(drone_info, "wpml:droneSubEnumValue")
    drone_sub_enum_value.text = str(drone_sub_enum)

    if payload_enum is not None:
        payload_info = ET.SubElement(mission_config, "wpml:payloadInfo")
        payload_enum_value = ET.SubElement(payload_info, "wpml:payloadEnumValue")
        payload_enum_value.text = str(payload_enum)
        if payload_sub_enum is not None:
            payload_sub_enum_value = ET.SubElement(
                payload_info, "wpml:payloadSubEnumValue"
            )
            payload_sub_enum_value.text = str(payload_sub_enum)
        payload_position = ET.SubElement(payload_info, "wpml:payloadPositionIndex")
        payload_position.text = "0"

    return mission_config


def create_folder(
    placemarks,
    global_height,
    drone_type: DroneType,
    flight_mode: FlightMode,
    template: bool = False,
):
    """The waylines.wpml route, or with template the same route as template.kml."""
    folder = ET.Element("Folder")

    if template:
        template_type = ET.SubElement(folder, "wpml:templateType")
        template_type.text = "waypoint"

    template_id = ET.SubElement(folder, "wpml:templateId")
    template_id.text = "0"

    if template:
        add_template_settings(folder, global_height)
    else:
        execute_height_mode = ET.SubElement(folder, "wpml:executeHeightMode")
        execute_height_mode.text = "relativeToStartPoint"

        wayline_id = ET.SubElement(folder, "wpml:waylineId")
        wayline_id.text = "0"

        # Pilot 2 shows the mission's progress against these
        legs = leg_distances(placemarks)
        speeds = [placemark["properties"]["speed"] for placemark in placemarks]
        distance = ET.SubElement(folder, "wpml:distance")
        distance.text = str(round(sum(legs), 2))

        duration = ET.SubElement(folder, "wpml:duration")
        leg_durations = (leg / speed for leg, speed in zip(legs, speeds))
        duration.text = str(round(sum(leg_durations), 2))

    # NOTE this setting ensure we fly in a straight line & stop at the waypoint
    # NOTE not sure these settings work, so we set per point instead
    global_waypoint_turn_mode = ET.SubElement(folder, "wpml:globalWaypointTurnMode")
    global_waypoint_turn_mode.text = "toPointAndStopWithDiscontinuityCurvature"
    single_straight_line = ET.SubElement(folder, "wpml:globalUseStraightLine")
    single_straight_line.text = "1"

    # Only Pilot 2 drones have a photo_spacing
    photo_spacing = None
    if flight_mode == FlightMode.WAYLINES and placemarks:
        photo_spacing = placemarks[0]["properties"].get("photo_spacing")

    auto_flight_speed = ET.SubElement(folder, "wpml:autoFlightSpeed")
    auto_flight_speed.text = "2.5"
    turn_dampings = [0] * len(placemarks)
    if photo_spacing is not None:
        first_properties = placemarks[0]["properties"]
        auto_flight_speed.text = str(first_properties["speed"])
        if not template:
            create_start_action_group(folder, first_properties["gimbal_angle"])
        turn_dampings = turn_damping_distances(placemarks)

    lines = flight_lines(placemarks)
    lens_index = DRONE_PARAMS[drone_type].get("DJI_LENS_INDEX")
    for placemark, turn_damping in zip(placemarks, turn_dampings, strict=True):
        placemark = create_placemark(
            placemark,
            lines,
            lens_index,
            photo_spacing,
            turn_damping,
            template,
        )
        folder.append(placemark)

    if template:
        add_payload_param(folder, lens_index)

    return folder


def create_kml(mission_config, folder):
    kml = ET.Element("kml")
    kml.set("xmlns", "http://www.opengis.net/kml/2.2")
    kml.set("xmlns:wpml", "http://www.dji.com/wpmz/1.0.2")

    document = ET.SubElement(kml, "Document")
    document.append(mission_config)
    document.append(folder)

    return kml


def create_xml(
    placemarks,
    global_height,
    output_file_path: str | None = None,
    drone_type: DroneType = DroneType.DJI_MINI_4_PRO,
    flight_mode: FlightMode = FlightMode.WAYLINES,
):
    mission_config = create_mission_config(global_height, drone_type)
    folder = create_folder(placemarks, global_height, drone_type, flight_mode)
    kml = create_kml(mission_config, folder)
    wpml = ET.tostring(kml, encoding="UTF-8", xml_declaration=True)

    # Older callers passed a directory to write into
    if output_file_path and os.path.isdir(output_file_path):
        output_file_path = os.path.join(output_file_path, "output.kmz")
    output_file_name = resolve_output_path(output_file_path, suffix=".kmz")

    with zipfile.ZipFile(output_file_name, "w") as kmz:
        # Pilot 2 rejects a KMZ without the template it would have written itself
        if DRONE_PARAMS[drone_type]["DJI_APP"] == DjiApp.PILOT_2:
            template_folder = create_folder(
                placemarks, global_height, drone_type, flight_mode, template=True
            )
            template = create_kml(mission_config, template_folder)
            kmz.writestr(
                "wpmz/template.kml",
                ET.tostring(template, encoding="UTF-8", xml_declaration=True),
            )
        kmz.writestr("wpmz/waylines.wpml", wpml)

    return output_file_name


def create_wpml(
    placemark_geojson: str | FeatureCollection | dict,
    output_file_path: str | None = None,
    drone_type: DroneType = DroneType.DJI_MINI_4_PRO,
    flight_mode: FlightMode = FlightMode.WAYLINES,
):
    """Arguments:
        placemark_geojson: The placemark coordinates to be included in the flightplan mission
        output_file_path: Destination path for the generated .kmz file.
            An existing directory is also accepted, in which case output.kmz
            is written inside it. Defaults to a temporary file, which the
            caller is responsible for removing.
        drone_type: Sets the drone identifiers DJI apps check on import.
        flight_mode: In waylines mode, placemarks with a photo_spacing are
            shot continuously by distance, as DJI Pilot 2 does.
    Returns:
        Path to the generated .kmz file.
    """
    # global height is taken from the first point
    try:
        global_height = placemark_geojson["features"][0]["geometry"]["coordinates"][2]
    except IndexError:
        global_height = 100

    placemarks = placemark_geojson["features"]

    output_file = create_xml(
        placemarks, global_height, output_file_path, drone_type, flight_mode
    )

    return output_file


def main(args_list: list[str] | None = None):
    parser = argparse.ArgumentParser(
        description="Generate wpml file for drone missions."
    )
    parser.add_argument(
        "--placemark",
        required=True,
        type=str,
        help="The placemark geojson file to be included in the flightplan mission",
    )
    parser.add_argument(
        "--outfile",
        required=True,
        type=str,
        help="The output file path for the wpml file",
    )
    args = parser.parse_args(args_list)

    with open(args.placemark) as infile:
        placemarks = infile.read()

    create_wpml(geojson.loads(placemarks), args.outfile)


if __name__ == "__main__":
    main()
