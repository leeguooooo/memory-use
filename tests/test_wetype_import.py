"""WeType (微信输入法 AI 录音笔) import. Run: python3 -m unittest tests.test_wetype_import"""
import base64
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_memory_use import MemoryUseCase, mu  # noqa: E402

import wetype_import as wt  # noqa: E402  (scripts/ is on sys.path via test_memory_use)

HTML = ("<html><head><style>.x{}</style><script>var a=1</script></head><body><div class=page>"
        "<header><h1>周会：活动上线</h1><p class=hero-sub>本周上线活动。</p><svg><text>图</text></svg></header>"
        "<section><div><h2>活动与服务</h2><div class=rule></div></div>"
        "<article><h3>活动服务拆成独立系统</h3><p>其他系统<b>直接复用</b>。</p><div>↓</div>"
        "<ul><li>今天 数据出来</li><li>本周 上线</li></ul><button>分享</button></article></section></div></body></html>")


def ms(y, mo, d, h, mi):
    return int(dt.datetime(y, mo, d, h, mi).astimezone().timestamp() * 1000)


class WeTypeImportTest(MemoryUseCase):
    def setUp(self):
        super().setUp()
        mu.WETYPE_STARTS = Path(self.tmp.name) / "starts.json"
        mu.VOICE_DIR = Path(self.tmp.name) / "voice"
        mu.RECORDINGS_SKIPPED = Path(self.tmp.name) / "skipped.json"
        mu.save_config(recordings_sync=True)
        self.src = Path(self.tmp.name) / "wetype"
        (self.src / "recap-details").mkdir(parents=True)
        (self.src / "local-sessions").mkdir()
        self.recap("v1", "周会：活动上线", ms(2026, 12, 16, 11, 0), transcript="今天说活动的事")   # summary saved 2 days later
        self.recap("v2", "评审", ms(2026, 12, 14, 15, 0))
        self.recap("v3", "昨天", ms(2026, 12, 13, 10, 0))
        self.recap("v4", "还在生成", ms(2026, 12, 14, 16, 0), final=False)
        (self.src / "local-sessions" / "s1.json").write_text(json.dumps(
            {"voiceID": "v1", "createdAt": ms(2026, 12, 14, 9, 30), "durationSec": 613}))

    def recap(self, vid, title, updated, transcript="", final=True, name=None):
        (self.src / "recap-details" / f"{name or vid}.json").write_text(json.dumps({
            "voiceID": vid, "title": title, "html": HTML, "asrText": transcript, "isFinal": final,
            "sessionStatus": 2 if final else 1, "version": 7, "updatedAt": updated}, ensure_ascii=False))

    def imp(self, *extra):
        return self.run_cmd("import", "wetype", "--source", str(self.src), *extra)

    def test_html_to_markdown_keeps_text_drops_decoration(self):
        h1, body = wt.html_to_markdown(HTML)
        self.assertEqual(h1, "周会：活动上线")
        self.assertEqual(body, "本周上线活动。\n\n### 活动与服务\n\n#### 活动服务拆成独立系统\n\n"
                               "其他系统直接复用。\n\n- 今天 数据出来\n- 本周 上线")

    def test_import_writes_one_file_per_day_and_commits(self):
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        day = (self.root / "recordings" / "2026" / "2026-12-14.md").read_text()
        self.assertTrue(day.startswith("# 2026-12-14（12月14日 周一）录音\n\n> 更新：2026-12-14"))
        self.assertIn("复核：不复核", day.splitlines()[2])
        self.assertIn("- 09:30 周会：活动上线\n- 约 15:00 评审", day)   # session start wins; summary time is marked
        self.assertIn("_09:30 开始录音 · 10 分钟", day)
        self.assertIn("录音时间未知，纪要生成于 12-14 15:00", day)
        self.assertNotIn("今天说活动的事", day)                               # transcripts are opt-in
        self.assertNotIn("还在生成", day)
        self.assertNotIn("v1", day)                                          # raw voice IDs stay out of notes
        self.assertTrue((self.root / "recordings" / "2026" / "2026-12-13.md").exists())
        self.assertIn("[录音](recordings/README.md)", (self.root / "README.md").read_text())
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertEqual(status, "")
        log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertIn("2026-12-13..2026-12-14", log)
        lint = self.run_cmd("lint")[1]
        self.assertNotIn("recordings/", lint)

    def test_second_run_is_a_no_op_and_new_recap_rewrites_only_its_day(self):
        self.imp()
        code, out = self.imp()
        self.assertIn("up to date", out)
        self.recap("v5", "晚上", ms(2026, 12, 14, 20, 0))
        code, out = self.imp("--dry-run")
        self.assertEqual([l for l in out.splitlines() if l.startswith("would")], ["would write recordings/2026/2026-12-14.md"])
        self.imp()
        self.assertIn("20:00 晚上", (self.root / "recordings" / "2026" / "2026-12-14.md").read_text())

    def test_hand_edited_day_is_kept(self):
        self.imp()
        f = self.root / "recordings" / "2026" / "2026-12-14.md"
        f.write_text(f.read_text().replace("评审", "评审（我补的备注）"))
        self.recap("v5", "晚上", ms(2026, 12, 14, 20, 0))
        code, out = self.imp()
        self.assertIn("kept recordings/2026/2026-12-14.md", out)
        self.assertIn("我补的备注", f.read_text())
        self.assertNotIn("晚上", f.read_text())

    def test_transcript_and_since(self):
        self.imp("--transcript", "--since", "2026-12-14")
        self.assertFalse((self.root / "recordings" / "2026" / "2026-12-13.md").exists())
        self.assertIn("<summary>原文转写</summary>\n\n今天说活动的事",
                      (self.root / "recordings" / "2026" / "2026-12-14.md").read_text())

    def test_start_time_from_cache_name_and_remembered_sessions(self):
        start = int(dt.datetime(2026, 12, 11, 17, 42).astimezone().timestamp() * 1_000_000)
        name = base64.urlsafe_b64encode(f"{start}-EF4704CD-0BF3-4BD2-A453-3CB862CC1915".encode()).decode().rstrip("=")
        self.recap("v6", "冲刺会", ms(2026, 12, 14, 9, 42), name=name)
        self.imp()
        self.assertIn("- 17:42 冲刺会", (self.root / "recordings" / "2026" / "2026-12-11.md").read_text())
        # WeType deletes the local session once the summary is ready; the remembered start still applies
        (self.src / "local-sessions" / "s1.json").unlink()
        (self.root / "recordings" / "2026" / "2026-12-14.md").unlink()
        subprocess.run(["git", "commit", "-qam", "rm"], cwd=self.root, check=True)
        self.imp()
        self.assertIn("- 09:30 周会：活动上线", (self.root / "recordings" / "2026" / "2026-12-14.md").read_text())

    def test_time_is_pinned_once_written(self):
        self.imp()
        self.recap("v2", "评审", ms(2026, 12, 20, 8, 0))     # re-summarised later: must not move days
        self.imp()
        self.assertFalse((self.root / "recordings" / "2026" / "2026-12-20.md").exists())
        self.assertIn("约 15:00 评审", (self.root / "recordings" / "2026" / "2026-12-14.md").read_text())

    def test_failed_commit_is_retried(self):
        with __import__("unittest.mock").mock.patch.object(mu, "_save_locked", return_value=1):
            self.assertEqual(self.imp()[0], 1)
        code, out = self.imp()
        self.assertEqual(code, 0, out)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertEqual(status, "")

    def test_missing_source_is_not_an_error(self):
        code, out = self.run_cmd("import", "wetype", "--source", str(self.src / "nope"))
        self.assertEqual(code, 0)
        self.assertIn("no recordings yet", out)

    def test_auto_flag_runs_import_inside_autosync(self):
        self.run_cmd("import", "wetype", "--source", str(self.src / "nope"), "--auto", "on", "--transcript")
        self.assertEqual(mu.load_config().get("import_wetype"), {"transcript": True, "source": str(self.src / "nope")})
        mu.save_config(import_wetype={"transcript": True})
        with __import__("unittest.mock").mock.patch.object(wt, "DEFAULT_SOURCE", self.src), \
                __import__("unittest.mock").mock.patch.object(mu, "autosync_once", return_value=(True, "ok")):
            with __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
                mu.autosync_run()
        self.assertIn("原文转写", (self.root / "recordings" / "2026" / "2026-12-14.md").read_text())
        self.run_cmd("import", "wetype", "--auto", "off")
        self.assertFalse(mu.load_config().get("import_wetype"))
