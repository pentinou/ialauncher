"""FLYX (github.com/enwove/flyx) : second moteur de texte, expérimental.

Moteur C++/CUDA (GGUF) centré sur le décodage spéculatif intégré (MTP, brouillons par
blocs, reprise de suites du contexte), sans perte : la sortie est celle du modèle seul.
Mesuré sur RTX 3090 avec Qwen 3.8 27B : génération ×1,2 à ×2 par rapport à llama.cpp
avec MTP, mais lecture des longs prompts ≈ 35 % plus lente. Limites : tous les poids
sur le GPU (pas de déport des experts MoE), CUDA seulement, peu d'architectures.
Mêmes API que llama-server (OpenAI, Responses, Anthropic) : agents et chat s'y branchent.
"""
import hashlib
import json
import re
import shutil
import sys
import urllib.request
from pathlib import Path

from . import download, engine, paths

API = "https://api.github.com/repos/enwove/flyx/releases/latest"
# Architectures GGUF que FLYX 0.2 sait charger (Qwen3 dense, Qwen 3.5/3.8, Inkling-2-Mini)
ARCHS = ("qwen3", "qwen35", "inkling2_loop")


def home():
    return paths.engines_dir() / "flyx"


def bin_path():
    exe = "flyx.exe" if sys.platform == "win32" else "flyx"
    return next((p for p in home().rglob(exe) if p.is_file() and p.parent.name == "bin"), None) if home().exists() else None


def version():
    try:
        return json.loads((home() / "VERSION").read_text()).get("tag", "")
    except (OSError, ValueError):
        return ""


def supports(profile):
    return profile.get("arch") in ARCHS


def status():
    b = bin_path()
    return {"installed": bool(b), "version": version(), "bin": str(b or ""), "archs": list(ARCHS),
            "platform_ok": sys.platform.startswith("linux") or sys.platform == "win32"}


def latest():
    return download.fetch_json(API)


def _asset(rel):
    want = "windows-x86_64-cuda13.zip" if sys.platform == "win32" else "linux-x86_64-cuda13.tar.gz"
    a = next((x for x in rel.get("assets", []) if x["name"].endswith(want)), None)
    if not a:
        raise RuntimeError(f"pas de binaire FLYX « {want} » dans la release {rel.get('tag_name')}")
    return a


def install(job):
    """Télécharge la dernière release (binaire CUDA autonome), vérifie sa somme SHA256 et
    remplace l'installation précédente."""
    job.set(0.02, "recherche de la dernière release de FLYX…")
    rel = latest()
    a = _asset(rel)
    sums = next((x for x in rel["assets"] if x["name"] == "SHA256SUMS.txt"), None)
    arc = paths.cache_dir() / a["name"]
    download.download(a["browser_download_url"], str(arc), job, a.get("size"), "FLYX")
    if job.cancel_requested:
        return None
    if sums:
        req = urllib.request.Request(sums["browser_download_url"], headers={"User-Agent": download.UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            want = next((ln.split()[0] for ln in r.read().decode().splitlines() if ln.endswith(a["name"])), "")
        h = hashlib.sha256()
        with open(arc, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if want and h.hexdigest() != want:
            arc.unlink(missing_ok=True)
            raise RuntimeError("somme SHA256 de l'archive FLYX incorrecte : téléchargement corrompu")
    job.set(0.9, "extraction…")
    tmp = paths.engines_dir() / "flyx.nouveau"
    shutil.rmtree(tmp, ignore_errors=True)
    engine._extract(str(arc), tmp)
    (tmp / "VERSION").write_text(json.dumps({"tag": rel["tag_name"]}))
    shutil.rmtree(home(), ignore_errors=True)
    tmp.rename(home())
    arc.unlink(missing_ok=True)
    job.set(1.0, f"FLYX {rel['tag_name']} installé")
    return status()


def build_args(cfg, model_path, mmproj=None, alias=None):
    """Arguments de « flyx serve ». Une seule session (comme -np 1) : sinon FLYX en alloue
    autant que la VRAM en contient, et la jauge ne voudrait plus rien dire."""
    a = ["serve", model_path, "--host", cfg.get("host", "127.0.0.1"), "--port", str(cfg.get("port", 8080)),
         "--ctx", str(cfg.get("ctx", 8192)), "--sessions", "1", "--no-browser", "--no-monitor"]
    if alias:
        a += ["--name", alias]
    if cfg.get("flyx_kv") in ("fp8", "16"):
        a += ["--kv", cfg["flyx_kv"]]
    if not cfg.get("flyx_spec", True):
        a += ["--no-spec"]
    a += ["--mmproj", mmproj] if mmproj else ["--no-vision"]
    if "cache_ram" in cfg:
        a += ["--host-cache", str(max(0, round(int(cfg["cache_ram"]) / 1024)))]
    return a


# « memory: weights: model 15.18 GB, workspace: kernels 0.70 GB | … | one session (65536 tokens) 3.20 GB »
RE_MEM = re.compile(r"memory: weights: model ([\d.]+) GB, workspace: kernels ([\d.]+) GB .*one session \((\d+) tokens\) ([\d.]+) GB")


def parse_memory(line):
    """Tailles réelles (Mio) au format de Server.mem, ou None. FLYX compte en Go décimaux."""
    m = RE_MEM.search(line)
    if not m:
        return None
    mib = lambda gb: float(gb) * 1e9 / 2 ** 20  # noqa: E731
    return {"weights": {"CUDA0": mib(m.group(1))}, "compute": {"CUDA0": mib(m.group(2))}, "kv": {"CUDA0": mib(m.group(4))}}


def busy(base_url):
    """Requêtes en cours de traitement (l'équivalent des /slots de llama-server)."""
    with urllib.request.urlopen(base_url + "/v1/telemetry", timeout=3) as r:
        return int((json.loads(r.read()).get("state") or {}).get("running") or 0)
