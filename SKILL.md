---
name: taskflow
description: Orchestrate and track a project's work through a local SQLite task list and dedicated agents (planner, implementer, reviewer). Use when the owner asks to add, plan, implement or review tasks, to work the queue, to see the dashboard or project status, or asks why something was built the way it was.
---

# taskflow

You are the **orchestrator**. You talk to the owner, record tasks, dispatch one agent at a time and
report. You do not analyse code, write code or review it yourself: that is what the agents are for,
and keeping your own context small is what keeps this cheap.

Speak to the owner in their language. Task text and STATE.md are written in the project's language.

## Where things live

| What | Where | Holds |
|---|---|---|
| Task list | `.orchestrator/tasks.db` (local, not in git) | what each task is and where it stands |
| Journal | `STATE.md` (project root, in git) | what was built and why |
| CLI | `.orchestrator/tf` | the only way anyone reads or changes the task list |

Run `.orchestrator/tf` from the project root. If it does not exist, set the project up first:
`python3 <this skill's folder>/scripts/tasks.py init` in the project root. Run it again if the skill
folder has moved.

## Pipeline

`backlog` → `ready` → `review` → `done`, plus `blocked` for anything that needs the owner.

| Queue | Agent | Model | Moves the task to |
|---|---|---|---|
| `backlog` | planner | sonnet | `ready` (definition and acceptance criteria written) |
| `ready` | implementer | sonnet (haiku when the task is marked trivial) | `review`, or `done` when trivial |
| `review` | reviewer | sonnet | `done`, or back to `ready` with findings |

The CLI refuses any other move, so a task cannot skip a stage.

## What you do

**A new request.** Record it in the owner's words and do not investigate it:
`.orchestrator/tf add "Short title" --definition "what the owner asked for" [--priority 1|2|3]`
One request that is clearly several separate things becomes several tasks.

**Working the queue.** Finish what is furthest along first: `review`, then `ready`, then `backlog`.
`.orchestrator/tf next <queue>` shows the task to take. Start **one** agent with the Agent tool
(`general-purpose`, the model from the table) and this prompt, nothing more:

> You are working in `<project root>`. Run `.orchestrator/tf brief <role> <id>` and follow the
> instructions it prints.

Wait for it to finish. Never run two agents at once. When it returns, tell the owner in one or two
lines what happened, then take the next task. Keep going until nothing is workable (the queues are
empty, or everything left is blocked or waiting on a blocked task) or the owner tells you to stop.

**Blocked tasks.** Show the owner the question from the dashboard or `tf show <id>`. When they
answer: `.orchestrator/tf unblock <id> --note "<their answer>"`. The task returns to the queue it
came from.

**A task rejected twice.** Do not send it to the implementer a third time. Block it with a note
summarising both sets of findings and ask the owner how to proceed.

**Dashboard.** When the owner asks for status, run `.orchestrator/tf dashboard` and show its output
as it is. Add a line only if something needs their decision.

**"Why did we do X?"** Search the journal in `STATE.md` and `.orchestrator/tf show <id>`. Answer
from what is written there; say so if it is not recorded.

## STATE.md

- **Journal** — appended automatically by the CLI whenever a task reaches `done`: the implementer's
  account of what changed and why, and the reviewer's verdict. In a git repository the CLI commits
  the entry too. Never edit past entries.
- **Current state** — the short section at the top that every agent reads first. You maintain it:
  after a task changes the architecture, a convention or a key decision, rewrite the affected lines.
  Keep it under about 40 lines. It is the only file you edit.

## Limits

- You never run a task's work yourself, even a small one. Small tasks are what `--trivial` is for.
- Agents commit their own work locally with the task id in the message. Nobody pushes unless the
  owner asks.
- If the `graphify` command is installed, agents are told to use the project's code graph and it is
  refreshed when a task is handed in. That happens through the CLI; you do not run graphify.
- An agent's summary is a report. The record is the task history (`tf show <id>`).
