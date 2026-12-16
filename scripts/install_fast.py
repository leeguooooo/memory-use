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
ROOT = Path(__file__).resolve().parents[1]
LABEL = "com.leeguooooo.memory-use.recall"
PLIST = HOME / "Library/LaunchAgents" / (LABEL + ".plist")
PLUGIN = "memory-use@leeguooooo-plugins"
CLI = HOME / ".local/bin/memory-use"
BIN = HOME / ".local/bin/memory-use-recall"
STATE = socket_path().parent
MARKER = STATE / "allow-family"
PARENT = STATE.parent / "recall-backups"
DOMAIN = f"gui/{os.getuid()}"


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
                {"type": "command", "command": shlex.quote(str(BIN)), "timeout": 1}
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


def sha(data):
    return hashlib.sha256(data).hexdigest()


def settings(file, claude):
    cfg = json.loads(file.read_bytes()) if file.exists() else {}
    if claude and PLUGIN in cfg.get("enabledPlugins", {}):
        cfg["enabledPlugins"][PLUGIN] = False
    for event, rule in hooks(claude).items():
        batch = cfg.setdefault("hooks", {}).setdefault(event, [])
        if rule not in batch:
            batch.append(rule)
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


def configure_files(binary):
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("missing executable")
    launcher = {
        "Label": LABEL,
        "ProgramArguments": [
            sys.executable,
            "-B",
            str(ROOT / "scripts/memory_use.py"),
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
        yield file, settings(file, claude), 0o600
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
    for name, rule in hooks(claude).items():
        batch = result.get("hooks", {}).get(name, [])
        if rule in batch and rule not in before.get("hooks", {}).get(name, []):
            batch.remove(rule)
        if not batch and name not in before.get("hooks", {}):
            result.get("hooks", {}).pop(name, None)
    if (
        claude
        and PLUGIN in before.get("enabledPlugins", {})
        and result.get("enabledPlugins", {}).get(PLUGIN) is False
    ):
        result["enabledPlugins"][PLUGIN] = before["enabledPlugins"][PLUGIN]
    return (json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode()


def rollback(backup):
    if backup.resolve().parent != PARENT.resolve() or backup.is_symlink():
        raise ValueError("not a managed backup")
    entries = json.loads((backup / "manifest.json").read_bytes())
    merged = {}
    for n, e in enumerate(entries):
        old = b""
        if e["original"] is not None and not e.get("link"):
            old = (backup / str(n)).read_bytes()
            if sha(old) != e["original"]:
                raise ValueError("backup hash mismatch")
        if current(e) not in (e["updated"], e["original"]):
            p = Path(e["path"])
            if p.is_symlink() or e.get("link"):
                raise RuntimeError("link changed; inspect backup")
            merged[n] = unmerge(p, old)
    if PLIST.exists():
        subprocess.run(
            ["launchctl", "bootout", DOMAIN, str(PLIST)], capture_output=True
        )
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
            old = (backup / str(n)).read_bytes()
            if sha(old) != e["original"]:
                raise ValueError("backup hash mismatch")
            write(path, old, e["mode"])
    print("restored configuration; local index retained")


def install(binary):
    if any(
        os.environ.get(k)
        for k in ("MEMORY_USE_STATE_DIR", "MEMORY_USE_DIR", "MEMORY_USE_CONFIG_DIR")
    ):
        raise ValueError("use the default profile for LaunchAgent installation")
    if PLIST.exists() or BIN.exists() or MARKER.exists():
        raise ValueError("existing installation; rollback first")
    from fast_recall import private_dir

    private_dir()
    backup = PARENT / time.strftime("%Y%m%d-%H%M%S")
    backup.mkdir(mode=0o700, parents=True)
    files = list(configure_files(binary))
    links = [(CLI, ROOT / "scripts/memory_use.py")] + [
        (HOME / d / "memory-use", ROOT)
        for d in (".agents/skills", ".claude/skills", ".codex/skills")
    ]
    entries = snapshot(backup, files, links)
    print("backup", backup, flush=True)
    try:
        for n, (p, data, mode) in enumerate(files):
            if current(entries[n]) != entries[n]["original"]:
                raise RuntimeError("concurrent edit")
            write(p, data, mode)
            if p == PLIST:
                subprocess.run(
                    ["launchctl", "bootstrap", DOMAIN, str(PLIST)], check=True
                )
                for _ in range(100):
                    if exchange({"hook_event_name": "status"}).get("ready"):
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("daemon did not become ready")
        for n, (p, t) in enumerate(links, len(files)):
            if current(entries[n]) != entries[n]["original"]:
                raise RuntimeError("link changed")
            link(p, t)
    except BaseException:
        rollback(backup)
        raise
    print(
        "Review the new Codex memory-use-recall hooks with /hooks. No trust state was changed."
    )


if __name__ == "__main__":
    if sys.platform != "darwin":
        sys.exit("macOS installer only")
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    a = parser.add_mutually_exclusive_group(required=True)
    a.add_argument("--apply", type=Path)
    a.add_argument("--rollback", type=Path)
    opts = parser.parse_args()
    if opts.apply:
        install(opts.apply.resolve())
    else:
        rollback(opts.rollback)
