# Scaling Drone Crews

We're writing a field guide for teams mapping whole cities in Africa with
DroneTM and cheap drones like the DJI Mini 4 Pro and Mini 5 Pro. The first
version will be based on our 2026 fieldwork in Bo, Sierra Leone.

## A: Setup

### A1. Well in advance

- Decide where to fly. Use the **council's administrative boundary** as the
  area, as that is what their permission covers. In Bo we tried using
  MapSwipe to map the full extent of the urban area, but it was much larger
  and crossed into another council's area, needing a second set of
  permissions.
- Contact the authorities early, as flight approval can take weeks:
  - The city council: both the administrative head (chief administrator)
    and the political head (mayor).
  - The police. In Bo, the inspector general of police was informed.
  - The aviation authority. In Sierra Leone it only has an office in
    Freetown, so we worked with a focal person there.
  - The national security office (OWNS in Sierra Leone), at national level
    and in the city, so drones aren't seen as a security threat.
- Send the pilots' names to the aviation authority, so they are on the
  list of people permitted to fly. In Bo we got no written reply, but our
  focal person confirmed the names were in their database.
- Use local media to tell people about the flights and why they help (e.g.
  urban planning and revenue generation). In Bo this was the council's
  weekly "Know Your City" radio show.
- Work out the capacity needed: how many teams and drones, and how many
  batteries and chargers each. Flying is best from about 10am to 2pm, so
  this determines how many days the city will take to cover.
- Buy or borrow the equipment in time to test it before the trip,
  including power banks for charging in the field and hi-vis vests.

### A2. On arrival

- When arriving in the new city, go straight to the town council to
  confirm permissions. Ask to use their office as a base, and to train the
  crew there.
- Also inform the local police and national security office of activities
  over the next few days / weeks.
- Have a coordinator at the council to take calls from community leaders,
  if they stop the pilots and want to check the flights are allowed.

### A3. Project creation and task division

- Create a project in DroneTM for the AOI.
- Divide the area into tasks, likely 400m x 400m.
- Divide the local operators into teams of 2 people, then evenly
  divide tasks by the number of teams flying (one drone per team),
  based on **two clusters of flight tasks per team** and an even
  distribution of hilly and non-hilly tasks amongst the teams (fairness
  is important).
- Pair people who know how to fly with people who don't. Start with teams
  of 3-4 if needed, so everyone is trained by someone capable, then split
  into pairs once it's working well. Adjust the teams as you go. In Bo, eventually one
  team managed to fly 14 tasks in a single day (with extra batteries).
- In DroneTM, assign each team its tasks, with a comment naming the team.
  This way everyone knows which tasks to fly, and no task is flown twice.
- Print out copies of the task areas, clearly showing which
  team is assigned to what, and with the task numbers. Distribute
  amongst the teams.
- Load the tasks into an SWMaps (or QField) project with two layers: the whole task
  grid, and only the tasks each team is to fly, with colours and labels.
  Pilots can then toggle the layers to see just their area. Use shapefiles,
  as GeoJSON loses the labels (GeoPackage could also be an option).

### A4. Setting up the equipment

- Connect the drone controllers to the WiFi, and ensure the map
  page loads to the local area (based on GPS). This stores the basemaps
  in the controller cache, for in the field crosschecking of the flight area.
- Ensure all the batteries are charged, SD cards in the drones, etc:
  Follow the [checklist](../manuals/flight-checklists.md).
- Have every operator install SWMaps or QField, for navigation in the
  field and identification of their flight area.
- Have every operator install the DroneTM flightplan transfer app.
- And ensure that every operator team has relevant documents for the
  flight, including the printed (ideally laminated) permit / approval letter, their
  ID cards, or anything else to prove that the activities are legitimate.
- Give each team the pre- and post-flight checklists on paper, and hi-vis
  vests with the organisations' logos, so they look official.

### A5. Basic training

Train the crew before any fieldwork. In Bo the pilots had no field
experience, and we had to recall them once for extra training.

- Each team has a printout of their tasks areas, and is oriented
  on how to read the map and locate themself (using their phone
  GPS too).
- Do a quick orientation on how to use the phone GPS to locate yourself,
  in relation to the task area sheet.
- Practise with SWMaps: finding the task area, moving from one task to the
  next.
- Practise transferring flightplans with the DroneTM app (this worked well
  on most phones), and checking the blue GPS location on the controller is
  inside the flight area.
- At the office, practise flying manually: basic control, and how to abort
  a flight and land safely if something goes wrong. Control during an emergency
  landing is essential. Turn the drone so it faces away from you first,
  so the sticks move it the way you expect, then land slowly.
- Practise answering common questions from the community: what you are
  doing, why, and who gave permission.

## B: Flying the drones

### B1. Informing people in the area about what is happening

- Based on the flight [checklists](../manuals/flight-checklists.md), it's
  essential to ensure that people in the vicinity of the flight understand
  what is happening and are accepting of the flights taking place.
- For example, if you are flying near a school, then engage the headmaster.
- People in residential areas may be wary of drones, but are also curious.
  Engage the people you meet, explain why you are there, and show your
  permit, checklist and vest.
- Not everyone hears about the flights in advance. In Bo, some elders
  stopped pilots, and the council coordinator reassured them by phone.

!!! note

    If you encounter issues with the police or other authorities, then
    be sure to explain clearly what you are doing, and who gave you
    permission to do so.

    Keep your IDs at hand and any permission letters / document for inspection.

### B2. Loading the flightplans

- When arriving at the task area, identify a suitable flat takeoff point.
- Open the DroneTM flight planner to generate a flightplan. Use the GPS
  button to set your current location as the takeoff point.
- Using the DroneTM flight transfer app and a USB cable, transfer the
  flightplan from your mobile phone to the controller.

### B3. Capturing the imagery

- One team member reads out each item on the pre-flight
  [checklist](../manuals/flight-checklists.md). Only fly once every step is
  ok, then start the flight via the drone controller.
- Record the **start time of the flight** in a notebook, with the task
  number and the estimated takeoff time.
- Stand in an open space during the flight, so buildings and trees don't
  block the signal between the controller and the drone.
- Capture the imagery and return the drone.
- Go through the post-flight checklist.
- Cross the task off on the paper map. It's quick, and makes progress
  easy to see.
- If possible, start charging the battery as soon as the drone returns,
  using power banks in the field.
- One person should conduct the flight, while the other person
  keeps watch of the drone in the area, and also stays near any unpacked
  equipment to ensure it's safety.

!!! warning "Don't touch the zoom or gimbal"

    Some operators used the zoom wheel during flights, by accident or on
    purpose. Make it clear that touching the zoom or gimbal wheels will
    probably result in needing to fly the task again.

## C: Managing the data

### C1. Operators give SD cards to the data manager

- Each drone crew gives the SD card in their drone to
  the data manager.
- The data manager **copies** the photos from the SD card onto the local
  processing laptop, checks the photo count matches, and only then deletes
  them from the SD card.

### C2. (Optional) Sort the photos into tasks

- If you need a local archive of the imagery (e.g. on government servers,
  or a backup hard drive), sort the photos into task folders with the
  [DroneTM sorter](https://drone.hotosm.org/plan/sort.html).
- It takes a folder of photos and splits them into a subfolder per task.
  A flight that matches no task gets a folder named by its start time:

```sh
<photos_folder>/
├── task-1/
│   ├── DJI_0001.JPG
│   ├── DJI_0002.JPG
│   └── ...
├── task-2/
│   └── ...
└── flight-2026-11-16_1351/
    └── ...
```

- It only needs internet to load the first time. Sorting works offline,
  and no imagery is uploaded.

### C3. Check each task

- Run a quick QA/QC of each task area with the
  [coverage checker](https://drone.hotosm.org/plan/check.html). It flags
  gaps in coverage and photos taken with the wrong zoom (from nudging the
  wheel on the controller), so the team knows quickly if a reflight is
  needed.

### C4. Upload to DroneTM

- Upload all the imagery to DroneTM overnight, for final QA/QC and
  processing of tasks (and the whole project) on the platform.

!!! tip

    Uploading is quicker when spread across connections. Give each operator
    a copy of the photos for a few tasks to take home, to upload overnight on their own
    internet connection.

## D: Checking the data

- Hold a short debrief at the end of each day, to pick up any problems from
  the operators early.
- If a flight has gaps or distorted images, the operator goes out to **fly that task again**,
  the same day if possible (it's easy to do this now,
  but difficult to request it in a few weeks time).

## E: The next city

- For the next city, send the most experienced pilots from the last
  project, paying their per-diem and lodging.
- This is probably as cost efficient as the extra time spent training a
  new crew from scratch.
- The experienced pilots pass on methods and tips to the new crew, and
  teaching it helps solidify their own knowledge.
