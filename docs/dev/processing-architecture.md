# Processing Architecture

This page follows the imagery after the user clicks "process". It covers what
happens in DroneTM, how [ScaleODM](https://github.com/hotosm/scaleodm) runs
OpenDroneMap jobs, and how our
[k8s-infra](https://github.com/hotosm/k8s-infra) cluster provisions AWS machines to run it.

If you are looking for higher level project architecture (frontend, API, flightplans),
look at the [overview](architecture.md) instead.

## High level

Processing drone imagery is a sporadic workflow, where nothing may be running
for a long time, then a user submits a big processing job, or many in parallel.

Everything runs in a single EKS cluster in AWS `us-east-1`, split in two parts:

- A small, **fixed set of core nodes** runs the always-on services: the
  DroneTM API and workers, ScaleODM API, Argo workflows controller, the databases.
- **ODM nodes** are created on demand by
  [Karpenter](https://karpenter.sh) when a job needs one, and deleted once the
  job is done. This allows us to _scale to 0_.

```mermaid
flowchart TB
    User((Browser))

    subgraph AWS["AWS"]
        CF["CloudFront<br/>drone.hotosm.org"]
        S3[("S3 dronetm-prod<br/>imagery + outputs")]
        LOGS[("S3 hotosm-argo-logs")]

        subgraph EKS["EKS cluster"]
            subgraph Core["Core nodegroup: fixed size, t3.xlarge"]
                subgraph NSdrone["ns: drone"]
                    API["FastAPI backend<br/>api.drone.hotosm.org"]
                    DF[("Dragonfly<br/>job queue")]
                    W["ARQ workers"]
                end
                subgraph NSodm["ns: odm"]
                    SAPI["ScaleODM API"]
                    REC["ScaleODM reconciler"]
                end
                subgraph NSargo["ns: argo"]
                    ARGO["Argo Workflows<br/>controller"]
                end
                subgraph NSpg["ns: postgres (CloudNativePG)"]
                    DTMDB[("drone_tm_prod")]
                    SODB[("scaleodm")]
                end
                KARP["Karpenter"]
            end

            subgraph ODMNodes["Karpenter ODM nodes: scale to zero"]
                SMALL["scaleodm pool<br/>4-32 vCPU, NVMe swap"]
                LARGE["scaleodm-large pool<br/>48-96 vCPU, NVMe swap"]
            end
        end
    end

    User --> CF
    User -->|API calls| API
    User -.->|presigned upload / download| S3
    API --> DTMDB
    API --> DF --> W
    W --> DTMDB
    W -->|POST /task/new| SAPI
    SAPI --> SODB
    SAPI -->|create Workflow| ARGO
    ARGO -->|pods pending| KARP
    KARP -->|launch EC2| SMALL
    KARP -->|launch EC2| LARGE
    SMALL <-->|rclone images / outputs| S3
    LARGE <-->|rclone images / outputs| S3
    ARGO -.->|archived logs| LOGS
    REC -->|poll every 30s| ARGO
    REC --> SODB
    REC -.->|webhook| API
    W -->|COG + 3D Tiles| S3
```

Where everything is located:

| Component      | Where it's defined                                          | Notes                                                  |
| -------------- | ----------------------------------------------------------- | ------------------------------------------------------ |
| DroneTM        | `chart/` in this repo, values in `k8s-infra/apps/drone-tm/` | Frontend is deployed to S3 + CloudFront by the chart   |
| ScaleODM       | ScaleODM `chart/`, values in `k8s-infra/apps/scaleodm/`     | Ships Argo Workflows as a subchart                     |
| Databases      | `k8s-infra/apps/cloudnativepg/`, `databases/`               | One CloudNativePG cluster per app                      |
| Core nodes     | `k8s-infra/terraform/nodes.tf`, `vars/production.tfvars`    | EKS managed nodegroup, fixed size, no autoscaling      |
| ODM node pools | `k8s-infra/apps/karpenter/scaleodm-*.yaml`                  | Two NodePools sharing the `scaleodm-swap` EC2NodeClass |

DroneTM talks to ScaleODM inside the cluster
(`scaleodm.odm.svc.cluster.local:31100`), and the ScaleODM API isn't public.
There's a read-only UI for browsing jobs at
[processing.drone.hotosm.org](https://processing.drone.hotosm.org).

## Life of a processing job

There are two kinds of job. Each task gets a quick fast-orthophoto run as soon
as its imagery is approved. Later, the project manager can process the whole
project in one go (`process_all_drone_images`), with whatever outputs they
asked for, such as a DSM or DTM. Both jobs follow the same path:

```mermaid
sequenceDiagram
    autonumber
    participant W as DroneTM worker
    participant S as ScaleODM API
    participant A as Argo Workflows
    participant K as Karpenter
    participant N as ODM node
    participant S3 as S3
    participant R as ScaleODM reconciler
    participant D as DroneTM API

    W->>S: POST /task/new (readS3Path, writeS3Path, options, webhook)
    S->>S3: Count images
    S->>S: Estimate peak RAM, size CPU / RAM / disk
    S->>A: Submit Workflow (nodeSelector, tolerations, resources)
    S-->>W: Task UUID (stored on the task)
    A->>K: Pod pending, no node fits
    K->>N: Launch right-sized EC2 instance
    Note over N: Boot, NVMe RAID0, 2x RAM swap,<br/>pull ODM image (~3-5 min)
    A->>N: download: rclone images to workspace PVC
    S3-->>N: Images
    A->>N: process: ODM
    A->>N: upload: rclone outputs
    N->>S3: Orthophoto, DEM, point cloud, 3D model
    loop every 30s
        R->>A: Workflow phase?
        R->>R: Save status in Postgres
    end
    R->>D: Webhook (job finished or failed)
    D->>S3: Orthophoto present?
    D->>S: GET /task/{uuid}/info
    Note over D: Update task state, then queue<br/>COG + 3D Tiles conversion
    Note over K,N: Node empty for 1 min, so Karpenter removes it
```

Key factor: DroneTM receives a webhook, but the main factor to decide if processing
is actually complete is if the products are present on S3 (via HEAD request) or if
the ScaleODM API reports it done on GET (more details for
[Processing status](architecture.md#processing-status)).

## Autoscaling and scheduling

ScaleODM doesn't have a queue of its own. Its main job is to determine how big each
job is, then pass it to Argo. From there the Kubernetes scheduler and
Karpenter decide when and where it runs.

```mermaid
flowchart TD
    A["Job submitted<br/>N images, ODM options"] --> B["Estimate peak RAM<br/>from image count + profile"]
    B --> C["RAM request = peak / 2<br/>(swap covers the rest)<br/>CPU = 0.125 vCPU per GiB"]
    C --> D{"Request >= 128Gi?"}
    D -->|no| E["Tolerate dedicated=scaleodm<br/>scaleodm pool only"]
    D -->|yes| F["Also tolerate scaleodm-size=large<br/>scaleodm or scaleodm-large pool"]
    E --> G{">= 5000 images?"}
    F --> G
    G -->|yes| H[On-demand]
    G -->|no| I["capacityType from request<br/>(e.g. can use spot)"]
    H --> J["Argo Workflow created<br/>(max 15 running at once)"]
    I --> J
    J --> K{"Pool under its<br/>vCPU limit?"}
    K -->|no| L["Pod pending<br/>(while 48h deadline still ticks...)"]
    L --> K
    K -->|yes| M["Karpenter picks cheapest<br/>c/m/r instance with NVMe that fits"]
    M --> N["Job runs"]
    N --> O["Node empty for 1 min,<br/>Karpenter removes it"]
```

Key params for k8s-infra deployment:

| Setting               | Value                                  | Where                                         |
| --------------------- | -------------------------------------- | --------------------------------------------- |
| `scaleodm` pool       | 4-32 vCPU, limit 96 vCPU / 768Gi       | `apps/karpenter/scaleodm-nodepool.yaml`       |
| `scaleodm-large` pool | 48-96 vCPU, limit 192 vCPU / 1536Gi    | `apps/karpenter/scaleodm-large-nodepool.yaml` |
| Consolidation         | `WhenEmpty`, after 1 min               | both NodePools                                |
| Swap                  | 2x node RAM on NVMe RAID0, fail-closed | `apps/karpenter/scaleodm-ec2nodeclass.yaml`   |
| Large job threshold   | request >= 128Gi                       | `config.workflow.largeJobMinMemoryGiB`        |
| On-demand threshold   | >= 5000 images                         | `config.workflow.onDemandImageThreshold`      |
| Max peak estimate     | 1200Gi (about 12k images, DSM/DTM)     | `config.processSizing.memoryMaxGiB`           |
| Concurrent workflows  | 15                                     | `argo.controller.parallelism`                 |
| Job deadline          | 48h, 1 retry                           | `config.workflow.activeDeadlineSeconds`       |

The `config.*` and `argo.*` values are in
`k8s-infra/apps/scaleodm/helm/values.yaml`.

### Why it's set up this way

**Why two pools?** Karpenter only removes an ODM node once it's completely
empty. We learnt the hard way that if small jobs can land on a big node, a
steady trickle of them keeps a $7/hr machine alive for days, running at 10%.
So big nodes are tainted, and only big jobs are allowed on them.

**Why never move running jobs to underutilised machines?** Karpenter can consolidate
nodes that are underused, but that means evicting the pods on them. For a job
that's 20 hours into a 24 hour run, that's the last thing we want. So ODM nodes
are only ever removed when empty.

**Why use swap memory?** ODM's memory use is mostly flat, with a short spike (usually in
OpenMVS). Rather than paying for a machine big enough for the spike, we
request about half of it and let swap on the node's fast local NVMe disk cover
the rest. That roughly halves the instance size. If swap fails to set up, the
node never joins the cluster and Karpenter tries again, which is much better
than a job running out of memory hours down the line. ScaleODM's
[swap](https://github.com/hotosm/scaleodm/blob/main/docs/swap.md) and
[memory sizing](https://github.com/hotosm/scaleodm/blob/main/docs/system-requirements.md)
docs have the details and benchmarks.

**Any limits on size/cost?** The node pool has limits. Together they allow 288 vCPU,
roughly $21/hr if everything is busy on on-demand instances. Argo's limit of
15 workflows only stops too many jobs starting at once, but don't know how big
each job is.

**What about really big projects?** Somewhere past 12,000 images a single run
outgrows our biggest node (ScaleODM caps the request rather than refusing). We are
looking at an optimised city-scale split merge processing that functions
well using the small consumer grade drones we target - it's a lot of work!

## Storage on an ODM node

```mermaid
flowchart LR
    subgraph Node["ODM node (EC2)"]
        ROOT["Root EBS gp3, 80Gi<br/>OS + container images"]
        NVME["NVMe instance store, RAID0<br/>swap file + pod ephemeral storage"]
        POD["ODM pod"]
    end
    PVC[("Workspace PVC<br/>gp3, sized per job, up to 2TiB")]
    S3[("S3")]

    S3 -->|download step| PVC
    POD --- PVC
    POD --- NVME
    PVC -->|upload step| S3
```

Each node has two disks dedicated to it. The small root disk holds the OS and
container images, and the fast NVMe disk holds swap and scratch space.

ODM's actual working directory is a separate EBS volume that each job gets in
addition (the `scaleodm-workspace` storageclass). It's sized from the image
count and the outputs requested, up to 2TiB, and is deleted along with the
workflow: after a day if the job worked, or a week if it failed, so there's
time to dig into what went wrong.

## Deployment

```mermaid
flowchart LR
    DTM["drone-tm repo<br/>release"] -->|chart + image| GHCR[("ghcr.io<br/>OCI charts + images")]
    SODM["ScaleODM repo<br/>release"] -->|chart + image| GHCR
    K8S["k8s-infra repo<br/>values + NodePools"] --> ARGOCD
    GHCR -->|tracks latest chart| ARGOCD["ArgoCD"]
    ARGOCD --> CLUSTER["EKS cluster"]
    TF["Terraform<br/>(k8s-infra/terraform)"] -->|EKS, core nodes,<br/>Karpenter, S3| CLUSTER
```

Deployment works the same way as all our other tools
([more on that here](https://docs.hotosm.org/devops/deployment-process)).
ArgoCD watches `k8s-infra/apps/{drone-tm,scaleodm}.yaml`, which track the
latest published Helm chart. So creating a release in the DroneTM or ScaleODM
repo is what puts it into production. Changes to node pools or Helm values are
separate PRs to k8s-infra.

If a job looks stuck, [Production Debugging](prod-debug.md) and the commands
at the bottom of `k8s-infra/scaleodm-nodepools.md` are a good place to check.
