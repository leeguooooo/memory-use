"""The packaged prompt hook must fail open before the host discards its output."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from test_memory_use import mu  # isolate config/state before importing helpers
import prompt_hook


class PromptHookTest(unittest.TestCase):
    def test_hook_past_its_budget_exits_quietly(self):
        # every event goes through cmd_hook: output held back, process gone before the host's limit
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import memory_use as mu\n"
                "mu.AS_PROCESS = True; mu.HOOK_BUDGET = 0.3; mu.STARTED = time.monotonic()\n"
                "def slow(a):\n    print('partial nudge'); time.sleep(10)\n"
                "mu.hook_event = slow\nmu.cmd_hook(type('A', (), {'event': sys.argv[2]})())\nprint('not reached')\n")
        for event in ("prompt", "stop", "tool", "session", "compact"):
            started = time.monotonic()
            result = subprocess.run([sys.executable, "-c", code, str(mu.TOOL_ROOT / "scripts"), event],
                                    input=b"{}", capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout), (0, b""), event)
            self.assertLess(time.monotonic() - started, 3, event)

    def test_hook_in_time_prints_everything(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import memory_use as mu\n"
                "mu.AS_PROCESS = True\nmu.hook_event = lambda a: print('一行 nudge')\n"
                "mu.cmd_hook(type('A', (), {'event': 'prompt'})())\n")
        result = subprocess.run([sys.executable, "-c", code, str(mu.TOOL_ROOT / "scripts")],
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode("utf-8").strip(), "一行 nudge")

    def test_packaged_supervisor_stops_a_slow_worker_before_host_timeout(self):
        with tempfile.TemporaryDirectory() as temp:
            scripts = Path(temp)
            (scripts / "prompt_hook.py").write_bytes((mu.TOOL_ROOT / "scripts/prompt_hook.py").read_bytes())
            # a hung import: nothing printed, out well before the host's five seconds
            (scripts / "memory_use.py").write_text(
                "import time\nprint('incomplete nudge',flush=True)\ntime.sleep(20)\n")
            started = time.monotonic()
            result = subprocess.run([sys.executable, str(scripts / "prompt_hook.py")], input=b"{}",
                                    capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertEqual(result.stderr, b"")
            self.assertLess(time.monotonic() - started, 5)

    def test_packaged_command_preserves_nudges_and_session_deduplication(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".git").mkdir()
            (root / "glossary.md").write_text("- NAS / nas-box — storage\n")
            command = json.loads((mu.TOOL_ROOT / "hooks/hooks.json").read_text())["hooks"]["UserPromptSubmit"][0]["hooks"][0]
            self.assertIn("scripts/prompt_hook.py", command["command"])
            self.assertLess(prompt_hook.PROMPT_TIMEOUT, command["timeout"])
            env = {**os.environ, "MEMORY_USE_DIR": str(root), "MEMORY_USE_STATE_DIR": str(root / "state"),
                   "MEMORY_USE_CONFIG_DIR": str(root / "config"), "MEMORY_USE_NO_SKILL_LINKS": "1"}
            unmatched = json.dumps({"prompt": "unrelated question", "session_id": "unmatched"}).encode()
            result = subprocess.run([sys.executable, str(mu.TOOL_ROOT / "scripts/prompt_hook.py")],
                                    input=unmatched, env=env, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, b"")
            self.assertFalse((root / "state").exists(), "unmatched prompts must not acquire the session lock")
            payload = json.dumps({"prompt": "check nas-box", "session_id": "test"}).encode()
            for expected in (True, False):
                result = subprocess.run([sys.executable, str(mu.TOOL_ROOT / "scripts/prompt_hook.py")],
                                        input=payload, env=env, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(b"memory-use brief nas" in result.stdout, expected)


if __name__ == "__main__":
    unittest.main()
