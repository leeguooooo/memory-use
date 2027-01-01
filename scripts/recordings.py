"""Day notes for recordings: recordings/<year>/<date>.md, one per day, shared by every source.

Sources: WeType (微信输入法) AI 录音笔 recaps (wetype_import) and memory-use voice recordings (voice/vm.py
writes one JSON per recording plus a task table). Every write renders the whole day from all sources, so
two importers never overwrite each other. Standard library only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from pathlib import Path

SECTION = "recordings"
SOURCE_NAMES = {"wetype": "微信输入法 AI 录音笔", "voice": "录音"}
STAMP = re.compile(r"\n<!-- memory-use import sha256=([0-9a-f]{64}) -->\n?\Z")
MARK = re.compile(r"<!-- (?:wetype|voice):([0-9a-f]{12}) ")
WEEKDAYS = "一二三四五六日"


def stamped(text: str) -> str:
    return text + f"\n<!-- memory-use import sha256={hashlib.sha256(text.encode()).hexdigest()} -->\n"


def edited_by_hand(existing: str) -> bool:
    """True when a file we wrote was changed afterwards (or was never ours), so it must not be overwritten."""
    m = STAMP.search(existing)
    return not m or hashlib.sha256(existing[:m.start()].encode()).hexdigest() != m.group(1)


def day_path(day: dt.date, section: str = SECTION) -> str:
    return f"{section}/{day:%Y}/{day.isoformat()}.md"


def duration(sec) -> str:
    try:
        sec = int(sec)
    except (TypeError, ValueError):
        return ""
    if sec < 60:
        return f"{max(1, sec)} 秒"
    return f"{sec // 3600} 小时 {sec % 3600 // 60} 分" if sec >= 3600 else f"{round(sec / 60)} 分钟"


def clock(e: dict) -> str:
    return f"{e['when']:%H:%M}" if e["basis"] == "start" else f"约 {e['when']:%H:%M}"


def render_day(day: dt.date, entries: list[dict], transcript: bool = False, tail: list[str] | None = None) -> str:
    """entries: when, basis, title, marker, meta, body, transcript, source."""
    entries = sorted(entries, key=lambda e: (e["when"], e["marker"]))
    sources = [s for s in SOURCE_NAMES if any(e["source"] == s for e in entries)]
    status = "和".join(SOURCE_NAMES[s] for s in sources) + "自动导入"
    lines = [f"# {day.isoformat()}（{day.month}月{day.day}日 周{WEEKDAYS[day.weekday()]}）录音", "",
             f"> 更新：{day.isoformat()} · 状态：{status} · 复核：不复核", "", "**要点**"]
    lines += [f"- {clock(e)} {e['title']}" for e in entries]
    for e in entries:
        lines += ["", f"## {clock(e)} {e['title']}", "", e["marker"], f"_{e['meta']}_", "", e["body"]]
        if transcript and e["transcript"]:
            lines += ["", "<details><summary>原文转写</summary>", "", e["transcript"], "", "</details>"]
    if tail:
        lines += [""] + tail
    return "\n".join(lines).rstrip() + "\n"


def without(text: str, ids: set[str]) -> str | None:
    """A day file without these recordings; None when nothing but our own frame would be left. What the user wrote
    into it stays, and so does the mark that says whether they did."""
    ours = not edited_by_hand(text)
    body = STAMP.sub("", text) if ours else text
    head, *parts = re.split(r"(?m)^(?=## )", body)
    gone = [p for p in parts if (m := MARK.search(p)) and m.group(1) in ids]
    if not gone:
        return text
    kept = [p for p in parts if p not in gone]
    if ours and not any(MARK.search(p) for p in kept):
        return None
    lines = head.split("\n")
    for p in gone:
        entry = "- " + p.split("\n", 1)[0][3:]
        if entry in lines:
            lines.remove(entry)
    out = ("\n".join(lines) + "".join(kept)).rstrip() + "\n"
    return stamped(out) if ours else out


def for_programs(e: dict, skipped: set[str], notes: dict[str, str]) -> dict:
    """One recording as JSON. Nothing is guessed: no source tells the place, and without a kept start only the time of
    the summary is known (exact: false)."""
    text = e["body"]
    return {
        "id": e["id"], "title": e["title"],
        "version": hashlib.sha256(f"{e['title']}\n{text}".encode()).hexdigest()[:12],
        "at": e["when"].isoformat(timespec="seconds"), "exact": e["basis"] == "start",
        "seconds": e.get("seconds"), "place": None,
        "source": {"kind": "recording", "app": e["source"], "name": SOURCE_NAMES[e["source"]], "made": "ai", "from": "transcript"},
        "text": text, "people": e.get("people", []), "tasks": e.get("tasks", []), "decisions": e.get("decisions", []),
        "note": notes.get(e["id"]), "skipped": e["id"] in skipped,
    }


def in_notes(root: Path) -> dict[str, str]:
    """id -> the day file that has it, relative to the notes."""
    found = {}
    for f in sorted((root / SECTION).rglob("*.md")) if (root / SECTION).is_dir() else []:
        for m in MARK.finditer(f.read_text(encoding="utf-8", errors="ignore")):
            found[m.group(1)] = f.relative_to(root).as_posix()
    return found


# ---------------------------------------------------------------- voice recordings


def voice_entries(out_dir: Path) -> tuple[list[dict], list[str]]:
    """Entries for recordings processed by voice/vm.py (data/out/*.json)."""
    entries, skipped = [], []
    for f in sorted(out_dir.glob("*.json")) if out_dir.is_dir() else []:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            when = dt.datetime.fromisoformat(rec["started"])
        except (OSError, ValueError, KeyError, TypeError):
            skipped.append(f"{f.name}: unreadable voice recording")
            continue
        m = rec.get("memory") or {}
        who = "、".join(s["name"] for s in rec.get("speakers", [])) or "（没有识别到说话人）"
        rid = hashlib.sha256(f"{f.name}".encode()).hexdigest()[:12]
        body: list[str] = []
        if m:
            body.append(m.get("summary", "").strip())
            if m.get("people"):
                body += ["", "**谁说了什么**", ""] + [f"- {p['name']}：{p['note']}" for p in m["people"]]
            if m.get("tasks"):
                body += ["", "**任务**", ""]
                for t in m["tasks"]:
                    state = {"open": "待办", "done": "已完成", "cancelled": "取消"}.get(t.get("status"), "待办")
                    due = f"（{t['due']} 前）" if t.get("due") else ""
                    tid = f"#{t['id']} " if t.get("id") is not None else ""
                    body.append(f"- [{'x' if t.get('status') == 'done' else ' '}] {tid}{t.get('owner') or '?'}："
                                f"{t['text']}{due} · {state}")
            if m.get("decisions"):
                body += ["", "**决定**", ""] + [f"- {d}" for d in m["decisions"]]
        else:
            body.append("（还没整理：运行 memory-use voice process 时没能完成抽取）")
        entries.append({
            "id": rid, "ready": bool(m), "seconds": rec.get("duration"),
            "people": [s["name"] for s in rec.get("speakers", [])],
            "tasks": [{k: t.get(k) for k in ("id", "text", "owner", "due", "status")} for t in m.get("tasks") or []],
            "decisions": list(m.get("decisions") or []),
            "source": "voice", "when": when, "basis": "start",
            "title": (m.get("title") or f"和{who}的对话").strip(),
            "marker": f"<!-- voice:{rid} at={when.isoformat(timespec='seconds')} start -->",
            "meta": " · ".join(x for x in (f"{when:%H:%M} 开始录音", duration(rec.get("duration")), who,
                                           "来源：录音") if x),
            "body": "\n".join(body).strip(),
            "transcript": "\n".join(f"- {t['speaker']}：{t['text']}" for t in rec.get("turns", [])),
        })
    return entries, skipped


def open_tasks(db: Path, day: dt.date) -> list[str]:
    """Tasks still open at the end of that day, from voice/vm.py's task table (read-only)."""
    if not db.is_file():
        return []
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time()).astimezone()
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = con.execute("select id, owner, text, due, history from tasks order by due is null, due, id").fetchall()
        con.close()
    except sqlite3.Error:
        return []
    out = []
    for tid, owner, text, due, hist in rows:
        try:
            seen = [h for h in json.loads(hist) if dt.datetime.fromisoformat(h["at"]) < end]
        except (ValueError, KeyError, TypeError):
            continue
        if seen and seen[-1].get("status") == "open":
            out.append(f"- [ ] #{tid} {owner or '?'}：{text}" + (f"（{due} 前）" if due else ""))
    return out


def plan(entries: list[dict], since: dt.date | None = None, transcript: bool = False,
         tasks_db: Path | None = None, section: str = SECTION) -> dict[str, str]:
    """relative path -> full stamped file text, one per day that has recordings."""
    days: dict[dt.date, list[dict]] = {}
    for e in entries:
        day = e["when"].date()
        if since is None or day >= since:
            days.setdefault(day, []).append(e)
    out = {}
    for day, items in sorted(days.items()):
        tail = None
        if tasks_db and any(e["source"] == "voice" for e in items):
            todo = open_tasks(tasks_db, day)
            tail = ["## 到这天还没完成的事", ""] + (todo or ["- 没有"])
        out[day_path(day, section)] = stamped(render_day(day, items, transcript, tail))
    return out
