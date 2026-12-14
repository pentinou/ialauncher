"""Son du mode Expert : les voix (Qwen3-TTS, Apache 2.0) et les bruitages (ThinkSound,
Apache 2.0 ; son VAE vient de Stable Audio Open, licence communautaire de Stability AI).

Comme ComfyUI, chaque moteur a son dossier dans apps/ et son environnement Python créé par
`uv`. Aucun ne tourne en permanence : une tâche libère la carte graphique, lance le script
du moteur et attend sa fin (quelques secondes pour une voix, une à deux minutes pour les
bruitages d'un plan)."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import paths, download
from .music import ensure_uv, _stream_count
from .services import claim_gpu

TTS_MODELS = ("Qwen3-TTS-12Hz-1.7B-VoiceDesign", "Qwen3-TTS-12Hz-1.7B-Base")   # dépôts Qwen/… sur Hugging Face
FOLEY_REPO = "https://github.com/FunAudioLLM/ThinkSound"
FOLEY_CKPTS = (("synchformer_state_dict.pth", 950058171), ("vae.ckpt", 2521255758), ("thinksound_light.ckpt", 5733246918))
# encodeurs que ThinkSound charge par transformers (téléchargés à l'installation, dans son dossier hf/)
FOLEY_HF = (("facebook/metaclip-h14-fullcc2.5b", ["*.json", "*.txt", "model.safetensors"]),
            ("google/t5-v1_1-xl", ["*.json", "*.model", "pytorch_model.bin"]))


def tts_dir():
    return paths.apps_dir() / "Qwen3-TTS"


def foley_dir():
    return paths.apps_dir() / "ThinkSound"


def _py(d):
    return str(d / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


def status():
    t, f = tts_dir(), foley_dir()
    return {"tts": Path(_py(t)).exists() and all((t / "models" / m / "config.json").exists() for m in TTS_MODELS),
            "foley": Path(_py(f)).exists() and all((f / "ckpts" / n).exists() for n, _ in FOLEY_CKPTS)
            and (f / "hf" / ".ok").exists()}


def _hf_get(job, py, repo, dest, patterns, env=None):
    """Téléchargement d'un dépôt Hugging Face par le Python du moteur (huggingface_hub)."""
    code = ("import sys, json; from huggingface_hub import snapshot_download; "
            "snapshot_download(sys.argv[1], local_dir=sys.argv[2] or None, allow_patterns=json.loads(sys.argv[3]) or None)")
    job.logline(f"{repo}")
    r = subprocess.run([py, "-I", "-c", code, repo, str(dest or ""), json.dumps(patterns or [])],
                       capture_output=True, text=True, env=dict(os.environ, HF_HUB_DISABLE_TELEMETRY="1", **(env or {})))
    if r.returncode:
        raise RuntimeError(f"téléchargement de {repo} : " + (r.stderr.strip().splitlines() or ["?"])[-1])


def install(job, what):
    from .comfyui import torch_cuda, TORCH_INDEX
    uv = ensure_uv(job)
    if what == "tts":
        d = tts_dir()
        d.mkdir(parents=True, exist_ok=True)
        if not (d / ".venv").is_dir():
            _stream_count(job, [uv, "venv", "--python", "3.12", ".venv"], d, 0.02, 0.05)
        py = _py(d)
        job.set(0.05, "installation de PyTorch — plusieurs Go, patience")
        _stream_count(job, [uv, "pip", "install", "--upgrade", "--python", py, "torch", "torchaudio",
                            "--index-url", TORCH_INDEX + torch_cuda()], d, 0.05, 0.6)
        job.set(0.6, "installation de Qwen3-TTS…")
        _stream_count(job, [uv, "pip", "install", "--upgrade", "--python", py, "qwen-tts"], d, 0.6, 0.75)
        for i, m in enumerate(TTS_MODELS):
            if job.cancel_requested:
                return None
            job.set(0.75 + 0.12 * i, f"téléchargement de {m} (≈ 4,5 Go)…")
            _hf_get(job, py, f"Qwen/{m}", d / "models" / m, None)
        job.set(1.0, "Qwen3-TTS installé")
        return {"dir": str(d)}
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git est nécessaire pour installer ThinkSound")
    d = foley_dir()
    if (d / ".git").is_dir():
        _stream_count(job, [git, "-C", str(d), "pull", "--ff-only"], d, 0.01, 0.02)
    else:
        job.set(0.01, "téléchargement du code de ThinkSound…")
        _stream_count(job, [git, "clone", "--depth", "1", FOLEY_REPO, str(d)], paths.apps_dir(), 0.01, 0.02)
    if not (d / ".venv").is_dir():
        _stream_count(job, [uv, "venv", "--python", "3.10", ".venv"], d, 0.02, 0.03)
    # dépendances figées par ThinkSound, sauf flash-attn (optionnel, long à compiler)
    req = [ln for ln in (d / "requirements.txt").read_text().splitlines()
           if ln.strip() and not ln.lower().startswith("flash-attn")]
    # remplacés : PyAV (sa version figée n'a pas de paquet précompilé, il faudrait les en-têtes de
    # ffmpeg) et SoundFile (la version figée cherche libsndfile sur le système ; les récentes l'embarquent)
    req = ["av" if ln.startswith("av==") else "soundfile>=0.12" if ln.lower().startswith("soundfile==") else ln
           for ln in req]
    req.append("setuptools<81")   # pkg_resources, encore importé par sa version de librosa
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(req) + "\n")
    job.set(0.03, "installation des dépendances (PyTorch 2.6…) — plusieurs Go, patience")
    try:
        _stream_count(job, [uv, "pip", "install", "--python", _py(d), "--only-binary", "av", "-r", f.name], d, 0.03, 0.4)
    finally:
        os.unlink(f.name)
    (d / "ckpts").mkdir(exist_ok=True)
    todo = [(n, s) for n, s in FOLEY_CKPTS if not (d / "ckpts" / n).exists()]
    for i, (n, s) in enumerate(todo, 1):
        if job.cancel_requested:
            return None
        download.download(f"https://huggingface.co/FunAudioLLM/ThinkSound/resolve/main/{n}", str(d / "ckpts" / n),
                          job, s, f"[{i}/{len(todo)}] {n} —")
    for repo, pats in FOLEY_HF:
        job.set(0.85, f"téléchargement de l'encodeur {repo}…")
        _hf_get(job, _py(d), repo, None, pats, {"HF_HOME": str(d / "hf")})
    (d / "hf" / ".ok").touch()
    job.set(1.0, "ThinkSound installé")
    return {"dir": str(d)}


def _run(job, cmd, cwd, env, p0, p1, n=None):
    """Lance un script de moteur ; les lignes « STEP i/n » font avancer la progression."""
    job.logline("$ " + " ".join(map(str, cmd)))
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env=dict(os.environ, HF_HUB_DISABLE_TELEMETRY="1", **env))
    tail = []
    for line in proc.stdout:
        tail = (tail + [line.rstrip()])[-30:]
        if line.startswith("STEP "):
            i, tot = map(int, line.split()[1].split("/"))
            job.set(p0 + (p1 - p0) * i / tot, f"{i}/{tot}")
        if job.cancel_requested:
            proc.terminate()
            break
    if proc.wait() and not job.cancel_requested:
        job.logline("\n".join(tail))
        err = next((ln for ln in reversed(tail) if "Error" in ln), tail[-1] if tail else "?")
        raise RuntimeError(f"{Path(str(cmd[2] if cmd[1] == '-I' else cmd[1])).name} : {err}")


def tts(job, items):
    """Voix : voir tts_runner.py pour le format des éléments."""
    if not status()["tts"]:
        raise RuntimeError("Qwen3-TTS n'est pas installé (onglet Vidéo, mode Expert : carte Moteurs)")
    stopped = claim_gpu("son")
    if stopped:
        job.logline("arrêté pour libérer la carte graphique : " + ", ".join(stopped))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"models": str(tts_dir() / "models"), "items": items}, f)
    try:
        job.set(0.02, "chargement de Qwen3-TTS…")
        _run(job, [_py(tts_dir()), "-I", str(Path(__file__).with_name("tts_runner.py")), f.name], tts_dir(), {}, 0.05, 1.0)
    finally:
        os.unlink(f.name)


def foley(job, video, seconds, caption, description, out):
    """Bruitages d'une prise avec ThinkSound (extraction des repères de l'image puis
    génération), d'après les scripts de son application de démonstration (app.py)."""
    if not status()["foley"]:
        raise RuntimeError("ThinkSound n'est pas installé (onglet Vidéo, mode Expert : carte Moteurs)")
    stopped = claim_gpu("son")
    if stopped:
        job.logline("arrêté pour libérer la carte graphique : " + ", ".join(stopped))
    d, py = foley_dir(), _py(foley_dir())
    env = {"HF_HOME": str(d / "hf"), "HF_HUB_OFFLINE": "1"}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for sub in ("videos", "cot", "res"):
            (tmp / sub).mkdir()
        shutil.copyfile(video, tmp / "videos" / "demo.mp4")
        clean = lambda s: s.replace('"', "'").replace("\n", " ")
        (tmp / "cot" / "cot.csv").write_text(f'id,caption,caption_cot\ndemo,"{clean(caption)}","{clean(description)}"\n')
        job.set(0.05, "analyse de la vidéo (images, synchronisation, texte)…")
        _run(job, [py, "extract_latents.py", "--duration_sec", str(seconds), "--root", str(tmp / "videos"),
                   "--tsv_path", str(tmp / "cot" / "cot.csv"), "--save-dir", str(tmp / "res")], d, env, 0.05, 0.5)
        job.set(0.5, "génération des bruitages…")
        _run(job, [py, "predict.py", "--duration-sec", str(seconds), "--results-dir", str(tmp / "res")], d, env, 0.5, 0.95)
        wav = next((tmp / "res").glob("*_batch_size1/demo.wav"), None)
        if not wav:
            raise RuntimeError("ThinkSound n'a produit aucun son")
        shutil.copyfile(wav, out)
