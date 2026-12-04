#!/usr/bin/env python3
"""taskflow — task tracking for an orchestrated project. SQLite, standard library only.

State lives in the project:  .orchestrator/tasks.db  (tasks, dependencies, history)
                             STATE.md                (current state + journal of what and why)
Pipeline:  backlog -> ready -> review -> done      (+ blocked, from any open status)

  init                      set up the current directory as a taskflow project
  add TITLE                 create a task in backlog
  edit ID                   change title, definition, acceptance, priority, trivial, depends
  show ID                   full task with history
  list [--status S]         one line per task
  next STATUS               the task to work on next in backlog | ready | review
  brief ROLE [ID]           instructions + task for planner | implementer | reviewer
  move ID STATUS            advance or return a task (validated)
  block ID / unblock ID     park a task that needs the owner, and resume it
  dashboard                 compact status overview (markdown)
"""
import argparse
import datetime as dt
import os
import shutil
import sqlite3
import subprocess
import sys

DIR = ".orchestrator"
DB = "tasks.db"
QUEUES = ("backlog", "ready", "review")
STATUSES = QUEUES + ("done", "blocked")
ROLES = {"planner": "backlog", "implementer": "ready", "reviewer": "review"}
# (from, to): who normally makes the move
MOVES = {
    ("backlog", "ready"): "planner: definition and acceptance criteria are written",
    ("ready", "review"): "implementer: work is finished and checked",
    ("ready", "done"): "implementer: trivial tasks only (skips review)",
    ("ready", "backlog"): "implementer: the definition is wrong or insufficient",
    ("review", "done"): "reviewer: accepted",
    ("review", "ready"): "reviewer: rejected, with findings",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  definition TEXT NOT NULL DEFAULT '',
  acceptance TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'backlog',
  priority INTEGER NOT NULL DEFAULT 2,
  trivial INTEGER NOT NULL DEFAULT 0,
  blocked_from TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deps (
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  depends_on INTEGER NOT NULL REFERENCES tasks(id),
  PRIMARY KEY (task_id, depends_on)
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  ts TEXT NOT NULL,
  actor TEXT NOT NULL,
  from_status TEXT,
  to_status TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS events_task ON events(task_id);
"""
GRAPH = os.path.join("graphify-out", "graph.json")
GRAPH_EXISTS = ("This project has a code graph in `graphify-out/`. It is refreshed automatically each time a "
                "task is handed in.")
GRAPH_ABSENT = ("This project has no code graph yet. Build it once with `graphify update .` (local, no LLM), "
                "then use it.")
STATE_FALLBACK = "# STATE\n\n## Current state\n_Nothing recorded yet._\n\n## Journal\n"


def die(msg):
    print(f"taskflow: {msg}", file=sys.stderr)
    sys.exit(1)


def now():
    return dt.datetime.now().replace(microsecond=0).isoformat()


def skill_dir():
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def find_root():
    d = os.getcwd()
    while True:
        if os.path.isfile(os.path.join(d, DIR, DB)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            die(f"no {DIR}/{DB} here or in any parent folder; run `init` in the project root")
        d = parent


def connect(root):
    con = sqlite3.connect(os.path.join(root, DIR, DB))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def text_arg(args, name):
    """Value of --NAME, or the contents of --NAME-file. None when neither was given."""
    path = getattr(args, name + "_file", None)
    if path:
        try:
            with open(path) as fh:
                return fh.read().strip()
        except OSError as e:
            die(f"cannot read --{name}-file: {e}")
    val = getattr(args, name, None)
    return val.strip() if val is not None else None


def get_task(con, tid):
    row = con.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
    if not row:
        die(f"no task #{tid}")
    return row


def log_event(con, tid, actor, frm, to, note):
    con.execute("INSERT INTO events (task_id, ts, actor, from_status, to_status, note) VALUES (?,?,?,?,?,?)",
                (tid, now(), actor, frm, to, note or ""))


def deps_of(con, tid):
    return con.execute("SELECT t.id, t.title, t.status FROM deps d JOIN tasks t ON t.id = d.depends_on "
                       "WHERE d.task_id = ? ORDER BY t.id", (tid,)).fetchall()


def open_deps(con, tid):
    return [d["id"] for d in deps_of(con, tid) if d["status"] != "done"]


def rejections(con, tid):
    return con.execute("SELECT COUNT(*) FROM events WHERE task_id = ? AND from_status = 'review' "
                       "AND to_status = 'ready'", (tid,)).fetchone()[0]


def set_deps(con, tid, spec):
    ids = []
    for part in spec.replace("#", "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            die(f"--depends takes task ids separated by commas, got '{part}'")
        ids.append(int(part))
    for d in ids:
        get_task(con, d)
        if d == tid:
            die("a task cannot depend on itself")
        seen, stack = set(), [d]          # would tid become reachable from its own dependency?
        while stack:
            cur = stack.pop()
            if cur == tid:
                die(f"dependency cycle: #{d} already depends on #{tid}")
            if cur in seen:
                continue
            seen.add(cur)
            stack += [r[0] for r in con.execute("SELECT depends_on FROM deps WHERE task_id = ?", (cur,))]
    con.execute("DELETE FROM deps WHERE task_id = ?", (tid,))
    con.executemany("INSERT INTO deps (task_id, depends_on) VALUES (?,?)", [(tid, d) for d in sorted(set(ids))])


def age(ts):
    try:
        s = int((dt.datetime.now() - dt.datetime.fromisoformat(ts)).total_seconds())
    except ValueError:
        return "?"
    if s < 3600:
        return f"{max(s, 0) // 60}m"
    return f"{s // 3600}h" if s < 86400 else f"{s // 86400}d"


def one_line(s, n):
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- graphify (optional)

def graphify_bin():
    """Path of the graphify CLI, or None when it is absent or switched off."""
    if os.environ.get("TASKFLOW_NO_GRAPHIFY") == "1":
        return None
    return shutil.which("graphify")


def graph_hint(root):
    """Text added to every brief when graphify is installed; '' otherwise."""
    if not graphify_bin():
        return ""
    try:
        with open(os.path.join(skill_dir(), "agents", "graphify.md")) as fh:
            text = fh.read().strip()
    except OSError:
        return ""
    return text.replace("{GRAPH}", GRAPH_EXISTS if os.path.isfile(os.path.join(root, GRAPH)) else GRAPH_ABSENT)


def refresh_graph(root):
    """Rebuild an existing graph after code changed. Never fails the caller. Returns a status line or ''."""
    exe = graphify_bin()
    if not exe or not os.path.isfile(os.path.join(root, GRAPH)):
        return ""
    try:
        p = subprocess.run([exe, "update", "."], cwd=root, capture_output=True, text=True, timeout=180)
        if p.returncode == 0:
            return "code graph refreshed"
        why = one_line(p.stderr or p.stdout, 120) or f"exit {p.returncode}"
    except subprocess.TimeoutExpired:
        why = "timed out after 180s"
    except OSError as e:
        why = str(e)
    return f"WARNING: `graphify update .` failed ({why}); the code graph may be stale"


# ---------------------------------------------------------------- git

def git(root, *args):
    """(ok, output) of a git command in the project. ok is False when git is missing."""
    try:
        p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=60)
        return p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr or p.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def in_git(root):
    ok, out = git(root, "rev-parse", "--is-inside-work-tree")
    return ok and out == "true"


def commit_journal(root, task):
    """Commit the journal entry just written, and nothing else. Returns a status line or ''."""
    if os.environ.get("TASKFLOW_NO_COMMIT") == "1" or not in_git(root):
        return ""
    ok, out = git(root, "add", "--", "STATE.md")
    if ok:
        ok, out = git(root, "commit", "-q", "-m", f"#{task['id']}: journal entry", "--only", "--", "STATE.md")
    if ok:
        return "journal entry committed"
    return f"WARNING: could not commit STATE.md ({one_line(out, 120)}); commit it yourself"


# ---------------------------------------------------------------- journal

def state_path(root):
    return os.path.join(root, "STATE.md")


def ensure_state(root):
    p = state_path(root)
    if os.path.exists(p):
        return False
    try:
        with open(os.path.join(skill_dir(), "templates", "STATE.md")) as fh:
            text = fh.read()
    except OSError:
        text = STATE_FALLBACK
    with open(p, "w") as fh:
        fh.write(text)
    return True


def append_journal(root, task, what, review):
    ensure_state(root)
    p = state_path(root)
    with open(p) as fh:
        text = fh.read()
    entry = f"### {now()[:10]} · #{task['id']} · {task['title']}\n**What and why:** {what}\n"
    if review:
        entry += f"\n**Review:** {review}\n"
    with open(p, "w") as fh:
        fh.write(text.rstrip("\n") + "\n\n" + entry)


# ---------------------------------------------------------------- commands

def cmd_init(args):
    root = os.getcwd()
    os.makedirs(os.path.join(root, DIR), exist_ok=True)
    fresh = not os.path.exists(os.path.join(root, DIR, DB))
    con = connect(root)
    con.executescript(SCHEMA)
    con.commit()
    wrapper = os.path.join(root, DIR, "tf")
    with open(wrapper, "w") as fh:
        fh.write(f'#!/bin/sh\nexec python3 "{os.path.realpath(__file__)}" "$@"\n')
    os.chmod(wrapper, 0o755)
    made_state = ensure_state(root)
    ignore = [f"{DIR}/"] + (["graphify-out/"] if graphify_bin() else [])
    gi = os.path.join(root, ".gitignore")
    lines = []
    if os.path.exists(gi):
        with open(gi) as fh:
            lines = fh.read().splitlines()
    missing = [e for e in ignore if e not in [l.strip() for l in lines]]
    if missing:
        with open(gi, "a") as fh:
            fh.write(("\n" if lines and lines[-1].strip() else "") + "".join(e + "\n" for e in missing))
    print(f"taskflow: {'created' if fresh else 'kept existing'} {DIR}/{DB} in {root}")
    print(f"taskflow: STATE.md {'created' if made_state else 'kept'}; .gitignore covers {', '.join(ignore)}")
    if len(ignore) > 1:
        print("taskflow: graphify found; agents will be told to use the code graph")
    print(f"taskflow: run commands as  {DIR}/tf <command>")


def cmd_add(args):
    root = find_root()
    con = connect(root)
    if not args.title.strip():
        die("title is empty")
    ts = now()
    cur = con.execute("INSERT INTO tasks (title, definition, acceptance, priority, trivial, created_at, updated_at) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (args.title.strip(), text_arg(args, "definition") or "", text_arg(args, "acceptance") or "",
                       args.priority, 1 if args.trivial else 0, ts, ts))
    tid = cur.lastrowid
    if args.depends:
        set_deps(con, tid, args.depends)
    log_event(con, tid, args.actor, None, "backlog", "created")
    con.commit()
    print(f"#{tid} created in backlog: {args.title.strip()}")


def cmd_edit(args):
    root = find_root()
    con = connect(root)
    t = get_task(con, args.id)
    if t["status"] == "done":
        die(f"#{t['id']} is done; create a new task instead of editing it")
    changes = {}
    if args.title is not None:
        changes["title"] = args.title.strip() or die("title is empty")
    for name in ("definition", "acceptance"):
        val = text_arg(args, name)
        if val is not None:
            changes[name] = val
    if args.priority is not None:
        changes["priority"] = args.priority
    if args.trivial is not None:
        changes["trivial"] = 1 if args.trivial else 0
    fields = list(changes)
    if args.depends is not None:
        set_deps(con, t["id"], args.depends)
        fields.append("depends")
    if not fields:
        die("nothing to change")
    if changes:
        sets = ", ".join(f"{k} = ?" for k in changes)
        con.execute(f"UPDATE tasks SET {sets}, updated_at = ? WHERE id = ?", (*changes.values(), now(), t["id"]))
    log_event(con, t["id"], args.actor, t["status"], t["status"], "edited: " + ", ".join(fields))
    con.commit()
    print(f"#{t['id']} updated: {', '.join(fields)}")


def render_task(con, t, history=True):
    out = [f"# Task #{t['id']}: {t['title']}",
           f"status: {t['status']} · priority: {t['priority']} · trivial: {'yes' if t['trivial'] else 'no'}"
           f" · rejected: {rejections(con, t['id'])}x · updated: {t['updated_at']}"]
    deps = deps_of(con, t["id"])
    if deps:
        out.append("depends on: " + ", ".join(f"#{d['id']} ({d['status']})" for d in deps))
    out += ["", "## Definition", t["definition"] or "(none yet)", "", "## Acceptance criteria",
            t["acceptance"] or "(none yet)"]
    if history:
        out += ["", "## History (oldest first)"]
        for e in con.execute("SELECT * FROM events WHERE task_id = ? ORDER BY id", (t["id"],)):
            arrow = e["to_status"] if e["from_status"] in (None, e["to_status"]) else f"{e['from_status']} -> {e['to_status']}"
            out.append(f"- {e['ts']} · {e['actor']} · {arrow}" + (f"\n  {e['note']}" if e["note"] else ""))
    return "\n".join(out)


def cmd_show(args):
    con = connect(find_root())
    print(render_task(con, get_task(con, args.id)))


def cmd_list(args):
    con = connect(find_root())
    q, params = "SELECT * FROM tasks", ()
    if args.status:
        q, params = q + " WHERE status = ?", (args.status,)
    rows = con.execute(q + " ORDER BY id", params).fetchall()
    for t in rows:
        print(f"#{t['id']}\t{t['status']}\tP{t['priority']}\t{t['title']}")
    if not rows:
        print("no tasks")


def pick_next(con, status):
    """(task or None, reason when None)"""
    rows = con.execute("SELECT * FROM tasks WHERE status = ? ORDER BY priority, id", (status,)).fetchall()
    if not rows:
        return None, f"no task in {status}"
    if status != "ready":
        return rows[0], ""
    for t in rows:
        if not open_deps(con, t["id"]):
            return t, ""
    return None, f"{len(rows)} task(s) in ready, all waiting on unfinished dependencies"


def cmd_next(args):
    con = connect(find_root())
    t, why = pick_next(con, args.status)
    print(render_task(con, t) if t else why)


def cmd_brief(args):
    root = find_root()
    con = connect(root)
    status = ROLES[args.role]
    if args.id is None:
        t, why = pick_next(con, status)
        if not t:
            die(why)
    else:
        t = get_task(con, args.id)
        if t["status"] != status:
            die(f"#{t['id']} is in {t['status']}; the {args.role} works on tasks in {status}")
        waiting = open_deps(con, t["id"]) if status == "ready" else []
        if waiting:
            die(f"#{t['id']} waits on " + ", ".join(f"#{d}" for d in waiting))
    try:
        with open(os.path.join(skill_dir(), "agents", f"{args.role}.md")) as fh:
            brief = fh.read().strip()
    except OSError as e:
        die(f"cannot read the {args.role} brief: {e}")
    print(f"Project root: {root}\nGit repository: {'yes' if in_git(root) else 'no'}\n"
          f"Run every `{DIR}/tf` command from the project root.\n")
    print(brief.replace("{ID}", str(t["id"])))
    hint = graph_hint(root)
    if hint:
        print("\n" + hint)
    print("\n---\n")
    print(render_task(con, t))


def cmd_move(args):
    root = find_root()
    con = connect(root)
    t = get_task(con, args.id)
    frm, to = t["status"], args.status
    note = text_arg(args, "note") or ""
    if to == "blocked" or frm == "blocked":
        die("use `block ID --note` and `unblock ID --note` for blocked tasks")
    if (frm, to) not in MOVES:
        allowed = [b for (a, b) in MOVES if a == frm]
        die(f"#{t['id']} cannot go {frm} -> {to}. From {frm}: " + (", ".join(allowed) if allowed else "nothing (final)"))
    if (frm, to) == ("backlog", "ready"):
        missing = [f for f in ("definition", "acceptance") if not t[f].strip()]
        if missing:
            die(f"#{t['id']} needs {' and '.join(missing)} before it is ready (use `edit`)")
    elif not note:
        die(f"{frm} -> {to} needs --note: " + MOVES[(frm, to)])
    if (frm, to) == ("ready", "done") and not t["trivial"]:
        die(f"#{t['id']} is not marked trivial; it goes to review first")
    if to == "review" and open_deps(con, t["id"]):
        die(f"#{t['id']} waits on " + ", ".join(f"#{d}" for d in open_deps(con, t["id"])))
    journal = None
    if to == "done":
        if frm == "review":
            handin = con.execute("SELECT note FROM events WHERE task_id = ? AND to_status = 'review' "
                                 "AND from_status = 'ready' ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
            journal = (handin["note"] if handin else "(no hand-in note recorded)", note)
        else:
            journal = (note, None)
    con.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?", (to, now(), t["id"]))
    log_event(con, t["id"], args.actor, frm, to, note)
    con.commit()
    committed = ""
    if journal:
        append_journal(root, t, *journal)
        committed = commit_journal(root, t)
    print(f"#{t['id']} {frm} -> {to}" + (" · journal entry added to STATE.md" if journal else ""))
    if committed:
        print(f"taskflow: {committed}")
    if frm == "ready" and to in ("review", "done"):      # the implementer just changed code
        status = refresh_graph(root)
        if status:
            print(f"taskflow: {status}")


def cmd_block(args):
    con = connect(find_root())
    t = get_task(con, args.id)
    if t["status"] in ("done", "blocked"):
        die(f"#{t['id']} is {t['status']}")
    note = text_arg(args, "note") or die("block needs --note: what the owner must decide or provide")
    con.execute("UPDATE tasks SET status = 'blocked', blocked_from = ?, updated_at = ? WHERE id = ?",
                (t["status"], now(), t["id"]))
    log_event(con, t["id"], args.actor, t["status"], "blocked", note)
    con.commit()
    print(f"#{t['id']} {t['status']} -> blocked")


def cmd_unblock(args):
    con = connect(find_root())
    t = get_task(con, args.id)
    if t["status"] != "blocked":
        die(f"#{t['id']} is not blocked")
    note = text_arg(args, "note") or die("unblock needs --note: the owner's answer or what changed")
    back = t["blocked_from"] or "backlog"
    con.execute("UPDATE tasks SET status = ?, blocked_from = NULL, updated_at = ? WHERE id = ?", (back, now(), t["id"]))
    log_event(con, t["id"], args.actor, "blocked", back, note)
    con.commit()
    print(f"#{t['id']} blocked -> {back}")


def cmd_dashboard(args):
    root = find_root()
    con = connect(root)
    counts = dict(con.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall())
    total = sum(counts.values())
    order = ("blocked", "review", "ready", "backlog", "done")
    print(f"**{os.path.basename(root)}** · {total} task(s) · " + " · ".join(f"{s} {counts.get(s, 0)}" for s in order))
    rows = con.execute("SELECT * FROM tasks WHERE status != 'done' ORDER BY CASE status WHEN 'blocked' THEN 0 "
                       "WHEN 'review' THEN 1 WHEN 'ready' THEN 2 ELSE 3 END, priority, id").fetchall()
    if rows:
        print("\n| # | Status | P | Task | Notes | Updated |\n|---|---|---|---|---|---|")
    for t in rows:
        notes = []
        if t["status"] == "blocked":
            last = con.execute("SELECT note FROM events WHERE task_id = ? AND to_status = 'blocked' "
                               "ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
            notes.append("needs owner: " + one_line(last["note"] if last else "", 110))
        waiting = open_deps(con, t["id"])
        if waiting:
            notes.append("waits on " + ", ".join(f"#{d}" for d in waiting))
        rej = rejections(con, t["id"])
        if rej:
            notes.append(f"rejected {rej}x")
        if t["trivial"]:
            notes.append("trivial")
        cells = (f"#{t['id']}", t["status"], str(t["priority"]), one_line(t["title"], 60), "; ".join(notes), age(t["updated_at"]))
        print("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    done = con.execute("SELECT * FROM tasks WHERE status = 'done' ORDER BY updated_at DESC, id DESC LIMIT 5").fetchall()
    if done:
        print("\nRecently done: " + " · ".join(f"#{t['id']} {one_line(t['title'], 40)} ({age(t['updated_at'])})" for t in done))
    if not total:
        print("\nNo tasks yet.")


# ---------------------------------------------------------------- cli

def main():
    ap = argparse.ArgumentParser(prog="tf", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def text_opts(p, name):
        p.add_argument(f"--{name}")
        p.add_argument(f"--{name}-file", metavar="PATH")

    def actor(p):
        p.add_argument("--actor", default="orchestrator")

    sub.add_parser("init").set_defaults(fn=cmd_init)

    p = sub.add_parser("add"); p.set_defaults(fn=cmd_add)
    p.add_argument("title")
    text_opts(p, "definition"); text_opts(p, "acceptance")
    p.add_argument("--priority", type=int, choices=(1, 2, 3), default=2, help="1 = first")
    p.add_argument("--trivial", action="store_true")
    p.add_argument("--depends", metavar="IDS")
    actor(p)

    p = sub.add_parser("edit"); p.set_defaults(fn=cmd_edit)
    p.add_argument("id", type=int)
    p.add_argument("--title")
    text_opts(p, "definition"); text_opts(p, "acceptance")
    p.add_argument("--priority", type=int, choices=(1, 2, 3))
    p.add_argument("--trivial", dest="trivial", action="store_true", default=None)
    p.add_argument("--no-trivial", dest="trivial", action="store_false")
    p.add_argument("--depends", metavar="IDS", help="replaces the list; '' clears it")
    actor(p)

    p = sub.add_parser("show"); p.set_defaults(fn=cmd_show)
    p.add_argument("id", type=int)

    p = sub.add_parser("list"); p.set_defaults(fn=cmd_list)
    p.add_argument("--status", choices=STATUSES)

    p = sub.add_parser("next"); p.set_defaults(fn=cmd_next)
    p.add_argument("status", choices=QUEUES)

    p = sub.add_parser("brief"); p.set_defaults(fn=cmd_brief)
    p.add_argument("role", choices=tuple(ROLES))
    p.add_argument("id", type=int, nargs="?")

    p = sub.add_parser("move"); p.set_defaults(fn=cmd_move)
    p.add_argument("id", type=int)
    p.add_argument("status", choices=STATUSES)
    text_opts(p, "note"); actor(p)

    for name, fn in (("block", cmd_block), ("unblock", cmd_unblock)):
        p = sub.add_parser(name); p.set_defaults(fn=fn)
        p.add_argument("id", type=int)
        text_opts(p, "note"); actor(p)

    sub.add_parser("dashboard").set_defaults(fn=cmd_dashboard)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
