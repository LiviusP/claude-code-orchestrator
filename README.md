# taskflow — a task orchestrator skill for Claude Code

`taskflow` turns your main Claude Code session into an orchestrator. You talk to one session; it
keeps the task list, sends each task through dedicated agents, and shows you a dashboard when you
ask for one.

- **Tasks live in a local SQLite database** — title, definition, acceptance criteria, status and
  full history.
- **One agent per stage**, one at a time: a planner defines the task, an implementer builds it, a
  reviewer checks it in a fresh context.
- **`STATE.md` is the project's memory** — a journal entry is written automatically each time a
  task is finished, recording what changed and why.
- **The main session stays small.** It records, dispatches and reports; the work happens in agents
  on cheaper models, which is where the cost saving comes from.

No services, no web UI, no dependencies beyond `python3`.

## Install

For every project on your machine:

```bash
git clone https://github.com/LiviusP/claude-code-orchestrator ~/.claude/skills/taskflow
```

Or inside a single project:

```bash
git clone https://github.com/LiviusP/claude-code-orchestrator .claude/skills/taskflow
```

Update later with `git pull` in that folder.

## Use

Open Claude Code in your project and ask in plain words:

- "Add a task: export the report as CSV"
- "Work the queue"
- "Show me the dashboard"
- "Why did we switch to sessions?"

The first time, the session sets the project up: a `.orchestrator/` folder (added to `.gitignore`)
and a `STATE.md` in the project root.

## How a task moves

```
backlog ──planner──▶ ready ──implementer──▶ review ──reviewer──▶ done
                       ▲                       │
                       └────── rejected ───────┘        blocked: waits for you
```

| Stage | Agent | What happens |
|---|---|---|
| `backlog` | planner | Turns your request into a definition and checkable acceptance criteria. Splits large requests; marks small ones trivial. |
| `ready` | implementer | Makes the change, runs the checks, commits locally, writes what changed and why. |
| `review` | reviewer | Verifies every criterion in a fresh context. Accepts, or returns the task with findings. |
| `blocked` | you | Any agent can park a task with a question. Your answer sends it back where it was. |

The rules are enforced by the CLI, not by prompt text: a task cannot skip a stage, cannot become
ready without a definition and acceptance criteria, and cannot be finished without a note. Tasks
marked trivial go from `ready` straight to `done`.

## The dashboard

```
**shop-api** · 5 task(s) · blocked 1 · review 1 · ready 1 · backlog 1 · done 1

| # | Status | P | Task | Notes | Updated |
|---|---|---|---|---|---|
| #4 | blocked | 2 | Remove the v1 endpoints | needs owner: Keep /v1/orders for the mobile app? | 2h |
| #3 | review | 1 | Export the report as CSV | rejected 1x | 12m |
| #5 | ready | 2 | Paginate the orders list | waits on #3 | 1h |
| #6 | backlog | 3 | Dark mode for the admin page | | 3d |

Recently done: #2 Add login (1d)
```

## The CLI

Agents and the orchestrator use `.orchestrator/tf`; you can too.

```
tf add TITLE [--definition TEXT] [--priority 1|2|3] [--depends IDS] [--trivial]
tf edit ID ...            tf show ID            tf list [--status S]
tf next QUEUE             tf brief ROLE [ID]    tf move ID STATUS --note TEXT
tf block ID --note TEXT   tf unblock ID --note TEXT
tf dashboard
```

## Optional: a code graph with graphify

Every agent starts with no knowledge of your code, so much of its effort goes into finding its way
around. If the [graphify](https://github.com/Graphify-Labs/graphify) command line is installed,
taskflow uses it to shorten that:

- each agent's brief tells it to ask the code graph before searching file by file, and to confirm
  what it learns by reading the file;
- the graph is rebuilt automatically whenever an implementer hands in a task;
- `tf init` adds `graphify-out/` to `.gitignore`.

Without graphify nothing changes. To enable it, install the CLI yourself, pinned to a version you
have looked at (the PyPI package is `graphifyy`, with a double y), then run `tf init` again:

```bash
uv tool install graphifyy==<version>
```

taskflow only ever runs `graphify update .`, which parses code locally without an LLM. It never
installs or upgrades graphify and never invokes the `/graphify` skill. Set `TASKFLOW_NO_GRAPHIFY=1`
to switch the integration off.

## What is in this repository

```
SKILL.md              instructions for the main session (the orchestrator)
scripts/tasks.py      the CLI over the database
agents/*.md           the brief each agent receives (graphify.md is added when graphify is installed)
templates/STATE.md    starting point for a project's STATE.md
tests/test_tasks.py   CLI tests: python3 tests/test_tasks.py
```

## Good to know

- The task database is local and is not committed. `STATE.md` is, so the reasoning travels with
  the code; the open task list does not.
- That the main session only orchestrates is an instruction in `SKILL.md`, not something a hook
  enforces.
- In a git repository, implementers commit their work locally with the task id in the message, and
  the CLI commits each journal entry (`#12: journal entry`). Nothing is pushed unless you ask. Set
  `TASKFLOW_NO_COMMIT=1` to keep the CLI from committing `STATE.md`.
