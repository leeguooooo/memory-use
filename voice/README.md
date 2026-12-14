# memory-use voice

可选组件：认出录音里是谁在说话，整理出人物、任务和决定，写进 memory-use 的每日笔记 `recordings/<年>/<日期>.md`。方案见 [docs/voice-design.zh-CN.md](../docs/voice-design.zh-CN.md)。

```sh
memory-use voice setup                 # 一次性：venv + 模型，放在 ~/.local/share/memory-use/voice
memory-use voice enroll 婷婷 婷婷.m4a
memory-use voice process 会议.m4a --start 2026-12-15T10:00
memory-use voice label 未知说话人#1 老张
```

核心 `memory-use` 仍然只用 Python 标准库；这里的依赖（sherpa-onnx、numpy、soundfile）只装进上面那个 venv。声纹只存在本机 `voices.db`，不进 git，也不发给模型；抽取时只发转写文字给 Claude（`claude -p`）。
