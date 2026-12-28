"""Tests for trimming terrain-following waypoints down to waylines."""

import pytest
from drone_flightplan.terrain_following_waylines import waypoints2waylines

THRESHOLD = 5


def make_plan(altitudes):
    """One dummy takeoff point, then one eastward line with the given altitudes."""

    def feature(index, lon, altitude, heading):
        return {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, 0, altitude]},
            "properties": {"index": index, "heading": heading},
        }

    line = [
        feature(i + 1, 0.001 * i, altitude, 90) for i, altitude in enumerate(altitudes)
    ]
    return {
        "type": "FeatureCollection",
        "features": [feature(0, 0, altitudes[0], 0), *line],
    }


def kept_positions(altitudes):
    plan = waypoints2waylines(make_plan(altitudes), THRESHOLD)
    return [
        round(f["geometry"]["coordinates"][0] / 0.001) for f in plan["features"][1:]
    ]


@pytest.mark.parametrize(
    ("altitudes", "expected"),
    [
        pytest.param([100] * 11, [0, 10], id="flat"),
        pytest.param(
            [100, 100, 100, 140, 100, 100, 100, 100, 130, 100, 100],
            [0, 2, 3, 4, 7, 8, 9, 10],
            id="second ridge after the first is kept",
        ),
    ],
)
def test_keeps_every_point_needed_to_follow_terrain(altitudes, expected):
    assert kept_positions(altitudes) == expected
