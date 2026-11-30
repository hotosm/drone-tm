.pragma library

.import "geometry.js" as Geo
.import "parameters.js" as Params
.import "grid.js" as Grid
.import "drone_specs.js" as Specs
.import "terrain.js" as Terrain

// Keeps a drone clear of a no-fly zone despite GPS error, wind and turn overshoot.
var NO_FLY_ZONE_CLEARANCE_METERS = 20;

// ============================================================================
// Flightplan generation - main entry point
// Port of create_flightplan.py and waypoints.py::create_waypoint
// ============================================================================

// Generate a complete flightplan from a polygon AOI
//
// Parameters:
//   polygonCoords - Array of [lon, lat] coordinate pairs (WGS84)
//   config - Object with:
//     agl: altitude above ground level (m)
//     gsd: ground sampling distance (cm/px), optional (overrides agl)
//     forwardOverlap: forward overlap percentage (default 70)
//     sideOverlap: side overlap percentage (default 70)
//     rotationAngle: grid rotation in degrees (default 0, auto-calculated)
//     flightMode: "waylines" or "waypoints" (default "waylines")
//     droneType: drone type key (default "DJI_MINI_4_PRO")
//     gimbalAngle: gimbal angle string (default "-80")
//     imageInterval: seconds between photos (default 2)
//     noFlyZones: array of [lon, lat] rings the flight must stay clear of
//     takeoffPoint: {lon, lat}, required with noFlyZones
//
// Throws if the flight there and back can't avoid a no-fly zone. A final
// no-photo waypoint is added if the direct line home is blocked.
//
// Returns:
//   Object with:
//     geojson: GeoJSON FeatureCollection of waypoints
//     batteryWarning: boolean
//     noFlyReturnWarning: true if returning home early would cross a no-fly zone
//     estimatedFlightTimeMinutes: number
//     parameters: calculated flight parameters
//
function generate(polygonCoords, config) {
    // Defaults
    var agl = config.agl || 115;
    var gsd = config.gsd || null;
    var forwardOverlap = config.forwardOverlap || 70;
    var sideOverlap = config.sideOverlap || 70;
    var rotationAngle = config.rotationAngle || 0;
    var autoRotation = (config.autoRotation !== undefined) ? config.autoRotation : true;
    var flightMode = config.flightMode || Specs.FlightMode.WAYLINES;
    var droneType = config.droneType || Specs.DroneType.DJI_MINI_4_PRO;
    var gimbalAngle = config.gimbalAngle || Specs.GimbalAngle.OFF_NADIR;
    var imageInterval = config.imageInterval || 2;
    var pilot2 = Specs.PILOT_2_DRONES.indexOf(droneType) !== -1;

    // Pilot 2 maps at nadir
    if (pilot2) {
        gimbalAngle = Specs.GimbalAngle.NADIR;
    }

    // If user specifies clockwise rotation, convert to counter-clockwise
    rotationAngle = 360 - rotationAngle;

    // Calculate flight parameters
    var parameters = Params.calculateParameters(
        forwardOverlap, sideOverlap, agl, gsd, imageInterval, droneType
    );

    if (gsd) {
        agl = parameters.altitude_above_ground_level;
    }

    var sideSpacing = parameters.side_spacing;
    var forwardSpacing = parameters.forward_spacing;

    // https://github.com/hotosm/drone-tm/issues/751
    // In waylines mode photos are triggered on a fixed 2s timer, so the actual
    // E-W photo gap is ground_speed * image_interval. When ground_speed is
    // clamped (e.g. 11.5 m/s on DJI drones), the real gap shrinks below
    // forward_spacing and effective E-W overlap creeps above the requested
    // value. N-S spacing is purely geometric and unaffected, so we get
    // asymmetric coverage. Tighten side_spacing to match if needed.
    // Waypoints mode is untouched (no timer; photos land at the waypoints).
    // Pilot 2 drones shoot by distance, so have no timer gap
    if (flightMode === Specs.FlightMode.WAYLINES && !pilot2) {
        var groundSpeedParam = parameters.ground_speed;
        var forwardPhotoHeight = parameters.forward_photo_height;
        var sidePhotoWidth = parameters.side_photo_width;
        var actualForwardSpacing = groundSpeedParam * imageInterval;
        if (forwardPhotoHeight > 0 && sidePhotoWidth > 0 &&
            actualForwardSpacing < forwardSpacing) {
            var matchedSideSpacing =
                sidePhotoWidth * actualForwardSpacing / forwardPhotoHeight;
            if (matchedSideSpacing < sideSpacing) {
                sideSpacing = matchedSideSpacing;
            }
            forwardSpacing = actualForwardSpacing;
        }
    }

    // Project polygon to EPSG:3857 for meter-based calculations
    var poly3857 = [];
    for (var i = 0; i < polygonCoords.length; i++) {
        var projected = Geo.toMercator(polygonCoords[i][0], polygonCoords[i][1]);
        poly3857.push({ x: projected.x, y: projected.y });
    }

    // Auto-calculate rotation angle if enabled
    if (autoRotation && (rotationAngle === 0 || rotationAngle === 360)) {
        rotationAngle = Grid.calculateOptimalRotationAngle(poly3857);
    }

    // Omit sideOverlap to match the Python grid's default corner threshold.
    var grid = Grid.generateGridInAoi(
        poly3857, forwardSpacing, sideSpacing, rotationAngle
    );

    // Create flight path with snake pattern
    var path = Grid.createPath(
        grid, forwardSpacing, rotationAngle, poly3857, gimbalAngle
    );

    var noFlyZones = projectRings(config.noFlyZones || []);
    // Mercator stretches distances away from the equator
    var latitudeRadians = polygonCoords[0][1] * Math.PI / 180;
    var noFlyClearance = NO_FLY_ZONE_CLEARANCE_METERS / Math.cos(latitudeRadians);
    if (noFlyZones.length > 0) {
        path = Grid.removeNoFlyPoints(path, noFlyZones, noFlyClearance);
    }

    // Debug: log grid and path sizes for diagnostics
    // (console.log outputs to QField log via Qt message handler)
    console.log("DroneTM grid: " + grid.length + " points, path: " + path.length +
        " points, rotation: " + rotationAngle.toFixed(1) +
        ", spacing: " + forwardSpacing.toFixed(1) + "x" + sideSpacing.toFixed(1) +
        "m, mode: " + flightMode);

    // Simplify to waylines if requested
    var waypoints;
    if (flightMode === Specs.FlightMode.WAYLINES) {
        waypoints = Grid.removeMiddlePoints(path);
    } else {
        waypoints = path;
    }

    var noFlyReturnWarning = false;
    if (noFlyZones.length > 0) {
        var route = routeRoundTrip(waypoints, config.takeoffPoint, noFlyZones, noFlyClearance);
        waypoints = route.waypoints;
        noFlyReturnWarning = route.returnWarning;
    }

    // Calculate total distance and flight time
    var totalDistance = 0;
    for (var d = 0; d < waypoints.length - 1; d++) {
        totalDistance += Geo.distance(
            waypoints[d].x, waypoints[d].y,
            waypoints[d + 1].x, waypoints[d + 1].y
        );
    }

    var groundSpeed = parameters.ground_speed;
    var estimatedFlightTimeMinutes = 0;
    if (groundSpeed > 0) {
        estimatedFlightTimeMinutes = (totalDistance / groundSpeed) / 60;
    }

    // Check battery life
    var batteryWarning = false;
    var specs = Specs.DRONE_SPECS[droneType];
    if (specs && specs.max_battery_life_minutes) {
        var batteryLife = specs.max_battery_life_minutes.tested_value ||
                          specs.max_battery_life_minutes.quoted_value;
        if (estimatedFlightTimeMinutes > (batteryLife * 0.8)) {
            batteryWarning = true;
        }
    }

    // Convert waypoints to GeoJSON (back to WGS84)
    var features = [];
    for (var wi = 0; wi < waypoints.length; wi++) {
        var wp = waypoints[wi];
        var wgs = Geo.toWgs84(wp.x, wp.y);
        features.push({
            type: "Feature",
            geometry: {
                type: "Point",
                coordinates: [wgs.lon, wgs.lat]
            },
            properties: {
                index: wi,
                heading: wp.angle,
                take_photo: wp.take_photo,
                gimbal_angle: wp.gimbal_angle
            }
        });
        if (pilot2) {
            // Tells the DJI writer to shoot by distance
            features[wi].properties.photo_spacing = forwardSpacing;
        }
    }

    var geojson = {
        type: "FeatureCollection",
        features: features
    };

    return {
        geojson: geojson,
        batteryWarning: batteryWarning,
        noFlyReturnWarning: noFlyReturnWarning,
        estimatedFlightTimeMinutes: Math.round(estimatedFlightTimeMinutes * 100) / 100,
        parameters: parameters
    };
}

// Finish a path, keeping the flight there and back clear of no-fly zones
function routeRoundTrip(waypoints, takeoffPoint, zones, clearance) {
    if (!takeoffPoint) {
        throw new Error("Set a takeoff point first: this project has no-fly zones.");
    }
    var home = Geo.toMercator(takeoffPoint.lon, takeoffPoint.lat);
    var route = waypoints.length > 0
        ? Grid.addReturnHomeWaypoint(waypoints, home, zones, clearance)
        : waypoints;
    if (route.length === 0 || !Grid.roundTripIsClear(route, home, zones, clearance)) {
        throw new Error(
            "This flight plan would enter a no-fly zone, or pass within " +
            NO_FLY_ZONE_CLEARANCE_METERS + " m of one. " +
            "Move the takeoff point, or split the task around the zone."
        );
    }
    return {
        waypoints: route,
        returnWarning: !Grid.everyWaypointHasClearReturn(route, home, zones, clearance)
    };
}

function projectRings(rings) {
    var projected = [];
    for (var r = 0; r < rings.length; r++) {
        var ring = [];
        for (var i = 0; i < rings[r].length; i++) {
            ring.push(Geo.toMercator(rings[r][i][0], rings[r][i][1]));
        }
        projected.push(ring);
    }
    return projected;
}

// Add DEM elevations to a flightplan GeoJSON and create placemarks
// This is called from QML after DEM sampling has been done via ExpressionEvaluator
//
// Parameters:
//   geojson - FeatureCollection with elevation in coordinates[2]
//   parameters - flight parameters from generate()
//   flightMode - "waylines" or "waypoints"
//   takeoffElevation - DEM elevation at takeoff point (null to use first waypoint)
//   threshold - AGL deviation threshold for terrain following (default 5m)
//
// Returns:
//   Updated GeoJSON FeatureCollection with altitude/speed properties
function applyTerrainFollowing(geojson, parameters, flightMode, takeoffElevation, threshold) {
    if (threshold === undefined) threshold = 5;

    // Add altitude/speed properties based on elevation
    var placemarks = Terrain.createPlacemarks(geojson, parameters, takeoffElevation);

    // For waylines mode, simplify to terrain-aware waylines
    // This removes intermediate points while maintaining AGL within threshold
    if (flightMode === Specs.FlightMode.WAYLINES) {
        placemarks = Terrain.waypoints2waylines(placemarks, threshold);
    }

    return placemarks;
}
