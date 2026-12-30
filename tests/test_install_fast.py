"""Install, upgrade, fail and roll back in a throwaway HOME, with real services and a stand-in for launchctl."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LAUNCHCTL = """#!{python}
import os, plistlib, signal, subprocess, sys, time
from pathlib import Path
pidfile = Path(os.environ["HOME"]) / "service.pid"
def alive():
    try:
        pid = int(pidfile.read_text()); os.kill(pid, 0); return pid
    except (OSError, ValueError): return 0
verb = sys.argv[1]
if verb == "print": sys.exit(0 if pidfile.exists() else 113)
if verb == "bootstrap":
    if pidfile.exists(): sys.exit(5)
    job = plistlib.loads(Path(sys.argv[3]).read_bytes())
    p = subprocess.Popen(job["ProgramArguments"], env={{**os.environ, **job["EnvironmentVariables"]}}, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pidfile.write_text(str(p.pid)); sys.exit(0)
if verb == "bootout":
    pid = alive()
    if pid: os.kill(pid, signal.SIGKILL)
    pidfile.unlink(missing_ok=True); sys.exit(0)
sys.exit(64)
"""


@unittest.skipUnless(sys.platform == "darwin" and sys.version_info >= (3, 11), "the installer is for macOS with Python 3.11+")
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="mu", dir="/tmp")).resolve()      # a socket path has to be short
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.addCleanup(self.launchctl, "bootout")
        stub = self.home / "stub/launchctl"
        stub.parent.mkdir()
        stub.write_text(LAUNCHCTL.format(python=sys.executable)); stub.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("MEMORY_USE", "USE_FAMILY"))}
        self.env.update(HOME=str(self.home), PATH=f"{stub.parent}:{os.environ['PATH']}")
        notes = self.home / "github.com/personal-memory"
        notes.mkdir(parents=True)
        (notes / "README.md").write_text("# notes\n")
        subprocess.run(["git", "init", "-q"], cwd=notes, check=True)
        self.old, self.new = self.home / "worktree/memory-use", self.home / ".agents/use-family/memory-use"
        for place in (self.old, self.new):
            shutil.copytree(REPO / "scripts", place / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        served = self.old / "scripts/fast_recall.py"
        text = served.read_text()
        line = "                code=str(Path(__file__).resolve().parents[1]),\n"
        self.assertIn(line, text)
        served.write_text(text.replace(line, ""))       # the version before did not say where it runs from
        self.hook = self.home / "hook"
        self.hook.write_text("#!/bin/sh\n"); self.hook.chmod(0o755)
        self.claude, self.codex = self.home / ".claude/settings.json", self.home / ".codex/config.toml"
        for f, text in ((self.claude, '{"model": "x", "enabledPlugins": {"memory-use@leeguooooo-plugins": true}}'), (self.codex, "a = 1\n")):
            f.parent.mkdir(); f.write_text(text)
        self.cli = self.home / ".local/bin/memory-use"
        self.before = self.look()

    def launchctl(self, *args):
        return subprocess.run([str(self.home / "stub/launchctl"), *args], env=self.env).returncode if (self.home / "stub").exists() else 0

    def run_(self, call, ok=True, wait=20, **env):
        code = f"import sys; from pathlib import Path; sys.path.insert(0, {str(REPO / 'scripts')!r}); import install_fast as i; i.WAIT = {wait}; {call}"
        p = subprocess.run([sys.executable, "-c", code], env={**self.env, **env}, text=True, capture_output=True, timeout=120)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def look(self):
        """Everything the installer may touch."""
        paths = [self.claude, self.codex, self.codex.with_name("hooks.json"), self.cli, self.home / ".local/bin/memory-use-recall",
                 self.home / "Library/LaunchAgents/com.leeguooooo.memory-use.recall.plist", self.home / ".local/state/memory-use/recall/allow-family",
                 *[self.home / d / "skills/memory-use" for d in (".agents", ".claude", ".codex")]]
        return {str(p): os.readlink(p) if p.is_symlink() else p.read_bytes() if p.exists() else None for p in paths}

    def code(self):
        p = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(REPO / 'scripts')!r}); import json, recall_client as r; "
                            "print(json.dumps(r.exchange({'hook_event_name': 'status'}, 1)))"], env=self.env, text=True, capture_output=True)
        state = json.loads(p.stdout)
        return state.get("code", "earlier version") if state.get("ready") else None

    def backups(self):
        return sorted((self.home / ".local/state/memory-use/recall-backups").iterdir())

    def install_old(self):
        self.run_(f"i.install(Path({str(self.hook)!r}))", MEMORY_USE_HOME=str(self.old))
        self.assertEqual((self.code(), os.readlink(self.cli)), ("earlier version", str(self.old / "scripts/memory_use.py")))
        return self.look()

    def test_upgrade_moves_to_the_lasting_folder_and_uninstall_still_works(self):
        self.install_old()
        settings = self.claude.read_bytes()
        self.run_("i.upgrade()")
        self.assertEqual(self.code(), str(self.new))
        self.assertNotIn(str(self.old), str(self.look()))
        self.assertEqual(self.claude.read_bytes(), settings)      # same hooks, so nothing to review again
        shutil.rmtree(self.old)
        self.assertEqual(subprocess.run([str(self.cli), "fast", "status"], env=self.env, capture_output=True).returncode, 0)
        self.assertIn("the earlier version is gone", self.run_(f"i.rollback(Path({str(self.backups()[-1])!r}))", ok=False))
        self.assertEqual(self.code(), str(self.new))               # the refusal touched nothing
        self.claude.write_text(self.claude.read_text().replace('"x"', '"changed later"'))
        self.run_(f"i.rollback(Path({str(self.backups()[0])!r}))")
        after = self.look()
        self.assertEqual(json.loads(after.pop(str(self.claude))), {"model": "changed later", "enabledPlugins": {"memory-use@leeguooooo-plugins": True}, "hooks": {}})
        self.before.pop(str(self.claude))
        self.assertEqual((after, self.code()), (self.before, None))

    def test_upgrade_leaves_a_plugin_that_was_switched_on_again(self):
        self.install_old()
        self.claude.write_text(self.claude.read_text().replace('plugins": false', 'plugins": true'))
        self.codex.write_text('a = 1\n\n[plugins."memory-use@leeguooooo-plugins"]\nenabled = true\n')
        chosen = self.claude.read_bytes(), self.codex.read_bytes()
        said = self.run_("i.upgrade()")
        self.assertEqual((self.claude.read_bytes(), self.codex.read_bytes()), chosen)
        self.assertIn("plugin is on in Claude Code", said)
        self.assertIn("plugin is on in Codex", said)
        self.assertEqual(self.code(), str(self.new))

    def test_upgrade_keeps_the_hooks_of_a_host_and_names_a_short_timeout(self):
        self.install_old()
        self.assertNotIn("less than", self.run_("i.upgrade()"))
        self.claude.write_text(self.claude.read_text().replace('"timeout": 10', '"timeout": 1'))
        chosen = self.claude.read_bytes()
        said = self.run_("i.upgrade()")
        self.assertIn("Claude Code gives the hook less than 10 s", said)
        self.assertNotIn("Codex gives", said)
        self.assertEqual(self.claude.read_bytes(), chosen)
        self.run_(f"i.rollback(Path({str(self.backups()[0])!r}))")
        self.assertEqual(json.loads(self.claude.read_bytes())["hooks"], {})      # found again with another timeout too

    def test_a_failed_upgrade_brings_the_old_one_back(self):
        installed = self.install_old()
        (self.new / "scripts/fast_recall.py").write_text("raise SystemExit('broken')\n")
        self.assertIn("daemon did not become ready", self.run_("i.upgrade()", ok=False, wait=3))
        self.assertEqual((self.look(), self.code()), (installed, "earlier version"))
        shutil.copy(REPO / "scripts/fast_recall.py", self.new / "scripts")
        self.assertIn("late failure", self.run_("n = i.link; i.link = lambda p, t: n(p, t) if '.codex' not in str(p) or 'worktree' in str(t) else exec('raise RuntimeError(\"late failure\")'); i.upgrade()", ok=False))
        self.assertEqual((self.look(), self.code()), (installed, "earlier version"))
        self.run_("i.upgrade()")
        self.run_(f"i.rollback(Path({str(self.backups()[-1])!r}))")
        self.assertEqual((self.look(), self.code()), (installed, "earlier version"))
        self.run_(f"i.rollback(Path({str(self.backups()[0])!r}))")
        self.assertEqual((self.look(), self.code()), (self.before, None))

    def test_it_never_points_at_a_worktree(self):
        (self.new / ".git").write_text("gitdir: elsewhere\n")
        self.assertIn("is a git worktree", self.run_(f"i.install(Path({str(self.hook)!r}))", ok=False))
        shutil.rmtree(self.new)
        self.assertIn("run install.sh first", self.run_(f"i.install(Path({str(self.hook)!r}))", ok=False))
        self.assertEqual(self.look(), self.before)
        self.assertIn("use --apply", self.run_("i.upgrade()", ok=False))


if __name__ == "__main__":
    unittest.main()
