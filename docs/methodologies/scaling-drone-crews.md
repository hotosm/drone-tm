# Scaling Drone Crews

We're writing a field guide for teams mapping whole cities in Africa with
DroneTM and cheap drones like the DJI Mini 4 Pro and Mini 5 Pro. The first
version will be based on our 2026 fieldwork in Bo, Sierra Leone.

## A: Setup

### A1. On arrival

- When arriving in the new city, go straight to the town council
  / local aviation authority office to seek permissions.
- Also inform local police of activities over next few days / weeks?

### A2. Project creation and task division

- Create a project in DroneTM for the AOI.
- Divide the area into tasks, likely 400m x 400m.
- Divide the local operators into teams of 2 people, then evenly
  divide tasks by the number of teams flying (one drone per team),
  based on **two clusters of flight tasks per team** and an even
  distribution of hilly and non-hilly tasks amongst the teams (fairness
  is important).
- Print out copies of the task areas, clearly showing which
  team is assigned to what, and with the task numbers. Distribute
  amongst the teams.

### A3. Setting up the equipment

- Connect the drone controllers to the WiFi, and ensure the map
  page loads to the local area (based on GPS). This stores the basemaps
  in the controller cache, for in the field crosschecking of the flight area.
- Ensure all the batteries are charged, SD cards in the drones, etc:
  Follow the [checklist](../manuals/flight-checklists.md).
- Have every operator install SWMaps or QField, for navigation in the
  field and identification of their flight area.
- Have every operator install the DroneTM flightplan transfer app.
- And ensure that every operator team has relevant documents for the
  flight, including any printed authoritization documents, their
  ID cards, or anything else to prove that the activities are legitimate.

### A4. Basic training on map reading

- Each team has a printout of their tasks areas, and is oriented
  on how to read the map and locate themself (using their phone
  GPS too).
- Do a quick orientation on how to use the phone GPS to locate yourself,
  in relation to the task area sheet.

## B: Flying the drones

### B1. Informing people in the area about what is happening

- Based on the flight [checklists](../manuals/flight-checklists.md), it's
  essential to ensure that people in the vicinity of the flight understand
  what is happening and are accepting of the flights taking place.
- For example, if you are flying near a school, then engage the headmaster.

!!! note

    If you encounter issues with the police or other authorities, then
    be sure to explain clearly what you are doing, and who gave you
    permission to do so.

    Keep your IDs at hand and any permission letters / document for inspection.

### B2. Loading the flightplans

- When arriving at the task area, identify a suitable takeoff point.
- Open the DroneTM flight planner to generate a flightplan, including
  your current location as the takeoff point.
- Using the DroneTM flight transfer app, transfer the flightplan from
  your mobile phone to the controller.

### B3. Capturing the imagery

- Following the pre-flight [checklists](../manuals/flight-checklists.md),
  start the flight via the drone controller.
- Record the **start time of the flight** in a notebook, with the task
  number and the estimated takeoff time.
- Capture the imagery and return the drone.
- If possible, start charging the battery as soon as the drone returns.
- One person should conduct the flight, while the other person
  keeps watch of the drone in the area, and also stays near any unpacked
  equipment to ensure it's safety.

## C: Managing the data

### C1. Operators give SD cards to the data manager

- Each drone crew gives the SD card in their drone to
  the data manager.
- The data is **moved** (not copied) from the SD Card onto the
  local processing laptop for storage (this ensures the 'date modified'
  timestamps remain correct).
- The recorded flight times for each task number are also given to the
  data manager, and ideally stored in a `.txt` file alongside the
  flight images.

### C2. (Optional) Sort the flights into directories

- Using the timestamps on the images (date modified), gaps between image capture,
  and the recorded flight times, it's possible to correlate each block of photos
  to a specific task captured.
- Place each block of photos into a subdirectory:

```sh
/
└── <project_id>/
    └── <task_id>/
        ├── image_001.jpeg
        ├── image_002.jpeg
        ├── image_003.jpeg
        └── ...
```

### C3. Continue the DroneTM workflows with the imagery

**Option 1**: process each task's worth of imagery on the local processing
laptop.

**Option 2**: upload all of the imagery to DroneTM, then handle the processing
of tasks (and the whole project) on the platform.
