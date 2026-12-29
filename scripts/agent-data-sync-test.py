#!/usr/bin/env python3
"""roles/agent_host/files/agent-data-sync against a repository on disk: both sides' changes arrive, and what a command can plant in
the folder runs nothing, deletes nothing and stops nothing for good."""
import importlib.machinery
import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "roles/agent_host/files/agent-data-sync"
CLEAN = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
         **{f"GIT_{who}_{what}": "owner@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}}


def load():
    loader = importlib.machinery.SourceFileLoader("agent_data_sync", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("agent_data_sync", loader))
    loader.exec_module(module)
    return module


class DataSync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sync-")
        self.addCleanup(tmp.cleanup)
        self.tmp, self.m = Path(tmp.name), load()
        self.remote, self.owner, self.files = self.tmp / "remote.git", self.tmp / "owner", self.tmp / "bot/files"
        self.files.mkdir(parents=True)
        self.sh("git", "init", "-q", "--bare", "-b", "main", self.remote)
        self.sh("git", "clone", "-q", self.remote, self.owner)
        self.push({"tracker.md": "head\nrow 1\n", "notes/a.md": "a\n", ".gitignore": ".DS_Store\n"})
        self.sync = self.m.Sync(self.tmp / "bot", str(self.remote), "helperbot")

    def sh(self, *argv, cwd=None):
        return subprocess.run([str(a) for a in argv], cwd=cwd or self.tmp, env=CLEAN, check=True, capture_output=True, text=True).stdout

    def push(self, files, pull=False):
        """The owner's own commit."""
        if pull:
            self.sh("git", "pull", "-q", "--no-rebase", cwd=self.owner)
        for name, text in files.items():
            path = self.owner / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink() if text is None else path.write_text(text)
        self.sh("git", "add", "-A", cwd=self.owner)
        self.sh("git", "commit", "-qm", "owner", cwd=self.owner)
        self.sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.owner)

    def held(self, ref="main"):
        """What the repository holds, by path."""
        names = self.sh("git", "-C", self.remote, "ls-tree", "-r", "-z", "--name-only", ref).split("\0")
        return {n: self.sh("git", "-C", self.remote, "show", f"{ref}:{n}") for n in names if n}

    def write(self, name, text):
        path = self.files / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def stops(self, words):
        with self.assertRaises(self.m.Stop) as e:
            self.sync.run()
        self.assertIn(words, str(e.exception))

    def test_both_sides_changes_arrive(self):
        self.sync.run()
        self.assertEqual((self.files / "notes/a.md").read_text(), "a\n")
        self.write("reports/one.md", "1\n")
        (self.files / "notes/a.md").unlink()
        self.sync.run()
        self.assertEqual(self.held(), {"tracker.md": "head\nrow 1\n", "reports/one.md": "1\n", ".gitignore": ".DS_Store\n"})
        self.push({"profile.md": "me\n", "reports/one.md": None}, pull=True)
        self.write("reports/two.md", "2\n")
        self.sync.run()
        self.assertEqual((self.files / "profile.md").read_text(), "me\n")
        self.assertFalse((self.files / "reports/one.md").exists())
        self.assertIn("reports/two.md", self.held())
        before = self.sh("git", "-C", self.remote, "rev-parse", "main")
        self.sync.run()
        self.assertEqual(self.sh("git", "-C", self.remote, "rev-parse", "main"), before)

    def test_the_first_run_wants_an_empty_folder(self):
        self.write("old.md", "x")
        self.stops("not empty")
        self.assertFalse((self.tmp / "bot/git/synced").exists())
        (self.files / "old.md").unlink()
        self.sync.run()
        self.assertTrue((self.files / "tracker.md").exists())

    def test_a_first_run_that_failed_anywhere_is_repeated(self):
        for step in ("fetch", "update-ref", "read-tree", "push"):
            with self.subTest(step):
                self.setUp()
                git = self.sync.git

                def failing(*args, **kw):
                    if args[0] == step:
                        # Half of the files are there.
                        self.write("tracker.md", "he") if step == "read-tree" else None
                        raise self.m.Stop(step)
                    return git(*args, **kw)
                self.sync.git = failing
                self.stops(step)
                self.sync.git = git
                self.sync.run()
                self.assertEqual(((self.files / "tracker.md").read_text(), (self.files / "notes/a.md").read_text()), ("head\nrow 1\n", "a\n"))
                self.assertEqual(self.held()["tracker.md"], "head\nrow 1\n")

    def test_most_files_gone_deletes_nothing_until_the_owner_deletes_them(self):
        self.sync.run()
        for name in ("tracker.md", "notes/a.md"):
            (self.files / name).unlink()
        self.write("new.md", "n\n")
        self.stops("half")
        self.assertEqual(len(self.held()), 3)
        self.push({"tracker.md": None}, pull=True)
        self.write("new.md", "n\n")
        self.sync.run()
        self.assertEqual(set(self.held()), {".gitignore", "new.md"})

    def test_what_does_not_belong_in_main_stays_out_of_the_folder_and_its_correction_arrives(self):
        self.sync.run()
        for name, make in (("link.md", lambda p: os.symlink("/etc/hostname", p)), ("big.bin", lambda p: p.write_bytes(b"x" * (self.m.LARGEST + 1))),
                           ("sub", lambda p: self.sh("git", "clone", "-q", self.remote, p))):
            with self.subTest(name):
                self.sh("git", "pull", "-q", "--no-rebase", cwd=self.owner)
                make(self.owner / name)
                self.push({f"with-{name}.md": "o\n"})
                self.write(f"bot-{name}.md", "b\n")
                for _ in range(2):
                    self.stops("take it out of main")
                self.assertFalse((self.files / name).exists())
                self.sh("rm", "-r", self.owner / name)
                self.push({f"after-{name}.md": "o\n"})
                self.sync.run()
                self.assertTrue((self.files / f"after-{name}.md").exists())
                self.assertIn(f"bot-{name}.md", self.held())

    def test_a_first_main_with_a_link_is_refused(self):
        os.symlink("/etc/hostname", self.owner / "link.md")
        self.push({"x.md": "x\n"})
        self.stops("take it out of main")
        self.assertEqual(list(self.files.iterdir()), [])

    def test_a_repository_in_the_folder_runs_nothing_and_its_files_arrive(self):
        self.sync.run()
        ran = self.tmp / "ran"
        for name in ("sub", "notes"):
            inner = self.files / name
            self.sh("git", "init", "-q", inner)
            hook = f"touch {ran}; cat"
            for key in ("filter.evil.clean", "filter.evil.smudge", "filter.evil.process", "diff.external", "core.fsmonitor", "merge.evil.driver"):
                self.sh("git", "-C", inner, "config", key, hook)
            (inner / ".git/hooks/post-index-change").write_text(f"#!/bin/sh\ntouch {ran}\n")
            (inner / ".git/hooks/post-index-change").chmod(0o755)
            self.write(f"{name}/.gitattributes", "* filter=evil diff=evil merge=evil\n")
            self.write(f"{name}/cv.md", "0\n")
            self.sh("git", "-C", inner, "-c", "filter.evil.clean=cat", "-c", "filter.evil.process=", "-c", "core.fsmonitor=false",
                    "commit", "-q", "--allow-empty", "-m", "x")
        ran.unlink(missing_ok=True)
        self.write(".gitmodules", '[submodule "sub"]\n\tpath = sub\n\turl = ../remote.git\n')
        for run in range(3):
            self.write("sub/cv.md", f"{run}\n")
            self.push({"owner.md": f"{run}\n"}, pull=True)
            self.sync.run()
            self.assertFalse(ran.exists(), run)
            self.assertEqual((self.held()["sub/cv.md"], (self.files / "owner.md").read_text()), (f"{run}\n",) * 2)
        self.assertEqual({n for n in self.held() if n.startswith((".", "sub", "notes"))}, {".gitignore", "sub/cv.md", "notes/a.md", "notes/cv.md"})

    def test_names_with_a_dot_stay_and_what_they_say_is_not_followed(self):
        self.sync.run()
        self.write(".gitignore", "*\n")
        self.write(".gitattributes", "* merge=union\n*.md filter=x\n")
        self.write(".github/workflows/x.yml", "on: push\n")
        self.write("notes/.env", "KEY=1\n")
        for run in range(3):
            self.write(f"cv-{run}.md", "cv\n")
            self.sync.run()
        self.assertEqual(set(self.held()), {".gitignore", "tracker.md", "notes/a.md", "cv-0.md", "cv-1.md", "cv-2.md"})
        # `union` would take both sides and call it no conflict.
        self.push({"tracker.md": "head\nowner\n"}, pull=True)
        self.write("tracker.md", "head\nbot\n")
        self.stops("conflict")
        self.assertEqual(self.held()["tracker.md"], "head\nowner\n")

    def test_links_and_pipes_stay_and_nothing_outside_is_read(self):
        self.sync.run()
        secret = self.tmp / "secret"
        secret.write_text("token")
        os.symlink(secret, self.files / "link.md")
        os.symlink(self.tmp, self.files / "folder")
        os.mkfifo(self.files / "pipe")
        (self.files / "tracker.md").unlink()
        os.symlink(secret, self.files / "tracker.md")
        for _ in range(3):
            self.sync.run()
        self.assertEqual(set(self.held()), {".gitignore", "notes/a.md"})
        (self.files / "tracker.md").unlink()
        self.write("tracker.md", "back\n")
        self.sync.run()
        self.assertEqual(self.held()["tracker.md"], "back\n")

    def test_a_file_that_becomes_a_folder_and_back(self):
        self.sync.run()
        (self.files / "tracker.md").unlink()
        self.write("tracker.md/part.md", "p\n")
        self.sync.run()
        self.assertEqual(set(self.held()), {".gitignore", "notes/a.md", "tracker.md/part.md"})
        (self.files / "tracker.md/part.md").unlink()
        (self.files / "tracker.md").rmdir()
        self.write("tracker.md", "t\n")
        self.sync.run()
        self.assertEqual(self.held()["tracker.md"], "t\n")

    def swapped(self, name, make):
        """The file changes between the look at the folder and Git's own read."""
        look = self.sync.plain

        def plain(n):
            found = look(n)
            if n == name.encode() and (self.files / name).is_file():
                (self.files / name).unlink()
                make(self.files / name)
            return found
        self.sync.plain = plain

    def test_a_file_swapped_during_the_run_stops_it_and_the_next_run_goes_on(self):
        for make in (lambda p: os.symlink("/etc/hostname", p), lambda p: self.sh("git", "clone", "-q", self.remote, p)):
            with self.subTest():
                self.setUp()
                self.sync.run()
                self.swapped("tracker.md", make)
                with self.assertRaises(self.m.Stop):
                    self.sync.run()
                self.assertEqual(self.held()["tracker.md"], "head\nrow 1\n")
                self.sync = self.m.Sync(self.tmp / "bot", str(self.remote), "helperbot")
                self.sync.run()
                self.assertNotIn("tracker.md", self.held())
                self.assertNotIn("160000", self.sh("git", "-C", self.remote, "ls-tree", "-r", "main"))

    def conflict(self):
        """The branch the bot's side of the present conflict is on."""
        name = "conflict-" + self.sh("git", "-C", self.remote, "rev-parse", "main")[:12]
        return name, self.held(name)

    def merged_by_the_owner(self, how):
        name, _ = self.conflict()
        self.sh("git", "fetch", "-q", cwd=self.owner)
        self.sh("git", "reset", "-q", "--hard", "origin/main", cwd=self.owner)
        if how == "editor":     # GitHub's: main into the conflict's branch, that branch back into main
            self.sh("git", "switch", "-q", "-C", "solve", f"origin/{name}", cwd=self.owner)
            self.sh("git", "merge", "-q", "-X", "theirs", "-m", "solved", "origin/main", cwd=self.owner)
            self.sh("git", "push", "-q", "origin", f"HEAD:{name}", cwd=self.owner)
            self.sh("git", "switch", "-q", "-C", "main", "origin/main", cwd=self.owner)
            self.sh("git", "merge", "-q", "--no-ff", "-m", "pull request", "solve", cwd=self.owner)
        else:
            self.sh("git", "merge", "-q", "-X", "ours", "-m", "both", *(["--squash"] if how == "squash" else []), f"origin/{name}", cwd=self.owner)
            if how == "squash":
                self.sh("git", "commit", "-q", "--allow-empty", "-m", "squashed", cwd=self.owner)
        self.sh("git", "push", "-q", "origin", "HEAD:main", cwd=self.owner)

    def test_a_conflict_leaves_both_sides_alone_until_the_owner_merges_it(self):
        self.sync.run()
        for how in ("merge", "editor", "merge"):
            for later in ("x", "y"):
                if later == "x":
                    self.push({"tracker.md": f"head\nowner {how}\n"}, pull=True)
                    self.write("tracker.md", f"head\nbot {how}\n")
                self.write(f"later-{later}.md", how)
                self.stops("conflict")
                self.assertEqual((self.files / "tracker.md").read_text(), f"head\nbot {how}\n")
                self.assertEqual(self.held()["tracker.md"], f"head\nowner {how}\n")
            self.assertEqual({k: self.conflict()[1][k] for k in ("tracker.md", "later-y.md")}, {"tracker.md": f"head\nbot {how}\n", "later-y.md": how})
            self.merged_by_the_owner(how)
            self.write("after.md", how)
            self.sync.run()
            self.assertEqual((self.files / "tracker.md").read_text(), f"head\nowner {how}\n")
            self.assertEqual({k: self.held()[k] for k in ("later-y.md", "after.md")}, {"later-y.md": how, "after.md": how})

    def test_a_new_conflict_before_the_next_run_and_a_squash_by_mistake_end_with_one_more_merge(self):
        for how in ("editor", "squash"):
            with self.subTest(how):
                self.setUp()
                self.sync.run()
                self.push({"tracker.md": "head\nowner\n"}, pull=True)
                self.write("tracker.md", "head\nbot\n")
                self.stops("conflict")
                self.merged_by_the_owner(how)
                self.write("tracker.md", "head\nbot\nbot again\n")
                self.stops("conflict")
                self.assertEqual(self.conflict()[1]["tracker.md"], "head\nbot\nbot again\n")
                self.merged_by_the_owner("merge")
                self.sync.run()
                self.assertEqual((self.files / "tracker.md").read_text(), self.held()["tracker.md"])

    def test_a_file_being_written_all_the_time_stops_nothing_for_good(self):
        self.sync.run()
        writer = subprocess.Popen(["python3", "-c", "import sys\nwhile True:\n    open(sys.argv[1], 'w').write('x' * 100000)", self.files / "busy.md"])
        self.addCleanup(writer.wait)
        self.addCleanup(writer.kill)
        for _ in range(20):
            try:
                self.sync.run()
            except self.m.Stop:     # Git died of a file that shrank while it read it
                pass
        writer.kill()
        writer.wait()
        self.write("busy.md", "done\n")
        self.sync.run()
        self.assertEqual(self.held()["busy.md"], "done\n")

    def test_a_write_during_the_merge_is_kept(self):
        self.sync.run()
        self.push({"tracker.md": "head\nowner\n"})
        merge = self.sync.merge

        def late(ours, theirs):
            self.write("tracker.md", "head\nrow 1\nlate\n")
            return merge(ours, theirs)
        self.sync.merge = late
        self.stops("read-tree")
        self.assertEqual((self.files / "tracker.md").read_text(), "head\nrow 1\nlate\n")
        self.assertEqual(self.held()["tracker.md"], "head\nowner\n")

    def test_a_run_that_was_killed_is_repaired_by_the_next(self):
        self.sync.run()
        for step in ("read-tree", "update-ref"):
            with self.subTest(step):
                self.push({f"{step}.md": "owner\n"}, pull=True)
                self.write(f"bot-{step}.md", "bot\n")
                git, seen = self.sync.git, []

                def killed(*args, **kw):
                    seen.append(args[0])
                    # The second update-ref is the merge's.
                    if args[0] == step and (step == "read-tree" or seen.count(step) == 2):
                        (self.sync.dir / "index.lock").write_text("")
                        raise KeyboardInterrupt
                    return git(*args, **kw)
                self.sync.git = killed
                with self.assertRaises(KeyboardInterrupt):
                    self.sync.run()
                self.sync.git = git
                self.sync.run()
                self.assertTrue({f"{step}.md", f"bot-{step}.md"} <= set(self.held()))
                self.assertTrue((self.files / f"{step}.md").exists())

    def test_a_push_of_the_owners_in_between_is_not_overwritten(self):
        self.sync.run()
        self.write("bot.md", "b\n")
        push = self.sync.push

        def late(branch):
            self.push({"owner.md": "o\n"})
            push(branch)
        self.sync.push = late
        self.stops("push")
        self.assertNotIn("bot.md", self.held())
        self.sync.push = push
        self.sync.run()
        self.assertTrue({"owner.md", "bot.md"} <= set(self.held()))

    def test_a_large_file_and_a_folder_nobody_can_read_stop_it(self):
        self.sync.run()
        stamp = self.tmp / "bot/git/synced"
        os.utime(stamp, (1, 1))
        with (self.files / "big.bin").open("wb") as f:
            f.truncate(self.m.LARGEST + 1)
        self.stops("larger")
        (self.files / "big.bin").unlink()
        if os.geteuid():
            (self.files / "notes").chmod(0)
            self.stops("cannot be read")
            (self.files / "notes").chmod(0o755)
        self.assertEqual(stamp.stat().st_mtime, 1)
        self.sync.run()
        self.assertGreater(stamp.stat().st_mtime, 1)

    def test_odd_names_arrive(self):
        self.sync.run()
        for name in ("a b.md", "ñandú — cv.pdf", "-rf", "line\nbreak", "quote\".md", ":(top)x"):
            self.write(name, "x")
        self.sync.run()
        self.assertEqual(len(self.held()), 9)


if __name__ == "__main__":
    unittest.main()
