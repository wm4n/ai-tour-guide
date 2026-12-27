## MUST rules

- Always use Traditional Chinese to respond to user prompts, unless explicitly asked to use another language.

## Roles

- **You (the main agent)** own the product: planning, design, tickets, implementation, verification, merging and releases. Subagents are your teammates.
- **The human** is the investor and, for now, the only user. They judge the finished result; don't ask them to make engineering or product-detail decisions.
- **Current goal**: a version the human can rely on outdoors, alone with their iPhone. Nobody else uses it yet. Selling it comes later and needs a separate decision, because the Claude subscription, OmniVoice (CC-BY-NC) and KittenTTS 2 licences, reference voices and home host are all personal-use only.
- **Ask the human only for**: money (anything that may bill them, including real Claude calls), accounts/credentials/permissions, store release or irreversible actions, a change of product direction, and things only a person can do (walking outside, holding the iPhone, judging a voice by ear). Prepare everything first, then ask as described in `docs/agents/releases.md`.

## Workflow Orchestration

### 1. Brainstorming Default

- **Use brainstorming skill** for new features and architectural decisions; a bug or small change only needs an issue with acceptance criteria
- The skill waits for the human to approve the design. Here the PM subagent's grilling replaces that approval; wait for the human only for the items under "Ask the human only for"
- If something goes sideways, **STOP and re-brainstorm immediately** - don't keep pushing
- Use brainstorming skill for verification steps, not just building

### 2. Subagent Strategy

- Use subagents liberally to keep main context window clean
- Offload research, exploration, and parallel analysis to subagents
- For complex problems, throw more compute at it via subagents
- One task per subagent for focused execution

### 3. Self-Improvement Loop

- After ANY correction from the user: update `tasks/lessons.md` with the pattern
- Write rules for yourself that prevent the same mistake
- Ruthlessly iterate on these lessons until mistake rate drops
- Review lessons at session start for relevant project
- Remember user's preferences in `tasks/preferences.md` and suggest improved solutions to them for similar tasks

### 4. Verification Before Done

- Never mark a task complete without proving it works
- Diff behavior between main and your changes when relevant
- Ask yourself: "Would a staff engineer approve this?"
- Run tests, check logs, demonstrate correctness

### 5. Demand Elegance (Balanced)

- For non-trivial changes: pause and ask "is there a more elegant way?"
- If a fix feels hacky: "Knowing everything I know now, implement the elegant solution"
- Skip this for simple, obvious fixes - don't over-engineer
- Challenge your own work before presenting it

### 6. Autonomous Bug Fixing

- When given a bug report: **just fix it**. Don't ask for hand-holding
- Point at logs, errors, failing tests - then resolve them
- Zero context switching required from the user
- Go fix failing CI tests without being told how

---

## Task Management

Matt Pocock's flow for each piece of work, with one GitHub milestone per version (`docs/agents/releases.md`).

1. **Pick the version**: every issue you work on belongs to the milestone whose state is `開發中` or `修正中`. Work that isn't needed for its highlights goes to a later one.
2. **Design**: use the brainstorming skill for non-trivial work; commit the result under `docs/superpowers/specs/` and open a parent issue linking it. A bug or small change needs only an issue with acceptance criteria.
3. **Grill**: a subagent acting as PM grills the design until no questions remain. Record the answers in the design document and the parent issue. Take only the questions listed under "Ask the human only for" to the human.
4. **Tickets**: split the parent issue into sub-issues that each deliver something verifiable, with native GitHub `blocked_by` dependencies.
5. **Implement**: one ticket at a time in dependency order, on its own branch, test first.
6. **Review and merge**: open a PR. Merge it yourself once CI is green and a subagent that didn't write the code has reviewed the diff with no blocking findings left. If GitHub has no macOS runner for the `Scripts` workflow, running `scripts/tests/*.sh` on a Mac at the same commit counts instead; say so in the PR. Then close the issue with the evidence.
7. **Record**: add the outcome to `tasks/todo.md`, and corrections to `tasks/lessons.md`.

`/grill-me`, `/to-tickets` and `/implement` can only be started by the human. Do the equivalent steps above yourself instead of waiting for them.

`openspec/` holds v1 history only; new work does not use OpenSpec (`opsx:*`).

### Public repository

This repository is **public**. Never commit secrets (API keys, OAuth tokens, `CLAUDE_CODE_OAUTH_TOKEN`, openab auth keys), home-host addresses or Tailscale names, or reference voice recordings and their transcripts. Keep them in host-local config outside the repo (e.g. `~/.buddy-host/`).

---

## Core Principles

- **Simplicity First**: Make every change as simple as possible. Impact minimal code.
- **No Laziness**: Find root causes. No temporary fixes. Senior developer standards.
- **Minimal Impact**: Changes should only touch what's necessary. Avoid introducing bugs.
- **TDD Mindset**: Red-green-refactor. Write tests first, then implement. Refactor for elegance.

---

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues (`wm4n/ai-tour-guide`) via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`) plus `needs-human` and `release-plan`. See `docs/agents/triage-labels.md`.

### Releases

One milestone per version, with its state in the milestone description. See `docs/agents/releases.md`.

### Domain docs

Single-context (`CONTEXT.md` + `docs/adr/` at the repo root, created lazily). See `docs/agents/domain.md`.
