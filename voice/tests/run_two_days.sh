#!/bin/sh
# End to end on the synthetic meetings, in a throwaway voice dir and notes clone (never your real ones):
#   sh voice/tests/make_test_audio.sh && sh voice/tests/run_two_days.sh /path/to/scratch
set -eu
H=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$H/../.." && pwd); W=${1:?usage: run_two_days.sh <scratch dir>}
REAL=${MEMORY_USE_VOICE_DIR:-$HOME/.local/share/memory-use/voice}
mkdir -p "$W/voice" "$W/notes"
[ -e "$W/voice/models" ] || ln -s "$REAL/models" "$W/voice/models"
[ -e "$W/voice/venv" ] || ln -s "$REAL/venv" "$W/voice/venv"
rm -rf "$W/voice/out" "$W/voice/voices.db"
[ -d "$W/notes/.git" ] || { git init -q "$W/notes"; printf '# notes\n\n| 专栏 | 内容 |\n|---|---|\n' > "$W/notes/README.md"; git -C "$W/notes" add -A; git -C "$W/notes" commit -qm init; }
export MEMORY_USE_VOICE_DIR="$W/voice" MEMORY_USE_DIR="$W/notes" MEMORY_USE_NO_UPDATE_CHECK=1
MU="python3 $ROOT/scripts/memory_use.py"
$MU voice enroll 婷婷 "$H/test/enroll_Tingting.wav"
$MU voice enroll 瑞德 "$H/test/enroll_Reed.wav"
$MU voice process "$H/test/dialogue.wav" --start 2026-12-14T09:30:00
$MU voice label 未知说话人#1 老张
$MU voice process "$H/test2/dialogue.wav" --start 2026-12-15T10:00:00
$MU voice people
$MU voice tasks
cat "$W/notes/recordings/2026/2026-12-15.md"
