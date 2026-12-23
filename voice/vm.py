#!/usr/bin/env python3
"""memory-use voice: who said what in a recording, matched to a persistent voiceprint library.

Run through `memory-use voice …`, which uses the venv made by `memory-use voice setup`.

  vm.py fetch-models                 download the models (about 260 MB) into $VM_HOME/models
  vm.py enroll <name> <audio>...     add voice samples for a person
  vm.py process <audio> [--start T]  diarize + identify + transcribe + extract -> $VM_HOME/out/<start>.json
  vm.py extract <out/x.json>         (re)run the LLM step: title, summary, people, tasks, decisions
  vm.py label <speaker> <name>       name an unknown speaker (voiceprints, tasks and old recordings follow)
  vm.py people | tasks               list people / open tasks

Voiceprints are biometric data: they stay in $VM_HOME/voices.db (mode 600), never in git or a prompt.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import sherpa_onnx
import soundfile as sf

HOME = Path(os.environ.get("VM_HOME", Path.home() / ".local/share/memory-use/voice"))
MODELS = Path(os.environ.get("VM_MODELS", HOME / "models"))
DB = Path(os.environ.get("VM_DB", HOME / "voices.db"))
OUT = Path(os.environ.get("VM_OUT", HOME / "out"))
SR = 16000
EMB_MODEL = MODELS / "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
SEG_MODEL = MODELS / "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
SV_DIR = MODELS / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
CLUSTER_THRESHOLD = float(os.environ.get("VM_CLUSTER_THRESHOLD", "0.5"))
MATCH_THRESHOLD = float(os.environ.get("VM_MATCH_THRESHOLD", "0.65"))   # cosine: same person if at least this
AUTO_ADD = float(os.environ.get("VM_AUTO_ADD", "0.75"))   # only this sure a match may extend that person's prints
MIN_SEG = 0.5
MIN_ID_SEG = 1.5   # shorter segments give unreliable voiceprints
MARGIN = 0.05      # a segment is named only if it clearly beats the runner-up


def load(path: str) -> np.ndarray:
    """Any audio file as 16 kHz mono float32; non-WAV or other rates go through ffmpeg."""
    try:
        a, sr = sf.read(path, dtype="float32", always_2d=True)
        if sr == SR:
            return a.mean(axis=1)
    except (RuntimeError, sf.LibsndfileError):
        pass
    try:
        raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                             capture_output=True, check=True).stdout
    except FileNotFoundError:
        raise SystemExit(f"{path}: not 16 kHz WAV and ffmpeg is not installed (brew install ffmpeg)")
    except subprocess.CalledProcessError as e:
        raise SystemExit(f"{path}: ffmpeg could not read it: {e.stderr.decode(errors='replace')[:300]}")
    return np.frombuffer(raw, dtype=np.float32).copy()


MODEL_URLS = {   # sherpa-onnx releases (Apache-2.0); 3D-Speaker CAM++ is trained for Mandarin
    "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx":
        "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
    "sherpa-onnx-pyannote-segmentation-3-0": "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17":
        "asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
}


def cmd_fetch_models(_a):
    import tarfile
    import tempfile
    import urllib.request
    MODELS.mkdir(parents=True, exist_ok=True)
    for name, rel in MODEL_URLS.items():
        if (MODELS / name).exists():
            print(f"have {name}")
            continue
        url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/" + rel
        print(f"downloading {url}", flush=True)
        with tempfile.NamedTemporaryFile(dir=MODELS, delete=False) as tmp:
            with urllib.request.urlopen(url, timeout=60) as r:
                while chunk := r.read(1 << 20):
                    tmp.write(chunk)
        if rel.endswith(".tar.bz2"):
            with tarfile.open(tmp.name) as t:
                t.extractall(MODELS, filter="data")
            os.unlink(tmp.name)
        else:
            os.replace(tmp.name, MODELS / name)
    print(f"models ready in {MODELS}")


_extractor = None


def embed(samples: np.ndarray) -> np.ndarray:
    global _extractor
    if _extractor is None:
        _extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(EMB_MODEL), num_threads=4))
    s = _extractor.create_stream()
    s.accept_waveform(SR, samples)
    s.input_finished()
    v = np.array(_extractor.compute(s), dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def db() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.executescript("""
    create table if not exists people(id integer primary key, name text unique, known integer not null default 1,
                                      created text not null);
    create table if not exists tasks(id integer primary key, text text not null, owner text, requested_by text,
                                     due text, status text not null default 'open', created text not null,
                                     updated text not null, source text, history text not null default '[]');
    create table if not exists counters(name text primary key, value integer not null);
    create table if not exists voiceprints(id integer primary key, person_id integer not null references people(id),
                                           emb blob not null, seconds real, source text, created text not null);
    """)
    os.chmod(DB, 0o600)
    return c


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def add_print(c, person_id: int, v: np.ndarray, seconds: float, source: str):
    c.execute("insert into voiceprints(person_id, emb, seconds, source, created) values (?,?,?,?,?)",
              (person_id, v.astype(np.float32).tobytes(), seconds, source, now()))


def new_unknown(c) -> str:
    """未知说话人#N, never reused: tasks and notes keep pointing at the same voice after others are named."""
    c.execute("insert into counters(name, value) values ('unknown', 1) "
              "on conflict(name) do update set value = value + 1")
    n = c.execute("select value from counters where name='unknown'").fetchone()[0]
    return f"未知说话人#{n}"


def person(c, name: str, known: bool = True) -> int:
    row = c.execute("select id from people where name=?", (name,)).fetchone()
    if row:
        return row[0]
    return c.execute("insert into people(name, known, created) values (?,?,?)", (name, int(known), now())).lastrowid


def centroids(c) -> list[tuple[int, str, bool, np.ndarray]]:
    """One normalised mean voiceprint per person (as in Omi's person_pool)."""
    out = []
    for pid, name, known in c.execute("select id, name, known from people"):
        vs = [np.frombuffer(b, dtype=np.float32) for (b,) in
              c.execute("select emb from voiceprints where person_id=?", (pid,))]
        if vs:
            m = np.mean(vs, axis=0)
            out.append((pid, name, bool(known), m / (np.linalg.norm(m) + 1e-9)))
    return out




def cmd_enroll(a):
    c = db()
    pid = person(c, a.name)
    for w in a.wavs:
        x = load(w)
        add_print(c, pid, embed(x), len(x) / SR, f"enroll:{Path(w).name}")
    c.commit()
    print(f"{a.name}: {len(a.wavs)} sample(s) enrolled")


def diarize(x: np.ndarray):
    cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(SEG_MODEL)), num_threads=4),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(EMB_MODEL), num_threads=4),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=CLUSTER_THRESHOLD),
        min_duration_on=0.3, min_duration_off=0.5)
    sd = sherpa_onnx.OfflineSpeakerDiarization(cfg)
    return [(s.start, s.end, s.speaker) for s in sd.process(x).sort_by_start_time()]


_asr = None


def transcribe(x: np.ndarray) -> str:
    global _asr
    if _asr is None:
        _asr = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(SV_DIR / "model.int8.onnx"), tokens=str(SV_DIR / "tokens.txt"), use_itn=True, num_threads=4)
    s = _asr.create_stream()
    s.accept_waveform(SR, x)
    _asr.decode_stream(s)
    return s.result.text.strip()


def cmd_process(a):
    x = load(a.wav)
    started = dt.datetime.fromisoformat(a.start) if a.start else dt.datetime.fromtimestamp(Path(a.wav).stat().st_mtime)
    segs = diarize(x)
    c = db()
    # Identify first: each long-enough segment is compared with the library on its own, so a known voice that
    # unsupervised clustering merged with someone else still gets its own name. Whatever stays unknown is
    # grouped by its diarization cluster.
    people = centroids(c)
    seg_owner: dict[int, tuple[int, str, float]] = {}
    for i, (st, en, _spk) in enumerate(segs):
        if en - st < MIN_ID_SEG or not people:
            continue
        v = embed(x[int(st * SR):int(en * SR)])
        scored = sorted(((float(np.dot(v, m)), pid, name) for pid, name, _k, m in people), reverse=True)
        top = scored[0]
        second = scored[1][0] if len(scored) > 1 else -1.0
        if top[0] >= MATCH_THRESHOLD and top[0] - second >= MARGIN:
            seg_owner[i] = (top[1], top[2], top[0])
    groups: dict[str, dict] = {}   # key -> person info + segment indexes
    for i, (st, en, spk) in enumerate(segs):
        if i in seg_owner:
            pid, name, s = seg_owner[i]
            g = groups.setdefault(f"p{pid}", {"person_id": pid, "name": name, "scores": [], "segs": []})
            g["scores"].append(s)
        else:
            g = groups.setdefault(f"c{spk}", {"person_id": None, "name": None, "scores": [], "segs": []})
        g["segs"].append(i)
    leftovers = {k: embed(np.concatenate([x[int(segs[i][0] * SR):int(segs[i][1] * SR)] for i in g["segs"]]))
                 for k, g in groups.items() if g["person_id"] is None}
    taken = {g["person_id"] for g in groups.values() if g["person_id"]}
    unknowns = [(pid, name, m) for pid, name, known, m in people if pid not in taken]
    for k, v in leftovers.items():   # a cluster may still be an earlier unknown (or a known voice in short bits)
        g = groups[k]
        best = max(((float(np.dot(v, m)), pid, name) for pid, name, m in unknowns), default=(-1.0, None, None))
        if best[0] >= MATCH_THRESHOLD:
            g.update(person_id=best[1], name=best[2], scores=[best[0]])
            unknowns = [u for u in unknowns if u[0] != best[1]]
        else:
            label = new_unknown(c)
            g.update(person_id=person(c, label, known=False), name=label, scores=[])
            add_print(c, g["person_id"], v, sum(segs[i][1] - segs[i][0] for i in g["segs"]), f"recording:{Path(a.wav).name}")
    names: dict[int, dict] = {}
    for k, g in groups.items():
        if g["scores"] and min(g["scores"]) >= AUTO_ADD:   # only confident matches grow the library
            audio_ = np.concatenate([x[int(segs[i][0] * SR):int(segs[i][1] * SR)] for i in g["segs"]])
            add_print(c, g["person_id"], embed(audio_), len(audio_) / SR, f"recording:{Path(a.wav).name}")
        for i in g["segs"]:
            names[i] = {"person_id": g["person_id"], "name": g["name"],
                        "score": round(min(g["scores"]), 3) if g["scores"] else None}
    c.commit()
    turns = []
    for i, (st, en, _spk) in enumerate(segs):
        if en - st < MIN_SEG:
            continue
        text = transcribe(x[int(st * SR):int(en * SR)])
        if text:
            turns.append({"start": round(st, 2), "end": round(en, 2), "speaker": names[i]["name"], "text": text})
    rec = {"source": str(Path(a.wav).resolve()), "started": started.astimezone().isoformat(timespec="seconds"),
           "duration": round(len(x) / SR, 1), "speakers": list({n["name"]: n for n in names.values()}.values()), "turns": turns}
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{started:%Y-%m-%d-%H%M%S}.json"
    out.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
    for t in turns:
        print(f"[{t['start']:6.1f}] {t['speaker']}: {t['text']}")
    if not a.no_extract and turns:
        data = extract(c, rec)
        apply_tasks(c, rec, data)
        rec["memory"] = data
        out.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
        print(f"{data['title']}：{len(data['tasks'])} task(s)")
    print(out)


EXTRACT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["title", "summary", "people", "tasks", "decisions"],
    "properties": {
        "title": {"type": "string", "description": "at most 20 characters: what this conversation was, e.g. 周会：活动上线分工"},
        "summary": {"type": "string", "description": "2-3 plain sentences: what this conversation was about"},
        "people": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                   "required": ["name", "note"],
                   "properties": {"name": {"type": "string"}, "note": {"type": "string",
                                  "description": "what they did or said today, one short clause"}}}},
        "tasks": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                  "required": ["existing_id", "text", "owner", "requested_by", "due", "status", "evidence"],
                  "properties": {
                      "existing_id": {"type": ["integer", "null"], "description": "id from OPEN TASKS when this updates one"},
                      "text": {"type": "string"}, "owner": {"type": ["string", "null"]},
                      "requested_by": {"type": ["string", "null"]},
                      "due": {"type": ["string", "null"], "description": "YYYY-MM-DD resolved from the recording date"},
                      "status": {"type": "string", "enum": ["open", "done", "cancelled"]},
                      "evidence": {"type": "string", "description": "the speaker line this comes from"}}}},
        "decisions": {"type": "array", "items": {"type": "string"}},
    },
}

EXTRACT_PROMPT = """You turn one diarized Mandarin conversation into memory for someone who may forget it.
Recording started {started} ({weekday}). Speaker names come from voice recognition; "未知说话人#N" are
voices not yet named - keep those labels, never invent names for them. Speech recognition has errors;
correct obvious ones only when the meaning is clear.

KNOWN PEOPLE: {people}
OPEN TASKS (from earlier days; reuse existing_id when this conversation updates, finishes or cancels one):
{tasks}

TRANSCRIPT:
{transcript}

Extract: a short title; a short summary; each person who spoke or was assigned something; every commitment or request
(owner = who will do it; due resolved to a date when said, e.g. 周三 -> the coming Wednesday); earlier
open tasks this conversation reports progress on (status done when it says finished); and decisions.
Write all text in Chinese."""


def extract(c, rec: dict) -> dict:
    started = dt.datetime.fromisoformat(rec["started"])
    tasks = c.execute("select id, text, owner, due from tasks where status='open' order by id").fetchall()
    prompt = EXTRACT_PROMPT.format(
        started=started.strftime("%Y-%m-%d %H:%M"), weekday="周" + "一二三四五六日"[started.weekday()],
        people=", ".join(r[0] for r in c.execute("select name from people order by known desc, name")) or "(none)",
        tasks="\n".join(f"- id={i} owner={o or '?'} due={d or '-'}: {t}" for i, t, o, d in tasks) or "(none)",
        transcript="\n".join(f"[{t['start']:.0f}s] {t['speaker']}: {t['text']}" for t in rec["turns"]))
    r = subprocess.run(["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(EXTRACT_SCHEMA),
                        "--tools", "", "--setting-sources", "", "--model", os.environ.get("VM_MODEL", "sonnet")],
                       input=prompt, text=True, capture_output=True, timeout=600)
    if r.returncode:
        raise SystemExit(f"claude failed: {r.stderr or r.stdout}"[:2000])
    out = json.loads(r.stdout)
    data = out.get("structured_output") or json.loads(out["result"])
    return data


def apply_tasks(c, rec: dict, data: dict) -> None:
    src, ts = Path(rec["source"]).name, now()
    for t in data["tasks"]:
        row = c.execute("select history from tasks where id=?", (t["existing_id"],)).fetchone() \
            if t["existing_id"] is not None else None
        if row:   # the long-term part: an earlier day's task moves on
            hist = json.loads(row[0]) + [{"at": rec["started"], "status": t["status"], "evidence": t["evidence"]}]
            c.execute("update tasks set status=?, text=?, due=coalesce(?, due), owner=coalesce(?, owner), updated=?, "
                      "history=? where id=?", (t["status"], t["text"], t["due"], t["owner"], ts,
                                               json.dumps(hist, ensure_ascii=False), t["existing_id"]))
            t["id"] = t["existing_id"]
        else:
            hist = [{"at": rec["started"], "status": t["status"], "evidence": t["evidence"]}]
            t["id"] = c.execute(
                "insert into tasks(text, owner, requested_by, due, status, created, updated, source, history) "
                "values (?,?,?,?,?,?,?,?,?)", (t["text"], t["owner"], t["requested_by"], t["due"], t["status"],
                                               rec["started"], ts, src, json.dumps(hist, ensure_ascii=False))).lastrowid
    c.commit()


def cmd_extract(a):
    p = Path(a.recording)
    rec = json.loads(p.read_text())
    c = db()
    data = extract(c, rec)
    apply_tasks(c, rec, data)
    rec["memory"] = data
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
    print(json.dumps(data, ensure_ascii=False, indent=1))


def cmd_tasks(_a):
    for tid, owner, text, due in db().execute("select id, owner, text, due from tasks where status='open' order by due is null, due, id"):
        print(f"#{tid}\t{owner or '?'}\t{due or '-'}\t{text}")


def rename_in_json(text: str, old: str, new: str) -> str:
    """Rename a speaker inside JSON text. A numbered label never matches a longer number (#1 is not #10)."""
    def quoted(s: str) -> str:
        return json.dumps(s, ensure_ascii=False)[1:-1]
    end = r"(?!\d)" if old[-1:].isdigit() else ""
    return re.sub(re.escape(quoted(old)) + end, lambda _m: quoted(new), text)


def cmd_label(a):
    if a.speaker == a.name:   # would delete the person and orphan their voiceprints
        raise SystemExit("the new name is the same as the old one")
    c = db()
    src = c.execute("select id from people where name=?", (a.speaker,)).fetchone()
    if not src:
        raise SystemExit(f"no speaker {a.speaker}")
    dst = person(c, a.name)
    c.execute("update voiceprints set person_id=? where person_id=?", (dst, src[0]))
    c.execute("delete from people where id=?", (src[0],))
    for col in ("owner", "requested_by"):
        c.execute(f"update tasks set {col}=? where {col}=?", (a.name, a.speaker))
    for f in OUT.glob("*.json"):   # earlier recordings name the voice too
        rec = json.loads(f.read_text())
        text = json.dumps(rec, ensure_ascii=False)
        renamed = rename_in_json(text, a.speaker, a.name)
        if renamed != text:
            f.write_text(renamed)
    c.commit()
    print(f"{a.speaker} -> {a.name}")


def cmd_people(_a):
    c = db()
    for name, known, n, secs in c.execute(
            "select p.name, p.known, count(v.id), coalesce(sum(v.seconds),0) from people p "
            "left join voiceprints v on v.person_id=p.id group by p.id order by p.known desc, p.name"):
        print(f"{name}\t{'known' if known else 'unknown'}\t{n} prints\t{secs:.0f}s")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("enroll"); s.add_argument("name"); s.add_argument("wavs", nargs="+"); s.set_defaults(fn=cmd_enroll)
    s = sub.add_parser("process"); s.add_argument("wav"); s.add_argument("--start", help="recording start, ISO time")
    s.add_argument("--no-extract", action="store_true", help="skip the LLM step")
    s.set_defaults(fn=cmd_process)
    s = sub.add_parser("label"); s.add_argument("speaker"); s.add_argument("name"); s.set_defaults(fn=cmd_label)
    sub.add_parser("people").set_defaults(fn=cmd_people)
    s = sub.add_parser("extract"); s.add_argument("recording"); s.set_defaults(fn=cmd_extract)
    sub.add_parser("tasks").set_defaults(fn=cmd_tasks)
    sub.add_parser("fetch-models").set_defaults(fn=cmd_fetch_models)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
