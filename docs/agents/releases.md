# Releases

Versions are planned with GitHub milestones, following the conventions of Summer's `release-manage` skill. Only the conventions are used: no pollers, bots or automatic publishing.

## Milestone

- One version is one milestone, titled `v<x>.<y>.<z>`. The issues on it are the only list of what the version promises.
- Each version has one or two **highlights**: something the user notices. A patch version (`z > 0`) doesn't need one.
- Only one `z = 0` version is `開發中` at a time.
- The description starts with a state block, ending at the first `---` line. Keep everything after that line unchanged when editing the block.

  ```
  狀態：開發中
  亮點：……
  版本單：#46
  ---
  free text
  ```

| 狀態     | Meaning                                                              | Next step                                     |
| -------- | -------------------------------------------------------------------- | --------------------------------------------- |
| `草案`   | Planned, not started                                                 | `開發中` when no other version is in progress |
| `開發中` | Tickets being implemented                                            | `待定版` when no agent work is left open      |
| `待定版` | Build is ready; waiting for the human's outdoor test                 | `已上線` if it passes, `修正中` if not        |
| `修正中` | The test found problems; fixes are issues on the same milestone      | `待定版`                                      |
| `已上線` | The human is using it: tag `v<x>.<y>.<z>`, GitHub Release, close it  |                                               |

Only the human knows whether an outdoor test passed. Never write `已上線` or `修正中` from your own guess.

## Version issue

Each milestone has one issue labelled `release-plan`: highlights, scope, what is left out, acceptance criteria and the human's test steps. Record scope changes there as comments with the reason. When the human decides something, quote them under `## 人類決定`; your later judgement doesn't override it.

## Asking the human

1. Finish everything that doesn't depend on the answer.
2. Label the issue `needs-human` (a decision) or `ready-for-human` (an action), and comment with: what you need, why, the exact steps or options, your recommendation, and how long it takes. If it costs money, the issue only says that a cost needs approval; give the amount, number of calls and billing account in the conversation.
3. Group requests, so that one walk outside covers as many checks as possible, and tell the human in the conversation.

The repository is public: leave costs, account details and anything listed under "Public repository" in `AGENTS.md` out of issues.
