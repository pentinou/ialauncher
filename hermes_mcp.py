#!/usr/bin/env python3
"""Outils d'IA Launcher pour Hermes : serveur MCP (stdio, JSON-RPC ligne par ligne).

Hermes le lance lui-même (mcp_servers.ialauncher dans sa configuration, posé par l'onglet
Hermes). Chaque outil appelle l'API HTTP du launcher, via le portier s'il y en a un
(IALAUNCHER_URL) : le launcher est réveillé au besoin et peut se rendormir entre deux
demandes. Les générations et résumés passent par la file des tâches, comme ceux lancés depuis
l'interface. Bibliothèque standard uniquement."""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from launcher import paths  # noqa: E402

URL = os.environ.get("IALAUNCHER_URL", "http://127.0.0.1:8765").rstrip("/")
UA = "Hermes (outils IA Launcher)"
_out = threading.Lock()


def api(path, body=None, timeout=120):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(URL + path, data=data, headers={"Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error")
        except ValueError:
            msg = None
        raise RuntimeError(msg or f"IA Launcher : HTTP {e.code}") from None
    except OSError as e:
        raise RuntimeError(f"IA Launcher injoignable ({URL}) : {e}") from None


def wait(job):
    """Attend la fin d'une tâche du launcher ; renvoie son résultat."""
    while job["state"] == "running":
        time.sleep(2)
        job = api(f"/api/jobs/{job['id']}")
    if job["state"] != "done":
        raise RuntimeError(f"tâche {job['state']} : {job.get('error') or 'annulée'}")
    return job["result"]


# ---------------------------------------------------------------- outils
def etat(_):
    """Ce qui tourne : file des tâches, modèles chargés."""
    jobs = api("/api/jobs")
    jobs = jobs if isinstance(jobs, list) else jobs.get("jobs", [])
    run = [{"tâche": j["label"], "par": j.get("who", ""), "avancement": f"{j['progress']:.0%}", "détail": j.get("detail", "")}
           for j in jobs if j["state"] == "running"]
    srv = api("/api/server")
    sd = api("/api/gen/status")["sd"].get("service") or {}
    return {"tâches_en_cours": run,
            "modèle_de_texte": (srv.get("model") or {}).get("name") if srv.get("state") == "ready" else None,
            "modèle_image_ou_vidéo": (sd.get("info") or {}).get("id") if sd.get("state") == "ready" else None}


def _models(kind):
    return [m for m in api(f"/api/gen/models?kind={kind}")["models"] if m.get("installed")]


def modeles(a):
    out = {}
    for kind in ("image", "video"):
        out[kind] = [{"id": m["id"], "nom": m.get("name") or m["id"], "réglages": m.get("defaults", {}),
                      "fonctions": m.get("features") or []} for m in _models(kind)]
    return out


def _gen(kind, a, prefer):
    ms = _models(kind)
    if not ms:
        raise RuntimeError(f"aucun modèle de {kind} installé (onglet {'Image' if kind == 'image' else 'Vidéo'} du launcher)")
    m = next((x for x in ms if x["id"] == a.get("modele")), None)
    if a.get("modele") and not m:
        raise RuntimeError(f"modèle inconnu ou pas installé : {a['modele']} (voir ialauncher_modeles)")
    m = m or next((x for x in ms if x["id"] == prefer), ms[0])
    d = m.get("defaults", {})
    req = {"kind": kind, "model": m["id"], "prompt": a["prompt"], "seed": int(a.get("graine", -1)),
           "negative": (a.get("negatif", "") + (", " + d["negative_prompt"] if d.get("negative_prompt") else "")).strip(", ")
           if d.get("negative") else "",
           "width": int(a.get("largeur") or d.get("width", 1024)), "height": int(a.get("hauteur") or d.get("height", 1024)),
           "steps": int(a.get("etapes") or d.get("steps", 20)), "cfg": float(d.get("cfg", 1.0)),
           "sampler": d.get("sampler", ""), "scheduler": d.get("scheduler", ""), "opts": {"offload": "auto", "flash_attn": True}}
    for k in ("high_noise_steps", "flow_shift", "clip_skip"):
        if d.get(k) is not None:
            req[k] = d[k]
    if kind == "image":
        req["batch"] = max(1, min(4, int(a.get("nombre", 1))))
    else:
        req["fps"] = int(a.get("ips") or d.get("fps") or 16)
        req["frames"] = int(a.get("images") or d.get("frames") or 4 * int(req["fps"] * 3 / 4) + 1)   # ≈ 3 s
    res = wait(api("/api/gen/run", req)["job"])
    root = paths.outputs_dir()
    files = [str(root / f["url"].split("/outputs/", 1)[1]) for f in res["files"]]
    return {"fichiers": files, "modèle": m["id"], "graine": res.get("seed"), "secondes": res.get("seconds"),
            "pour_les_envoyer": "écris le chemin absolu de chaque fichier dans ta réponse : il est joint au message"}


def image(a):
    return _gen("image", a, "z-image-turbo")


def video(a):
    return _gen("video", a, "wan2.2-t2v-a14b")


def _texte_resume(item):
    m, s = item.get("meta", {}), item.get("summary") or {}
    out = [f"{m.get('title', '')} — {m.get('channel') or m.get('author') or ''}".strip(" —")]
    for p in s.get("points", []):
        out.append(f"• {p.get('phrase', '')}")
        for d in p.get("detail", []):
            out.append(f"  - {d.get('texte', '')}" + (f" ({d['qui']})" if d.get("qui") else ""))
            out += [f"    · {x}" for x in d.get("plus", [])]
    if s.get("divers"):
        out.append("Divers :")
        out += [f"  - {d['texte']}" + (f" ({d['qui']})" if d.get("qui") else "") for d in s["divers"]]
    if s.get("sujets"):
        out.append("Sujets : " + ", ".join(map(str, s["sujets"])))
    return "\n".join(out)


def youtube(a):
    r = api("/api/youtube/run", {"url": a["url"], "again": bool(a.get("refaire"))})
    return _texte_resume(r["item"] if "item" in r else wait(r["job"]))


def _date(t):
    return time.strftime("%Y-%m-%d", time.localtime(t)) if isinstance(t, (int, float)) else t


def podcast(a):
    look = api("/api/podcasts/lookup", {"url": a["url"]})
    eid = a.get("episode") or look.get("episode")
    if not eid:
        return {"podcast": look["feed"]["title"], "à_faire": "rappelle cet outil avec « episode » = l'id choisi",
                "épisodes": [{"id": e["id"], "titre": e["title"], "date": _date(e.get("date"))}
                             for e in look["episodes"][:15]]}
    ep = next((e for e in look["episodes"] if e["id"] == eid), {})
    r = api("/api/podcasts/run", {"id": eid, "url": look["feed"]["url"], "title": ep.get("title", ""),
                                  "again": bool(a.get("refaire"))})
    return _texte_resume(r["item"] if "item" in r else wait(r["job"]))


S = lambda **p: p  # noqa: E731
TOOLS = [
    ("ialauncher_etat", etat, "État d'IA Launcher sur le PC : tâches en cours ou en attente (générations, résumés), modèles chargés.",
     {}, []),
    ("ialauncher_modeles", modeles, "Modèles d'image et de vidéo installés dans IA Launcher, avec leurs réglages conseillés.", {}, []),
    ("ialauncher_image", image,
     "Génère une ou plusieurs images en local avec IA Launcher (attend son tour dans la file des générations). "
     "Renvoie les chemins des fichiers : écris-les dans ta réponse pour qu'ils soient envoyés. "
     "Prompt en anglais, détaillé. Modèle par défaut : z-image-turbo.",
     {"prompt": S(type="string", description="description de l'image, en anglais de préférence"),
      "modele": S(type="string", description="id d'un modèle (ialauncher_modeles) ; défaut z-image-turbo"),
      "negatif": S(type="string", description="ce qu'il ne faut pas voir (modèles qui l'acceptent)"),
      "largeur": S(type="integer"), "hauteur": S(type="integer"), "etapes": S(type="integer"),
      "graine": S(type="integer", description="-1 = aléatoire"), "nombre": S(type="integer", description="1 à 4 images")},
     ["prompt"]),
    ("ialauncher_video", video,
     "Génère une courte vidéo en local avec IA Launcher (plusieurs minutes ; attend son tour dans la file). "
     "Renvoie le chemin du fichier : écris-le dans ta réponse pour qu'il soit envoyé.",
     {"prompt": S(type="string", description="description de la scène et du mouvement, en anglais de préférence"),
      "modele": S(type="string", description="id d'un modèle vidéo (ialauncher_modeles)"),
      "negatif": S(type="string"), "largeur": S(type="integer"), "hauteur": S(type="integer"),
      "images": S(type="integer", description="nombre d'images (durée = images / ips)"), "ips": S(type="integer"),
      "graine": S(type="integer")},
     ["prompt"]),
    ("ialauncher_resume_youtube", youtube,
     "Résume une vidéo YouTube avec IA Launcher (sous-titres ou transcription Whisper, puis résumé). Un résumé déjà fait "
     "est renvoyé tout de suite ; sinon plusieurs minutes.",
     {"url": S(type="string", description="adresse de la vidéo"), "refaire": S(type="boolean", description="refaire un résumé existant")},
     ["url"]),
    ("ialauncher_resume_podcast", podcast,
     "Résume un épisode de podcast avec IA Launcher (transcription Whisper puis résumé). Lien d'un épisode (Apple Podcasts, "
     "page de l'épisode) : résumé directement. Lien d'un podcast (flux RSS, page) : renvoie ses derniers épisodes, puis "
     "rappelle l'outil avec « episode ».",
     {"url": S(type="string"), "episode": S(type="string", description="id d'un épisode renvoyé par un premier appel"),
      "refaire": S(type="boolean")},
     ["url"]),
]


# ---------------------------------------------------------------- protocole MCP
def send(msg):
    with _out:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def call(mid, params):
    name, args = params.get("name"), params.get("arguments") or {}
    fn = next((t[1] for t in TOOLS if t[0] == name), None)
    try:
        if not fn:
            raise RuntimeError(f"outil inconnu : {name}")
        r = fn(args)
        text = r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, indent=1)
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": False}})
    except Exception as e:  # noqa: BLE001 — l'erreur va à l'agent, qui l'explique
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"Erreur : {e}"}], "isError": True}})


def main():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if mid is None:            # notification (initialized, cancelled…)
            continue
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "ialauncher", "version": "1"},
                "instructions": "Outils du PC de l'utilisateur (IA Launcher) : images, vidéos, résumés YouTube et podcasts, "
                                "en local. Une génération attend la fin des précédentes."}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r}}
                for n, _, d, p, r in TOOLS]}})
        elif method == "tools/call":
            threading.Thread(target=call, args=(mid, params), daemon=True).start()
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"méthode inconnue : {method}"}})


if __name__ == "__main__":
    main()
