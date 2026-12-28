"""Hooks must work in any locale, and neither they nor the secret scan may fail invisibly."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_memory_use import mu  # isolate config/state before importing helpers


class HookRobustnessTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "notes/.git").mkdir(parents=True)
        (self.root / "notes/glossary.md").write_text("- 群晖 / NAS盘 — 存储\n", encoding="utf-8")
        self.env = {**os.environ, "MEMORY_USE_DIR": str(self.root / "notes"), "MEMORY_USE_STATE_DIR": str(self.root / "state"),
                    "MEMORY_USE_CONFIG_DIR": str(self.root / "config"), "MEMORY_USE_NO_UPDATE_CHECK": "1"}

    def hook(self, event, payload, **env):
        return subprocess.run([sys.executable, str(mu.TOOL_ROOT / "scripts/memory_use.py"), "hook", event],
                              input=json.dumps(payload, ensure_ascii=False).encode("utf-8"), capture_output=True,
                              env={**self.env, **env}, timeout=20)

    def test_prompt_nudge_survives_non_utf8_locales(self):
        for n, env in enumerate(({"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0", "PYTHONIOENCODING": "ascii"},
                                 {"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"})):
            result = self.hook("prompt", {"prompt": "群晖坏了", "session_id": f"s{n}"}, **env)
            self.assertIn("群晖", result.stdout.decode("utf-8"), env)

    def test_hook_failure_stays_open_and_reaches_doctor(self):
        with mock.patch.object(mu, "STATE_DIR", self.root / "state"), mock.patch.object(mu, "repo_dir", side_effect=ValueError("private text")):
            self.assertEqual(mu.cmd_hook(mock.Mock(event="prompt")), 0)
            errors = mu.recent_hook_errors()
        self.assertEqual([e["error"] for e in errors], ["ValueError"])
        self.assertNotIn("private text", json.dumps(errors))

    def test_compaction_allows_the_same_topic_again(self):
        prompt = {"prompt": "群晖坏了", "session_id": "s"}
        self.assertIn(b"memory-use", self.hook("prompt", prompt).stdout)
        self.assertEqual(self.hook("prompt", prompt).stdout, b"")
        self.hook("compact", {"session_id": "s"})
        self.assertIn(b"memory-use", self.hook("prompt", prompt).stdout)

    def test_autosync_that_stopped_running_is_reported(self):
        now = dt.datetime.now().astimezone()
        fresh = {"ok": True, "at": now.isoformat()}
        stale = {"ok": True, "at": (now - dt.timedelta(days=3)).isoformat()}
        with mock.patch.object(mu, "autosync_installed", return_value=True):
            self.assertIsNone(mu.autosync_problem(fresh))
            self.assertIn("has not run since", mu.autosync_problem(stale))
        with mock.patch.object(mu, "autosync_installed", return_value=False):
            self.assertIsNone(mu.autosync_problem(stale))
        self.assertIn("stuck", mu.autosync_problem({"ok": False, "result": "x"}))

    def test_autosync_unit_with_deleted_interpreter_is_reported(self):
        unit = self.root / "unit"
        script = self.root / "memory_use.py"
        script.touch()
        unit.write_text(f"<string>/gone/bin/python3.14</string><string>{script}</string>", encoding="utf-8")
        with mock.patch.object(mu, "autosync_units", return_value={"darwin": unit, "systemd-service": unit}):
            self.assertEqual(mu.autosync_missing_paths(), ["/gone/bin/python3.14"])


class AutosyncCommitTest(unittest.TestCase):
    def repo(self, text):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        d = Path(temp.name)
        for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@example.com"],
                     ["commit", "-q", "--allow-empty", "-m", "base"]):
            mu.git(*args, cwd=d)
        (d / "note.md").write_text(text, encoding="utf-8")
        return d

    def age(self, d, seconds):
        old = time.time() - seconds
        os.utime(d / "note.md", (old, old))

    def test_settled_edit_is_committed_and_recent_edit_is_not(self):
        d = self.repo("hello\n")
        self.assertIsNone(mu.commit_settled_edits(d))
        self.assertTrue(mu.git("status", "--porcelain", cwd=d).stdout)
        self.age(d, mu.AUTOSYNC_SETTLE_SECONDS + 60)
        self.assertIsNone(mu.commit_settled_edits(d))
        self.assertEqual(mu.git("status", "--porcelain", cwd=d).stdout, "")
        self.assertIn("note.md", mu.git("show", "--name-only", cwd=d).stdout)

    def test_settled_secret_is_never_committed(self):
        d = self.repo("password=hunter2hunter2\n")
        self.age(d, mu.AUTOSYNC_SETTLE_SECONDS + 60)
        self.assertIn("secrets", mu.commit_settled_edits(d))
        self.assertTrue(mu.git("status", "--porcelain", cwd=d).stdout)


class SecretScanTest(unittest.TestCase):
    V = "abcd1234EFGH5678ijkl9012MNOP3456qrst7890" * 4   # synthetic; prefixes are split so no scanner takes this file for a leak
    HEX = "0123456789abcdef" * 4

    def tokens(self):
        v, h = self.V, self.HEX
        return ["cf" + "ut_" + v[:48], "cf" + "at_" + v[:48], "cf" + "k_" + v[:48], "dckr" + "_pat_" + v[:27], "dop" + "_v1_" + h,
                "xai" + "-" + v[:80], "gsk" + "_" + v[:52], "r8" + "_" + v[:37], "pplx" + "-" + v[:48], "sbp" + "_" + h[:40],
                "sb_sec" + "ret_" + v[:30], "napi" + "_" + v.lower()[:64], "vcp" + "_" + v[:56], "SG" + "." + v[:22] + "." + v[:43],
                "lin" + "_api_" + v[:40], "ntn" + "_" + v[:46], "sntryu" + "_" + h, "sntrys" + "_" + v[:80], "glsa" + "_" + v[:32] + "_" + h[:8],
                "figd" + "_" + v[:43], "GOC" + "SPX-" + v[:28], "ya29" + "." + v[:60], "pypi" + "-AgE" + v[:80], "ops" + "_eyJ" + v[:120],
                "whsec" + "_" + v[:32], "shp" + "at_" + h[:32], "AGE-SECRET" + "-KEY-1" + "QPZRY9X8GF2TVDW0" * 3 + "QPZRY9X8GF",
                "ASI" + "AABCD1234EFGH5678", "xapp" + "-1-A1-" + v[:40]]

    def test_bare_vendor_tokens_are_caught(self):
        for token in self.tokens():
            for line in ("- 备忘 " + token, "令牌" + token, "`" + token + "`"):
                with self.subTest(line=line[:24]):
                    self.assertTrue(mu.scan_text(line, [], set()))

    def test_older_tokens_right_after_chinese_text_are_caught(self):
        for token in ("gh" + "p_" + self.V[:36], "hf" + "_" + self.V[:34], "AK" + "IAABCD1234EFGH5678", "sk" + "-ant-api03-" + self.V[:40]):
            self.assertTrue(mu.scan_text("令牌" + token, [], set()), token[:8])

    def test_webhooks_cookies_and_curl_users_are_caught(self):
        for line in ("https://hooks.slack" + ".com/services/T00000000/B00000000/" + self.V[:24],
                     "https://discord" + ".com/api/webhooks/123456789012345678/" + self.V[:68],
                     "Cookie: theme=dark; sessionid=" + self.V[:32], "set-cookie: sid=" + self.V[:32] + "; Path=/",
                     "curl -u leo:" + self.V[:12] + " https://nas.example", "curl -s --user 'leo:" + self.V[:12] + "' https://nas.example"):
            self.assertTrue(mu.scan_text(line, [], set()), line[:40])

    def test_text_that_only_looks_like_the_new_formats_passes(self):
        for line in ("令牌以 cfut_ 开头，存在 bw", "`gsk_…` 是 Groq 的 key", "xai-grok-4-fast-reasoning", "Cookie: theme=dark; lang=zh",
                     "document.cookie = name + value", "登录后 cookie: 会过期，重新登录即可", "Set-Cookie: sid=<redacted>; Path=/",
                     "curl -u leo:$PASS https://nas.example", "curl -u leo https://nas.example", "docker run -u 1000:1000000 img",
                     "https://discord.com/api/webhooks/<id>/<token>", "https://hooks.slack.com/services/…", "pypi-AgE 开头",
                     "https://example.com/r8_notes_about_the_replicate_models_we_use"):
            self.assertEqual(mu.scan_text(line, [], set()), [], line)

    def test_credentials_in_common_shapes_are_flagged(self):
        for line in ("DB_PASSWORD=hunter2hunter2", '{"password": "hunter2hunter2"}', "https://leo:hunter2hunter@git.example.com/x",
                     "Authorization: Bearer abcdefgh12345678", "sshpass -p hunter2hunter ssh nas", "password: 12345678", "密码：66668888", "mysql -uroot -phunter2hunter"):
            self.assertTrue(mu.scan_text(line, [], set()), line)

    def test_names_limits_and_placeholders_pass(self):
        for line in ("MAX_TOKEN=4096", "TOKEN_LIMIT=8192", "postgres://admin:${DB_PASS}@db/app", "Authorization: Bearer $TOKEN",
                     "mysql -uroot -p", "https://example.com:8443/path@v2", '{"password": "required"}'):
            self.assertEqual(mu.scan_text(line, [], set()), [], line)

    def test_any_text_file_is_scanned_and_binaries_are_skipped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("secrets.env", ".env", "id.pem", "notes"):
                (root / name).write_text("password=hunter2hunter2\n", encoding="utf-8")
            (root / "blob.bin").write_bytes(b"\0password=hunter2hunter2\n")
            found = mu.scan_paths(sorted(root.iterdir()))
            self.assertEqual(len(found), 4)
            self.assertFalse([x for x in found if "blob.bin" in x])


if __name__ == "__main__":
    unittest.main()
