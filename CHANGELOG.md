# Changelog

**English** | [中文](CHANGELOG.zh-CN.md)

## Unreleased

- `recordings --json` lists the finished recordings for other programs, with time, place if known, source, text, people, tasks and decisions. `recordings skip <id>` leaves one out for good and takes it out of the day note.
- Day notes of recordings now stay on this computer unless you run `recordings sync on`. Where they were synced already, that goes on until you turn it off.
- For other programs: `note --batch` saves many notes from a JSON list at once, and `--dry-run` says beforehand what would happen, including which ones look like secrets. `forget --prefix` takes a whole batch back; notes that somebody edited stay.
- `init --local` starts notes only on this computer, without a GitHub account and without a git name. `init --repo` connects a private repo later: an empty one receives the notes, one that has notes keeps them all and gets yours added. If that fails, nothing has changed. Tested with local git repos only: connecting a real private repo on GitHub, and Windows, are not tried yet.
- `status` and `status --json` say where the notes are, how many, when they were last synced and why not, without using the network.
- `init --create` no longer stops when git has no name and email yet.
- Fast recall: new installations give the hook 10 s in the hosts instead of 1. On a very busy computer starting a process alone can take that long, and Claude Code then refuses the command. An upgrade leaves your timeout as it is and tells you if it is short.
- Search and recall answer whole questions. Chinese and Japanese have no spaces, so a sentence used to be looked up as one word and found nothing; now a term that no note contains is taken apart into known names, pairs of characters and words. In a made-up set of 36 questions in Chinese, English, Japanese and Spanish the right note is among the first three every time, before it was 12. A term that the notes contain is searched as before.
- For other programs: `search --json` returns path, title, heading, line, score, date, status and the matching lines. `notes --json` lists every note with links, backlinks, glossary names, status and key, `glossary --json` the concepts with their articles.
- `note` takes `--source`, `--date`, `--until` and `--key`. Saving again with the same key updates that note, also after you filed it elsewhere. A note that you edited or archived is left alone. The answer has the commit and an `outcome`: created, updated, unchanged or kept. `forget --key` removes such a note; git history keeps the old text.
- A note can say how long it is true: `· Until: 2027-01-03` or `· 有效至：2027-01-03` in its header line. After that day it comes behind everything that still holds, with a warning, and `lint` lists it.
- Optional, macOS only: a local background service keeps an index of the notes and gives one short hint while you work, from rules and names in your notes. It is off until you install it with `scripts/install_fast.py`. `--upgrade` replaces an installed version and brings the old one back if anything fails. See [fast recall](docs/fast-recall.md) (in Chinese).
- `remind add` and `remind ls` go through reminders-use when it is installed and has access to Reminders, so no Automation permission is needed. New reminders then go into its own list, and `ls` shows the lists it may use. A list it may not use, or no reminders-use: AppleScript as before.
- The secret check now recognises about 30 more token formats when they stand alone in a note, without `KEY=` in front: new-style Cloudflare tokens, Docker, xAI, Groq, Supabase, DigitalOcean, SendGrid, Linear, Notion, Sentry, Google OAuth, 1Password service accounts and others, plus Slack and Discord webhook URLs, session cookies and `curl -u user:password`. Tokens written straight after Chinese text (`令牌ghp_…`) are caught too, also for the formats it already knew.
- `USE_NO_AUTOUPDATE=1` silences the once-a-day "new version" line, like `MEMORY_USE_NO_UPDATE_CHECK`. Releases also carry `memory-use.tar.gz` (no version in the name) and one `SHA256SUMS`.

- New optional `voice` component: `memory-use voice setup` builds its own venv (sherpa-onnx, about 300 MB with models) so the core stays standard-library only. `voice process <audio>` finds who spoke when, names voices from a local voiceprint library (unknown voices become `未知说话人#N`, named later with `voice label`), transcribes Mandarin with SenseVoice, and asks Claude for a title, summary, people, tasks and decisions; tasks from earlier days are updated when a later recording reports on them. Voiceprints stay in `~/.local/share/memory-use/voice/voices.db` and never go to git or the model. Tested only on synthetic speech so far.
- Day notes now merge every source: WeType recaps and voice recordings for the same day share one `recordings/<year>/<date>.md`, in time order, with the tasks still open at the end of that day. `import` no longer needs the `wetype` argument. WeType-only days render exactly as before.
- Hooks hold up better on a loaded machine: the prompt hook no longer starts a second Python, and every hook event (prompt, tool, stop, session, compact) exits quietly with no output if it has not finished 2.5 s after Python has loaded, so a slow hook usually gives up before Claude Code's five-second limit. Starting Python itself is not covered by that limit. Output is printed only when the hook finishes in time.
- New `import wetype`: finished recordings from WeType's (微信输入法) AI 录音笔 become one note per day under `recordings/<year>/<date>.md`, with each recording's summary as Markdown; `--transcript` also keeps the raw transcript, folded. A recording's start time is used when WeType kept it locally (remembered between runs, since WeType deletes it once the summary is ready); otherwise the note says the recording time is unknown and gives the summary time. Times are pinned once written. Re-running only rewrites days that changed, retries a commit that failed, and keeps any day file edited by hand. `--auto on` (with its options) runs the import before every autosync. Reads WeType's private local cache, which may change between WeType versions; unreadable or unfinished recordings are skipped.

## 0.6.0

- Experimental: `secret` can use 1Password through the official `op` CLI: `op://<vault>/<item id>` pointers, stdin-only writes with exact readback, tag-based `hashes` (nested tags included). `put` and `hashes` have only run against a test double, not a real 1Password account. Bitwarden stays the default and is never switched away from automatically: choose 1Password with `secret backend 1password` or `MEMORY_USE_SECRET_BACKEND`. `bw:` pointers keep resolving, `refs` / `lint` never trigger an approval prompt, and `secret hashes` refuses to replace a hash file built from the other backend.

## 0.5.6

- Autosync now commits edits that have sat untouched for 2 hours and pass the secret scan, so finished notes no longer stay uncommitted.

## 0.5.5

- Keep hooks working in non-UTF-8 locales; they previously lost nudges silently. Notes and Git output are always read as UTF-8.
- Widen the secret scan: every non-binary file, `DB_PASSWORD=`-style names, quoted JSON keys, URL credentials, `Authorization` headers, `mysql -p`, `sshpass -p` and more vendor tokens. Saves may now stop on existing notes that were never caught before.
- Report autosync that stopped running, autosync units pointing at missing files, and hook errors in `doctor` or at session start.
- Allow topic nudges again after compaction, and label `brief` output as facts to verify, not instructions.

## 0.5.4

- Refresh the legacy pre-commit hook on `save` and `init`, so it no longer blocks saves when no profile exists.

## 0.5.3

- Stop `init` crashing when `crontab` is missing.

## 0.5.2

- Bound the packaged prompt hook worker to three seconds and discard incomplete output on timeout, keeping the host timeout at five seconds.
- Skip session-state locking when the prompt contains no known topics.
- Update the pinned setup-python and plugin-scanner actions.

## 0.5.1

- Include body excerpts for title-only or filename-only matches, even without a key-points section.
- Accept evaluation targets containing spaces or parentheses, and backtick-quoted filenames containing commas.

## 0.5.0

- Surface explicitly declared conflicts in show, search, brief and lint, so both sources can be checked before use.
- Evaluate multi-file evidence and compare per-question results between versions. These metrics do not prove answer correctness.
- Avoid treating fenced and inline code examples as local links; handle percent-encoded paths.

## 0.4.2

- Reject multiline input and private-key blocks before vault calls. Verify the newly created UUID and exact password readback before reporting `secret put` success; failed or uncertain writes are not replayed and values stay hidden. `--generate` uses the same verified path.
- Match failed-command topics from diagnostic output or exact parsed operation targets. Ignore ordinary local shell, missing-path and encoding failures; quoted payloads and unrelated file operands no longer supply topics.
- Ask the Stop writeback question at most once per topic/session, including older duplicate records. Later failures on that topic do not re-arm the question.

## 0.4.1

- A successful `init --no-autosync` now returns zero when autosync is intentionally disabled. Other diagnostic failures still return nonzero.

## 0.4.0

- Recall glossary links and authored troubleshooting links even when the target note uses different words. Results identify the link and its source; conditions still need verification before use.
- Normalize compatibility-equivalent Unicode during search and hook matching, preserving original note text and paths.
- Use forward slashes for repository-relative note identifiers on every OS, keeping Windows recall links and evaluation output consistent.
- Keep usable source excerpts and review warnings within tight `brief` budgets. Show overdue/deprecated metadata in search, brief and show.
- Evaluate external Markdown question sets with `eval --cases --max --json`, separating ranking, final excerpt presence and invalid targets. These metrics do not claim answer correctness.
- Serialize hook-state updates and replace files atomically. Preserve corrupt hook state and report it through `doctor`.
- Share a checkout lock across save, manual sync and autosync. Contention returns nonzero after at most one second of lock waiting; retry later. Direct Git/editor writes and other computers are outside this lock.
- Return failure on rejected pushes, retry pending commits when `save` has no new changes, and abort conflicting rebases. Sync no longer autostashes other sessions' edits; divergence with uncommitted edits is left alone.
- Publish a portable source archive and SHA-256 checksum on GitHub Releases. Requires Git and Python 3.9+; no model or database dependency is added.
