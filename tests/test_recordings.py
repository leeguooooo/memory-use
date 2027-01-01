"""Recordings for other programs, leaving one out, and keeping them on this computer. Run: python3 -m unittest tests.test_recordings"""
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_memory_use import mu  # noqa: E402
from test_wetype_import import WeTypeImportTest as Base, ms  # noqa: E402

DAY = "recordings/2026/2026-12-14.md"


class RecordingsTest(Base):
    def setUp(self):
        super().setUp()
        config = mu.load_config()
        config.pop("recordings_sync")
        mu.CONFIG.write_text(json.dumps(config))

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=True).stdout

    def rec(self, *args):
        return self.run_cmd("recordings", *args)

    def listed(self, *args):
        code, out = self.rec("--json", "--source", str(self.src), *args)
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def test_json_says_what_is_known_and_guesses_nothing(self):
        got = self.listed()
        self.assertEqual([r["title"] for r in got["recordings"]], ["评审", "周会：活动上线", "昨天"])   # newest first
        self.assertEqual((got["waiting"], got["synced"]), (1, False))
        review, weekly = got["recordings"][:2]
        self.assertEqual((weekly["exact"], weekly["seconds"], weekly["at"][:16]), (True, 613, "2026-12-14T09:30"))
        self.assertEqual((review["exact"], review["seconds"], review["place"]), (False, None, None))
        self.assertEqual(weekly["source"], {"kind": "recording", "app": "wetype", "name": "微信输入法 AI 录音笔", "made": "ai", "from": "transcript"})
        self.assertIn("今天 数据出来", weekly["text"])
        self.assertNotIn("今天说活动的事", json.dumps(got, ensure_ascii=False))      # not the transcript
        self.assertEqual((weekly["note"], weekly["skipped"], weekly["tasks"]), (None, False, []))
        self.assertEqual([r["title"] for r in self.listed("--since", "2026-12-14")["recordings"]], ["评审", "周会：活动上线"])
        self.imp()
        self.assertEqual(self.listed()["recordings"][0]["note"], DAY)

    def test_the_version_changes_with_the_summary_only(self):
        first = {r["title"]: r["version"] for r in self.listed()["recordings"]}
        self.recap("v3", "昨天", ms(2026, 12, 13, 12, 0))
        self.recap("v2", "评审（改）", ms(2026, 12, 14, 15, 0))
        then = {r["title"]: r["version"] for r in self.listed()["recordings"]}
        self.assertEqual(then["昨天"], first["昨天"])
        self.assertNotIn(then["评审（改）"], first.values())

    def test_a_voice_recording_brings_its_people_and_tasks(self):
        out = mu.VOICE_DIR / "out"
        out.mkdir(parents=True)
        (out / "a.json").write_text(json.dumps({"started": "2026-12-15T10:00:00+08:00", "duration": 60, "speakers": [{"name": "甲"}],
            "memory": {"title": "对账", "summary": "说了对账", "tasks": [{"id": 3, "text": "发表格", "owner": "甲", "due": "2026-12-18", "status": "open"}], "decisions": ["周五对"]}}))
        (out / "b.json").write_text(json.dumps({"started": "2026-12-15T11:00:00+08:00"}))            # not put together yet
        got = self.listed()
        one = got["recordings"][0]
        self.assertEqual((one["title"], one["source"]["app"], one["people"], one["decisions"]), ("对账", "voice", ["甲"], ["周五对"]))
        self.assertEqual(one["tasks"], [{"id": 3, "text": "发表格", "owner": "甲", "due": "2026-12-18", "status": "open"}])
        self.assertEqual(got["waiting"], 2)

    def test_it_works_before_there_are_notes(self):
        (self.root / ".git").rename(self.root / "nogit")
        self.assertEqual(len(self.listed()["recordings"]), 3)
        self.assertEqual(self.rec("skip", self.listed()["recordings"][0]["id"])[0], 0)
        self.assertTrue(self.listed()["recordings"][0]["skipped"])

    def test_new_day_notes_stay_on_this_computer_and_are_found(self):
        head = self.git("rev-parse", "HEAD")
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        self.assertIn("only on this computer", out)
        self.assertTrue((self.root / DAY).exists())
        self.assertEqual((self.git("rev-parse", "HEAD"), self.git("status", "--porcelain")), (head, ""))
        self.git("add", "-A")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
        self.assertIn(DAY, self.run_cmd("search", "活动服务拆成独立系统")[1])
        self.assertIn("up to date", self.imp()[1])

    def test_synced_before_stays_synced(self):
        mu.save_config(recordings_sync=True)
        self.imp()
        config = mu.load_config()
        config.pop("recordings_sync")
        mu.CONFIG.write_text(json.dumps(config))
        self.recap("v5", "晚上", ms(2026, 12, 14, 20, 0))
        self.imp()
        self.assertIn("晚上", self.git("show", "HEAD:" + DAY))
        self.assertTrue(self.listed()["synced"])

    def test_turning_sync_on_and_off(self):
        self.imp()
        code, out = self.rec("sync", "on", "--source", str(self.src))
        self.assertEqual(code, 0, out)
        self.assertIn(DAY, self.git("ls-files"))
        self.assertIn("[录音](recordings/README.md)", (self.root / "README.md").read_text())
        self.assertEqual(self.git("status", "--porcelain"), "")
        (self.root / "nas" / "x.md").write_text("mine")
        self.git("add", "nas/x.md")
        self.assertEqual(self.rec("sync", "off")[0], 1)                         # nothing of the user's goes along
        self.assertIn(DAY, self.git("ls-files"))
        self.git("reset", "-q")
        self.assertEqual(self.rec("sync", "off")[0], 0)
        self.assertEqual(self.git("ls-files", "recordings"), "")
        self.assertTrue((self.root / DAY).exists())
        self.assertEqual(self.git("status", "--porcelain"), "?? nas/x.md\n")
        self.recap("v5", "晚上", ms(2026, 12, 14, 20, 0))
        self.imp()
        self.assertIn("晚上", (self.root / DAY).read_text())
        self.assertEqual(self.git("ls-files", "recordings"), "")
        self.rec("sync", "on", "--source", str(self.src))                       # and back: the section is listed once
        self.assertIn("晚上", self.git("show", "HEAD:" + DAY))
        self.assertEqual((self.root / "README.md").read_text().count("recordings/README.md"), 1)

    def test_one_left_out_goes_and_does_not_come_back(self):
        for synced in (False, True):
            with self.subTest(synced=synced):
                self.imp()
                if synced:
                    self.rec("sync", "on", "--source", str(self.src))
                ids = {r["title"]: r["id"] for r in self.listed()["recordings"]}
                self.assertEqual(self.rec("skip", ids["评审"], ids["昨天"])[0], 0)
                day = (self.root / DAY).read_text()
                self.assertNotIn("评审", day)
                self.assertIn("- 09:30 周会：活动上线", day)
                self.assertFalse((self.root / "recordings/2026/2026-12-13.md").exists())
                self.assertEqual(self.git("status", "--porcelain"), "")
                self.imp()
                self.assertNotIn("评审", (self.root / DAY).read_text())
                self.assertEqual({r["title"] for r in self.listed()["recordings"] if r["skipped"]}, {"评审", "昨天"})
                self.rec("unskip", ids["评审"], ids["昨天"])
                self.imp()
                self.assertIn("评审", (self.root / DAY).read_text())

    def test_leaving_one_out_of_an_edited_day_keeps_the_users_words(self):
        self.imp()
        f = self.root / DAY
        f.write_text(f.read_text().replace("**要点**", "**要点**\n- 我自己记的一句"))
        ids = {r["title"]: r["id"] for r in self.listed()["recordings"]}
        self.rec("skip", *ids.values())
        self.assertIn("我自己记的一句", f.read_text())
        self.assertNotIn("活动", f.read_text())
        self.assertNotEqual(self.rec("skip", "nonsense")[0], 0)


for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(RecordingsTest, name, None)      # those ran in their own class
