"""Notes only on this computer, connecting a repo later, and what `status` says. All data is made up."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_memory_use as base

mu, sh = base.mu, base.sh


class LocalNotes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = Path(self.tmp.name).resolve()
        self.home = self.t / "home"; self.home.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR", "GIT_COMMITTER", "MEMORY_USE_DIR"))}
        env.update(HOME=str(self.home), MEMORY_USE_REPO="", MEMORY_USE_SCRIPT=str(Path(mu.__file__).resolve()))
        for p in (patch.dict(os.environ, env, clear=True),
                  patch.object(mu, "CONFIG_DIR", self.t / "cfg"), patch.object(mu, "CONFIG", self.t / "cfg" / "config.json"),
                  patch.object(mu, "KNOWN_SECRETS", self.t / "cfg" / "known"), patch.object(mu, "STATE_DIR", self.t / "state"),
                  patch.object(mu, "STATE_FILE", self.t / "state" / "autosync.json"),
                  patch.object(mu, "LOCAL_NOTES", self.t / "notes"), patch.object(mu, "autosync_enable", return_value=True),
                  patch.object(mu, "autosync_installed", return_value=True)):
            p.start(); self.addCleanup(p.stop)
        self.notes = self.t / "notes"

    def run_cmd(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                rc = mu.main(list(argv))
            except SystemExit as e:
                rc = e.code
        return rc, buf.getvalue()

    def status(self):
        rc, out = self.run_cmd("status", "--json")
        self.assertEqual(rc, 0)
        return json.loads(out)

    def note(self, title, body, key=None):
        rc, out = self.run_cmd("note", "--title", title, "--body", body, *(["--key", key] if key else []))
        self.assertEqual(rc, 0, out)
        return json.loads(out)["path"]

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.notes, text=True, capture_output=True, check=True).stdout.strip()

    def bare(self, **files):
        repo = self.t / "remote.git"
        sh("git", "init", "-q", "--bare", "-b", "main", str(repo), cwd=self.t)
        if files:
            seed = self.t / "seed"
            sh("git", "clone", "-q", str(repo), str(seed), cwd=self.t)
            for name, text in files.items():
                (seed / (name + ".md")).write_text(text)
            who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
            sh("git", "add", "-A", cwd=seed); sh("git", *who, "commit", "-qm", "seed", cwd=seed); sh("git", "push", "-q", "origin", "HEAD:main", cwd=seed)
        return repo

    def test_starts_without_account_or_git_name(self):
        self.assertEqual(self.status()["mode"], "none")
        rc, out = self.run_cmd("init", "--local", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("WARN", out)
        self.assertEqual(self.git("config", "--local", "user.email"), "memory-use@localhost")
        self.assertFalse((self.home / ".gitconfig").exists())
        self.note("Printer", "The printer on floor 3 is called Otter")
        st = self.status()
        self.assertEqual((st["mode"], st["notes"], st["problem"], st["dir"]), ("local", 1, None, str(self.notes)))
        self.assertEqual(self.run_cmd("sync")[0], 0)
        rc, out = self.run_cmd("migrate")
        self.assertEqual(rc, 1); self.assertIn("only in", out)

    def test_again_changes_nothing(self):
        self.run_cmd("init", "--local")
        self.note("Printer", "Otter")
        head = self.git("rev-parse", "HEAD")
        for args in (("init", "--local"), ("init",)):
            self.assertEqual(self.run_cmd(*args)[0], 0)
            self.assertEqual((self.git("rev-parse", "HEAD"), self.status()["mode"]), (head, "local"))

    def test_a_bound_repo_stays_bound(self):
        repo = self.bare(README="# notes\n")
        self.assertEqual(self.run_cmd("init", "--repo", str(repo), "--dir", str(self.t / "mine"))[0], 0)
        self.assertEqual(self.run_cmd("init", "--local")[0], 0)
        st = self.status()
        self.assertEqual((st["mode"], st["dir"], st["repo"]), ("synced", str(self.t / "mine"), str(repo)))
        self.assertFalse(self.notes.exists())

    def test_a_folder_with_other_files_is_left_alone(self):
        self.notes.mkdir(); (self.notes / "mine.txt").write_text("x")
        rc, _ = self.run_cmd("init", "--local")
        self.assertIn("not empty", rc)
        self.assertEqual(os.listdir(self.notes), ["mine.txt"])

    def test_connect_an_empty_repo(self):
        self.run_cmd("init", "--local")
        path = self.note("Printer", "Otter")
        (self.notes / "loose.md").write_text("# Written by hand\n")
        repo = self.bare()
        rc, out = self.run_cmd("init", "--repo", str(repo))
        self.assertEqual(rc, 0, out)
        there = self.git("ls-tree", "-r", "--name-only", "main", cwd=repo).splitlines()
        self.assertIn(path, there); self.assertIn("loose.md", there)
        self.assertIn(str(repo), self.git("show", "main:setup-new-computer.md", cwd=repo))
        self.assertEqual((self.status()["mode"], self.status()["waiting"]), ("synced", 0))
        self.note("Desk", "Kim moved")
        self.assertEqual(self.status()["waiting"], 1)
        self.assertEqual(self.run_cmd("autosync", "run")[0], 0)
        st = self.status()
        self.assertEqual((st["waiting"], st["problem"]), (0, None)); self.assertTrue(st["last_sync"])

    def test_connect_a_repo_with_notes_keeps_both(self):
        self.run_cmd("init", "--local")
        path = self.note("Printer", "Otter", "t:1")
        (self.notes / "desk.md").write_text("# Desk\n\nhere\n")
        repo = self.bare(README="# My notes\n", AGENTS="# My rules\n", desk="# Desk\n\nthere\n")
        rc, out = self.run_cmd("init", "--repo", str(repo))
        self.assertEqual(rc, 0, out)
        self.assertEqual((self.notes / "README.md").read_text(), "# My notes\n")
        self.assertEqual((self.notes / "AGENTS.md").read_text(), "# My rules\n")
        self.assertIn("there", (self.notes / "desk.md").read_text())
        self.assertIn("here", (self.notes / "desk-this-computer.md").read_text())
        self.assertFalse((self.notes / "setup-new-computer.md").exists())
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "main", cwd=repo))
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("show", f"before-sync:{path}")[:9], "# Printer")
        self.assertEqual(self.run_cmd("forget", "--key", "t:1")[0], 0)
        self.assertFalse((self.notes / path).exists())

    def test_a_failed_connect_changes_nothing(self):
        self.run_cmd("init", "--local")
        path = self.note("Printer", "Otter")
        head, config = self.git("rev-parse", "HEAD"), mu.CONFIG.read_text()

        def unchanged(rc):
            self.assertIsInstance(rc, str)
            self.assertEqual((self.git("rev-parse", "HEAD"), self.git("remote"), mu.CONFIG.read_text()), (head, "", config))
            self.assertTrue((self.notes / path).exists())
            self.assertEqual((self.git("status", "--porcelain"), self.status()["mode"]), ("", "local"))
            return rc
        unchanged(self.run_cmd("init", "--repo", str(self.t / "nowhere.git"))[0])
        repo = self.bare(README="# My notes\n", other="# Other\n")
        with patch.object(mu, "safe_push", return_value=(False, "rejected")):
            self.assertIn("rejected", unchanged(self.run_cmd("init", "--repo", str(repo))[0]))
        with patch.object(mu, "github_repo", return_value={"private": False, "id": 1, "full_name": "kim/notes"}):
            self.assertIn("public", unchanged(self.run_cmd("init", "--repo", "kim/notes")[0]))
        with patch.object(mu, "github_repo", return_value=None):
            self.assertIn("gh is missing", unchanged(self.run_cmd("init", "--repo", "kim/notes")[0]))

    def test_a_secret_in_the_folder_stops_the_connect(self):
        self.run_cmd("init", "--local")
        (self.notes / "loose.md").write_text("sudo password: Fakepw123ZZ\n")  # memory-use: allow
        repo = self.bare()
        rc, _ = self.run_cmd("init", "--repo", str(repo))
        self.assertIn("possible secrets", rc)
        self.assertNotIn("Fakepw123ZZ", rc)
        self.assertEqual((self.git("ls-remote", str(repo)), self.status()["mode"]), ("", "local"))

    def test_status_says_why_nothing_is_synced(self):
        repo = self.bare(README="# notes\n")
        self.run_cmd("init", "--repo", str(repo), "--dir", str(self.notes))
        self.assertEqual(self.run_cmd("autosync", "run")[0], 0)
        good = self.status()["last_sync"]
        repo.rename(self.t / "gone.git")
        self.assertEqual(self.run_cmd("autosync", "run")[0], 1)
        st = self.status()
        self.assertEqual(st["last_sync"], good); self.assertTrue(st["problem"])
        with patch.object(mu, "autosync_installed", return_value=False):
            mu.STATE_FILE.unlink()
            self.assertEqual(self.status()["problem"], "off")
        for said, word in (("fetch failed (offline?): fatal: Authentication failed for 'https://github.com/kim/notes.git/'", "login"),
                           ("fetch failed (offline?): fatal: unable to access 'https://github.com/kim/notes.git/': Could not resolve host: github.com", "offline"),
                           ("push failed: could not confirm github.com/kim/notes is still private (gh missing or logged out, an account that cannot see it, or offline)", "login"),
                           ("push failed: github.com/kim/notes is PUBLIC now; not pushing private notes. Make it private again first", "public"),
                           ("diverged (ahead 1, behind 2): rebase conflicts; aborted, needs a human", "conflict"),
                           ("settled edits look like secrets; left uncommitted (`memory-use check`)", "secret"), ("?", "other")):
            self.assertEqual(mu.sync_trouble(said), word, said)


if __name__ == "__main__":
    unittest.main()
