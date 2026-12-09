# GCPs for Community Cadastral Mapping

!!! warning "Not yet field tested"

    Methodology currently being tested.
    We'll update it after we try it in the field.

Community cadastral mapping means working with residents to record land
parcels and their boundaries. Drone imagery makes a good base map, but with
only the drone's own GPS, the map can be off by several metres. That's fine
for tracing buildings in OpenStreetMap. For land parcels, it can put a wall or
fence on the wrong side of a boundary.

[Ground control points](../manuals/ground-control-points.md) (GCPs) fix this.
They are spots on the ground, visible in the drone photos, whose position we
measure to a few centimetres. During processing they pin the map to the right
place.

## How the teams work

- One team flies the DroneTM flight plans.
- A second team measures GCPs at the same time, a few minutes per point. On
  a small project, one person can do both.
- A **base station** sits on a nearby roof and sends position corrections
  over the internet.
- A **rover** is a satellite receiver on a pole. It gets the corrections
  through a phone and measures each point to about 2 cm.

```mermaid
flowchart LR
    A[Base station<br/>on a roof] -->|corrections<br/>over internet| B[RTK2go<br/>caster]
    B -->|mobile data| C[Phone<br/>SW Maps]
    C <-->|Bluetooth| D[Rover<br/>on a pole]
```

## What to record for each point

1. **Coordinates**: position and height.
2. **Photos**: close up, from a distance and from a few angles, so someone
   can find the point in the drone photos later.
3. **A description** of the exact spot. For example, _"centre of the manhole
   cover"_ or _"south-west corner of the third crosswalk stripe from the
   east"_.

## RTK or PPP?

- **RTK** (real-time kinematic) uses live corrections from a base station.
- **PPP** (precise point positioning) means logging raw data on a receiver for hours,
  then uploading to an online service to receive a precise coordinate.

|                | RTK (base + rover)                       | PPP (one receiver)                    |
| -------------- | ---------------------------------------- | ------------------------------------- |
| Time per point | A few minutes                            | 2-4 hours or more                     |
| Needs          | A base station and internet (or a radio) | Just the receiver                     |
| Best for       | Many points, quickly                     | A few points, when less time critical |

**Lots of time, little money?** PPP is the cheapest option. You only need one
receiver, with no base station or internet. It's just slow, at hours per point.

For the base station, record at least 4 hours (2 is probably ok, but 4 makes it failsafe).

!!! tip "Near the coast"

    Ocean tides can move coastal land vertically by a few centimetres. In a
    local RTK survey, the base and rover tend to move together, so the effect
    on their relative positions is smaller. Near the coast, record about
    24 hours of base station data for PPP to help average out tidal effects.

**Our approach:** use PPP once to fix the base station's position, then RTK
for every GCP.

RTK corrections reach the rover over the internet (NTRIP) or by radio. If
the live connection drops, we fall back to PPK (post-processed kinematic):
record raw data on both base and rover and correct it afterwards.

!!! tip "Existing reference stations (CORS)"

    If a permanent reference station (CORS) is within ~10-20 km, use it
    instead of your own base and skip the base PPP step. National networks
    usually need access from the mapping agency. Community networks are
    another option: CentipedeRTK (free), GEODNET and onocoy (paid). Coverage
    is sparse in many regions, so check their maps first.

---

## Step 1: Before you travel

- [ ] Register a free mountpoint on [RTK2go](http://rtk2go.com). This is the
      named stream for your corrections. Allow a few hours for the confirmation
      email.
- [ ] Create accounts for
      [CSRS-PPP](https://webapp.csrs-scrs.nrcan-rncan.gc.ca/geod/tools-outils/ppp.php)
      and [PostProcessing Master](https://postprocessingmaster.com) (or
      similar). Store the logins where the local team can reach them.
- [ ] Assemble the rovers and configure them (u-center on Windows, or use
      ArduSimple's configuration service).
- [ ] Test the connection before you travel: base → RTK2go → phone → rover →
      **RTK Fixed**.
- [ ] Set up and test the radio link and raw data recording as backups.
      Check the base writes **RINEX** files to its microSD card. For the
      rover, load ArduSimple's raw logging (PPK) settings in u-center, sent
      out on the connection that feeds the Bluetooth slot, and check that
      SW Maps **Log to File** records it.
- [ ] Install [SW Maps](https://aviyaantech.com/swmaps/) (or QField) on each
      team's phone. Get a local SIM with data.
- [ ] Pack kit loosely so it looks used, not in a stack of retail
      boxes (or it will likely get held at customs).

## Step 2: Set up the base station

Allow about half a day for this.

**Choose a site**

- [ ] Within ~10 km of the flight areas.
- [ ] Open sky, mains power, internet (a router with a spare Ethernet port).
- [ ] A secure spot where you can leave the equipment.
- [ ] A low roof, a little above where the survey team will work.

**Set it up**

- [ ] Mount the antenna (magnetic stand on a steel roof, or another solid
      mount). Run the 20 m cable indoors.
- [ ] Connect the antenna **before** powering on the base.
- [ ] Measure and write down the antenna height.
- [ ] Don't move the antenna once its position is measured.
- [ ] Open the base web page (USB, then `192.168.3.1`) and point it at
      RTK2go. RTK2go relays corrections to the rovers, so the base never
      needs to accept incoming connections.
  - Communication → Ethernet → DHCP.
  - Corrections → NTRIP → new NTRIP server: `rtk2go.com`, port `2101`, v1.
  - Corrections Output → new RTCM3 output to your mountpoint.

**Find the base position**

- [ ] Put a microSD card in the base and turn on **RINEX** logging (in the
      base web page, under Logging). Record for at least 4 hours (~24 hours
      near a tidal coast).
- [ ] While waiting, you can use **Auto** mode (survey-in) to get mapping immediately.
      Once it shows Fixed, enter that position as the fixed position, so a restart
      won't change it.
- [ ] Upload the RINEX file to CSRS-PPP and PostProcessing Master (static,
      ITRF). Each takes ~2 hours. If you logged Septentrio's own SBF format
      instead, convert it first with `sbf2rin` (part of Septentrio RxTools).
- [ ] Enter the PPP result as the fixed position (GNSS → Position → Static,
      Geodetic). Write down the position, date and antenna height.
- [ ] Shift any GCPs recorded before this by the difference between the Auto
      and PPP positions.
- [ ] Re-submit the log ~24 hours later (better satellite data). If it
      differs slightly, apply that difference too.
- [ ] Check the stream is live: connect a rover and get an RTK fix.

!!! tip "No internet at the base?"

    Use the radio backup instead (see the kit list). It reaches ~10 km at
    best (in most countries), with line of sight, and less in urban areas.

## Step 3: Set up the rover and phone

- [ ] Connect SW Maps to the rover over Bluetooth LE (or the USB-C cable).
- [ ] Add the NTRIP connection (your RTK2go mountpoint). The phone needs
      mobile data.
- [ ] Set instrument height to **2.000 m**. SW Maps subtracts this for you, so
      don't subtract it again later.
- [ ] Turn on point averaging.
- [ ] Create a point layer with these fields: GCP ID, fix type, horizontal
      accuracy, vertical accuracy, number of samples, notes, photo.

## Step 4: Choose GCP locations

- [ ] 5-8 points per flight area.
- [ ] Spread them out, but not right at the edges.
- [ ] On the ground (points on roofs cause errors).
- [ ] Open sky: away from walls, trees and metal roofs.
- [ ] Easy to see from the air.
- [ ] Safe and easy to reach (not in the middle of a road).
- [ ] Mobile signal, where possible.
- [ ] Prefer permanent features: manhole covers, football pitch corners, kerb
      corners, crosswalk stripes, bridge corners. Temporary markers work, but
      can't be reused.
- [ ] Pick a few spare points per area, in case some get painted over or built
      on.

!!! tip "Practise first"

    Mark possible points on recent drone or satellite imagery, then walk the
    area in pairs. Save each point in SW Maps with photos and a description.
    Swap descriptions with another pair: can they find the exact spot from
    your notes alone?

## Step 5: At each GCP

1. Place a marker flat on the ground, or pick a permanent feature.
2. Stand the pole on the point and level it with the bubble. Use the bipod
   if you have one.
3. Wait for **RTK Fixed**. Aim for a reported accuracy of 3 cm or better,
   and don't record anything worse than 5 cm.
4. Record an averaged point over 30-60 seconds, with its GCP ID.
5. Photograph the setup and the sky, then the point itself, close up and
   wide, from a few angles.
6. Write the description.

**No fix?**

- If the base is recording, log raw data on the rover for 15-20+ minutes and
  process it later (PPK).
- If not, record for 2-4 hours and use PPP.
- Record it in SW Maps with **Log to File**. The log is in u-blox UBX
  format. Convert it to RINEX with RTKLIB (`convbin` or RTKCONV) before
  processing.
- Or move the GCP somewhere with a clearer sky.

Each day, re-measure one or two points at a different time, setting the
pole up from scratch. They should agree within a few centimetres.

## Step 6: Each evening (data manager)

- [ ] Export the SW Maps layer (CSV or GeoPackage) and photos.
- [ ] Check every point is Fixed, with good accuracy.
- [ ] Compare repeat points. Plan any re-measurements.
- [ ] Back up raw rover logs and the base station's SD card.

## Step 7: Processing

1. If the base used Auto mode, apply the PPP shift (see Step 2).
2. Convert coordinates from ITRF to the project's coordinate system (e.g. for Bo,
   Sierra Leone: `EPSG:32629`, UTM 29N).
3. Tag each GCP in at least 3 images (5+ is better) using WebODM's GCP tool,
   or write a `gcp_list.txt` by hand. See the
   [OpenDroneMap GCP docs](https://docs.opendronemap.org/gcp).
4. Set aside one or two surveyed points as independent checkpoints. In QGIS,
   compare their surveyed positions with where they appear on the finished
   map.

---

## Example kit

This is the kit we bought for two GCP teams in Bo, Sierra Leone. The GNSS
parts came from [ArduSimple](https://www.ardusimple.com), for about €4,000
in total.

**Base stations (x2)**

| Item                                    | Qty        | Notes                                                                                                                |
| --------------------------------------- | ---------- | -------------------------------------------------------------------------------------------------------------------- |
| RTK base station (Septentrio mosaic-X5) | 2          | Built-in NTRIP and raw logging. Ethernet + USB only (no wifi or SIM). Powered by 5 V USB. First setup needs Windows. |
| Tripleband survey GNSS antenna          | 3          | 2 + 1 spare. Includes a 2.5 m cable.                                                                                 |
| Magnetic antenna stand (5/8")           | 2          | Needs a steel surface, like a corrugated iron roof.                                                                  |
| SMA cable extender, 20 m                | 1          | Antenna on the roof, base and router indoors.                                                                        |
| SMA cable extender, 5 m                 | 2          | Extra reach / spare.                                                                                                 |
| microSD card, 32 GB (FAT32)             | 3          | 2 for the bases + 1 spare.                                                                                           |
| Router with Ethernet + internet         | 1 per base | Host-site router, a 4G router with a local SIM, or a travel router.                                                  |

**Rovers (x2)**

Ideally buy ready-made RTK Handheld 2 kits. These were out of stock, so we
built ours from parts.

| Item                                   | Qty | Notes                                                                                                                                                                  |
| -------------------------------------- | --- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| simpleRTK2B Micro (u-blox ZED-F9P)     | 2   | Dual-band. Gives ~1-2 cm with RTK, plenty for GCPs.                                                                                                                    |
| Portable 2 mainboard + case            | 2   | Assembled by hand.                                                                                                                                                     |
| Helical multiband GNSS antenna (L1/L2) | 4   | 2 + 2 spare. Screws onto the case.                                                                                                                                     |
| BT+BLE Bridge                          | 2   | Connects to Android and iOS phones.                                                                                                                                    |
| USB-C OTG cable, 15 cm                 | 4   | Backup phone link. The phone can also power the rover.                                                                                                                 |
| Survey pole + thread adapter           | 2   | Lock at 2.000 m.                                                                                                                                                       |
| Bipod for survey pole                  | 1   | For long recordings.                                                                                                                                                   |
| Waterproof transport case              | 2   | Pack the base stations separately, padded.                                                                                                                             |
| Serial datalogger to microSD           | 1   | Backup only. Records raw data without a phone. Check it fits inside the case before travel: the antenna connector is fragile, so never run the rover without its case. |

**Backup radio link (only if the base has no internet)**

| Item                     | Qty | Notes                                                                                         |
| ------------------------ | --- | --------------------------------------------------------------------------------------------- |
| LR radio module, 868 MHz | 2   | Base + one rover. Check the radio is approved by the local regulator (NatCA in Sierra Leone). |
| Dipole antenna for radio | 2   | Radios ship without antennas.                                                                 |

!!! note "Why not the longer-range radio?"

    The XLR radio (~50 km) only comes in 902-928 MHz versions, which overlap
    mobile phone frequencies in Sierra Leone.

**Bought separately**

| Item                                    | Qty        | Notes                                                                                                                               |
| --------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Windows laptop                          | 1          | Base station setup, u-center for the rovers, PPP uploads.                                                                           |
| USB power banks + USB-C cables          | 4-5        | Must stay on at low current. Test before relying on them.                                                                           |
| Phone with SW Maps + local SIM          | 1 per team | The rover gets corrections through the phone's mobile data.                                                                         |
| Temporary GCP markers                   | If needed  | Only where no permanent feature exists.                                                                                             |
| Raspberry Pi Zero 2 W + microSD + power | 1          | Last-resort raw logger (RTKLIB `str2str`). Bring a USB-C to micro-USB OTG cable. Download Raspberry Pi OS and RTKLIB before travel. |

## Approaches we decided against

- **CentipedeRTK**: a free community CORS network (mostly in France), shared
  over NTRIP. It only covers ~10 km around one station, needs a permanent
  host, and no longer accepts new ZED-F9P stations. It doesn't scale to
  smaller cities.
- **RTK/PPK on the drone**: needs a more expensive drone (e.g. Mavic 3 +
  RTK module), and still needs a base or NTRIP.
- **Standalone PPP loggers**: one receiver per GCP, recording for 90+ minutes
  each. Simple, with no base or internet needed, but far slower. About
  €700 per unit.
