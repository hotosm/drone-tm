# Thermal Mapping

!!! note "Work in progress"

    We are working this method out in Freetown, Sierra Leone (2026), and will
    update it as we go.

Thermal drone photos show how hot surfaces like roofs and roads get. Cities
can use them to find hotspots, and to check whether things like reflective
roofs or more trees are actually cooling an area down.

Surfaces heat up and cool down a lot through the day, so we fly each site
three times: before sunrise, at solar noon and after dark.

## Mapping heat across the city

A thermal drone can pick out single roofs and streets, but it only covers a
small area. Satellite thermal imagery covers the whole city, but each pixel
is about 70-100 m across for the imagery we plan to use. We want to test
whether combining the two gets us surface temperatures for all of Freetown:

- Fly normal colour (optical) photos across the city with cheap drones,
  such as the DJI Mini series.
- Fly thermal at a handful of sites with a mix of surfaces: metal roofs,
  concrete, vegetation and bare ground.
- Train a model to predict surface temperature from the optical imagery,
  then correct it citywide using the satellite data.

The heat map can then be combined with population data, to see where
cooling measures would help the most people. There is more detail in the
[research summary](https://github.com/hotosm/dji-thermal-convert/tree/main/research).

Surface temperature isn't the whole story though. Air temperature and shade
matter too. If you can, measure the air temperature and humidity at the site
for each flight. The thermal conversion uses them, and they make it much
easier to compare sites and times of day later.

## Choosing sites

- Pick areas with a range of building types, building densities and
  elevations.
- Include areas where cooling measures are planned.
- In Freetown we are looking at hilltop communities, industrial areas, the
  central business district, informal settlements, urban gardens and the
  municipal dump sites (where smoke from burning rubbish may affect the
  readings).
- Aim for sites of about 400 × 400 m to 500 × 500 m (roughly three
  neighbouring communities in Freetown).

!!! warning "Avoid flat sites"

    Stitching thermal photos on their own needs some height difference in
    the site, such as buildings, trees or slopes. Over flat, open ground
    (fields, beaches, car parks) processing can fail completely. Bigger
    sites are more likely to have enough, so fly the largest area you can.
    If a site is flat, stretch it to take in nearby buildings or trees. We
    don't have a fix for fully flat sites yet.

## Setting up the projects

Make a separate DroneTM project for each time of day (morning, noon and
evening), all with the same area. Temperatures shift so much between
sessions that they can't be processed together.

When creating each project:

- Choose **Thermal** as the use case.
- Leave the defaults of **9 cm/pixel** and **75%** front and side overlap.
  This is the same as the field team's original DJI Pilot 2 missions, and
  is high enough for thermal photos to line up with each other.
- Keep terrain following on. DroneTM works out the heights from an
  elevation model for you, so there is no need to download DSM files onto
  the controller.
- Split the area so there is one task per drone. Each task should fit on a
  single battery, which is up to about 350 × 350 m (0.12 km²) at
  these settings.

## When to fly

| Flight  | Time (Freetown)                      | Why                                            |
| ------- | ------------------------------------ | ---------------------------------------------- |
| Morning | ~6am, before sunrise                 | Surfaces before any direct sunlight.           |
| Noon    | Solar noon, ~12:45-13:05             | Surfaces when the sun is highest.              |
| Evening | ~8pm, more than an hour after sunset | Surfaces once the ground has had time to cool. |

!!! tip

    Solar noon moves with location and season, so look it up for your site
    and date.

Avoid the hour right after sunset, as surfaces are cooling quickly then.

The thermal photos are stitched on their own, with no colour photos to help
line them up. This is why the overlap is kept high.

## Permissions

Flying at dawn and after dark draws attention, and night flights often need
their own permission. In Freetown we:

- Share a day-by-day schedule (sites, dates and times of day) with the
  aviation authority, police and community leaders, and get it signed.
- Carry the signed copies, permits and ID on every flight.
- Let community leaders know on each flying day, and tell everyone again if
  the schedule changes.

The aviation authority told us to always fly within sight of the drone, and
to finish by about 6-7pm. To fly at 8pm, we plan to bring an officer from
the Office of National Security along for safety, and train them to fly too.
Expect to negotiate this in advance, and pay them a stipend.

## A day at one site

That's nine flights in a day, using three drones with two sets of batteries
each. While one set flies, the other charges, so every flight starts full:

1. **Morning**: each drone flies its task in the morning project on its
   first battery, then those batteries go on charge.
2. **Noon**: fly the same tasks in the noon project on the second batteries,
   then put those on charge.
3. **Evening**: fly the same tasks again in the evening project, on the
   recharged batteries.
4. Back up all the images the same day. Before formatting an SD card, check
   the photo count matches the backup.

Give each drone at least 20 minutes rest between flights.

## Flying

DroneTM creates the flight plan for each task, so there is no need to draw
an Area Route in DJI Pilot 2. Select **DJI Mavic 3T Advanced** (or **DJI
Mavic 3T**) as the drone, download the `.kmz` and import it into Pilot 2.
See [Flying with DJI Pilot 2](../manuals/dji/dji-pilot-2.md) for the steps.

The flight plan already sets:

- About 100 m above ground, following the terrain.
- 7 m/s flight speed.
- Camera pointing straight down, taking thermal photos only at a set
  distance apart.
- Return to home when the route finishes.

### Why thermal only?

The colour imagery comes from the citywide DJI Mini flights instead:

- **The Mini 5 Pro has a better camera** (1" sensor) than the Mavic 3T's
  wide camera (1/2").
- **The heat model we develop will be for city-scale imagery.** The DJI Mini
  4/5 Pro models are more likely used here, so we should train on their data.
- **The Mavic's colour photos don't help alignment.** They share the
  thermal camera's same GPS error, so can't help there.
- **The morning and evening flights are in the dark.** Colour photos from
  those flights are no use.
- **There is less to store, back up and upload.**

**Take off from the take-off point shown in DroneTM.** Heights in the plan
are relative to where the drone takes off, so taking off somewhere else
shifts the whole flight up or down.

A few things aren't part of the flight plan, so set them on the drone before
each flight (they are also in the pre-flight checklist):

- Thermal gain mode: **High**.
- Thermal photo format: **R-JPEG**. Only R-JPEG photos keep a temperature
  for each pixel.
- Run a manual flat field calibration (FFC) just before take-off.

We don't use ground control points for thermal flights. The markers are hard
to spot in thermal photos, and that level of precision isn't really needed
here.

## Checking the images

Check each flight's photos soon after landing, so you can reflight while
still on site:

- Open about 10 thermal photos from the start, middle and end of the flight.
  If they are all black, flat grey or all white, the gain mode was probably
  wrong. Reflight, as processing can't fix this.
- Uploading to DroneTM shows the coverage, but not the image quality, so
  still open the photos to check.

## Processing

Upload the photos to the task in DroneTM as usual. When the project creator
processes a task, they are asked for that flight's conditions:

- DroneTM suggests the air temperature and humidity from weather data for
  the time and place of the task's photos.
- If the pilot measured them on site, enter those instead, as they will be
  more accurate. Pilots should pass their readings to the project creator.
- Thermal tasks are processed one at a time, as each flight has its own
  conditions. The values used are listed in `thermal_conversion.log` in the
  task's outputs.

DroneTM then converts the R-JPEG photos into temperatures and stitches them
into a thermal map, in °C. Check the result shows sensible temperatures
before using it. If a spot looks odd, check what the surface is in the
optical imagery captured (e.g. in OAM).

Our scripts for batch converting and managing the Freetown data are in
[hotosm/freetown-uhi](https://github.com/hotosm/freetown-uhi).

## Planning a year of flights

!!! note "Proposal"

    This plan is not tested yet.

The hottest months in Sierra Leone are late February to April, so flying
then shows where heat builds up the most. But flying the cooler months too
lets us compare across the year, and spot months that are unusually hot.

One option is to fly three communities each month, at the same times of
day every month: two new communities, plus one reference community that is
flown every month. That covers around 23 communities in a year. The
reference community gives a monthly time series, and shows how much of a
difference between communities is just down to the month they were flown.
The next year, repeat the same plan so the years can be compared.
