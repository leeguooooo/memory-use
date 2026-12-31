"""Many notes at once, and taking them back. All data is made up."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_local_notes as local

mu = local.mu


class BatchNotes(local.LocalNotes):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.run_cmd("init", "--local", "--yes")[0], 0)

    def batch(self, items, *more):
        from unittest.mock import patch
        import io
        with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(items).encode()), encoding="utf-8")):
            rc, out = self.run_cmd("note", "--batch", *more)
        self.assertEqual(rc, 0, out)
        return json.loads(out)

    def forget(self, prefix, *more):
        rc, out = self.run_cmd("forget", "--prefix", prefix, *more)
        self.assertEqual(rc, 0, out)
        return json.loads(out)

    def commits(self):
        return int(self.git("rev-list", "--count", "HEAD"))

    def items(self, n, batch="import/one"):
        return [{"title": f"Pot {i}", "body": f"Pot {i} holds {i} litres.", "key": f"{batch}/{i}", "source": "made up"} for i in range(n)]

    def test_all_in_one_commit_and_gone_in_one(self):
        before = self.commits()
        got = self.batch(self.items(30), "--folder", "one")
        self.assertEqual({r["outcome"] for r in got}, {"created"})
        self.assertTrue(all(r["path"].startswith("inbox/one/") for r in got))
        self.assertEqual(self.commits(), before + 1)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual({r["outcome"] for r in self.batch(self.items(30))}, {"unchanged"})
        self.batch(self.items(2, "import/two"))
        gone = self.forget("import/one/")
        self.assertEqual([r["outcome"] for r in gone], ["removed"] * 30)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.commits(), before + 3)
        self.assertEqual(len(self.forget("import/two/")), 2)
        self.assertEqual(self.forget("import/two/"), [])

    def test_more_than_fit_into_one_commit(self):
        from unittest.mock import patch
        before = self.commits()
        with patch.object(mu, "COMMIT_AT_ONCE", 4):
            self.batch(self.items(9))
            self.assertEqual(self.commits(), before + 3)
            self.assertEqual(len(self.forget("import/one/")), 9)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_one_that_cannot_be_saved_does_not_stop_the_others(self):
        items = self.items(2) + [
            {"title": "Door", "body": "password = " + "hunter" + "2-Zebra-99x", "key": "import/one/door"},
            {"title": "No key", "body": "x"}, {"title": "Twice", "body": "x", "key": "import/one/0"},
            {"title": "", "body": "x", "key": "import/one/empty"}, "text"]
        for more in (["--dry-run"], []):
            before = self.commits()
            got = self.batch(items, *more)
            self.assertEqual([r["outcome"] for r in got], ["created", "created", "secret", "invalid", "invalid", "invalid", "invalid"])
            self.assertEqual(self.commits(), before + (0 if more else 1))
            self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertNotIn("hunter", self.git("log", "-p"))

    def test_what_somebody_edited_stays(self):
        path = self.notes / self.batch(self.items(3))[1]["path"]
        path.write_text(path.read_text() + "\nMy own line.\n")
        self.assertEqual([r["outcome"] for r in self.batch(self.items(3))], ["unchanged", "kept", "unchanged"])
        self.assertEqual(sorted(r["outcome"] for r in self.forget("import/one/")), ["kept", "removed", "removed"])
        self.assertIn("My own line.", path.read_text())
        self.assertEqual([r["outcome"] for r in self.forget("import/one/", "--force")], ["removed"])
        self.assertIn("My own line.", self.git("log", "-p"))    # in the history before it went

    def test_one_takes_the_place_of_another_and_gives_it_back(self):
        mine, keyed = self.note("Tap", "Turns left."), self.note("Lamp", "On the desk.", "lamp")
        before = {p: (self.notes / p).read_text() for p in (mine, keyed)}
        got = self.batch([{"title": "Tap", "body": "Turns right.", "key": "import/one/tap", "replaces": mine},
                          {"title": "Lamp", "body": "On the shelf.", "key": "import/one/lamp", "replaces": keyed},
                          {"title": "Gone", "body": "x", "key": "import/one/gone", "replaces": "../outside.md"}])
        self.assertEqual([r["outcome"] for r in got], ["created", "created", "invalid"])
        state = {n["path"]: n["status"] for n in json.loads(self.run_cmd("notes", "--json")[1])}
        self.assertEqual([state[mine], state[keyed], state[got[0]["path"]]], ["superseded", "superseded", "current"])
        self.assertIn("Turns left.", (self.notes / mine).read_text())
        # Still as the tool wrote it, so its program can go on with it.
        self.assertEqual(self.batch([{"title": "Lamp", "body": "On the desk.", "key": "lamp"}], "--dry-run")[0]["outcome"] != "kept", True)
        self.forget("import/one/")
        self.assertEqual({p: (self.notes / p).read_text() for p in before}, before)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_notes_of_the_user_are_never_taken_along(self):
        self.note("Mine", "Made by hand.")
        self.note("Other", "With a key.", "import-other")
        self.batch(self.items(1))
        self.forget("import/one/")
        self.assertEqual(self.status()["notes"], 2)
        for bad in ("import", "/", ""):
            with self.assertRaises((ValueError, AssertionError)):
                self.forget(bad)

    def test_from_another_program(self):
        got = subprocess.run([sys.executable, str(Path(mu.__file__).resolve()), "note", "--batch"], input=b"no list", capture_output=True)
        self.assertNotEqual(got.returncode, 0)
        self.assertNotIn(b"Traceback", got.stderr)


# The tests of the class that this one builds on run in their own file.
for name in [n for n in dir(local.LocalNotes) if n.startswith("test_")]:
    setattr(BatchNotes, name, None)
del local


if __name__ == "__main__":
    unittest.main()
