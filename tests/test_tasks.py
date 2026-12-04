#!/usr/bin/env python3
"""End-to-end tests for scripts/tasks.py. Each test runs the CLI in a fresh temp project.

Run:  python3 tests/test_tasks.py
"""
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "scripts", "tasks.py")


class Project:
    """Helpers: a fresh temp project and a way to run the CLI in it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.tf("init")

    def tearDown(self):
        self.tmp.cleanup()

    def tf(self, *args, ok=True, cwd=None, env=None):
        # graphify is switched off unless a test passes its own environment
        env = env or {**os.environ, "TASKFLOW_NO_GRAPHIFY": "1"}
        p = subprocess.run([sys.executable, SCRIPT, *args], cwd=cwd or self.root, capture_output=True, text=True,
                           env=env)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        return p.stderr

    def state(self):
        return self.read("STATE.md")

    def read(self, name):
        with open(os.path.join(self.root, name)) as fh:
            return fh.read()

    def ready(self, title="Task", **kw):
        args = ["add", title, "--definition", "do it", "--acceptance", "it works"]
        for k, v in kw.items():
            args += [f"--{k}"] if v is True else [f"--{k}", str(v)]
        tid = self.tf(*args).split()[0].lstrip("#")
        self.tf("move", tid, "ready")
        return tid


class Flow(Project, unittest.TestCase):
    def test_init_creates_project_files_and_is_idempotent(self):
        for f in (".orchestrator/tasks.db", ".orchestrator/tf", "STATE.md", ".gitignore"):
            self.assertTrue(os.path.exists(os.path.join(self.root, f)), f)
        self.tf("add", "Keep me")
        with open(os.path.join(self.root, "STATE.md"), "a") as fh:
            fh.write("mine\n")
        self.assertIn("kept existing", self.tf("init"))
        self.assertIn("Keep me", self.tf("list"))
        self.assertIn("mine", self.state())
        self.assertEqual(self.read(".gitignore").count(".orchestrator/"), 1)

    def test_wrapper_runs_from_a_subfolder(self):
        sub = os.path.join(self.root, "src", "deep")
        os.makedirs(sub)
        p = subprocess.run([os.path.join(self.root, ".orchestrator", "tf"), "add", "From below"],
                           cwd=sub, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("From below", self.tf("list"))

    def test_full_pipeline_writes_one_journal_entry(self):
        tid = self.ready("Add login")
        self.tf("move", tid, "review", "--actor", "implementer", "--note", "Used sessions because tokens were overkill")
        self.assertNotIn("Add login", self.state())
        out = self.tf("move", tid, "done", "--actor", "reviewer", "--note", "Ran the suite: 12 passed")
        self.assertIn("journal entry added", out)
        s = self.state()
        self.assertIn(f"#{tid} · Add login", s)
        self.assertIn("**What and why:** Used sessions because tokens were overkill", s)
        self.assertIn("**Review:** Ran the suite: 12 passed", s)
        self.assertEqual(s.count("### "), 1)

    def test_backlog_to_ready_needs_definition_and_acceptance(self):
        self.tf("add", "Vague")
        self.assertIn("needs definition and acceptance", self.tf("move", "1", "ready", ok=False))
        self.tf("edit", "1", "--definition", "x")
        self.assertIn("needs acceptance", self.tf("move", "1", "ready", ok=False))

    def test_stages_cannot_be_skipped(self):
        self.tf("add", "T", "--definition", "d", "--acceptance", "a")
        self.assertIn("cannot go backlog -> review", self.tf("move", "1", "review", "--note", "n", ok=False))
        self.assertIn("cannot go backlog -> done", self.tf("move", "1", "done", "--note", "n", ok=False))
        self.tf("move", "1", "ready")
        self.assertIn("not marked trivial", self.tf("move", "1", "done", "--note", "n", ok=False))

    def test_notes_are_required(self):
        tid = self.ready()
        self.assertIn("needs --note", self.tf("move", tid, "review", ok=False))
        self.tf("move", tid, "review", "--note", "done")
        self.assertIn("needs --note", self.tf("move", tid, "done", ok=False))
        self.assertIn("needs --note", self.tf("move", tid, "ready", ok=False))

    def test_done_is_final(self):
        tid = self.ready(trivial=True)
        self.tf("move", tid, "done", "--note", "typo fixed")
        self.assertIn("nothing (final)", self.tf("move", tid, "ready", "--note", "n", ok=False))
        self.assertIn("is done", self.tf("edit", tid, "--title", "x", ok=False))
        self.assertIn("is done", self.tf("block", tid, "--note", "n", ok=False))

    def test_trivial_skips_review_and_journals_the_note(self):
        tid = self.ready("Fix typo", trivial=True)
        self.tf("move", tid, "done", "--actor", "implementer", "--note", "Corrected the README heading")
        s = self.state()
        self.assertIn("**What and why:** Corrected the README heading", s)
        self.assertNotIn("**Review:**", s)

    def test_rejection_returns_to_ready_and_latest_hand_in_is_journaled(self):
        tid = self.ready()
        self.tf("move", tid, "review", "--note", "first attempt")
        self.tf("move", tid, "ready", "--actor", "reviewer", "--note", "empty input crashes")
        self.assertIn("rejected: 1x", self.tf("show", tid))
        self.assertIn("empty input crashes", self.tf("brief", "implementer", tid))
        self.assertIn("rejected 1x", self.tf("dashboard"))
        self.tf("move", tid, "review", "--note", "second attempt, handles empty input")
        self.tf("move", tid, "done", "--note", "ok")
        self.assertIn("second attempt", self.state())
        self.assertNotIn("first attempt", self.state())

    def test_block_and_unblock_return_to_the_same_queue(self):
        tid = self.ready()
        self.tf("move", tid, "review", "--note", "n")
        self.assertIn("needs --note", self.tf("block", tid, ok=False))
        self.tf("block", tid, "--note", "Keep the old API?")
        self.assertIn("needs owner: Keep the old API?", self.tf("dashboard"))
        self.assertIn("use `block", self.tf("move", tid, "done", "--note", "n", ok=False))
        self.assertIn("blocked -> review", self.tf("unblock", tid, "--note", "Yes, keep it"))
        self.assertIn("Yes, keep it", self.tf("show", tid))

    def test_next_honours_priority_and_dependencies(self):
        a = self.ready("Low", priority=3)
        b = self.ready("High", priority=1)
        self.assertIn(f"Task #{b}: High", self.tf("next", "ready"))
        self.tf("edit", b, "--depends", a)
        self.assertIn(f"Task #{a}: Low", self.tf("next", "ready"))
        self.assertIn(f"waits on #{a}", self.tf("brief", "implementer", b, ok=False))
        self.assertIn(f"waits on #{a}", self.tf("dashboard"))
        self.tf("edit", a, "--depends", a, ok=False)
        self.assertIn("cycle", self.tf("edit", a, "--depends", b, ok=False))
        self.assertIn("no task #99", self.tf("edit", a, "--depends", "99", ok=False))
        self.assertIn("no task in review", self.tf("next", "review"))

    def test_all_ready_tasks_waiting(self):
        self.tf("add", "Base")
        b = self.ready("Dependent", depends=1)
        self.assertIn("all waiting", self.tf("next", "ready"))
        self.assertIn("all waiting", self.tf("brief", "implementer", ok=False))
        self.assertIn("depends on: #1 (backlog)", self.tf("show", b))

    def test_brief_carries_role_text_task_and_root(self):
        self.tf("add", "Plan me", "--definition", "owner words")
        out = self.tf("brief", "planner")
        self.assertIn("Role: planner — task #1", out)
        self.assertIn("def-1.md", out)
        self.assertNotIn("{ID}", out)
        self.assertIn(f"Project root: {self.root}", out)
        self.assertIn("owner words", out)
        self.assertIn("the reviewer works on tasks in review", self.tf("brief", "reviewer", "1", ok=False))

    def test_text_from_files(self):
        path = os.path.join(self.root, "def.md")
        with open(path, "w") as fh:
            fh.write("line one\n`code` | pipe \"quotes\"\n")
        self.tf("add", "From file", "--definition-file", path)
        self.assertIn('`code` | pipe "quotes"', self.tf("show", "1"))
        self.assertIn("cannot read", self.tf("edit", "1", "--acceptance-file", "/nonexistent", ok=False))

    def test_dashboard_empty_and_counts(self):
        self.assertIn("No tasks yet", self.tf("dashboard"))
        self.tf("add", "A | B")
        self.ready("C")
        out = self.tf("dashboard")
        self.assertIn("2 task(s)", out)
        self.assertIn("ready 1 · backlog 1", out)
        self.assertIn("A \\| B", out)

    def test_outside_a_project(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertIn("run `init`", self.tf("list", ok=False, cwd=other))


class Git(Project, unittest.TestCase):
    """Journal commits and the git line in briefs."""

    def git(self, *args):
        p = subprocess.run(["git", "-C", self.root, *args], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def make_repo(self):
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")

    def test_brief_states_whether_the_project_is_a_git_repository(self):
        self.tf("add", "T")
        self.assertIn("Git repository: no", self.tf("brief", "planner"))
        self.make_repo()
        self.assertIn("Git repository: yes", self.tf("brief", "planner"))

    def test_done_commits_only_the_journal(self):
        self.make_repo()
        with open(os.path.join(self.root, "other.txt"), "w") as fh:
            fh.write("unrelated, staged\n")
        self.git("add", "other.txt")
        tid = self.ready("Add login")
        self.tf("move", tid, "review", "--note", "why")
        self.assertEqual(self.git("log", "--oneline").count("\n"), 1)
        out = self.tf("move", tid, "done", "--note", "ok")
        self.assertIn("journal entry committed", out)
        self.assertIn(f"#{tid}: journal entry", self.git("log", "-1", "--format=%s"))
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD").split(), ["STATE.md"])
        self.assertEqual(self.git("status", "--short").strip(), "A  other.txt")

    def test_no_commit_outside_git_or_when_switched_off(self):
        tid = self.ready(trivial=True)
        self.assertNotIn("committed", self.tf("move", tid, "done", "--note", "n"))
        self.make_repo()
        tid = self.ready(trivial=True)
        out = self.tf("move", tid, "done", "--note", "n",
                      env={**os.environ, "TASKFLOW_NO_GRAPHIFY": "1", "TASKFLOW_NO_COMMIT": "1"})
        self.assertNotIn("committed", out)
        self.assertIn("STATE.md", self.git("status", "--short"))

    def test_a_failing_commit_warns_but_the_move_stands(self):
        self.make_repo()
        hook = os.path.join(self.root, ".git", "hooks", "pre-commit")
        with open(hook, "w") as fh:
            fh.write("#!/bin/sh\necho 'hook says no' >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        tid = self.ready(trivial=True)
        out = self.tf("move", tid, "done", "--note", "n")
        self.assertIn("WARNING: could not commit STATE.md", out)
        self.assertIn("status: done", self.tf("show", tid))


class Graphify(Project, unittest.TestCase):
    """The optional graphify integration, driven by a stand-in `graphify` on PATH."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(os.path.realpath(self.tmp.name), "project")
        self.bin = os.path.join(os.path.realpath(self.tmp.name), "bin")
        os.makedirs(self.root)
        os.makedirs(self.bin)
        self.calls = os.path.join(self.bin, "calls.log")
        self.fake(0)
        base = {k: v for k, v in os.environ.items() if k != "TASKFLOW_NO_GRAPHIFY"}
        self.on = {**base, "PATH": self.bin}
        self.absent = {**base, "PATH": os.path.join(self.bin, "nothing-here")}
        self.tf("init", env=self.on)

    def fake(self, code):
        path = os.path.join(self.bin, "graphify")
        with open(path, "w") as fh:
            fh.write(f'#!/bin/sh\necho "$PWD: $*" >> "{self.calls}"\necho "parse error" >&2\nexit {code}\n')
        os.chmod(path, 0o755)

    def build_graph(self):
        os.makedirs(os.path.join(self.root, "graphify-out"))
        with open(os.path.join(self.root, "graphify-out", "graph.json"), "w") as fh:
            fh.write("{}")

    def log(self):
        if not os.path.exists(self.calls):
            return ""
        with open(self.calls) as fh:
            return fh.read()

    def handed_in(self, env, **kw):
        tid = self.ready(**kw)
        return tid, self.tf("move", tid, "done" if kw.get("trivial") else "review", "--note", "n", env=env)

    def test_init_ignores_graph_output_only_when_graphify_is_installed(self):
        self.assertIn("graphify-out/", self.read(".gitignore"))
        with tempfile.TemporaryDirectory() as other:
            self.tf("init", cwd=other, env=self.absent)
            with open(os.path.join(other, ".gitignore")) as fh:
                self.assertEqual(fh.read(), ".orchestrator/\n")

    def test_brief_tells_agents_to_build_then_to_query(self):
        self.tf("add", "T")
        out = self.tf("brief", "planner", env=self.on)
        self.assertIn("no code graph yet", out)
        self.assertIn("graphify update .", out)
        self.assertNotIn("{GRAPH}", out)
        self.build_graph()
        out = self.tf("brief", "planner", env=self.on)
        self.assertIn("has a code graph", out)
        self.assertIn('graphify query "<question>"', out)
        self.assertLess(out.index("Code graph (graphify)"), out.index("# Task #1"))

    def test_brief_is_silent_without_graphify_or_when_switched_off(self):
        self.tf("add", "T")
        self.build_graph()
        self.assertNotIn("graphify", self.tf("brief", "planner", env=self.absent))
        self.assertNotIn("graphify", self.tf("brief", "planner", env={**self.on, "TASKFLOW_NO_GRAPHIFY": "1"}))

    def test_hand_in_refreshes_an_existing_graph(self):
        self.build_graph()
        _, out = self.handed_in(self.on)
        self.assertIn("code graph refreshed", out)
        self.assertEqual(self.log(), f"{self.root}: update .\n")
        _, out = self.handed_in(self.on, trivial=True)
        self.assertIn("code graph refreshed", out)
        self.assertEqual(self.log().count("update ."), 2)

    def test_no_refresh_without_a_graph_or_on_moves_that_change_no_code(self):
        tid, out = self.handed_in(self.on)
        self.assertNotIn("graph", out)
        self.build_graph()
        self.tf("move", tid, "ready", "--note", "rejected", env=self.on)
        self.tf("move", tid, "review", "--note", "again", env=self.on)
        self.assertEqual(self.log().count("update ."), 1)
        self.tf("move", tid, "done", "--note", "ok", env=self.on)
        self.assertEqual(self.log().count("update ."), 1)

    def test_no_refresh_when_absent_or_switched_off(self):
        self.build_graph()
        for env in (self.absent, {**self.on, "TASKFLOW_NO_GRAPHIFY": "1"}):
            _, out = self.handed_in(env)
            self.assertNotIn("graph", out)
        self.assertEqual(self.log(), "")

    def test_a_failing_refresh_warns_but_the_move_stands(self):
        self.build_graph()
        self.fake(3)
        tid, out = self.handed_in(self.on)
        self.assertIn("WARNING", out)
        self.assertIn("parse error", out)
        self.assertIn("status: review", self.tf("show", tid))


if __name__ == "__main__":
    unittest.main()
