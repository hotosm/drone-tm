# Team assignment using the Field-TM task planner

Builds on [0008](./0008-browser-dem-sampling.md). The feature itself is
described in Field-TM's
[0008](https://github.com/hotosm/field-tm/blob/dev/docs/decisions/0008-planner-team-split.md).

## Context and Problem Statement

Operators need to divide tasks fairly between field teams (so the hills are
shared), and print a map of who goes where. Sometimes they also want to adjust
the task squares before flying starts.

The method was co-developed with the Sierra Leone field and drone mapping
team. The Field-TM task planner already does this, standalone or linked from
any app with URL parameters. Its source lives in
[`field-tm/src/planner`](https://github.com/hotosm/field-tm/tree/dev/src/planner).

## Considered Options

- Build team assignment into Drone-TM
- Bundle the planner into Drone-TM, saving back through an API
- Link out to the hosted planner, and hand back a file (chosen)

## Decision Outcome

Drone-TM keeps creating projects and splitting squares itself. The planner
is a separate tool, and the only contract between the two is a
[task plan](https://github.com/hotosm/field-tm/blob/dev/docs/task-plan.md)
GeoJSON file.

**How it works**:

1. After a project is created, Drone-TM suggests assigning teams before
   anyone flies.
2. "Edit task assignments" opens the hosted planner with
   `?tasks=<public task plan URL>`, so the user doesn't have to download
   anything first.
3. In the planner they divide teams (and, on a fresh project, edit the
   tasks), then download the task plan.
4. They upload it to the project in Drone-TM, which stores each task's team.

**Uploads**:

- **Before any task has started:** the upload replaces the tasks. A
  confirmation dialog warns that every task and flight plan is replaced.
- **After that:** only teams change. Task numbers must match the project's,
  and changed outlines are rejected.

Nothing is bundled, and there's no endpoint for saving from the planner.
Self-hosted instances can point at their own copy of the planner (a static
site).

Terrain comes from HOT's raster API (`api.imagery.hotosm.org`): task outlines
are sent there to measure slope. If it's unreachable, teams are divided by
location only.

### Consequences

- ✅ Project creation stays entirely in Drone-TM.
- ✅ One file format between the apps. No bundling, no image pins, and no API
  for the planner to save through.
- ✅ Teams are saved, and can be changed again later.
- ✅ Planner fixes arrive without a Drone-TM release.
- ❌ Users download and upload a file to bring changes back.
- ❌ Replacing tasks is destructive, so it's limited to fresh projects.
- ❌ The hosted planner's origin must be allowed by Drone-TM's CORS.
