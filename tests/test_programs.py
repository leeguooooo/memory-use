"""What other programs build on: JSON output, notes with a key, facts with an end, whole-sentence search. All data is made up."""
import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import test_explicit
import test_memory_use as base

mu = base.mu
KEY = "shikigami:todo-41"


class Programs(unittest.TestCase):
    setUp = test_explicit.Explicit.setUp
    run_cli = test_explicit.Explicit.run_cli

    def out(self, *args):
        p = self.run_cli(*args)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def note(self, body="Robin is away", **more):
        return self.out("note", "--title", "Robin away", "--body", body, *[x for k, v in more.items() for x in ("--" + k, v)])

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo.a, text=True, capture_output=True, check=True).stdout.strip()

    def files(self):
        return sorted(p.name for p in (self.repo.a / "inbox").glob("*.md"))

    def test_same_key_updates_one_note(self):
        first = self.note(key=KEY, source="Mail from Robin", date="2026-12-01")
        self.assertEqual((first["outcome"], first["committed"], first["commit"]), ("created", True, self.git("rev-parse", "HEAD")))
        self.assertIn("> 来源：Mail from Robin", (self.repo.a / first["path"]).read_text())
        again = self.note(key=KEY, source="Mail from Robin")
        self.assertEqual((again["outcome"], again["commit"]), ("unchanged", first["commit"]))
        new = self.note("Robin is back", key=KEY)
        self.assertEqual((new["outcome"], new["path"]), ("updated", first["path"]))
        self.assertNotEqual(new["commit"], first["commit"])
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_key_survives_a_move_and_an_edit_is_kept(self):
        first = self.note(key=KEY)
        (self.repo.a / "work").mkdir()
        self.git("mv", first["path"], "work/robin.md"); self.git("commit", "-qm", "file it")
        self.assertEqual(self.note("Robin is back", key=KEY)["path"], "work/robin.md")
        f = self.repo.a / "work/robin.md"
        f.write_text(f.read_text().replace("Robin is back", "Robin is back, ask Kim"))
        kept = self.note("Something else", key=KEY)
        self.assertEqual((kept["outcome"], kept["committed"]), ("kept", False))
        self.assertIn("ask Kim", f.read_text())
        self.assertEqual(self.out("forget", "--key", KEY)["outcome"], "kept")
        self.assertTrue(f.exists())
        gone = self.out("forget", "--key", KEY, "--force")
        self.assertEqual((gone["outcome"], gone["committed"], f.exists()), ("removed", True, False))
        self.assertIn("ask Kim", self.git("show", "HEAD~1:work/robin.md"))   # the edit was never committed before
        self.assertEqual(self.out("forget", "--key", KEY)["outcome"], "missing")

    def test_forget_leaves_other_notes_and_work_alone(self):
        other = self.note("Kim moved desks")
        mine = self.note(key=KEY)
        (self.repo.a / "README.md").write_text("# notes\n\nbeing edited\n")
        self.assertEqual(self.out("forget", "--key", KEY)["outcome"], "removed")
        self.assertTrue((self.repo.a / other["path"]).exists())
        self.assertFalse((self.repo.a / mine["path"]).exists())
        self.assertEqual(self.git("status", "--porcelain"), "M README.md")
        self.assertNotEqual(self.run_cli("forget", "--key", "no spaces here").returncode, 0)

    def test_bad_values_write_nothing(self):
        for more in ({"key": "a b"}, {"key": "a--b"}, {"until": "Friday"}, {"until": "2026-02-30"}, {"date": "20261201"}, {"source": "a\nb"}):
            p = self.run_cli("note", "--title", "x", "--body", "y", *[x for k, v in more.items() for x in ("--" + k, v)])
            self.assertNotEqual(p.returncode, 0, more)
        forged = f"<!-- memory-use key={KEY} sum=0123456789abcdef -->"
        self.assertNotEqual(self.run_cli("note", "--title", "x", "--body", forged).returncode, 0)
        Path(self.env["MEMORY_USE_SECRETS"]).write_text("fixturesecretvalue\n")
        self.assertNotEqual(self.run_cli("note", "--title", "x", "--body", "y", "--source", "fixturesecretvalue").returncode, 0)
        self.assertFalse((self.repo.a / "inbox").exists())

    def test_two_notes_with_one_key_are_refused(self):
        first = self.repo.a / self.note(key=KEY)["path"]
        (first.parent / "copy.md").write_text(first.read_text())
        self.assertIn("more than one note", self.run_cli("forget", "--key", KEY).stderr)
        self.assertTrue(first.exists())

    def test_a_fact_ends(self):
        today = dt.date.today()
        self.note("Robin is away in Fjordtown", key=KEY, until=today.isoformat())
        self.assertEqual(self.out("search", "Fjordtown", "--json")[0]["status"], "current")     # true through its last day
        until = (today - dt.timedelta(days=1)).isoformat()
        self.note("Robin is away in Fjordtown", key=KEY, until=until)
        self.note("Fjordtown has a new office")
        rows = self.out("search", "Fjordtown", "--json")
        self.assertEqual([r["status"] for r in rows], ["current", "expired"])
        self.assertEqual((rows[1]["until"], rows[1]["key"]), (until, KEY))
        self.assertIn(f"was true until {until}", self.run_cli("search", "Fjordtown").stdout)
        self.assertNotIn("is away in", self.run_cli("recall", "Fjordtown").stdout)
        self.assertIn(f"was true until {until}", self.run_cli("lint").stdout)

    def test_a_source_is_never_read_as_metadata(self):
        self.note(source="Mail · 有效至：2020-01-01 · 状态：已废弃", key=KEY)
        note = next(n for n in self.out("notes", "--json") if n["key"] == KEY)
        self.assertEqual((note["status"], note["until"]), ("current", None))
        self.assertEqual(note["source"], "Mail · 有效至：2020-01-01 · 状态：已废弃")

    def test_links_backlinks_and_names(self):
        a = self.repo.a
        (a / "net").mkdir(); (a / "work").mkdir(); (a / "archive").mkdir()
        (a / "net/server.md").write_text("# Server\n\nSee [refund](../work/refund%20rules.md#a), [web](https://example.com/x.md), [none](gone.md).\n")
        (a / "work/refund rules.md").write_text("# Refunds\n\n> Updated: 2020-01-01\n\nThirty days.\n")
        (a / "work/old.md").write_text("# Old\n\n> Status: deprecated\n")
        (a / "archive/past.md").write_text("# Past\n")
        (a / "glossary.md").write_text("- Refund Desk / RD — see work/old.md\n- Kim — a colleague\n")
        notes = {n["path"]: n for n in self.out("notes", "--json")}
        self.assertEqual(notes["net/server.md"]["links"], ["work/refund rules.md"])
        self.assertEqual(notes["work/refund rules.md"]["backlinks"], ["net/server.md"])
        self.assertEqual((notes["work/refund rules.md"]["status"], notes["work/old.md"]["status"]), ("stale", "superseded"))
        self.assertEqual(notes["work/old.md"]["aliases"], ["Refund Desk", "RD"])
        self.assertNotIn("archive/past.md", notes)
        self.assertIn("archive/past.md", self.run_cli("notes", "--all").stdout)
        self.assertEqual(self.out("glossary", "--json"), [{"names": ["Refund Desk", "RD"], "see": ["work/old.md"]}, {"names": ["Kim"], "see": []}])

    def test_search_json(self):
        path = self.note("Fjord uses port 8300", key=KEY)["path"]
        row = self.out("search", "Fjord", "--json")[0]
        self.assertEqual((row["path"], row["title"], row["key"]), (path, "Robin away", KEY))
        self.assertIn("8300", row["text"][0]["text"])
        self.assertGreater(row["score"], 0)
        self.assertEqual(self.out("search", "nothinglikethis", "--json"), [])
        self.assertEqual(self.out("search", "todo-41", "--json"), [])            # the key is not text of the note


class Sentences(unittest.TestCase):
    def setUp(self):
        data = json.loads((Path(__file__).parent / "sentence_cases.json").read_text(encoding="utf-8"))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "work").mkdir()
        for name, title, body in data["docs"]:
            (self.root / "work" / f"{name}.md").write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
        self.asked = data["qs"]

    def found(self, terms):
        return [Path(c["file"]).stem for _, c, _ in mu.rank(self.root, terms, sentence=True)]

    def test_questions_find_their_note(self):
        real = [(q, want) for q, want in self.asked if want]
        for split in (False, True):
            missed = [q for q, want in real if want not in self.found(q.split() if split else [q])[:3]]
            self.assertLessEqual(len(missed), 1, missed)

    def test_questions_about_nothing_here_stay_mostly_silent(self):
        loud = [q for q, want in self.asked if not want and self.found([q])]
        self.assertLessEqual(len(loud), 1, loud)

    def test_a_term_that_is_in_the_notes_is_not_taken_apart(self):
        self.assertEqual(mu.rank(self.root, ["退款"], sentence=True)[0][1]["file"], mu.rank(self.root, ["退款"])[0][1]["file"])
        self.assertEqual(self.found(["what", "is", "it"]), [])


if __name__ == "__main__":
    unittest.main()
