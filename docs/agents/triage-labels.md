# Triage Labels

The skills speak in terms of five canonical triage roles. This file maps those roles to the actual label strings used in this repo's issue tracker.

| Label in mattpocock/skills | Label in our tracker | Meaning                                  |
| -------------------------- | -------------------- | ---------------------------------------- |
| `needs-triage`             | `needs-triage`       | Maintainer needs to evaluate this issue  |
| `needs-info`               | `needs-info`         | Waiting on reporter for more information |
| `ready-for-agent`          | `ready-for-agent`    | Fully specified, ready for an AFK agent  |
| `ready-for-human`          | `ready-for-human`    | Requires human implementation            |
| `wontfix`                  | `wontfix`            | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

Edit the right-hand column to match whatever vocabulary you actually use.

## Labels added by this repo

| Label          | Meaning                                                                                  |
| -------------- | ---------------------------------------------------------------------------------------- |
| `needs-human`  | Blocked on a decision or authorisation from the human. Only the human's answer clears it |
| `release-plan` | The one issue per version that holds its plan and outdoor test steps                      |

`ready-for-human` means a person has to *do* something (walk outside, use the iPhone); `needs-human` means a person has to *decide* something.
