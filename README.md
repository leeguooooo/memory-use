# memory-use

[Optional fast local recall and rollback](docs/fast-recall.md)

**English** | [中文](README.zh-CN.md)

[Changelog](CHANGELOG.md) · [Releases & downloads](https://github.com/leeguooooo/memory-use/releases) · [User guide](docs/guide.md)

Long-term memory for Claude Code and Codex, stored as Markdown in **your own private Git repository**. Recall what you already know before work, then save verified changes for the next session or computer.

<p align="center">
  <a href="#install">Install</a> · <a href="#use">Use</a>
</p>

**Try a lookup after setup**

```sh
memory-use recall "deployment checklist" --json
```

Replace the phrase with a topic in your notes. This searches locally. Check any commands against the current project before using them. Save a correction only when you want it available in future sessions.

## Technical strengths

| Strength | What you get |
| --- | --- |
| **Portable Markdown + Git** | Read and edit your notes directly, audit their history, and bring them to another agent or computer. |
| **Traceable recall** | Ranked chunks, glossary aliases, Unicode normalization and authored troubleshooting links lead to source files and lines you can inspect. |
| **Failure-aware Claude Code hooks** | Surface relevant notes before retries, then prompt the agent to save a newly learned fix at turn end; deduplicate nudges within a session, and report stalled sync or hook errors instead of failing silently. |
| **Bounded context packs** | Fit useful excerpts, source locations and review warnings into a character budget, leaving more room for the task. |
| **Measurable retrieval** | Test your own questions with JSON reports that distinguish ranking misses from selection and context-budget losses. |
| **Pre-commit secret checks** | Scan every text file for common credentials, URL and header credentials, and configured known secrets before committing; keep vault pointers in notes instead. |
| **Recoverable local writes** | `save` commits only named files, autosync commits only edits left untouched for 2 hours, and checkout locks, atomic hook state updates and sync retries help concurrent sessions preserve their work. |

## Install

Requires Git and Python 3.9+; the helper uses Python's standard library.

```sh
gh auth login  # for a private GitHub notes repo
curl -fsSL https://raw.githubusercontent.com/leeguooooo/memory-use/main/install.sh | sh -s -- --repo you/notes
```

No GitHub account, or not yet? `… | sh -s -- --local` keeps the notes only on this computer. `memory-use init --repo you/notes` connects a private repo later and brings them along.

Add `--create` to start a new private notes repo. The installer links the skill, enables secret checks and schedules sync; add `--no-autosync` for manual sync.

## Use

Ask your agent “How did we set up the VPN?” or “Remember this change and how to roll it back.” You can also use the CLI:

```sh
memory-use brief vpn warp --max 1500
memory-use save vpn/servers.md -m "vpn: update exit node"
```

See the [user guide](docs/guide.md) for commands and configuration, and [how memory works](docs/memory-lifecycle.md) for the feedback loop, implementation evidence and import gaps.

[MIT](LICENSE)

### Hosts without hooks

Use `memory-use init --repo owner/notes --create --yes` for noninteractive setup with an authenticated GitHub CLI. Run `memory-use recall "topic" --json` for a local lookup. `memory-use note --title "Topic" --body "Approved fact"` creates one Markdown file in inbox/ and commits just that note. Use it only for facts the user wants saved. `--key` lets a program update or `forget` its own note, `--until` says how long the fact holds ([JSON for other programs](docs/guide.md#for-other-programs)). Configured autosync can push it later. `memory-use sync` uses the existing repository checks and may commit settled edits.

For MCP, configure a stdio server with command `memory-use` and argument `mcp`. The read-only tools are `memory_recall(query)` and `memory_read(path)`. The write tools are `memory_note(title, body)` and `memory_sync()`. Enable the server only for hosts you trust with your private notes. No hook registration is required.
