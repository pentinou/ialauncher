"""Voix du mode Expert : script lancé par sound.py avec le Python de Qwen3-TTS (apps/Qwen3-TTS),
pas par le launcher. Argument : un fichier JSON
  {"models": dossier des poids, "items": [...]}
où chaque élément est soit
  {"mode": "design", "text": ..., "instruct": description de la voix, "out": fichier .wav}
  (crée une voix d'après sa description : Qwen3-TTS VoiceDesign)
soit
  {"mode": "clone", "lines": [{"text": ..., "ref": extrait .wav, "ref_text": sa transcription ou ""}],
   "gap": secondes de silence entre deux répliques, "out": fichier .wav}
  (dit les répliques avec la voix de chaque extrait : Qwen3-TTS Base).
Les voix créées passent avant les répliques (un seul modèle chargé à la fois).
Progression : une ligne « STEP i/n » par élément."""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

job = json.loads(Path(sys.argv[1]).read_text())
models = Path(job["models"])
items = job["items"]
done = 0


def step():
    global done
    done += 1
    print(f"STEP {done}/{len(items)}", flush=True)


def load(name):
    return Qwen3TTSModel.from_pretrained(str(models / name), device_map="cuda:0", dtype=torch.bfloat16,
                                         attn_implementation="sdpa")


design = [x for x in items if x["mode"] == "design"]
if design:
    m = load("Qwen3-TTS-12Hz-1.7B-VoiceDesign")
    for x in design:
        w, sr = m.generate_voice_design(text=x["text"], language="Auto", instruct=x["instruct"])
        sf.write(x["out"], w[0], sr, subtype="PCM_16")
        step()
    del m
    torch.cuda.empty_cache()

clone = [x for x in items if x["mode"] == "clone"]
if clone:
    m = load("Qwen3-TTS-12Hz-1.7B-Base")
    prompts = {}
    for x in clone:
        parts, sr = [], 24000
        for ln in x["lines"]:
            key = (ln["ref"], ln.get("ref_text") or "")
            if key not in prompts:   # extrait sans transcription : seulement le timbre (x-vector)
                prompts[key] = m.create_voice_clone_prompt(ref_audio=key[0], ref_text=key[1] or None,
                                                           x_vector_only_mode=not key[1])
            w, sr = m.generate_voice_clone(text=ln["text"], language="Auto", voice_clone_prompt=prompts[key])
            if parts:
                parts.append(np.zeros(int(sr * x.get("gap", 0.4)), dtype=np.float32))
            parts.append(np.asarray(w[0], dtype=np.float32))
        sf.write(x["out"], np.concatenate(parts), sr, subtype="PCM_16")
        step()
