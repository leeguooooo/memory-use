import json, sys, numpy as np, soundfile as sf
T = sys.argv[1]
lines = json.load(open(f"{T}/script.json"))
gap = np.zeros(int(16000 * 0.7), dtype=np.float32)
out, truth, t = [], [], 0.0
for i, (voice, text) in enumerate(lines):
    a, sr = sf.read(f"{T}/l{i}.wav", dtype="float32")
    assert sr == 16000
    out += [a, gap]
    truth.append({"speaker": voice, "start": round(t, 2), "end": round(t + len(a) / sr, 2), "text": text})
    t += (len(a) + len(gap)) / sr
sf.write(f"{T}/dialogue.wav", np.concatenate(out), 16000)
json.dump(truth, open(f"{T}/truth.json", "w"), ensure_ascii=False, indent=1)
print(f"{t:.1f}s", len(truth), "turns")
