import argparse
from enum import Enum

from drone_flightplan.enums import DjiApp


class StrEnum(str, Enum):
    """Wrapper for string enums, until Python 3.11 upgrade."""


class DroneType(StrEnum):
    DJI_MINI_4_PRO = "DJI_MINI_4_PRO"
    DJI_AIR_3 = "DJI_AIR_3"
    DJI_MINI_5_PRO = "DJI_MINI_5_PRO"
    DJI_MAVIC_3T = "DJI_MAVIC_3T"
    DJI_MAVIC_3TA = "DJI_MAVIC_3TA"
    POTENSIC_ATOM_1 = "POTENSIC_ATOM_1"
    POTENSIC_ATOM_2 = "POTENSIC_ATOM_2"
    QGROUNDCONTROL = "QGROUNDCONTROL"
    LITCHI = "LITCHI"


# Battery life is calculated using a constant average speed of 11.5 m/s, using
# the quoted max flight time and the speed of the drone used for that test from the manufacturer.
# For any drones which are added that have a max speed of less than 11.5 m/s, it shouldn't be relevant
# as they can't get to that speed anyway, so we can just use the estimated battery life at those drones'
# maximum speeds.
# Results were estimated based on simulating a moderate drag force on the drone during flight
# at 11.5 m/s. TODO - Will need testing to see how realistic these speeds are.
DRONE_SPECS = {
    DroneType.DJI_MINI_4_PRO: {
        # 1/1.3-inch CMOS
        # 4:3 (or 16:9 cropped)
        # Testing speed is in kmph
        "max_battery_life_minutes": {"quoted_value": 34, "tested_value": 21.6},
        "sensor_height_mm": 7.2,
        "sensor_width_mm": 9.6,
        "equiv_focal_length_mm": 24,
        "image_width_px": 4032,  # taken from actual files, at 12MP
    },
    DroneType.DJI_AIR_3: {
        # 1/1.3-inch CMOS
        # 4:3 (or 16:9 cropped)
        "max_battery_life_minutes": {"quoted_value": 46, "tested_value": 28.8},
        "sensor_height_mm": 7.2,
        "sensor_width_mm": 9.6,
        "equiv_focal_length_mm": 24,
        "image_width_px": 4032,  # at 12MP
    },
    DroneType.DJI_MINI_5_PRO: {
        # 1-inch CMOS
        # 4:3 (or 16:9 cropped)
        "max_battery_life_minutes": {"quoted_value": 36, "tested_value": 21.6},
        "sensor_height_mm": 9.6,
        "sensor_width_mm": 12.8,
        "equiv_focal_length_mm": 24,
        "image_width_px": 4032,  # at 12MP
    },
    DroneType.DJI_MAVIC_3T: {
        # Thermal camera: 640x512 px, 12 µm pitch, 9.1 mm focal length
        "max_battery_life_minutes": {"quoted_value": 45, "tested_value": 28},
        "sensor_height_mm": 6.144,
        "sensor_width_mm": 7.68,
        "equiv_focal_length_mm": 40,
        "image_width_px": 640,
    },
    DroneType.DJI_MAVIC_3TA: {
        # Thermal camera: 640x512 px, 8 µm pitch, 9.1 mm focal length
        "max_battery_life_minutes": {"quoted_value": 45, "tested_value": 28},
        "sensor_height_mm": 4.096,
        "sensor_width_mm": 5.12,
        "equiv_focal_length_mm": 60,
        "image_width_px": 640,
    },
    DroneType.POTENSIC_ATOM_1: {
        # 1/3-inch CMOS
        # 4:3 (or 16:9 cropped)
        "max_battery_life_minutes": {"quoted_value": 32, "tested_value": 18},
        "sensor_height_mm": 4.80,
        "sensor_width_mm": 6.40,
        "equiv_focal_length_mm": 26,
        # FIXME check actual files to confirm image_width_px
        # FIXME, then re-calc constant in dict below
        "image_width_px": 4608,
    },
    DroneType.POTENSIC_ATOM_2: {
        # 1/2-inch CMOS
        # 4:3 (or 16:9 cropped)
        # FIXME untested max battery life, so using 80% of
        # FIXME quoted value to be conservative
        "max_battery_life_minutes": {"quoted_value": 32, "tested_value": 25},
        "sensor_height_mm": 4.80,
        "sensor_width_mm": 6.40,
        "equiv_focal_length_mm": 26,
        "image_width_px": 4608,
    },
    # FIXME these params can vary widely. We need a way for user to input
    # FIXME the current values are simply for testing
    # FIXME all values below need to be changed
    DroneType.QGROUNDCONTROL: {
        "sensor_height_mm": 7.2,
        "sensor_width_mm": 9.6,
        "equiv_focal_length_mm": 24,
        "image_width_px": 4032,
    },
    DroneType.LITCHI: {
        "sensor_height_mm": 7.2,
        "sensor_width_mm": 9.6,
        "equiv_focal_length_mm": 24,
        "image_width_px": 4032,
    },
}
# NOTE see calculate_parameters._calculate_constants
# 1. First get an accurate sensor width and height for the CMOS size
#    https://commonlands.com/blogs/technical/cmos-sensor-size
# 2. Next we must calculate the ACTUAL focal length, not the
#    EQUIVALENT focal length (for a 35mm camera).
# 3. Calculate the horizontal and vertical field of views using the formulas
#    below.
# 4. Calculate the GSD to AGL constant conversion factor with the formula below.abs
#    (we use this to calculate the altitude to fly, given a set GSD in cm/px)
#
# Here is a spreadsheet of DJI Drone specs:
#   https://docs.google.com/spreadsheets/d/15QyC3Y0HT1-zZm3nhE_2hRYHh6y5AnwBnO32uFtwNTw
#
# Some resources for double checking work:
#   https://www.scantips.com/lights/fieldofview.html
#   https://ardupilot.org/planner/docs/mission-planner-flight-plan.html
#   https://github.com/spifftek70/Drone-Footprints
#   https://github.com/OpenDroneMap/ODM/tree/master/contrib/orthorectify
# -------------------------------------------------------------
#
# - Vertical Field of View (FOV):
#   Formula: Vertical FOV = 2 * tan⁻¹(sensor height / 2 * focal length) * 180 / math.pi
#
# - Horizontal Field of View (FOV):
#   Formula: Horizontal FOV = 2 * tan⁻¹(sensor width / 2 * focal length) * 180 / math.pi
#
#   The typical GSD formula (for width only, in cm/px) is:
#      GSD = (AGL * sensor_width_mm) / (focal_length_mm * image_width_px) * 100
#   so our constant is
#      AGL/GSD = (focal_length_mm * image_width_px) / (sensor_width_mm * 100)
#   And we use it like so
#      AGL = GSD_cm_per_px * GSD_TO_AGL_CONST
#
# MAX_GROUND_SPEED (m/s) caps the timer-based speed. Pilot 2 drones shoot by
# distance, so always fly at it. 7.0 and 8.0 are field tested. 11.5 stays
# under 12 m/s, above which the DJI RC2 resets the speed to 2.5 m/s.
# DJI_ENUM_VALUES and DJI_LENS_INDEX are only needed for Pilot 2, which checks
# the exact model on import. DJI spells "visible" as "visable".
DRONE_PARAMS = {
    DroneType.DJI_MINI_4_PRO: {
        "VERTICAL_FOV": 0.99,
        "HORIZONTAL_FOV": 1.25,
        "GSD_TO_AGL_CONST": 27.95,
        "OUTPUT_FORMAT": "DJI_WMPL",
        "MAX_GROUND_SPEED": 11.5,
        "DJI_APP": DjiApp.FLY,
    },
    # NOTE Mini 4 Pro, Mini 3 Pro, and Air 3 all have same CMOS size
    # and focal length, so have the same stats here
    DroneType.DJI_AIR_3: {
        "VERTICAL_FOV": 0.99,
        "HORIZONTAL_FOV": 1.25,
        "GSD_TO_AGL_CONST": 27.95,
        "OUTPUT_FORMAT": "DJI_WMPL",
        "MAX_GROUND_SPEED": 11.5,
        "DJI_APP": DjiApp.FLY,
    },
    # NOTE the params are basically the same despite 1" CMOS, due to
    # increase in both actual_focal_length_mm and sensor_width_mm
    DroneType.DJI_MINI_5_PRO: {
        "VERTICAL_FOV": 0.99,
        "HORIZONTAL_FOV": 1.25,
        "GSD_TO_AGL_CONST": 27.95,
        "OUTPUT_FORMAT": "DJI_WMPL",
        "MAX_GROUND_SPEED": 11.5,
        "DJI_APP": DjiApp.FLY,
    },
    DroneType.DJI_MAVIC_3T: {
        "VERTICAL_FOV": 0.65,
        "HORIZONTAL_FOV": 0.80,
        "GSD_TO_AGL_CONST": 7.58,
        "OUTPUT_FORMAT": "DJI_WMPL",
        "MAX_GROUND_SPEED": 7.0,
        "DJI_APP": DjiApp.PILOT_2,
        # Not yet checked against a Pilot 2 export
        "DJI_ENUM_VALUES": (77, 1, 67, None),
        "DJI_LENS_INDEX": "wide,ir",
    },
    DroneType.DJI_MAVIC_3TA: {
        "VERTICAL_FOV": 0.44,
        "HORIZONTAL_FOV": 0.55,
        "GSD_TO_AGL_CONST": 11.36,
        "OUTPUT_FORMAT": "DJI_WMPL",
        "MAX_GROUND_SPEED": 7.0,
        "DJI_APP": DjiApp.PILOT_2,
        "DJI_ENUM_VALUES": (77, 0, 129, 2),
        "DJI_LENS_INDEX": "visable,ir",
    },
    DroneType.POTENSIC_ATOM_1: {
        "VERTICAL_FOV": 0.93,
        "HORIZONTAL_FOV": 1.17,
        "GSD_TO_AGL_CONST": 34.61,
        "OUTPUT_FORMAT": "POTENSIC_SQLITE",
        "MAX_GROUND_SPEED": 8.0,
    },
    DroneType.POTENSIC_ATOM_2: {
        "VERTICAL_FOV": 0.93,
        "HORIZONTAL_FOV": 1.17,
        "GSD_TO_AGL_CONST": 34.61,
        "OUTPUT_FORMAT": "POTENSIC_JSON",
        "MAX_GROUND_SPEED": 11.5,
    },
    # FIXME these params can vary widely. We need a way for user to input
    # FIXME the current values are simply for testing different output formats
    # FIXME everything below needs to be changed
    DroneType.QGROUNDCONTROL: {
        "VERTICAL_FOV": 0.99,
        "HORIZONTAL_FOV": 1.25,
        "GSD_TO_AGL_CONST": 27.95,
        "OUTPUT_FORMAT": "QGROUNDCONTROL",
        "MAX_GROUND_SPEED": 11.5,
    },
    DroneType.LITCHI: {
        "VERTICAL_FOV": 0.99,
        "HORIZONTAL_FOV": 1.25,
        "GSD_TO_AGL_CONST": 27.95,
        "OUTPUT_FORMAT": "LITCHI",
        "MAX_GROUND_SPEED": 11.5,
    },
}

PILOT_2_DRONES = tuple(
    drone
    for drone, params in DRONE_PARAMS.items()
    if params.get("DJI_APP") == DjiApp.PILOT_2
)

# Mapping and keeping track of known FC codes / camera identifiers to drone types
CAMERA_MODEL_ALIASES = {
    "FC8482": DroneType.DJI_MINI_4_PRO
    # Add more as we encounter them from supported drones
}


def drone_type_arg(value: str) -> DroneType:
    try:
        return DroneType[value.upper()]
    except KeyError:
        valid_options = ", ".join(DroneType.__members__)
        raise argparse.ArgumentTypeError(
            f"Invalid drone type '{value}'. Valid options are: {valid_options}"
        )
