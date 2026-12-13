"""ComfyUI (GPL-3.0) : le moteur du mode Expert de l'onglet Vidéo.

Comme ACE-Step (music.py) : le dépôt est cloné dans apps/, `uv` crée SON environnement
(Python 3.12, PyTorch CUDA…), et le launcher lance `main.py` en arrière-plan, sur
127.0.0.1 seulement. Les modèles ne sont pas recopiés : extra_model_paths.yaml pointe vers
le dossier diffusion/ du launcher (les mêmes fichiers que stable-diffusion.cpp), et le
nœud ComfyUI-GGUF lit les .gguf quantifiés que le launcher télécharge déjà.

Les workflows sont envoyés au format API (/prompt), puis suivis par /history ; la
progression vient des barres tqdm de la sortie de ComfyUI (services.RE_STEP)."""
import json
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import paths
from .music import uv_bin, ensure_uv, _stream_count
from .services import COMFY, claim_gpu

REPO = "https://github.com/comfyanonymous/ComfyUI"
NODES = {"ComfyUI-GGUF": "https://github.com/city96/ComfyUI-GGUF"}   # nœud custom : modèles .gguf
TORCH_INDEX = "https://download.pytorch.org/whl/"


def app_dir():
    return paths.apps_dir() / "ComfyUI"


def _python():
    d = app_dir() / ".venv"
    return str(d / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))


def torch_cuda():
    """Variante CUDA de PyTorch à installer : cu130 si le pilote NVIDIA la supporte (580 ou
    plus récent), sinon cu128. ComfyUI n'active ses opérations CUDA optimisées qu'en CUDA 13."""
    from . import hardware
    drv = next((g["driver"] for g in hardware.gpus_nvidia() if g.get("driver")), "")
    try:
        return "cu130" if int(drv.split(".")[0]) >= 580 else "cu128"
    except ValueError:   # nvidia-smi muet (lent à répondre) : garder la variante installée
        return torch_installed().partition("+")[2] or "cu128"


def torch_installed():
    """Version de PyTorch installée dans l'environnement de ComfyUI (ex. 2.11.0+cu128), lue
    dans site-packages sans lancer Python."""
    for p in (app_dir() / ".venv").glob("lib*/python*/site-packages/torch-*.dist-info"):
        return p.name[len("torch-"):-len(".dist-info")]
    return ""


def status():
    d = app_dir()
    torch = torch_installed()
    want = torch_cuda()
    return {"installed": (d / ".venv").is_dir() and (d / "custom_nodes" / "ComfyUI-GGUF").is_dir(),
            "dir": str(d), "uv": uv_bin(), "service": COMFY.status(),
            "url": COMFY.base_url if COMFY.state == "ready" else "",
            "torch": torch, "torch_cuda": want, "torch_outdated": bool(torch) and not torch.endswith("+" + want)}


def install(job):
    uv = ensure_uv(job)
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git est nécessaire pour installer ComfyUI")
    d = app_dir()
    env = dict(os.environ)
    for i, (name, url, dest) in enumerate([("ComfyUI", REPO, d)] +
                                          [(n, u, d / "custom_nodes" / n) for n, u in NODES.items()]):
        if (dest / ".git").is_dir():
            job.set(0.02 + i * 0.02, f"mise à jour de {name}…")
            _stream_count(job, [git, "-C", str(dest), "pull", "--ff-only"], d, job.progress or 0, 0.06)
        else:
            job.set(0.02 + i * 0.02, f"téléchargement du code de {name}…")
            _stream_count(job, [git, "clone", "--depth", "1", url, str(dest)], paths.apps_dir(), job.progress or 0, 0.06)
        if job.cancel_requested:
            return None
    if not (d / ".venv").is_dir():
        job.set(0.07, "création de l'environnement Python 3.12…")
        _stream_count(job, [uv, "venv", "--python", "3.12", ".venv"], d, 0.07, 0.1)
    py = _python()
    cuda = torch_cuda()
    job.set(0.1, f"installation de PyTorch ({cuda}) — plusieurs Go, patience")
    _stream_count(job, [uv, "pip", "install", "--upgrade", "--python", py, "torch", "torchvision", "torchaudio",
                        "--index-url", TORCH_INDEX + cuda], d, 0.1, 0.7)
    if job.cancel_requested:
        return None
    job.set(0.7, "installation des dépendances de ComfyUI…")
    _stream_count(job, [uv, "pip", "install", "--python", py, "-r", "requirements.txt", "imageio-ffmpeg"], d, 0.7, 0.95)
    for n in NODES:
        req = d / "custom_nodes" / n / "requirements.txt"
        if req.exists():
            _stream_count(job, [uv, "pip", "install", "--python", py, "-r", str(req)], d, 0.95, 0.99)
    write_model_paths()
    job.set(1.0, "ComfyUI installé")
    return {"dir": str(d)}


def write_model_paths():
    """ComfyUI lit les modèles du launcher sur place (il cherche dans les sous-dossiers)."""
    diff = paths.diffusion_dir()
    lines = ["ialauncher:", f"    base_path: {diff}"]
    for cat, sub in (("checkpoints", "checkpoints"), ("loras", "|\n        loras\n        lightx2v__Wan2.2-Distill-Loras"),
                     ("diffusion_models", "."), ("unet", "."), ("text_encoders", "."), ("clip", "."), ("vae", ".")):
        lines.append(f"    {cat}: {sub}")
    (app_dir() / "extra_model_paths.yaml").write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------- serveur

def ensure_server(job):
    if not status()["installed"]:
        raise RuntimeError("ComfyUI n'est pas installé (onglet Vidéo, mode Expert)")
    if COMFY.alive() and COMFY.state in ("starting", "ready"):
        COMFY.wait_ready(job, timeout=600)
        return
    stopped = claim_gpu("comfyui")
    if stopped:
        job.logline("arrêté pour libérer la carte graphique : " + ", ".join(stopped))
    write_model_paths()
    from .server import pick_port
    port = pick_port(8188)
    out = _output_dir()
    # --disable-smart-memory : un modèle est déchargé dès qu'il a servi. Sans lui, Wan 2.2 A14B
    # garde l'expert « bruit fort » en VRAM en chargeant le second, et déborde d'une carte de 24 Go.
    cmd = [_python(), "main.py", "--listen", "127.0.0.1", "--port", str(port), "--disable-auto-launch",
           "--disable-smart-memory", "--output-directory", str(out)]
    job.set(detail="démarrage de ComfyUI…")
    COMFY.start(cmd, dict(os.environ, PYTHONUNBUFFERED="1"), str(app_dir()), f"http://127.0.0.1:{port}",
                "/system_stats", "comfyui")
    COMFY.wait_ready(job, timeout=600)


def _output_dir():
    return paths.cache_dir() / "comfyui-output"


def _call(path, body=None, timeout=60):
    req = urllib.request.Request(COMFY.base_url + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ComfyUI : {_explain(e.read().decode('utf-8', 'replace'))}") from None


def _explain(text):
    """Erreur de validation de /prompt : le message utile est dans node_errors."""
    try:
        d = json.loads(text)
    except ValueError:
        return text[:400]
    msgs = [d.get("error", {}).get("message", "")]
    for nid, ne in (d.get("node_errors") or {}).items():
        for e in ne.get("errors", []):
            msgs.append(f"nœud {nid} ({ne.get('class_type')}) : {e.get('message')} {e.get('details', '')}")
    return " · ".join(m for m in msgs if m)[:600]


def run(job, graph, meta, kind="video"):
    """Exécute un workflow au format API et range ses fichiers dans outputs/<kind>/."""
    t0 = time.time()
    ensure_server(job)
    COMFY.step = None
    pid = _call("/prompt", {"prompt": graph, "client_id": uuid.uuid4().hex})["prompt_id"]
    while True:
        time.sleep(1)
        if job.cancel_requested:
            _call("/interrupt", {})
            return None
        if not COMFY.alive():
            raise RuntimeError(COMFY.error or "ComfyUI s'est arrêté pendant la génération")
        h = _call(f"/history/{pid}").get(pid)
        if h:
            break
        s = COMFY.step
        job.set(s[0] / s[1] if s else None, f"calcul · {s[0]}/{s[1]} {s[2]} · {int(time.time() - t0)} s" if s
                else f"chargement des modèles · {int(time.time() - t0)} s")
    st = h.get("status") or {}
    if st.get("status_str") == "error":
        err = next((m[1] for m in st.get("messages", []) if m[0] == "execution_error"), {})
        raise RuntimeError(f"ComfyUI : {err.get('node_type', '')} — {err.get('exception_message', 'erreur')}".strip())
    from .sdcpp import _save
    files = []
    for out in (h.get("outputs") or {}).values():
        for items in out.values():
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict) or "filename" not in it:
                    continue
                q = urllib.parse.urlencode({k: it.get(k, "") for k in ("filename", "subfolder", "type")})
                with urllib.request.urlopen(f"{COMFY.base_url}/view?{q}", timeout=300) as r:
                    data = r.read()
                ext = it["filename"].rsplit(".", 1)[-1]
                files.append(_save(kind, data, ext, dict(meta, seconds=round(time.time() - t0, 1))))
                if it.get("type") == "output":   # copié dans la galerie : pas de doublon sur le disque
                    (_output_dir() / it.get("subfolder", "") / it["filename"]).unlink(missing_ok=True)
    if not files:
        raise RuntimeError("ComfyUI n'a produit aucun fichier")
    job.set(1.0, f"terminé en {round(time.time() - t0, 1)} s")
    return {"files": files}


# ---------------------------------------------------------------- workflows

WAN14B = {   # fichiers des modèles « Wan 2.2 T2V A14B » et « I2V A14B » du catalogue (gen_catalog.py)
    "high": "QuantStack__Wan2.2-T2V-A14B-GGUF/Wan2.2-T2V-A14B-HighNoise-Q4_K_M.gguf",
    "low": "QuantStack__Wan2.2-T2V-A14B-GGUF/Wan2.2-T2V-A14B-LowNoise-Q4_K_M.gguf",
    "t5": "city96__umt5-xxl-encoder-gguf/umt5-xxl-encoder-Q8_0.gguf",
    "vae": "QuantStack__Wan2.2-T2V-A14B-GGUF/Wan2.1_VAE.safetensors",
}
WAN14B_I2V = dict(WAN14B, high="QuantStack__Wan2.2-I2V-A14B-GGUF/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf",
                  low="QuantStack__Wan2.2-I2V-A14B-GGUF/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf")


def lightning(image):
    """Entrée du catalogue des LoRA Lightning (T2V, ou I2V avec une image de départ)."""
    from . import gen_catalog
    return gen_catalog.find("wan2.2-i2v-lightning" if image else "wan2.2-t2v-lightning")


def lightning_installed(image):
    from . import sdcpp
    return all(ok for _, _, ok, _ in sdcpp._files_of(lightning(image)))


def wan14b(prompt, negative, image=None, seed=-1, width=832, height=480, frames=33, fps=16, steps=10, high_steps=5,
           cfg=3.5, shift=8.0, fast=False, prefix="ialauncher"):
    """Wan 2.2 A14B : l'expert « bruit fort » fait les premières étapes, l'expert « bruit
    faible » les suivantes (deux KSamplerAdvanced qui se passent le latent). Avec `image`
    (chemin d'un fichier), c'est la version I2V qui anime cette image de départ. `fast` :
    LoRA Lightning sur chaque expert, 4 étapes (2 + 2) sans CFG (le prompt négatif est
    ignoré), réglages de lightx2v."""
    if seed < 0:
        seed = random.randint(0, 2 ** 31 - 1)
    files = WAN14B_I2V if image else WAN14B
    for v in files.values():
        if not (paths.diffusion_dir() / v).exists():
            raise RuntimeError(f"Wan 2.2 {'I2V' if image else 'T2V'} A14B n'est pas téléchargé "
                               "(onglet Vidéo : mode Expert, ou carte du modèle en mode Basique)")
    g = {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": files["high"]}},
        "2": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": files["low"]}},
        "3": {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": files["t5"], "type": "wan"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": files["vae"]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["3", 0]}},
    }
    high, low = ["1", 0], ["2", 0]
    if fast:
        lora = lightning(image)["files"]
        g["16"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": high, "strength_model": 1.0,
                                                                   "lora_name": Path(lora["lora_high"][1]).name}}
        g["17"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": low, "strength_model": 1.0,
                                                                   "lora_name": Path(lora["lora_low"][1]).name}}
        high, low = ["16", 0], ["17", 0]
        steps, high_steps, cfg, shift = 4, 2, 1.0, 5.0
    g["8"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": high, "shift": shift}}
    g["9"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": low, "shift": shift}}
    if image:   # l'image est copiée dans le dossier input/ de ComfyUI, que lit LoadImage
        name = f"ialauncher-{Path(image).name}"
        (app_dir() / "input").mkdir(exist_ok=True)
        shutil.copyfile(image, app_dir() / "input" / name)
        g["15"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g["5"] = {"class_type": "WanImageToVideo", "inputs": {
            "positive": ["6", 0], "negative": ["7", 0], "vae": ["4", 0], "width": width, "height": height,
            "length": frames, "batch_size": 1, "start_image": ["15", 0]}}
        pos, neg, latent = ["5", 0], ["5", 1], ["5", 2]
    else:
        g["5"] = {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": width, "height": height,
                                                                     "length": frames, "batch_size": 1}}
        pos, neg, latent = ["6", 0], ["7", 0], ["5", 0]
    ks = {"noise_seed": seed, "steps": steps, "cfg": cfg, "sampler_name": "euler", "scheduler": "simple",
          "positive": pos, "negative": neg}
    g.update({
        "10": {"class_type": "KSamplerAdvanced", "inputs": dict(ks, model=["8", 0], latent_image=latent,
               add_noise="enable", start_at_step=0, end_at_step=high_steps, return_with_leftover_noise="enable")},
        "11": {"class_type": "KSamplerAdvanced", "inputs": dict(ks, model=["9", 0], latent_image=["10", 0],
               add_noise="disable", start_at_step=high_steps, end_at_step=10000, return_with_leftover_noise="disable")},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["4", 0]}},
        "13": {"class_type": "CreateVideo", "inputs": {"images": ["12", 0], "fps": fps}},
        "14": {"class_type": "SaveVideo", "inputs": {"video": ["13", 0], "filename_prefix": prefix,
                                                     "format": "auto", "codec": "auto"}},
    })
    return g, seed


# ---------------------------------------------------------------- ffmpeg (montage)

def ffmpeg(job):
    """Le binaire ffmpeg du paquet imageio-ffmpeg, installé dans l'environnement de ComfyUI
    (ffmpeg n'est pas forcément installé sur le système)."""
    if not status()["installed"]:
        raise RuntimeError("ComfyUI n'est pas installé (onglet Vidéo, mode Expert)")
    probe = [_python(), "-c", "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"]
    r = subprocess.run(probe, capture_output=True, text=True)
    if r.returncode:
        job.set(detail="installation de ffmpeg…")
        _stream_count(job, [uv_bin() or ensure_uv(job), "pip", "install", "--python", _python(), "imageio-ffmpeg"],
                      app_dir(), job.progress or 0, job.progress or 0)
        r = subprocess.run(probe, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("ffmpeg introuvable : " + (r.stderr.strip().splitlines() or ["?"])[-1])
    return r.stdout.strip()
