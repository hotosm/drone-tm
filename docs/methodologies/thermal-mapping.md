# Thermal Mapping

!!! note "Work in progress"

    We are developing this method in Freetown, Sierra Leone (2026). It will be
    updated as we learn more.

Thermal drone photos show how hot surfaces like roofs and roads are. Cities
can use them to find hotspots, and to check whether reflective roofs or more
trees are cooling things down.

Surfaces heat up and cool down through the day, so we fly each site three
times: before sunrise, at solar noon and after sunset.

## Mapping heat across the city

A drone's thermal camera can pick out single roofs and streets, but only
covers a small area. Satellite thermal imagery covers the whole city, but
coarsely (about 70-100 m per pixel for the imagery we plan to use). We want
to test whether combining the two can estimate surface temperature across
all of Freetown:

- Fly standard colour (optical) photos across the city with cheap drones,
  such as the DJI Mini series.
- Fly thermal at a few sites with a mix of surfaces: metal roofs, concrete,
  vegetation and bare ground.
- Train a model to predict surface temperature from the optical imagery, then
  adjust it citywide using the satellite data.

We'd then combine the heat map with population data to see where cooling
measures could help most. See the
[research summary](https://github.com/hotosm/dji-thermal-convert/tree/main/research).

Surface temperature isn't the whole story. Air temperature and shade matter
too. Record the time and weather for every flight so readings can be
compared across sites and times of day. Measure the air temperature and
humidity at the site if possible, as the thermal conversion uses them too.

## Choosing sites

- Choose areas with different building types, building densities and elevations.
- Include areas where cooling measures are planned.
- Choose sites about 400 × 400 m or 500 × 500 m (roughly the size of three
  neighbouring communities in Freetown).
- Divide each site into three equal sections and plan one route per drone.

!!! warning "Avoid flat sites"

    Stitching thermal photos on their own needs height differences in the
    site, such as buildings, trees or slopes. Over flat, open ground (fields,
    beaches, car parks) processing can fail completely. Bigger sites are more
    likely to include enough, so try to fly the largest area you can.
    If a site is flat, extend it to take in nearby buildings or trees. We
    don't yet have a fix for fully flat sites.

## When to fly

| Flight  | Time (Freetown)                      | Why                                                                 |
| ------- | ------------------------------------ | ------------------------------------------------------------------- |
| Morning | ~6am, before sunrise                 | Compare surface temperatures before direct sunlight.                |
| Noon    | Solar noon, ~12:45-13:05             | Measure surface temperatures when the sun is highest.               |
| Evening | ~8pm, more than an hour after sunset | Compare surface temperatures after the ground has had time to cool. |

!!! tip

    Solar noon changes with location and season. Look it up for your site and
    date.

Before sunrise and after dark, the optical photos are too dark to help, so
the software has to stitch the thermal images on their own. Keep the overlap
high so features show up in neighbouring photos and flight lines. Check
local rules for night flights.

## Permissions

Flights at dawn and after dark draw attention, and night flights often need
separate permission. In Freetown we:

- Share a day-by-day schedule (sites, dates and times of day) with the
  aviation authority, police and community leaders, and get it signed.
- Carry signed copies, permits and ID on every flight.
- Tell community leaders on each flying day, and tell everyone again if the
  schedule changes.

## A day at one site

Nine flights in one day, with three drones and two batteries per drone.
While one set of batteries flies, the other set charges, so every flight
starts on a full battery:

1. **Morning**: fly all 3 plans at once (one per drone) on batteries 1-3,
   then put them on charge.
2. **Noon**: fly all 3 again on batteries 4-6, then put them on charge.
3. **Evening**: fly all 3 again on the recharged batteries.
4. Back up all images the same day. Before formatting an SD card, check
   its photo count matches the backup.

Rest each drone for at least 20 minutes between flights.

## Flight settings

In DJI Pilot 2, choose **Area Route** for the **DJI Mavic 3T Advanced**.

| Setting                 | Value                  |
| ----------------------- | ---------------------- |
| Area                    | The site's KML file    |
| Camera                  | M3E Series: M3TA       |
| Lens                    | WIDE + IR              |
| Thermal gain mode       | High                   |
| Thermal photo format    | R-JPEG                 |
| Ortho GSD               | 9 cm/pixel             |
| Altitude mode           | AGL                    |
| Terrain follow altitude | 100 m                  |
| Real-time follow        | Off                    |
| DSM files               | Download from internet |
| Elevation optimisation  | On                     |
| Safe takeoff altitude   | 20 ft                  |
| Speed                   | 7 m/s                  |
| Takeoff speed           | 15 m/s                 |
| Upon completion         | Return to home         |
| Side overlap            | 75%                    |
| Frontal overlap         | 75%                    |
| Margin                  | 5 ft                   |
| Photo mode              | Distance interval shot |
| Custom camera angle     | Off                    |
| Route start point       | Set                    |

We skip ground control points for thermal flights because the markers can be
hard to pick out in thermal photos, and such high precision is not as useful.

## Checking the images

Check each flight's photos soon after landing, so problems can be reflown:

- Open about 10 thermal photos from the start, middle and end of the flight.
  If they are all black, flat grey or all white, the camera's gain mode was
  probably wrong. Reflight, as processing can't fix this.
- Check a similar spread of colour photos for blur and for gaps in coverage.
- Check there is one thermal (`_T`) photo for every colour (`_W`) photo.

## Processing

1. Convert the DJI thermal photos (R-JPEG files) into TIFFs that store a
   temperature for each pixel. Use
   [Thermal Tools](https://github.com/uav4geo/Thermal-Tools).
2. Stitch the TIFFs into a thermal map using WebODM or OpenDroneMap.
   Process each time of day separately. Don't enable radiometric
   calibration, as the TIFFs already store °C. Turn on
   `texturing-skip-global-seam-leveling`, which stops ODM altering the
   temperatures.
3. Check the map shows plausible temperatures in °C, not values stretched
   to 0-255.
4. Our scripts for batch converting and managing the Freetown data are in
   [hotosm/freetown-uhi](https://github.com/hotosm/freetown-uhi).
