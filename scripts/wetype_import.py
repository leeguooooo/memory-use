"""Import finished WeType (微信输入法) AI 录音笔 recaps into the notes repo, one Markdown file per day.

WeType keeps each finished recording's server-made summary (HTML) and transcript in
~/Library/Application Support/WeType/VoiceRecorderSessions/recap-details/*.json. That format is
private to WeType and may change; anything we cannot read is skipped, never guessed.
Standard library only.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import recordings

DEFAULT_SOURCE = Path.home() / "Library" / "Application Support" / "WeType" / "VoiceRecorderSessions"
SECTION = recordings.SECTION
MARKER = "<!-- wetype:"
FINISHED_STATUS = 2

_BLOCK = {"p", "div", "li", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
          "header", "footer", "ul", "ol", "tr", "td", "th", "blockquote", "figure", "br", "table", "main"}
_SKIP = {"script", "style", "svg", "head", "button", "noscript", "template", "canvas"}
_VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "col", "embed", "param", "track"}


class _Text(HTMLParser):
    def __init__(self, heading_offset: int):
        super().__init__(convert_charrefs=True)
        self.shift = heading_offset   # not "offset": HTMLParser uses that name
        self.skip = 0
        self.buf: list[str] = []
        self.prefix = ""
        self.lines: list[str] = []
        self.h1: str | None = None
        self._in_h1 = False

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text:
            if self._in_h1 and self.h1 is None:
                self.h1 = text
            else:
                line = self.prefix + text
                if not self.lines or self.lines[-1] != line:
                    self.lines.append(line)
        self.prefix = ""

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            if tag not in _VOID:
                self.skip += 1
            return
        if self.skip:
            return
        if tag in _BLOCK:
            self._flush()
            m = re.fullmatch(r"h([1-6])", tag)
            if tag == "h1":
                self._in_h1 = True
            elif m:
                self.prefix = "#" * min(6, int(m.group(1)) + self.shift) + " "
            elif tag == "li":
                self.prefix = "- "

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in _BLOCK:
            self._flush()
            if tag == "h1":
                self._in_h1 = False

    def handle_data(self, data):
        if not self.skip:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush()


def html_to_markdown(html: str, heading_offset: int = 1) -> tuple[str | None, str]:
    """Readable text of a recap page: (its h1, Markdown body). Drawings, scripts and buttons are dropped."""
    p = _Text(heading_offset)
    p.feed(html or "")
    p.close()
    lines = [l for l in p.lines if _WORDS.search(l.lstrip("#- "))]   # drop arrows and other decoration
    out: list[str] = []
    for line in lines:
        if out and not (line.startswith("- ") and out[-1].startswith("- ")):
            out.append("")                     # blank line between blocks; list items stay together
        out.append(line)
    return p.h1, "\n".join(out).strip()


_WORDS = re.compile(r"[0-9A-Za-z\u3400-\u9fff\uf900-\ufaff]")


def _ms(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(int(value) / 1000).astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _start_from_name(stem: str) -> dt.datetime | None:
    """Some cache files are named base64("<start, epoch µs>-<UUID>"); the start is the recording time."""
    try:
        name = base64.urlsafe_b64decode(stem + "=" * (-len(stem) % 4)).decode("ascii")
    except (ValueError, UnicodeDecodeError):
        return None
    m = re.match(r"(\d{16})-[0-9A-Fa-f-]{36}$", name)
    return _ms(int(m.group(1)) // 1000) if m else None


PIN = re.compile(r"<!-- wetype:([0-9a-f]{12}) version=\S* at=(\S+) (start|summary) -->")


def pinned_times(section_dir: Path) -> dict[str, tuple[dt.datetime, str]]:
    """Times already written to day files, so a recap re-summarised later does not move to another day."""
    pins: dict[str, tuple[dt.datetime, str]] = {}
    for f in sorted(section_dir.rglob("*.md")) if section_dir.is_dir() else []:
        for m in PIN.finditer(f.read_text(encoding="utf-8", errors="ignore")):
            try:
                pins[m.group(1)] = (dt.datetime.fromisoformat(m.group(2)), m.group(3))
            except ValueError:
                continue
    return pins


def load_recordings(source: Path = DEFAULT_SOURCE, pins: dict | None = None,
                    starts: dict | None = None) -> tuple[list[dict], list[str]]:
    """Finished recaps, oldest first, plus reasons for files skipped.

    Time: the recording start when WeType kept it locally (local session, or a time-stamped cache name);
    otherwise when the summary was last saved, marked "summary" so it is never shown as the start time."""
    pins = pins or {}
    starts = {} if starts is None else starts   # id -> {"createdAt", "durationSec"}; updated in place
    for f in sorted((source / "local-sessions").glob("*.json")):
        s = _load(f)   # WeType deletes these once the summary is done, so remember them while they exist
        if s:
            for key in ("voiceID", "originalSessionID"):
                if s.get(key) and _ms(s.get("createdAt")):
                    starts[hashlib.sha256(str(s[key]).encode()).hexdigest()[:12]] = {
                        "createdAt": s["createdAt"], "durationSec": s.get("durationSec")}
    recs, skipped = [], []
    for f in sorted((source / "recap-details").glob("*.json")):
        d = _load(f)
        if d is None:
            skipped.append(f"{f.name}: unreadable")
            continue
        vid = str(d.get("voiceID") or d.get("contentVoiceID") or "")
        if not vid:
            skipped.append(f"{f.name}: no voiceID")
            continue
        if d.get("isFinal") is not True or d.get("sessionStatus") != FINISHED_STATUS:
            skipped.append(f"{f.name}: summary not finished yet")
            continue
        rid = hashlib.sha256(vid.encode()).hexdigest()[:12]
        session = starts.get(rid) or {}
        when, basis = _ms(session.get("createdAt")) or _start_from_name(f.stem), "start"
        if when is None:
            when, basis = _ms(d.get("updatedAt")), "summary"
        pin = pins.get(rid)
        if pin and (basis == "summary" or pin[1] == "start"):
            when, basis = pin
        if when is None:
            skipped.append(f"{f.name}: no usable time")
            continue
        h1, summary = html_to_markdown(d.get("html") or "")
        title = str(d.get("title") or h1 or "").strip().splitlines()[0:1]
        recs.append({
            "id": rid,
            "when": when,
            "basis": basis,
            "title": (title[0] if title else "") or "未命名录音",
            "summary": summary,
            "transcript": str(d.get("asrText") or "").strip(),
            "duration": session.get("durationSec"),
            "version": d.get("version"),
        })
    recs.sort(key=lambda r: (r["when"], r["id"]))
    return recs, skipped


def entries(recs: list[dict]) -> list[dict]:
    """Recaps as day-note entries (see recordings.render_day)."""
    out = []
    for r in recs:
        when = (f"{r['when']:%H:%M} 开始录音" if r["basis"] == "start"
                else f"录音时间未知，纪要生成于 {r['when']:%m-%d %H:%M}")
        at = r["when"].isoformat(timespec="seconds")
        out.append({
            "id": r["id"], "ready": True, "seconds": r["duration"],
            "source": "wetype", "when": r["when"], "basis": r["basis"], "title": r["title"],
            "marker": f"{MARKER}{r['id']} version={r['version']} at={at} {r['basis']} -->",
            "meta": " · ".join(x for x in (when, recordings.duration(r["duration"]), "来源：微信输入法 AI 录音笔") if x),
            "body": r["summary"] or "（没有可读的纪要文字）",
            "transcript": r["transcript"],
        })
    return out
