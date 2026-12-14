#!/bin/sh
# Synthesize the two test "meetings" and enrollment clips with macOS Chinese voices (needs say + ffmpeg).
set -eu
H=$(cd "$(dirname "$0")" && pwd); PY=${VOICE_PY:-${MEMORY_USE_VOICE_DIR:-$HOME/.local/share/memory-use/voice}/venv/bin/python}
voice() { case $1 in Tingting) echo Tingting;; Reed) echo "Reed (中文（中国大陆）)";;
  Grandpa) echo "Grandpa (中文（中国大陆）)";; Eddy) echo "Shelley (中文（中国大陆）)";; esac; }
synth() { say -v "$(voice "$1")" -o "$2.aiff" "$3" && ffmpeg -loglevel error -y -i "$2.aiff" -ar 16000 -ac 1 "$2.wav" && rm "$2.aiff"; }
for d in test test2; do
  "$PY" -c 'import json,sys
for i,(v,t) in enumerate(json.load(open(sys.argv[1]))): print(i, v, t, sep="\t")' "$H/$d/script.json" |
  while IFS="$(printf '\t')" read -r i v t; do synth "$v" "$H/$d/l$i" "$t"; done
  "$PY" "$H/make_dialogue.py" "$H/$d"
done
synth Tingting "$H/test/enroll_Tingting" "我是婷婷，平时负责项目管理和需求沟通，这是我的声音样本。"
synth Reed "$H/test/enroll_Reed" "我是瑞德，主要做数据报表和数值调整，这段话用来登记声纹。"
