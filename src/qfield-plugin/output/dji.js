.pragma library

// ============================================================================
// DJI WPML XML output format
// Port of output/dji.py
// ============================================================================

// Drone, drone sub, payload and payload sub enum values. DJI Fly uses the
// same for every drone. The M3T values are unverified.
var DJI_FLY_ENUM_VALUES = [68, 0, null, null];
var DJI_ENUM_VALUES = { DJI_MAVIC_3T: [77, 1, 67, null], DJI_MAVIC_3TA: [77, 0, 129, 2] };
var DJI_PAYLOAD_LENS_INDEX = { DJI_MAVIC_3T: "ir", DJI_MAVIC_3TA: "ir" };
var EARTH_RADIUS_M = 6371008.8;
// As in DJI Pilot 2's own exports
var MAX_TURN_DAMPING_M = 10;
var START_HOVER_SECONDS = 1;
// Pilot 2's own defaults
var PILOT_2_TAKEOFF_SECURITY_HEIGHT_M = 20;
var PILOT_2_TRANSITIONAL_SPEED = 15;
// As in Pilot 2's own exports, ahead of the imageFormat lenses
var PILOT_2_PAYLOAD_PARAMS = [
    ["payloadPositionIndex", "0"],
    ["dewarpingEnable", "0"],
    ["returnMode", "singleReturnFirst"],
    ["samplingRate", "240000"],
    ["scanningMode", "nonRepetitive"],
    ["modelColoringEnable", "0"]
];

// Build WPML XML string for DJI flight controller
// Uses string concatenation since QML JS has no XML DOM API
function createWpml(placemarks, globalHeight, droneType, flightMode) {
    return createDocument(placemarks, globalHeight, droneType, flightMode, false);
}

// Pilot 2 rejects a KMZ without the template it would have written itself.
// Returns null for DJI Fly drones, which don't need one.
function createTemplateKml(placemarks, globalHeight, droneType, flightMode) {
    if (DJI_ENUM_VALUES[droneType] === undefined) return null;
    return createDocument(placemarks, globalHeight, droneType, flightMode, true);
}

function createDocument(placemarks, globalHeight, droneType, flightMode, template) {
    if (globalHeight === undefined) globalHeight = 100;

    var xml = '<?xml version="1.0" encoding="UTF-8"?>\n';
    xml += '<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:wpml="http://www.dji.com/wpmz/1.0.2">\n';
    xml += '  <Document>\n';

    // Mission config
    var enumValues = DJI_ENUM_VALUES[droneType];
    xml += missionConfig(globalHeight, enumValues || DJI_FLY_ENUM_VALUES, enumValues !== undefined);

    // Folder with waypoints
    var features = placemarks.features;
    xml += '    <Folder>\n';
    if (template) {
        xml += '      <wpml:templateType>waypoint</wpml:templateType>\n';
        xml += '      <wpml:templateId>0</wpml:templateId>\n';
        xml += templateSettings(globalHeight);
    } else {
        xml += '      <wpml:templateId>0</wpml:templateId>\n';
        xml += '      <wpml:executeHeightMode>relativeToStartPoint</wpml:executeHeightMode>\n';
        xml += '      <wpml:waylineId>0</wpml:waylineId>\n';
        // Pilot 2 shows the mission's progress against these
        var legs = legDistances(features);
        var distance = 0;
        var duration = 0;
        for (var leg = 0; leg < legs.length; leg++) {
            distance += legs[leg];
            duration += legs[leg] / features[leg].properties.speed;
        }
        xml += '      <wpml:distance>' + Math.round(distance * 100) / 100 + '</wpml:distance>\n';
        xml += '      <wpml:duration>' + Math.round(duration * 100) / 100 + '</wpml:duration>\n';
    }
    xml += '      <wpml:globalWaypointTurnMode>toPointAndStopWithDiscontinuityCurvature</wpml:globalWaypointTurnMode>\n';
    xml += '      <wpml:globalUseStraightLine>1</wpml:globalUseStraightLine>\n';

    // Only Pilot 2 drones have a photo_spacing
    var photoSpacing = null;
    if (flightMode === "waylines" && features.length > 0 &&
        features[0].properties.photo_spacing !== undefined) {
        photoSpacing = features[0].properties.photo_spacing;
    }

    var turnDampings = null;
    if (photoSpacing === null) {
        xml += '      <wpml:autoFlightSpeed>2.5</wpml:autoFlightSpeed>\n';
    } else {
        xml += '      <wpml:autoFlightSpeed>' + features[0].properties.speed + '</wpml:autoFlightSpeed>\n';
        if (!template) xml += startActionGroup(features[0].properties.gimbal_angle);
        turnDampings = turnDampingDistances(features);
    }

    var lines = flightLines(features);
    var lensIndex = DJI_PAYLOAD_LENS_INDEX[droneType] || null;

    for (var i = 0; i < features.length; i++) {
        var turnDamping = turnDampings === null ? 0 : turnDampings[i];
        xml += placemark(features[i], lines, lensIndex, photoSpacing, turnDamping, template);
    }

    if (template) xml += payloadParam(lensIndex);

    xml += '    </Folder>\n';
    xml += '  </Document>\n';
    xml += '</kml>\n';

    return xml;
}

function missionConfig(globalHeight, enumValues, isPilot2) {
    var xml = '    <wpml:missionConfig>\n';
    xml += '      <wpml:flyToWaylineMode>safely</wpml:flyToWaylineMode>\n';
    xml += '      <wpml:finishAction>goHome</wpml:finishAction>\n';
    xml += '      <wpml:exitOnRCLost>goContinue</wpml:exitOnRCLost>\n';
    var transitionalSpeed = 2.5;
    if (isPilot2) {
        xml += '      <wpml:takeOffSecurityHeight>' + PILOT_2_TAKEOFF_SECURITY_HEIGHT_M + '</wpml:takeOffSecurityHeight>\n';
        transitionalSpeed = PILOT_2_TRANSITIONAL_SPEED;
    }
    xml += '      <wpml:globalTransitionalSpeed>' + transitionalSpeed + '</wpml:globalTransitionalSpeed>\n';
    xml += '      <wpml:globalRTHHeight>' + globalHeight + '</wpml:globalRTHHeight>\n';
    xml += '      <wpml:droneInfo>\n';
    xml += '        <wpml:droneEnumValue>' + enumValues[0] + '</wpml:droneEnumValue>\n';
    xml += '        <wpml:droneSubEnumValue>' + enumValues[1] + '</wpml:droneSubEnumValue>\n';
    xml += '      </wpml:droneInfo>\n';
    if (enumValues[2] !== null) {
        xml += '      <wpml:payloadInfo>\n';
        xml += '        <wpml:payloadEnumValue>' + enumValues[2] + '</wpml:payloadEnumValue>\n';
        if (enumValues[3] !== null) {
            xml += '        <wpml:payloadSubEnumValue>' + enumValues[3] + '</wpml:payloadSubEnumValue>\n';
        }
        xml += '        <wpml:payloadPositionIndex>0</wpml:payloadPositionIndex>\n';
        xml += '      </wpml:payloadInfo>\n';
    }
    xml += '    </wpml:missionConfig>\n';
    return xml;
}

// The waypoint template header Pilot 2 needs to import a route
function templateSettings(globalHeight) {
    var xml = '      <wpml:waylineCoordinateSysParam>\n';
    xml += '        <wpml:coordinateMode>WGS84</wpml:coordinateMode>\n';
    xml += '        <wpml:heightMode>relativeToStartPoint</wpml:heightMode>\n';
    xml += '      </wpml:waylineCoordinateSysParam>\n';
    xml += '      <wpml:globalHeight>' + globalHeight + '</wpml:globalHeight>\n';
    xml += '      <wpml:gimbalPitchMode>manual</wpml:gimbalPitchMode>\n';
    xml += '      <wpml:globalWaypointHeadingParam>\n';
    xml += '        <wpml:waypointHeadingMode>followWayline</wpml:waypointHeadingMode>\n';
    xml += '      </wpml:globalWaypointHeadingParam>\n';
    return xml;
}

// Pilot 2 shoots the template's imageFormat lenses, not each action's
function payloadParam(lensIndex) {
    var xml = '      <wpml:payloadParam>\n';
    for (var i = 0; i < PILOT_2_PAYLOAD_PARAMS.length; i++) {
        var tag = PILOT_2_PAYLOAD_PARAMS[i][0];
        xml += '        <wpml:' + tag + '>' + PILOT_2_PAYLOAD_PARAMS[i][1] + '</wpml:' + tag + '>\n';
    }
    xml += '        <wpml:imageFormat>' + lensIndex + '</wpml:imageFormat>\n';
    xml += '      </wpml:payloadParam>\n';
    return xml;
}

// Template waypoints set their own height, speed, heading and turn
function templateWaypointSettings(height) {
    var xml = '        <wpml:ellipsoidHeight>' + height + '</wpml:ellipsoidHeight>\n';
    xml += '        <wpml:height>' + height + '</wpml:height>\n';
    xml += '        <wpml:useGlobalHeight>0</wpml:useGlobalHeight>\n';
    xml += '        <wpml:useGlobalSpeed>0</wpml:useGlobalSpeed>\n';
    xml += '        <wpml:useGlobalHeadingParam>0</wpml:useGlobalHeadingParam>\n';
    xml += '        <wpml:useGlobalTurnParam>0</wpml:useGlobalTurnParam>\n';
    return xml;
}

function placemark(feature, lines, lensIndex, photoSpacing, turnDamping, template) {
    var props = feature.properties;
    var coords = feature.geometry.coordinates;
    var index = props.index;
    var lon = coords[0];
    var lat = coords[1];
    var executeHeight = (coords.length > 2) ? coords[2] : 100;
    var speed = props.speed || 2.5;
    var heading = props.heading;
    var gimbal = props.gimbal_angle;
    var takePhoto = props.take_photo;

    var xml = '      <Placemark>\n';
    xml += '        <Point>\n';
    xml += '          <coordinates>' + lon + ',' + lat + '</coordinates>\n';
    xml += '        </Point>\n';
    xml += '        <wpml:index>' + index + '</wpml:index>\n';
    if (template) {
        xml += templateWaypointSettings(executeHeight);
    } else {
        xml += '        <wpml:executeHeight>' + executeHeight + '</wpml:executeHeight>\n';
    }
    xml += '        <wpml:waypointSpeed>' + speed + '</wpml:waypointSpeed>\n';

    // Heading
    xml += '        <wpml:waypointHeadingParam>\n';
    xml += '          <wpml:waypointHeadingMode>followWayline</wpml:waypointHeadingMode>\n';
    xml += '          <wpml:waypointHeadingAngle>' + heading + '</wpml:waypointHeadingAngle>\n';
    xml += '          <wpml:waypointPoiPoint>0.000000,0.000000,0.000000</wpml:waypointPoiPoint>\n';
    xml += '          <wpml:waypointHeadingAngleEnable>1</wpml:waypointHeadingAngleEnable>\n';
    xml += '        </wpml:waypointHeadingParam>\n';

    // With no damping distance the drone stops at the waypoint
    var turnMode = turnDamping > 0 ? 'coordinateTurn' : 'toPointAndStopWithDiscontinuityCurvature';
    xml += '        <wpml:waypointTurnParam>\n';
    xml += '          <wpml:waypointTurnMode>' + turnMode + '</wpml:waypointTurnMode>\n';
    xml += '          <wpml:waypointTurnDampingDist>' + turnDamping + '</wpml:waypointTurnDampingDist>\n';
    xml += '        </wpml:waypointTurnParam>\n';
    xml += '        <wpml:useStraightLine>1</wpml:useStraightLine>\n';

    // Pilot 2 drones shoot by distance, like Pilot 2's own missions
    if (photoSpacing !== null) {
        xml += continuousShootingGroups(index, lines, photoSpacing, gimbal, lensIndex);
        xml += '      </Placemark>\n';
        return xml;
    }

    // Action group 1: photo or gimbal rotate at waypoint
    xml += '        <wpml:actionGroup>\n';
    xml += '          <wpml:actionGroupId>1</wpml:actionGroupId>\n';
    xml += '          <wpml:actionGroupStartIndex>' + index + '</wpml:actionGroupStartIndex>\n';
    xml += '          <wpml:actionGroupEndIndex>' + index + '</wpml:actionGroupEndIndex>\n';
    xml += '          <wpml:actionGroupMode>parallel</wpml:actionGroupMode>\n';
    xml += '          <wpml:actionTrigger>\n';
    xml += '            <wpml:actionTriggerType>reachPoint</wpml:actionTriggerType>\n';
    xml += '          </wpml:actionTrigger>\n';

    // Waylines mode uses the manual photo timer
    if (takePhoto) {
        xml += takePhotoAction("1", lensIndex);
    } else {
        xml += gimbalRotateAction("0", gimbal);
    }

    xml += '        </wpml:actionGroup>\n';

    // Action group 3: smooth gimbal rotation
    xml += smoothGimbalGroup(index, gimbal);

    xml += '      </Placemark>\n';
    return xml;
}

function takePhotoAction(actionId, lensIndex) {
    var xml = '          <wpml:action>\n';
    xml += '            <wpml:actionId>' + actionId + '</wpml:actionId>\n';
    xml += '            <wpml:actionActuatorFunc>takePhoto</wpml:actionActuatorFunc>\n';
    xml += '            <wpml:actionActuatorFuncParam>\n';
    xml += '              <wpml:payloadPositionIndex>0</wpml:payloadPositionIndex>\n';
    if (lensIndex !== null) {
        xml += '              <wpml:payloadLensIndex>' + lensIndex + '</wpml:payloadLensIndex>\n';
        xml += '              <wpml:useGlobalPayloadLensIndex>0</wpml:useGlobalPayloadLensIndex>\n';
    }
    xml += '            </wpml:actionActuatorFuncParam>\n';
    xml += '          </wpml:action>\n';
    return xml;
}

// First and last index of each run of two or more same-heading waypoints.
// Lone waypoints, such as the take-off point, are not flight lines.
function flightLines(features) {
    var lines = [];
    var start = 0;
    for (var i = 1; i <= features.length; i++) {
        var runEnds = i === features.length ||
            features[i].properties.heading !== features[start].properties.heading;
        if (!runEnds) continue;
        if (i - 1 > start) lines.push([start, i - 1]);
        start = i;
    }
    return lines;
}

// Shoot every photoSpacing metres along each flight line, not in turns
function continuousShootingGroups(index, lines, photoSpacing, gimbalAngle, lensIndex) {
    var xml = '';
    for (var n = 0; n < lines.length; n++) {
        var start = lines[n][0];
        var end = lines[n][1];
        if (index === start) {
            xml += '        <wpml:actionGroup>\n';
            xml += '          <wpml:actionGroupId>' + (2 * n) + '</wpml:actionGroupId>\n';
            xml += '          <wpml:actionGroupStartIndex>' + start + '</wpml:actionGroupStartIndex>\n';
            xml += '          <wpml:actionGroupEndIndex>' + end + '</wpml:actionGroupEndIndex>\n';
            xml += '          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>\n';
            xml += '          <wpml:actionTrigger>\n';
            xml += '            <wpml:actionTriggerType>multipleDistance</wpml:actionTriggerType>\n';
            xml += '            <wpml:actionTriggerParam>' + photoSpacing + '</wpml:actionTriggerParam>\n';
            xml += '          </wpml:actionTrigger>\n';
            xml += gimbalRotateAction("0", gimbalAngle);
            xml += continuousShootingAction("1", true, lensIndex);
            xml += '        </wpml:actionGroup>\n';
        }
        if (index === end) {
            xml += '        <wpml:actionGroup>\n';
            xml += '          <wpml:actionGroupId>' + (2 * n + 1) + '</wpml:actionGroupId>\n';
            xml += '          <wpml:actionGroupStartIndex>' + end + '</wpml:actionGroupStartIndex>\n';
            xml += '          <wpml:actionGroupEndIndex>' + end + '</wpml:actionGroupEndIndex>\n';
            xml += '          <wpml:actionGroupMode>sequence</wpml:actionGroupMode>\n';
            xml += '          <wpml:actionTrigger>\n';
            xml += '            <wpml:actionTriggerType>reachPoint</wpml:actionTriggerType>\n';
            xml += '          </wpml:actionTrigger>\n';
            xml += continuousShootingAction("0", false, lensIndex);
            xml += '        </wpml:actionGroup>\n';
        }
    }
    return xml;
}

function continuousShootingAction(actionId, start, lensIndex) {
    var xml = '          <wpml:action>\n';
    xml += '            <wpml:actionId>' + actionId + '</wpml:actionId>\n';
    xml += '            <wpml:actionActuatorFunc>' +
        (start ? 'startContinuousShooting' : 'stopContinuousShooting') + '</wpml:actionActuatorFunc>\n';
    xml += '            <wpml:actionActuatorFuncParam>\n';
    xml += '              <wpml:payloadPositionIndex>0</wpml:payloadPositionIndex>\n';
    if (start) {
        xml += '              <wpml:useGlobalPayloadLensIndex>0</wpml:useGlobalPayloadLensIndex>\n';
    }
    xml += '              <wpml:payloadLensIndex>' + lensIndex + '</wpml:payloadLensIndex>\n';
    xml += '            </wpml:actionActuatorFuncParam>\n';
    xml += '          </wpml:action>\n';
    return xml;
}

// Point the camera before the route starts, then let it settle
function startActionGroup(gimbalAngle) {
    var xml = '      <wpml:startActionGroup>\n';
    xml += gimbalRotateAction("0", gimbalAngle);
    xml += '          <wpml:action>\n';
    xml += '            <wpml:actionId>1</wpml:actionId>\n';
    xml += '            <wpml:actionActuatorFunc>hover</wpml:actionActuatorFunc>\n';
    xml += '            <wpml:actionActuatorFuncParam>\n';
    xml += '              <wpml:hoverTime>' + START_HOVER_SECONDS + '</wpml:hoverTime>\n';
    xml += '            </wpml:actionActuatorFuncParam>\n';
    xml += '          </wpml:action>\n';
    xml += '      </wpml:startActionGroup>\n';
    return xml;
}

// Great-circle distance in metres
function groundDistance(a, b) {
    var rad = Math.PI / 180;
    var latTerm = Math.pow(Math.sin((b[1] - a[1]) * rad / 2), 2);
    var lonTerm = Math.cos(a[1] * rad) * Math.cos(b[1] * rad) *
        Math.pow(Math.sin((b[0] - a[0]) * rad / 2), 2);
    return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(latTerm + lonTerm));
}

// A third of the shorter neighbouring leg, up to MAX_TURN_DAMPING_M. The
// first and last waypoints get 0, so the drone stops there.
// Ground distance in metres from each waypoint to the next
function legDistances(features) {
    var legs = [];
    for (var i = 1; i < features.length; i++) {
        legs.push(groundDistance(features[i - 1].geometry.coordinates, features[i].geometry.coordinates));
    }
    return legs;
}

function turnDampingDistances(features) {
    var legs = [0].concat(legDistances(features), [0]);
    var dampings = [];
    for (var j = 0; j < features.length; j++) {
        var damping = Math.min(legs[j] / 3, legs[j + 1] / 3, MAX_TURN_DAMPING_M);
        dampings.push(Math.round(damping * 100) / 100);
    }
    return dampings;
}

function gimbalRotateAction(actionId, gimbalAngle) {
    var xml = '          <wpml:action>\n';
    xml += '            <wpml:actionId>' + actionId + '</wpml:actionId>\n';
    xml += '            <wpml:actionActuatorFunc>gimbalRotate</wpml:actionActuatorFunc>\n';
    xml += '            <wpml:actionActuatorFuncParam>\n';
    xml += '              <wpml:gimbalHeadingYawBase>aircraft</wpml:gimbalHeadingYawBase>\n';
    xml += '              <wpml:gimbalRotateMode>absoluteAngle</wpml:gimbalRotateMode>\n';
    xml += '              <wpml:gimbalPitchRotateEnable>1</wpml:gimbalPitchRotateEnable>\n';
    xml += '              <wpml:gimbalPitchRotateAngle>' + gimbalAngle + '</wpml:gimbalPitchRotateAngle>\n';
    xml += '              <wpml:gimbalRollRotateEnable>0</wpml:gimbalRollRotateEnable>\n';
    xml += '              <wpml:gimbalRollRotateAngle>0</wpml:gimbalRollRotateAngle>\n';
    xml += '              <wpml:gimbalYawRotateEnable>0</wpml:gimbalYawRotateEnable>\n';
    xml += '              <wpml:gimbalYawRotateAngle>0</wpml:gimbalYawRotateAngle>\n';
    xml += '              <wpml:gimbalRotateTimeEnable>0</wpml:gimbalRotateTimeEnable>\n';
    xml += '              <wpml:gimbalRotateTime>0</wpml:gimbalRotateTime>\n';
    xml += '              <wpml:payloadPositionIndex>0</wpml:payloadPositionIndex>\n';
    xml += '            </wpml:actionActuatorFuncParam>\n';
    xml += '          </wpml:action>\n';
    return xml;
}

function smoothGimbalGroup(index, gimbalAngle) {
    var xml = '        <wpml:actionGroup>\n';
    xml += '          <wpml:actionGroupId>3</wpml:actionGroupId>\n';
    xml += '          <wpml:actionGroupStartIndex>0</wpml:actionGroupStartIndex>\n';
    xml += '          <wpml:actionGroupEndIndex>1</wpml:actionGroupEndIndex>\n';
    xml += '          <wpml:actionGroupMode>parallel</wpml:actionGroupMode>\n';
    xml += '          <wpml:actionTrigger>\n';
    xml += '            <wpml:actionTriggerType>reachPoint</wpml:actionTriggerType>\n';
    xml += '          </wpml:actionTrigger>\n';
    xml += '          <wpml:action>\n';
    xml += '            <wpml:actionId>0</wpml:actionId>\n';
    xml += '            <wpml:actionActuatorFunc>gimbalEvenlyRotate</wpml:actionActuatorFunc>\n';
    xml += '            <wpml:actionActuatorFuncParam>\n';
    xml += '              <wpml:gimbalPitchRotateAngle>' + gimbalAngle + '</wpml:gimbalPitchRotateAngle>\n';
    xml += '              <wpml:gimbalRollRotateEnable>0</wpml:gimbalRollRotateEnable>\n';
    xml += '              <wpml:gimbalRollRotateAngle>0</wpml:gimbalRollRotateAngle>\n';
    xml += '              <wpml:gimbalYawRotateEnable>0</wpml:gimbalYawRotateEnable>\n';
    xml += '              <wpml:gimbalYawRotateAngle>0</wpml:gimbalYawRotateAngle>\n';
    xml += '              <wpml:gimbalRotateTimeEnable>0</wpml:gimbalRotateTimeEnable>\n';
    xml += '              <wpml:gimbalRotateTime>0</wpml:gimbalRotateTime>\n';
    xml += '              <wpml:payloadPositionIndex>0</wpml:payloadPositionIndex>\n';
    xml += '            </wpml:actionActuatorFuncParam>\n';
    xml += '          </wpml:action>\n';
    xml += '        </wpml:actionGroup>\n';
    return xml;
}
