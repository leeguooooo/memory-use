"""Explicit user install of the fast macOS bridge. Never grants host hook trust."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import sys
import tempfile
import time
import tomllib
from recall_client import exchange, socket_path

HOME = Path.home()
LABEL = "com.leeguooooo.memory-use.recall"
PLIST = HOME / "Library/LaunchAgents" / (LABEL + ".plist")
PLUGIN = "memory-use@leeguooooo-plugins"
CLI = HOME / ".local/bin/memory-use"
BIN = HOME / ".local/bin/memory-use-recall"
STATE = socket_path().parent
MARKER = STATE / "allow-family"
PARENT = STATE.parent / "recall-backups"
DOMAIN = f"gui/{os.getuid()}"
HOOK_TIMEOUT = 10  # the hook needs milliseconds; on a busy computer starting any process can take a second
WAIT = 30  # seconds for the service to read the notes for the first time
CONFIGS = (
    HOME / ".codex/hooks.json",
    HOME / ".claude/settings.json",
    HOME / ".codex/config.toml",
)


def checkout():
    """The lasting folder that install.sh keeps, never the folder this file happens to run from."""
    family = Path(os.environ.get("USE_FAMILY_DIR") or HOME / ".agents/use-family")
    root = Path(os.environ.get("MEMORY_USE_HOME") or family / "memory-use").expanduser().resolve()
    if not (root / "scripts/fast_recall.py").is_file():
        raise ValueError(f"no memory-use with fast recall in {root}; run install.sh first")
    if (root / ".git").is_file():
        raise ValueError(f"{root} is a git worktree, which may be removed; use a normal checkout")
    return root


def launchctl(*args, check=False):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)


def loaded():
    return launchctl("print", f"{DOMAIN}/{LABEL}").returncode == 0


def stop():
    if not loaded():
        return
    launchctl("bootout", f"{DOMAIN}/{LABEL}")
    for _ in range(150):
        if not loaded():
            return
        time.sleep(0.1)
    raise RuntimeError("the service does not stop")


def program():
    """The folder whose code the installed LaunchAgent runs."""
    return Path(plistlib.loads(PLIST.read_bytes())["ProgramArguments"][2]).parents[1]


def start():
    """Load the installed LaunchAgent and wait until its own code answers."""
    wanted = str(program().resolve())
    for _ in range(50):
        if launchctl("bootstrap", DOMAIN, str(PLIST)).returncode == 0 or loaded():
            break
        time.sleep(0.2)
    else:
        raise RuntimeError("launchd does not take the service")
    for _ in range(int(WAIT / 0.1)):
        state = exchange({"hook_event_name": "status"}, budget=0.5)
        # Versions before this one do not say where they run from.
        if state.get("ready") and state.get("code", wanted) == wanted:
            return
        time.sleep(0.1)
    raise RuntimeError("daemon did not become ready")


def write(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        os.fchmod(f.fileno(), mode)
    os.replace(f.name, path)


def link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        t = Path(tmp) / "link"
        t.symlink_to(target)
        os.replace(t, path)


def hooks(claude):
    names = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"]
    names.append("PostToolUseFailure" if claude else "PostCompact")
    result = {}
    for event in names:
        rule = {
            "hooks": [
                {"type": "command", "command": shlex.quote(str(BIN)), "timeout": HOOK_TIMEOUT}
            ]
        }
        if "ToolUse" in event:
            rule["matcher"] = "^(Bash|exec_command|mcp__.*github.*)$"
        if event == "SessionStart":
            rule["matcher"] = (
                "^(startup|resume|compact)$" if claude else "^(startup|resume)$"
            )
        result[event] = rule
    return result


def ours(batch):
    """The rules in a host's list that run this hook, whatever timeout the user gave them."""
    command = shlex.quote(str(BIN))
    return [r for r in batch if isinstance(r, dict) and r.get("hooks")
            and all(isinstance(h, dict) and h.get("command") == command for h in r["hooks"])]


def short_timeouts():
    """The hosts that may refuse a command because the hook could not start in time."""
    for host, file in (("Claude Code", CONFIGS[1]), ("Codex", CONFIGS[0])):
        rules = json.loads(file.read_bytes()).get("hooks", {}) if file.exists() else {}
        if any(h.get("timeout", HOOK_TIMEOUT) < HOOK_TIMEOUT for batch in rules.values() for r in ours(batch) for h in r["hooks"]):
            yield host, file


def sha(data):
    return hashlib.sha256(data).hexdigest()


def settings(file, claude, fresh=True):
    old = file.read_bytes() if file.exists() else b"{}"
    cfg = json.loads(old)
    if fresh and claude and PLUGIN in cfg.get("enabledPlugins", {}):
        cfg["enabledPlugins"][PLUGIN] = False
    for event, rule in hooks(claude).items():
        batch = cfg.setdefault("hooks", {}).setdefault(event, [])
        if not ours(batch):
            batch.append(rule)
    if file.exists() and cfg == json.loads(old):
        return old  # already set up: leave the file exactly as it is
    return (json.dumps(cfg, indent=2, ensure_ascii=False) + "\n").encode()


def configure(file):
    text = file.read_text()
    header = f'[plugins."{PLUGIN}"]'
    if tomllib.loads(text).get("plugins", {}).get(PLUGIN, {}).get("enabled"):
        pattern = r"(?m)(^" + re.escape(header) + r"[ \t]*\n[ \t]*enabled\s*=\s*)true\b"
        text, n = re.subn(pattern, r"\g<1>false", text)
        if n != 1:
            raise RuntimeError("review plugin configuration first")
    tomllib.loads(text)
    return text.encode()


def plugin_hosts():
    """The hosts where the memory-use plugin, with hooks of its own, is switched on."""
    claude, codex = CONFIGS[1], CONFIGS[2]
    if claude.exists() and json.loads(claude.read_bytes()).get("enabledPlugins", {}).get(PLUGIN):
        yield "Claude Code"
    if codex.exists() and tomllib.loads(codex.read_text()).get("plugins", {}).get(PLUGIN, {}).get("enabled"):
        yield "Codex"


def configure_files(binary, root, fresh=True):
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("missing executable")
    launcher = {
        "Label": LABEL,
        "ProgramArguments": [
            sys.executable,
            "-B",
            str(root / "scripts/memory_use.py"),
            "fast",
            "serve",
        ],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "Nice": 10,
        "EnvironmentVariables": {"MEMORY_USE_NO_UPDATE_CHECK": "1"},
    }
    yield BIN, binary.read_bytes(), 0o755
    yield PLIST, plistlib.dumps(launcher), 0o600
    yield MARKER, b"enabled\n", 0o600
    for file, claude in [
        (HOME / ".codex/hooks.json", False),
        (HOME / ".claude/settings.json", True),
    ]:
        yield file, settings(file, claude, fresh), 0o600
    if not fresh:
        return  # whether the plugin is on was settled at installation; since then it is the user's choice
    cfg = HOME / ".codex/config.toml"
    if cfg.exists():
        yield cfg, configure(cfg), 0o600


def snapshot(backup, files, links):
    entries = []
    for n, (p, data, mode) in enumerate(files):
        if p.is_symlink():
            raise ValueError("unexpected settings symlink")
        old = p.read_bytes() if p.exists() else None
        if old is not None:
            write(backup / str(n), old, 0o600)
        entries.append(
            dict(
                path=str(p),
                original=sha(old) if old is not None else None,
                updated=sha(data),
                mode=p.stat().st_mode & 0o777 if old is not None else mode,
            )
        )
    for p, t in links:
        if p.exists() and not p.is_symlink():
            raise ValueError("refusing to replace a real directory or command")
        entries.append(
            dict(
                path=str(p),
                link=True,
                original=os.readlink(p) if p.is_symlink() else None,
                updated=str(t),
            )
        )
    write(backup / "manifest.json", json.dumps(entries).encode(), 0o600)
    return entries


def current(entry):
    p = Path(entry["path"])
    if p.is_symlink():
        return os.readlink(p)
    return sha(p.read_bytes()) if p.exists() else None


def unmerge(p, old):
    """Keep unrelated edits made after activation, including new Codex hook reviews."""
    if p == HOME / ".codex/config.toml":
        original = tomllib.loads(old.decode())
        content = p.read_text()
        if original.get("plugins", {}).get(PLUGIN, {}).get("enabled"):
            header = f'[plugins."{PLUGIN}"]'
            pattern = (
                r"(?m)(^" + re.escape(header) + r"[ \t]*\n[ \t]*enabled\s*=\s*)false\b"
            )
            content = re.sub(pattern, r"\g<1>true", content)
            if (
                not tomllib.loads(content)
                .get("plugins", {})
                .get(PLUGIN, {})
                .get("enabled")
            ):
                raise ValueError("plugin configuration changed; review backup")
        return content.encode()
    if p not in (HOME / ".codex/hooks.json", HOME / ".claude/settings.json"):
        raise ValueError("later changes preserved; review backup")
    claude = p == HOME / ".claude/settings.json"
    before = json.loads(old or b"{}")
    result = json.loads(p.read_bytes())
    for name in hooks(claude):
        batch = result.get("hooks", {}).get(name, [])
        if not ours(before.get("hooks", {}).get(name, [])):
            for mine in ours(batch):
                batch.remove(mine)
        if not batch and name not in before.get("hooks", {}):
            result.get("hooks", {}).pop(name, None)
    if (
        claude
        and PLUGIN in before.get("enabledPlugins", {})
        and result.get("enabledPlugins", {}).get(PLUGIN) is False
    ):
        result["enabledPlugins"][PLUGIN] = before["enabledPlugins"][PLUGIN]
    return (json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode()


def manifest(backup):
    return json.loads((backup / "manifest.json").read_bytes())


def first_backup():
    """The backup from before fast recall was there at all: the one that uninstalls."""
    found = None
    for folder in sorted(PARENT.iterdir()) if PARENT.is_dir() else []:
        if (folder / "manifest.json").is_file():
            if any(e["path"] == str(PLIST) and e["original"] is None for e in manifest(folder)):
                found = folder
    return found


def follow(values):
    """Keep the uninstall backup usable after the installer changed its own files and links.
    Settings are left out: they are shared with others, and the rollback merges them."""
    backup = first_backup()
    if not backup:
        return
    entries = manifest(backup)
    for e in entries:
        if e["path"] in values and Path(e["path"]) not in CONFIGS:
            e["updated"] = values[e["path"]]
    write(backup / "manifest.json", json.dumps(entries).encode(), 0o600)


def rollback(backup):
    if backup.resolve().parent != PARENT.resolve() or backup.is_symlink():
        raise ValueError("not a managed backup")
    entries = manifest(backup)
    merged = {}
    earlier = None
    for n, e in enumerate(entries):
        old = b""
        if e["original"] is not None and not e.get("link"):
            old = (backup / str(n)).read_bytes()
            if sha(old) != e["original"]:
                raise ValueError("backup hash mismatch")
            if e["path"] == str(PLIST):
                earlier = Path(plistlib.loads(old)["ProgramArguments"][2])
        if current(e) not in (e["updated"], e["original"]):
            p = Path(e["path"])
            if p.is_symlink() or e.get("link"):
                raise RuntimeError("link changed; inspect backup")
            merged[n] = unmerge(p, old)
    if earlier and not earlier.is_file():
        raise ValueError(f"the earlier version is gone from {earlier}; to uninstall, roll back {first_backup()}")
    stop()
    for n, e in reversed(list(enumerate(entries))):
        path = Path(e["path"])
        if current(e) == e["original"]:
            continue
        if n in merged:
            write(path, merged[n], e["mode"])
        elif e["original"] is None:
            path.unlink(missing_ok=True)
        elif e.get("link"):
            link(path, e["original"])
        else:
            write(path, (backup / str(n)).read_bytes(), e["mode"])
    if earlier:
        start()
        follow({e["path"]: e["original"] for e in entries})
    print("restored configuration; local index retained")


def ready_to_change():
    if any(
        os.environ.get(k)
        for k in ("MEMORY_USE_STATE_DIR", "MEMORY_USE_DIR", "MEMORY_USE_CONFIG_DIR")
    ):
        raise ValueError("use the default profile for LaunchAgent installation")


def install(binary):
    ready_to_change()
    if PLIST.exists() or BIN.exists() or MARKER.exists():
        raise ValueError("existing installation; use --upgrade")
    switch(binary, checkout())
    print(
        "Review the new Codex memory-use-recall hooks with /hooks. No trust state was changed."
    )


def upgrade(binary=None):
    """From an installed version to the one in the lasting folder. Any failure brings the old one back."""
    ready_to_change()
    if not (PLIST.exists() and BIN.exists() and MARKER.exists()):
        raise ValueError("no complete installation to upgrade; use --apply")
    if not (program() / "scripts/memory_use.py").is_file():
        raise ValueError(f"the installed version is gone from {program()}, so a failure could not be undone; "
                         f"use --rollback {first_backup()}, then --apply")
    entries = switch(binary or BIN, checkout(), fresh=False)
    follow({e["path"]: e["updated"] for e in entries})
    for host, file in short_timeouts():
        print(f"note: {host} gives the hook less than {HOOK_TIMEOUT} s and may refuse a command on a busy computer; "
              f"raise its timeout in {file}. Left as it is")
    for host in plugin_hosts():
        print(f"note: the memory-use plugin is on in {host} as well, so its older hints may come on top; left as it is")
    print("upgraded; the hook commands are the same, so their review in Codex stays valid")


def switch(binary, root, fresh=True):
    from fast_recall import private_dir

    private_dir()
    backup = PARENT / time.strftime("%Y%m%d-%H%M%S")
    while backup.exists():
        time.sleep(0.2)
        backup = PARENT / time.strftime("%Y%m%d-%H%M%S")
    backup.mkdir(mode=0o700, parents=True)
    files = list(configure_files(binary, root, fresh))
    links = [(CLI, root / "scripts/memory_use.py")] + [
        (HOME / d / "memory-use", root)
        for d in (".agents/skills", ".claude/skills", ".codex/skills")
    ]
    entries = snapshot(backup, files, links)
    print("backup", backup, flush=True)
    try:
        stop()
        for n, (p, data, mode) in enumerate(files):
            if current(entries[n]) != entries[n]["original"]:
                raise RuntimeError("concurrent edit")
            if entries[n]["original"] != entries[n]["updated"]:
                write(p, data, mode)
            if p == MARKER:  # its own files are in place; the hosts come after it answers
                start()
        for n, (p, t) in enumerate(links, len(files)):
            if current(entries[n]) != entries[n]["original"]:
                raise RuntimeError("link changed")
            link(p, t)
    except BaseException:
        rollback(backup)
        raise
    return entries


if __name__ == "__main__":
    if sys.platform != "darwin":
        sys.exit("macOS installer only")
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    a = parser.add_mutually_exclusive_group(required=True)
    a.add_argument("--apply", type=Path, metavar="HOOK", help="first installation, with the compiled hook")
    a.add_argument("--upgrade", type=Path, nargs="?", const=False, metavar="HOOK",
                   help="replace an installed version; keeps the installed hook unless a new one is given")
    a.add_argument("--rollback", type=Path)
    opts = parser.parse_args()
    if opts.apply:
        install(opts.apply.resolve())
    elif opts.upgrade is not None:
        upgrade(opts.upgrade.resolve() if opts.upgrade else None)
    else:
        rollback(opts.rollback)
