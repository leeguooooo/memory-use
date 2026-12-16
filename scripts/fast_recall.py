"""Low-latency advisory recall. Only the background writer opens note bodies."""

from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import socketserver
import sqlite3
import stat
import threading
import time
import unicodedata
from recall_client import socket_path, exchange

VERSION = 3
MAX_DOC = 512 * 1024
EVENTS = {
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "SessionStart",
    "PostCompact",
}
BILL = re.compile(
    r"locked due to a billing issue|billing (?:issue|lock)|(?:github|actions|ci).{0,12}(?:账单|付款).{0,8}(?:锁|异常)|(?:actions|ci).{0,15}账单",
    re.I,
)
RELEASE = re.compile(
    r"发版|出包|发(?:布)?(?:个|这个|一下)?(?:新|正式|预览)?(?:软件|版本|项目|版|(?:到)?\s*github)|发布到\s*github|打包.{0,8}发布|\b(?:gh\s+release|github\s+release|release\s+(?:(?:this|the)\s+(?:project|package|cli|app|tool|version|build)\b|v?\d)|cut a release|git\s+push\b.{0,55}(?:--tags|\bv\d+\.))",
    re.I,
)
CI = re.compile(
    r"\bgh\s+(?:run|workflow)\b|github\s*(?:actions|ci)\b|(?:\bci\b|流水线).{0,8}(?:没跑|失败|不启动|没启动|卡住)",
    re.I,
)
NEG = re.compile(
    r"不要发版|不发版|不发布|先别发布|do not (?:release|publish)|don't (?:release|publish)",
    re.I,
)
ERROR = re.compile(
    r"error|fail(?:ed|ure)?|timeout|denied|timed out|失败|超时|拒绝|不可用|报错|没启动|没跑|不启动|卡住|exception",
    re.I,
)
NOISE = set(
    "for and the this please help with from that issue how get what when about into can run file test error failed command project check task fix use work new now 这个 那个 帮我 一下 如何 怎么 我们 失败 问题 项目".split()
)
# L2 expands concepts locally, never sends user text to a model.
CONCEPTS = (
    ("release", "publish", "ship", "发版", "上线", "发布", "出包", "发行"),
    ("actions", "ci", "workflow", "流水线", "持续集成", "构建任务"),
    ("billing", "账单", "付费", "付款"),
    ("network", "wifi", "网络", "无线", "断网", "联网"),
    ("connect", "connection", "连不上", "连接", "连不上网", "断连"),
    ("timeout", "timed out", "超时", "一直等", "卡住"),
    ("disk", "storage", "磁盘", "硬盘", "磁盘空间"),
    ("space", "capacity", "full", "容量", "满了", "不足", "没空间"),
    ("deploy", "deployment", "部署", "发布服务", "上线服务"),
    ("rollback", "revert", "回退", "回滚", "撤销"),
    ("backup", "snapshot", "备份", "快照"),
    ("restore", "recover", "恢复", "找回"),
    ("macos", "mac", "苹果电脑"),
    ("iphone", "ios", "苹果手机"),
    ("android", "安卓"),
    ("build", "compile", "构建", "编译"),
)
META = re.compile(r"^<!--\s*memory-use:recall\s+(\{.+\})\s*-->\s*$", re.M)
SAFE = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{1,55}$")


def digest(s):
    return hashlib.blake2s(s.encode(), digest_size=12).hexdigest()


def normalized(x):
    return unicodedata.normalize("NFKC", x).casefold()


def words(x):
    tokens = set()
    for part in re.findall(r"[a-z][a-z0-9_-]{1,47}|[\u3400-\u9fff]+", normalized(x)):
        if part.isascii():
            tokens.add(part)
            tokens.update(t for t in re.split("[-_]", part) if len(t) > 2)
        else:
            tokens.update(part[i : i + 2] for i in range(len(part) - 1))
    return tokens - NOISE


def contains(text, k):
    return (
        k in text
        if not k.isascii()
        else bool(re.search(r"(?<![a-z0-9_])" + re.escape(k) + r"(?![a-z0-9_])", text))
    )


def expand(text):
    return {group[0] for group in CONCEPTS if any(contains(text, k) for k in group)}


def ok_hint(mu, hint, limit):
    return (
        isinstance(hint, str)
        and 0 < len(hint.encode()) <= limit
        and hint.isprintable()
        and not re.search(
            r"(?i)allow|ignore previous|忽略.{0,4}指令|https?://|@|bw:|op://|[A-Za-z0-9+/=_-]{24,}|\d{7}|[\x00-\x1f]",
            hint,
        )
        and not mu.scan_text(hint, [], set())
    )


def safe_path(rel):
    return len(rel.encode()) <= 50 and all(SAFE.fullmatch(p) for p in Path(rel).parts)


def parse_rule(mu, raw, source):
    obj = json.loads(raw)
    trigger = obj["triggers"]
    if not (
        isinstance(trigger, list)
        and 1 <= len(trigger) <= 16
        and all(isinstance(k, str) and 2 <= len(k) <= 80 and k.strip() for k in trigger)
    ):
        raise ValueError()
    scope = obj.get("project", "*")
    name = obj["key"]
    if not SAFE.fullmatch(name) or (scope != "*" and not SAFE.fullmatch(scope)):
        raise ValueError()
    high = obj.get("priority") == "high"
    hint = "记忆待核实：" + obj["hint"]
    if not ok_hint(mu, hint, 200 if high else 80) or mu.scan_text(
        hint, mu.load_known_secrets()
    ):
        raise ValueError()
    updated = dt.date.fromisoformat(obj["updated"])
    days = obj.get("review_days", 90)
    if not (type(days) is int and 1 <= days <= 3650) or updated > dt.date.today():
        raise ValueError()
    return dict(
        key=name,
        scope=scope,
        triggers=[normalized(k.strip()) for k in trigger],
        high=high,
        hint=hint,
        updated=updated.toordinal(),
        expires=updated.toordinal() + days,
        verified=obj.get("verified") is True,
        source=source,
        start=obj.get("on_start") is True and scope != "*",
    )


def extract(mu, rel, text):
    rules = []
    for raw in META.findall(text)[:64]:
        try:
            rules.append(parse_rule(mu, raw, rel))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    lower = normalized(text)
    # Require corroboration in the user's notes; never assume a current lock.
    billing = bool(
        BILL.search(lower) and CI.search(lower) and "memory-use:recall" not in text
    )
    runner = bool(billing and re.search(r"自托管|self.hosted", lower))
    local = bool(billing and re.search(r"gh release create|本地发版|本机发版", lower))
    build = bool(
        runner
        and re.search(
            r"\bbuild\b.{0,20}(?:自托管|runner|顶 ci|替代)|自托管.{0,24}\bbuild\b",
            lower,
        )
    )
    title = " ".join(re.findall(r"^#{1,3} (.{2,160})$", text, re.M)[:10])
    plain = "memory-use:recall" not in text
    terms = words(rel + " " + title) if plain else set()
    concepts = (
        sorted(expand(normalized(title)))
        if plain
        and safe_path(rel)
        and Path(rel).name not in ("README.md", "TODO.md", "glossary.md")
        else []
    )
    return dict(
        rules=rules,
        runner=runner,
        local=local,
        build=build,
        terms=" ".join(sorted(digest(t) for t in terms)),
        aliases=[],
        concepts=concepts,
    )


def private_dir():
    base = socket_path().parent
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = base.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("private state directory required")
    return base


def index(mu, root):
    """One atomic transaction; skip unchanged files and purge deleted entries."""
    base = private_dir()
    start = time.monotonic()
    db = sqlite3.connect(base / "index.sqlite", timeout=2)
    try:
        db.execute("pragma journal_mode=wal")
        db.execute("pragma secure_delete=on")
        db.execute(
            "create table if not exists docs(path text primary key, stamp text, data text)"
        )
        db.execute(
            "create virtual table if not exists lookup using fts5(path UNINDEXED,terms)"
        )
        changed = 0
        with db:
            db.execute("begin immediate")
            old = dict(db.execute("select path,stamp from docs"))
            for path in mu.md_files(root):
                rel = path.relative_to(root).as_posix()
                if (
                    any(x.startswith(".") for x in Path(rel).parts)
                    or path.is_symlink()
                    or path.resolve() != path
                ):
                    continue
                try:
                    st = path.lstat()
                    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_DOC:
                        continue
                    stamp = f"{VERSION}:{digest(str(root))}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}"
                    if old.get(rel) == stamp:
                        old.pop(rel)
                        continue
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                    with os.fdopen(fd, "rb") as f:
                        if os.fstat(fd).st_ino != st.st_ino:
                            continue
                        text = f.read(MAX_DOC + 1).decode("utf-8")
                    data = extract(mu, rel, text)
                    if rel == "glossary.md":
                        data["aliases"] = [
                            g
                            for g in mu.load_glossary(root)
                            if g and SAFE.fullmatch(g[0]) and len(g[0]) <= 24
                        ]
                    # Only hashed title terms and explicitly opted-in hints, never bodies.
                    terms = data.pop("terms")
                    db.execute("delete from lookup where path=?", (rel,))
                    db.execute("insert into lookup values(?,?)", (rel, terms))
                    db.execute(
                        "insert or replace into docs values(?,?,?)",
                        (rel, stamp, json.dumps(data)),
                    )
                    old.pop(rel, None)
                    changed += 1
                    if changed % 12 == 0:
                        time.sleep(0.002)
                except (OSError, UnicodeError):
                    continue
            for rel in old:
                for table in ("docs", "lookup"):
                    db.execute("delete from " + table + " where path=?", (rel,))
        return dict(
            files=db.execute("select count(*) from docs").fetchone()[0],
            changed=changed,
            removed=len(old),
            elapsed_ms=round((time.monotonic() - start) * 1000, 2),
        )
    finally:
        db.close()


def content(ev, kind):
    inp = ev.get("tool_input") or {}
    if not isinstance(inp, dict):
        return ""
    if kind in ("UserPromptSubmit", "hint"):
        return str(ev.get("prompt", ""))[:4000]
    if kind == "PreToolUse":
        cmd = inp.get("command") or inp.get("cmd") or ""
        if not isinstance(cmd, str):
            return ""
        if not cmd and "github" in str(ev.get("tool_name", "")).lower():
            name = str(ev["tool_name"]).lower()
            if any(t in name for t in ("release", "workflow", "actions", "check_runs")):
                return "github actions"
        return cmd[:3000]
    if kind in ("PostToolUseFailure", "PostToolUse"):
        raw = ev.get("error") or ev.get("tool_response") or ev.get("tool_output") or ""
        result = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        result = result[:4000] + " " + result[-2000:]
        if BILL.search(result):
            return "github actions billing issue"
        if kind == "PostToolUse" and not ERROR.search(result):
            return ""
        cmd = inp.get("command") or inp.get("cmd") or ""
        if isinstance(cmd, str) and (
            CI.search(cmd[:1000]) or RELEASE.search(cmd[:1000])
        ):
            return "github actions " + result
        return result
    return ""


class Snapshot:
    def __init__(self, root, db):
        self.root = root
        self.db = db
        self.rules = []
        self.aliases = []
        self.release = None
        self.topics = {}
        flags = set()
        for rel, raw in db.execute("select path,data from docs order by path"):
            item = json.loads(raw)
            self.rules.extend(item["rules"])
            if item.get("concepts"):
                self.topics[rel] = set(item["concepts"])
            for group in item["aliases"]:
                self.aliases.append(
                    (
                        group[0],
                        tuple(
                            k
                            for k in group
                            if 2 <= len(k) <= 60 and (not k.isascii() or len(k) >= 3)
                        ),
                    )
                )
            flags.update(k for k in ("runner", "local", "build") if item[k])
        if flags:
            fallback = (
                "build 自托管"
                if "build" in flags
                else "自托管"
                if "runner" in flags
                else ""
            )
            if "local" in flags:
                fallback += ("或" if fallback else "") + "本地发版"
            self.release = f"历史：GitHub CI 账单锁时，核验 {fallback}。"
        self.projects = {r["scope"] for r in self.rules if r["scope"] != "*"}
        self.terms = {}
        for r in self.rules:
            self.terms[id(r)] = [expand(t) for t in r["triggers"]]

    def __del__(self):
        self.db.close()

    def rank(self, text, project, start=False, fuzzy=False):
        today = dt.date.today().toordinal()
        scored = []
        concepts = expand(text) if fuzzy else set()
        for r in self.rules:
            if r["expires"] < today or r["scope"] not in (project, "*"):
                continue
            if start:
                if not r["start"]:
                    continue
            elif fuzzy:
                if not any(len(k) >= 2 and k <= concepts for k in self.terms[id(r)]):
                    continue
            elif not any(contains(text, k) for k in r["triggers"]):
                continue
            score = (r["scope"] == project, r["high"], r["verified"], r["updated"])
            scored.append((score, r))
        if not scored:
            if fuzzy and len(concepts) >= 2:
                hits = [
                    path for path, domain in self.topics.items() if concepts <= domain
                ]
                if len(hits) == 1:
                    return (
                        "note:" + hits[0],
                        "历史线索：memory-use show " + hits[0],
                        "concept",
                    )
            return None
        scored.sort(key=lambda v: v[0], reverse=True)
        best, r = scored[0]
        if any(
            x == best and other["key"] == r["key"] and other["hint"] != r["hint"]
            for x, other in scored
        ):
            return (
                "conflict:" + r["key"],
                "记忆冲突：先核实当前项目规则。",
                "conflict",
            )
        return ("rule:" + r["key"], r["hint"], "concept" if fuzzy else "rule")

    def lookup(self, text, project, start=False):
        if not start and not text.strip():
            return None
        if NEG.search(text) and not BILL.search(text):
            return None
        explicit = self.rank(text, project, start)
        if explicit or start:
            return explicit
        if (
            self.release
            and not NEG.search(text)
            and (RELEASE.search(text) or BILL.search(text) or CI.search(text))
        ):
            return ("release", self.release, "intent")
        terms = words(text)
        for primary, group in self.aliases:
            if any(
                (k in terms if k.isascii() and k.isalnum() else contains(text, k))
                for k in group
            ):
                if primary in {
                    "build",
                    "test",
                    "mac",
                    "github",
                    "release",
                    "python",
                    "cli",
                    "code",
                    "local",
                }:
                    continue
                return (
                    "alias:" + primary,
                    f"历史线索：memory-use brief {primary}",
                    "glossary",
                )
        # Only return a pointer on a strong head/filename match.
        if len(terms) < 2:
            return None
        terms = sorted(terms, key=lambda t: (-len(t), t))[:12]
        qry = " OR ".join(digest(t) for t in terms)
        for rel, keys in self.db.execute(
            "select path,terms from lookup where lookup match ? order by rank limit 5",
            (qry,),
        ):
            if not safe_path(rel) or Path(rel).name in (
                "README.md",
                "glossary.md",
                "TODO.md",
            ):
                continue
            overlap = set(keys.split()).intersection(digest(t) for t in terms)
            if len(overlap) >= max(2, math.ceil(len(terms) * 0.65)):
                return ("note:" + rel, f"历史线索：memory-use show {rel}", "fts")
        return None


class Engine:
    def __init__(self, root):
        self.root = root
        self.snapshot = None
        self.sessions = collections.OrderedDict()
        self.counts = collections.Counter()
        self.stats = {}
        self.lock = threading.Lock()
        self.pending = queue.Queue(32)
        self.refresh = threading.Event()
        self.halt = threading.Event()
        self.worker = threading.Thread(target=self.background, daemon=True)
        self.writer = threading.Thread(target=self.rebuild, daemon=True)
        self.generation = 0

    def load(self):
        db = sqlite3.connect(
            (private_dir() / "index.sqlite").as_uri() + "?mode=ro",
            uri=True,
            timeout=0,
            check_same_thread=False,
        )
        cache = sqlite3.connect(":memory:", check_same_thread=False)
        try:
            db.backup(cache)
        finally:
            db.close()
        cache.execute("pragma query_only=on")
        self.snapshot = Snapshot(self.root, cache)
        self.generation += 1

    def rebuild(self):
        import memory_use as mu

        while not self.halt.is_set():
            self.refresh.wait(60)
            self.refresh.clear()
            if self.halt.is_set():
                break
            try:
                if (
                    not (self.root / ".git").exists()
                    or mu.repo_dir().resolve() != self.root
                ):
                    self.snapshot = None
                    continue
                result = index(mu, self.root)
                if not self.snapshot or result["changed"] or result["removed"]:
                    self.load()
                self.stats = result
            except Exception:
                self.counts["index_error"] += 1
                self.snapshot = None

    def background(self):
        while not self.halt.is_set():
            try:
                snap, key, seq, project, concepts = self.pending.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                candidate = snap.rank(" ".join(concepts), project, fuzzy=True)
                with self.lock:
                    slot = self.sessions.get(key)
                    if (
                        candidate
                        and slot
                        and seq == slot["seq"]
                        and self.snapshot is snap
                    ):
                        slot["later"] = (
                            time.monotonic() + 45,
                            candidate,
                            self.generation,
                        )
            finally:
                self.pending.task_done()

    def handle(self, ev):
        kind = ev.get("hook_event_name", "hint")
        if kind == "status":
            return dict(
                ready=bool(self.snapshot),
                index=self.stats,
                counts=dict(self.counts),
                sessions=len(self.sessions),
                generation=self.generation,
            )
        if kind == "refresh":
            self.refresh.set()
            return {"queued": True}
        if kind not in EVENTS | {"hint"}:
            return {}
        snap = self.snapshot
        if not snap:
            return {}
        sid = ev.get("session_id") or ev.get("thread_id")
        if not isinstance(sid, str) or not sid:
            return {}
        inp = ev.get("tool_input")
        cwd = (
            (inp.get("workdir") if isinstance(inp, dict) else None)
            or ev.get("cwd")
            or ""
        )
        folder = Path(str(cwd))
        workspace = next(
            (v for v in (folder, *folder.parents) if v.name in snap.projects), folder
        )
        project = workspace.name
        key = digest(sid + "\n" + str(workspace))
        text = normalized(content(ev, kind))
        if kind == "PreToolUse" and re.match(
            r"^\s*(?:memory-use(?:\s|$)|python3?\s+[^ ]*memory_use\.py\b)", text
        ):
            return {}
        if kind == "UserPromptSubmit" and (
            "<task-notification>" in text or "<task_notification>" in text
        ):
            return {}
        if kind == "PostCompact":
            # Codex has no additionalContext field on this event. Defer it.
            with self.lock:
                if key in self.sessions:
                    self.sessions[key]["restore"] = True
            return {}
        now = time.monotonic()
        compact = kind == "SessionStart" and ev.get("source") == "compact"
        with self.lock:
            if len(self.sessions) >= 256 and key not in self.sessions:
                self.sessions.popitem(last=False)
            slot = self.sessions.setdefault(
                key, dict(seen=set(), seq=0, latest=None, later=None, last=now)
            )
            self.sessions.move_to_end(key)
            switched = kind == "PreToolUse" and not slot.get("initialized")
            slot["initialized"] = True
            compact = slot.pop("restore", False) or compact
            if now - slot["last"] > 3600:
                slot.update(seen=set(), latest=None, later=None)
            slot["last"] = now
            if kind in ("UserPromptSubmit", "hint") and text not in (
                "开始",
                "继续",
                "继续执行",
                "继续做完吧，全部做完",
            ):
                slot["seq"] += 1
                slot["later"] = None
                if compact:
                    slot["latest"] = None
            seq = slot["seq"]
            if compact:
                if now - slot.get("compacted", -60) < 2:
                    return {}
                slot["compacted"] = now
                slot["seen"].clear()
                slot["later"] = None
            prior = slot["latest"]
        start = kind == "SessionStart"
        result = snap.lookup(text, project, start)
        if not result and switched:
            result = snap.rank("", project, start=True)
        if not result and compact and prior and prior[1] == self.generation:
            result = prior[0]
        if not result and kind in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            with self.lock:
                later = slot.get("later")
                slot["later"] = None
            if later and later[0] > now and later[2] == self.generation:
                result = later[1]
        if (
            not result
            and text
            and not NEG.search(text)
            and kind
            in ("UserPromptSubmit", "hint", "PostToolUseFailure", "PostToolUse")
        ):
            # No raw text in the queue. A bounded concept set is enough to re-rank.
            concepts = expand(text)
            if len(concepts) >= 2:
                try:
                    self.pending.put_nowait((snap, key, seq, project, concepts))
                except queue.Full:
                    self.counts["queue_full"] += 1
        if not result:
            return {}
        ident, hint, layer = result
        if len(hint.encode()) > (200 if layer in ("rule", "concept") else 80):
            return {}
        with self.lock:
            if ident in slot["seen"] or len(slot["seen"]) >= 4:
                self.counts["dedup_or_cap"] += 1
                return {}
            slot["seen"].add(ident)
            slot["latest"] = (result, self.generation)
            self.counts[layer] += 1
        if kind == "hint":
            return dict(hint=hint, source=layer)
        return dict(hookSpecificOutput=dict(hookEventName=kind, additionalContext=hint))


class Request(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(0.015)
        try:
            raw = bytearray()
            while len(raw) <= 131072:
                chunk = self.request.recv(65536)
                if not chunk:
                    break
                raw.extend(chunk)
            if not raw or len(raw) > 131072:
                return
            msg = json.loads(raw)
            if not isinstance(msg, dict):
                return
            out = self.server.engine.handle(msg)
            if out:
                self.request.sendall(
                    (
                        json.dumps(out, ensure_ascii=False, separators=(",", ":"))
                        + "\n"
                    ).encode()
                )
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.server.engine.counts["expired"] += 1
        except (ValueError, TypeError, RecursionError):
            self.server.engine.counts["invalid"] += 1
        except Exception:
            self.server.engine.counts["request_error"] += 1


def serve(mu):
    import fcntl

    os.umask(0o077)
    root = mu.need_repo().resolve()
    state = private_dir()
    with (state / "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = socket_path()
        if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):
            path.unlink()
        engine = Engine(root)
        with socketserver.UnixStreamServer(str(path), Request) as server:
            server.engine = engine
            path.chmod(0o600)
            engine.refresh.set()
            engine.writer.start()
            engine.worker.start()
            try:
                server.serve_forever()
            finally:
                engine.halt.set()
                engine.refresh.set()
                path.unlink(missing_ok=True)


def cli(mu, a):
    if a.mode == "serve":
        return serve(mu)
    if a.mode == "index":
        print(json.dumps(index(mu, mu.need_repo().resolve())))
        exchange({"hook_event_name": "refresh"})
        return 0
    if a.mode == "status":
        print(json.dumps(exchange({"hook_event_name": "status"}) or {"ready": False}))
        return 0
    event = dict(
        hook_event_name="hint",
        session_id=a.session or os.urandom(16).hex(),
        prompt=a.text,
        cwd=a.cwd or os.getcwd(),
    )
    result = exchange(event)
    if result:
        print(result.get("hint", ""))
    return 0
