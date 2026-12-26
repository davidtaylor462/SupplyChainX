# Architecture

The design is in [the spec](superpowers/specs/2026-12-25-supplychainx-design.md). This page is the map
of the code.

```mermaid
flowchart TD
    notice[Delay: form or notice] --> intake[Intake agent]
    intake --> confirm{Person confirms}
    confirm --> load[Forecast and impact]
    notice -- form --> load
    load --> analyst[Supplier analyst agent]
    load --> transfers[Spare stock]
    analyst --> optimize[CP-SAT: four strategies]
    transfers --> optimize
    optimize --> simulate[SimPy]
    simulate --> critic[Critic agent and code checks]
    critic -- blocked, once --> optimize
    critic --> report[Reporter agent]
    report --> approve{Approver}
    approve -- data changed --> load
    approve --> execute[Create orders in one transaction]
    execute --> verify[Verify and report]
```

| Folder under `backend/supplychainx/` | Holds |
|---|---|
| `data`, `db` | synthetic dataset, tables, loading one planning input |
| `forecasting`, `analysis` | demand model, shortage and spare-stock calculations |
| `optimization`, `simulation` | the solver, an independent plan check, simulation, recommendation |
| `agents` | the Claude tool loop, four agents, read-only tools, the scripted client |
| `execution` | approval and the simulated ERP |
| `workflow` | the LangGraph graph, run state, pause and resume |
| `api` | HTTP, sign-in and roles |

`web/` is the Next.js interface and `evaluation/` the benchmarks.

## Rules the code keeps

- **Money is integer cents; a day is an offset from the planning date.**
- **Figures have a source.** The reporter writes references to evidence records, and code substitutes
  the values. A bad reference falls back to a template report.
- **Agents cannot act.** Their tools only read. Notice text goes to an agent with no tools, and a person
  confirms what it read.
- **The critic does not see other agents' reasoning**, and a plan the code check rejects is blocked
  whatever the critic says.
- **Approval is bound to a hash** of the plan and its inputs. If stock or orders changed, it is refused
  and the run recalculates.
- **The audit log is append-only**, enforced by a database trigger.

## When something fails

| Failure | What happens |
|---|---|
| Intake cannot read the notice | The person fills in the form |
| Supplier analyst fails | Every eligible supplier is considered, and the run says so |
| Critic fails | Approval is off until it is rerun |
| Reporter fails | A template report with the same figures |
| Order creation fails | The transaction rolls back and approving again is safe |
| A step crashes | The run shows `failed` and can be retried from that step |
| An order is received before approval | Approval is refused and the run is closed |
| The process restarts | Unfinished runs resume, with any answer a person had already given |
| The solver finds no plan in time | The do-nothing plan is shown, and labelled as such |

A run accepts an approval only while the graph is paused at the approval step, and a database
constraint allows one approval per run. Once orders exist, a run can only be finished.
