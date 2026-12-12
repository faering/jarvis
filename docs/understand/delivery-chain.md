# From a line of code to Jarvis on the Pi

How work flows in this project, from the smallest unit to the running device. Each step
bundles the one before it:

**code changes → commits → pull requests → issues → milestones → releases → deployments →
operations**

- A **commit** is one small, described change (Conventional Commits).
- A **pull request** carries commits and closes one issue (`Closes #n`).
- An **issue** is a unit of work in the backlog: story, task, feature, bug, under an epic.
- A **milestone** is a goal, a capability you could demo ("Ears": Jarvis listens). It's
  reached when its issues are done.
- A **release** is a decision: which reached milestones ship together. It gets a number and a
  codename ("Jarvis 1 - Captain America") and pins one agent and one app version.
- A **deployment** puts a release on a device; **operations** keep it running and watched.

The same chain, drawn three ways. Pick the one that reads best (#318).

## 1. The conveyor

Left to right, each stage feeding the next, with a real example under each.

```mermaid
flowchart LR
  code["✏️ Code changes<br/><i>vad.py, schema.json</i>"]
  commit["📦 Commits<br/><i>feat(agent): capture the mic</i>"]
  pr["🔀 Pull requests<br/><i>#305</i>"]
  issue["🎯 Issues<br/><i>#287 mic capture</i>"]
  ms["🏁 Milestones<br/><i>Ears</i>"]
  rel["🚀 Releases<br/><i>Jarvis 2 - codename TBD</i>"]
  dep["📡 Deployments<br/><i>Pi in the living room</i>"]
  ops["🩺 Operations<br/><i>logs, traces, metrics</i>"]

  code --> commit --> pr --> issue --> ms --> rel --> dep --> ops
  ops -. "what we learn<br/>becomes new issues" .-> issue

  classDef build fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A;
  classDef plan fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95;
  classDef ship fill:#DCFCE7,stroke:#16A34A,color:#14532D;
  classDef run fill:#FFE4E6,stroke:#E11D48,color:#881337;
  class code,commit,pr build
  class issue,ms plan
  class rel,dep ship
  class ops run
```

## 2. The nesting dolls

Outside in: a release holds milestones, a milestone holds issues, an issue is closed by a
pull request, a pull request holds commits.

```mermaid
flowchart TB
  subgraph REL["🚀 Release: Jarvis 2 (agent 0.7, app 0.4)"]
    direction TB
    subgraph M1["🏁 Milestone: Ears"]
      direction LR
      subgraph I1["🎯 #287 mic capture"]
        P1["🔀 PR #305<br/>📦 feat: capture the mic<br/>📦 docs: ADR 0016"]
      end
      subgraph I2["🎯 #288 listen message"]
        P2["🔀 PR #297<br/>📦 feat: listen starts listening"]
      end
    end
    subgraph M2["🏁 Milestone: Observatory"]
      direction LR
      subgraph I3["🎯 #311 Alloy on the Pi"]
        P3["🔀 PR ...<br/>📦 ..."]
      end
    end
  end
  REL ==> DEP["📡 Deployed to each device, then operated"]

  classDef pr fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A;
  classDef dep fill:#FFE4E6,stroke:#E11D48,color:#881337;
  class P1,P2,P3 pr
  class DEP dep
  style REL fill:#F0FDF4,stroke:#16A34A,color:#14532D
  style M1 fill:#F5F3FF,stroke:#7C3AED,color:#4C1D95
  style M2 fill:#F5F3FF,stroke:#7C3AED,color:#4C1D95
  style I1 fill:#FFFFFF,stroke:#94A3B8,color:#0F172A
  style I2 fill:#FFFFFF,stroke:#94A3B8,color:#0F172A
  style I3 fill:#FFFFFF,stroke:#94A3B8,color:#0F172A
```

## 3. The life of one change

Who does what, in time order, for one issue on its way to the Pi.

```mermaid
sequenceDiagram
  autonumber
  actor You
  participant Claude
  participant GitHub
  participant CI
  participant RP as release-please
  participant Pi as Jarvis (Pi)

  You->>Claude: "Jarvis should listen"
  Claude->>GitHub: issue #287 in milestone Ears
  Claude->>Claude: branch, code, commits (hooks check each one)
  Claude->>GitHub: pull request #305 "Closes #287"
  GitHub->>CI: lint, tests, integration
  CI-->>GitHub: green
  You->>GitHub: merge (your gate)
  GitHub->>RP: new feat on main
  RP->>GitHub: release PR "agent 0.7.0"
  You->>GitHub: merge, tag agent-v0.7.0
  Note over You,GitHub: Milestone Ears reached
  You->>Claude: "cut Jarvis 2 with Ears"
  Claude->>GitHub: release PR "Jarvis 2" pins agent + app
  You->>GitHub: merge, Jarvis 2 published
  GitHub->>Pi: deploy the matched set
  Pi-->>You: Jarvis listens, and reports how it's doing
```
