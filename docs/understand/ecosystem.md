# The Faering ecosystem

The vision in one picture: four parts, each in its own repo, on one GitHub Project
(Faering). It's a foundation that will grow, and the names are working names. The page
lives here for now and moves to Faelab later.

```mermaid
flowchart TB
  you(["🧑 You"])

  subgraph ring["Faering"]
    huginn(["<b>Huginn</b><br/>thought<br/>Jarvis on the Pi 5"])
    muninn(["<b>Muninn</b><br/>memory<br/>the brain vault"])

    subgraph faelab["Faelab, the platform on the VPS"]
      notes["<b>Notes &amp; ideas</b><br/>an app"]
      apps["<b>More apps</b><br/>and the showcase"]
    end

    heimdall(["<b>Heimdall</b><br/>watches<br/>the observatory"])
  end

  you <-->|"talk"| huginn
  you <-->|"use"| faelab
  huginn -->|"remembers<br/>you approve"| muninn
  muninn -->|"recalls"| huginn
  huginn <-->|"uses apps<br/>MCP"| faelab
  notes <-->|"reads and<br/>saves notes"| muninn
  huginn ==>|"OTLP push"| heimdall
  faelab ==>|"OTLP push"| heimdall

  classDef mind fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A;
  classDef app fill:#DCFCE7,stroke:#16A34A,color:#14532D;
  classDef watch fill:#FEF3C7,stroke:#D97706,color:#78350F;
  classDef person fill:#F1F5F9,stroke:#475569,color:#0F172A;
  class huginn,muninn mind
  class notes,apps app
  class heimdall watch
  class you person
  style ring fill:#F8FAFC,stroke:#B45309,color:#78350F
  style faelab fill:#F0FDF4,stroke:#16A34A,color:#14532D
```

Thick arrows are telemetry.

| Part | What it is | Repo | Today |
|---|---|---|---|
| Huginn | Jarvis: listens, thinks, uses tools | `jarvis` | Running on the Pi |
| Muninn | An Obsidian vault in git, Jarvis's long-term memory | `jarvis-brain` | Filled from sparring sessions; Jarvis can't read it yet |
| Faelab | Where apps are built and shown, all of them usable by Jarvis | `faelab` | The website; no apps for Jarvis yet |
| Heimdall | The observatory: logs, traces and metrics from every part | None yet | Planned (#309) |

- **Telemetry is push only:** Grafana Alloy on each device sends OTLP over Tailscale. Heimdall
  never connects back to a device.
- **Notes & ideas** is a window onto the brain vault, with no store of its own. Jarvis uses
  it during sparring sessions, and you can open and use it yourself. Its goal is to make it
  easy to spar, brainstorm and mind map, so ideas grow into something useful.

## How it grows

```mermaid
flowchart LR
  ideas(["ideas"]) --> issues(["issues"]) --> milestones(["milestones"]) --> releases(["releases"]) --> deployments(["deployments"]) --> operations(["operations"])
  operations -. "what we learn" .-> ideas
```

Each step is explained in [the delivery chain](delivery-chain.md).
