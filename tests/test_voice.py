"""memory-use voice: day notes merge voice recordings with WeType recaps. Needs no audio stack.

Run: python3 -m unittest tests.test_voice
"""
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_memory_use import MemoryUseCase, mu  # noqa: E402
from test_wetype_import import HTML, ms  # noqa: E402


def iso(*a):
    return dt.datetime(*a).astimezone().isoformat(timespec="seconds")


class VoiceTest(MemoryUseCase):
    def setUp(self):
        super().setUp()
        mu.WETYPE_STARTS = Path(self.tmp.name) / "starts.json"
        mu.VOICE_DIR = Path(self.tmp.name) / "voice"
        self.out = mu.VOICE_DIR / "out"
        self.out.mkdir(parents=True)
        self.wetype = Path(self.tmp.name) / "wetype"
        (self.wetype / "recap-details").mkdir(parents=True)
        (self.wetype / "recap-details" / "v1.json").write_text(json.dumps({
            "voiceID": "v1", "title": "周会", "html": HTML, "isFinal": True, "sessionStatus": 2,
            "version": 1, "updatedAt": ms(2026, 12, 14, 15, 0)}, ensure_ascii=False))
        self.voice("2026-12-14-093000", iso(2026, 12, 14, 9, 30), 40, {
            "title": "早会：活动分工", "summary": "过了本周活动上线计划。",
            "people": [{"name": "瑞德", "note": "今天出报表"}],
            "tasks": [{"id": 1, "existing_id": None, "text": "整理报表", "owner": "瑞德", "requested_by": "婷婷",
                       "due": "2026-12-14", "status": "open", "evidence": "我负责把报表整理好"}],
            "decisions": ["瑞德今天出报表"]})
        db = sqlite3.connect(mu.VOICE_DIR / "voices.db")
        db.execute("create table tasks(id integer primary key, text text, owner text, requested_by text, due text,"
                   " status text, created text, updated text, source text, history text)")
        db.execute("insert into tasks values (1,'整理报表','瑞德','婷婷','2026-12-14','done',?,?,'x',?)",
                   (iso(2026, 12, 14, 9, 30), iso(2026, 12, 15, 10, 0), json.dumps([
                       {"at": iso(2026, 12, 14, 9, 30), "status": "open", "evidence": "a"},
                       {"at": iso(2026, 12, 15, 10, 0), "status": "done", "evidence": "b"}])))
        db.commit()
        db.close()

    def voice(self, name, started, secs, memory=None):
        (self.out / f"{name}.json").write_text(json.dumps({
            "source": f"/tmp/{name}.wav", "started": started, "duration": secs,
            "speakers": [{"name": "婷婷"}, {"name": "瑞德"}],
            "turns": [{"start": 0, "end": 3, "speaker": "瑞德", "text": "我负责把报表整理好"}],
            **({"memory": memory} if memory else {})}, ensure_ascii=False))

    def day(self, date="2026-12-14"):
        return (self.root / "recordings" / date[:4] / f"{date}.md").read_text()

    def test_one_day_note_merges_both_sources_in_time_order(self):
        code, out = self.run_cmd("import", "--source", str(self.wetype))
        self.assertEqual(code, 0, out)
        day = self.day()
        self.assertIn("状态：微信输入法 AI 录音笔和录音自动导入", day)
        self.assertIn("- 09:30 早会：活动分工\n- 约 15:00 周会", day)
        self.assertIn("_09:30 开始录音 · 40 秒 · 婷婷、瑞德 · 来源：录音_", day)
        self.assertIn("- [ ] #1 瑞德：整理报表（2026-12-14 前） · 待办", day)
        self.assertIn("**决定**\n\n- 瑞德今天出报表", day)
        # task #1 was done only on 12-15, so on 12-14 it is still open
        self.assertIn("## 到这天还没完成的事\n\n- [ ] #1 瑞德：整理报表（2026-12-14 前）", day)
        self.assertNotIn("我负责把报表整理好", day)                            # transcripts are opt-in
        self.assertIn("up to date", self.run_cmd("import", "--source", str(self.wetype))[1])

    def test_a_later_task_state_shows_on_its_day(self):
        self.voice("2026-12-15-100000", iso(2026, 12, 15, 10, 0), 23, {
            "title": "进度同步", "summary": "报表发了。", "people": [], "decisions": [],
            "tasks": [{"id": 1, "existing_id": 1, "text": "整理报表", "owner": "瑞德", "requested_by": None,
                       "due": None, "status": "done", "evidence": "报表昨天已经发了"}]})
        self.run_cmd("import", "--source", str(self.wetype))
        later = self.day("2026-12-15")
        self.assertIn("- [x] #1 瑞德：整理报表 · 已完成", later)
        self.assertIn("## 到这天还没完成的事\n\n- 没有", later)

    def test_wetype_only_days_do_not_change_format(self):
        import recordings as rc
        import wetype_import as wt
        recs, _ = wt.load_recordings(self.wetype)
        text = rc.render_day(dt.date(2026, 12, 14), wt.entries(recs))
        self.assertIn("状态：微信输入法 AI 录音笔自动导入 · 复核：不复核", text)
        self.assertNotIn("到这天还没完成的事", rc.plan(wt.entries(recs), tasks_db=mu.VOICE_DIR / "voices.db")
                         ["recordings/2026/2026-12-14.md"])

    def test_recording_without_memory_still_listed(self):
        self.voice("2026-12-16-080000", iso(2026, 12, 16, 8, 0), 125)
        self.run_cmd("import", "--source", str(self.wetype))
        day = self.day("2026-12-16")
        self.assertIn("- 08:00 和婷婷、瑞德的对话", day)
        self.assertIn("2 分钟", day)
        self.assertIn("还没整理", day)

    def test_label_renames_only_that_unknown_speaker(self):
        import argparse
        import importlib.util
        import types
        audio = {n: types.ModuleType(n) for n in ("numpy", "sherpa_onnx", "soundfile")}
        audio["numpy"].ndarray = object
        spec = importlib.util.spec_from_file_location("vm_under_test", Path(mu.__file__).parents[1] / "voice" / "vm.py")
        vm = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, audio):
            spec.loader.exec_module(vm)
        vm.DB, vm.OUT = Path(self.tmp.name) / "label.db", Path(self.tmp.name) / "label-out"
        vm.OUT.mkdir()
        c = vm.db()
        for _ in range(10):
            vm.person(c, vm.new_unknown(c), known=False)
        c.commit()
        rec = vm.OUT / "a.json"
        rec.write_text(json.dumps({"turns": [{"speaker": "未知说话人#1"}, {"speaker": "未知说话人#10"}],
                                   "memory": {"summary": "未知说话人#1和未知说话人#10开会"}}, ensure_ascii=False))
        vm.cmd_label(argparse.Namespace(speaker="未知说话人#1", name='老"张'))
        got = json.loads(rec.read_text())
        self.assertEqual([t["speaker"] for t in got["turns"]], ['老"张', "未知说话人#10"])
        self.assertEqual(got["memory"]["summary"], '老"张和未知说话人#10开会')
        with self.assertRaises(SystemExit):
            vm.cmd_label(argparse.Namespace(speaker='老"张', name='老"张'))
        self.assertIn(('老"张',), c.execute("select name from people").fetchall())

    def test_voice_needs_setup(self):
        code, out = self.run_cmd("voice", "people")
        self.assertEqual(code, 1)
        self.assertIn("memory-use voice setup", out)

    def test_process_and_label_rerender_day_notes(self):
        calls = []
        with patch.object(mu, "run_voice", side_effect=lambda *a: calls.append(a) or 0):
            code, out = self.run_cmd("voice", "process", "x.m4a", "--start", "2026-12-14T09:30:00")
            self.assertEqual(code, 0, out)
            self.assertEqual(calls[0][:1], ("process",))
            self.assertIn("--start", calls[0])
            self.assertTrue(self.day().startswith("# 2026-12-14"))
            # label rewrites the recording JSON (done by vm.py); the day note follows on the same call
            for f in self.out.glob("*.json"):
                f.write_text(f.read_text().replace("瑞德", "Reed"))
            self.run_cmd("voice", "label", "瑞德", "Reed")
        self.assertEqual(calls[-1], ("label", "瑞德", "Reed"))
        self.assertIn("Reed：整理报表", self.day())
