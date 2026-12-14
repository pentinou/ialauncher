"""Serveur HTTP local : sert l'interface (dossier ui/) et une API JSON. Bibliothèque
standard uniquement (ThreadingHTTPServer). Le chat est relayé vers llama-server
en flux (SSE) pour éviter tout souci de CORS."""
import json
import mimetypes
import os
import shutil
import sys
import threading
import time
import traceback
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote, quote

from . import (hardware, engine, flyx, jobs, journal, models, catalog, estimate, recommend, presets, paths, agents,
               sdcpp, music, gen_catalog, services, storage, civitai, updates, youtube, podcast, cleanup, hermes,
               comfyui, studio, sound, optimize)
from .server import SERVER

UI_DIR = Path(__file__).resolve().parent.parent / "ui"
_HW = {"data": None, "at": 0}
_LOCK = threading.Lock()
# Dernière requête reçue (hors /api/activity) : le portier à la demande (ondemand.py)
# s'en sert pour savoir si quelqu'un utilise encore le launcher avant de l'arrêter.
# « usage » : dernière vraie utilisation (action, appel au relais, tâche, réponse de
# llama-server), sans le suivi périodique d'un onglet ouvert ; sert au déchargement automatique.
_ACTIVITE = {"derniere": time.time(), "usage": time.time()}
DECHARGE_DEFAUT = 10   # minutes sans utilisation avant de décharger les modèles ; 0 = jamais


def activite():
    """Ce qui empêche d'arrêter le launcher : tâches en cours (téléchargement,
    compilation, génération) et requêtes que llama-server est en train de traiter
    (agents qui lui parlent directement, sans passer par le launcher)."""
    taches = [j.label for j in jobs.running()]
    llm = 0
    if SERVER.state == "ready":
        try:
            if SERVER.flyx:
                llm = flyx.busy(SERVER.base_url())
            else:
                with urllib.request.urlopen(SERVER.base_url() + "/slots", timeout=3) as r:
                    llm = sum(1 for s in json.loads(r.read()) if s.get("is_processing"))
        except Exception:   # /slots désactivé ou serveur occupé à démarrer : on ne bloque pas
            pass
    return {"derniere_requete": _ACTIVITE["derniere"], "derniere_utilisation": _ACTIVITE["usage"],
            "taches": taches, "llm_en_cours": llm,
            "occupe": bool(taches or llm)}


def decharge_minutes():
    return int(engine.load_config().get("unload_idle_min", DECHARGE_DEFAUT))


def _decharger_si_inactif():
    """Arrête llama-server, sd-server, ACE-Step et ComfyUI (RAM et VRAM libérées) après
    « unload_idle_min » minutes sans utilisation ; le launcher, lui, reste ouvert."""
    while True:
        time.sleep(30)
        try:
            if activite()["occupe"]:
                _ACTIVITE["usage"] = time.time()
                continue
            mins = decharge_minutes()
            if mins and time.time() - _ACTIVITE["usage"] > mins * 60:
                arretes = services.claim_gpu("aucun")
                if arretes:
                    journal.log(f"déchargement automatique après {mins} min sans utilisation : {', '.join(arretes)}")
        except Exception:  # noqa: BLE001
            journal.log(f"erreur du déchargement automatique :\n{traceback.format_exc()}")


def hw_inventory(max_age=30):
    with _LOCK:
        if not _HW["data"] or time.time() - _HW["at"] > max_age:
            _HW["data"] = hardware.inventory()
            _HW["at"] = time.time()
        return _HW["data"]


def hw_for_estimate():
    """Inventaire + VRAM libre réellement vue par le moteur (--list-devices), qui
    peut différer de nvidia-smi (WSL2 notamment) : on garde la plus prudente."""
    hw = json.loads(json.dumps(hw_inventory()))
    live = hardware.live()
    # Serveur en cours : la mémoire qu'il occupe est celle du modèle qu'on estime — on
    # repart de l'état d'avant lancement, sinon tout « ne tient plus ».
    if SERVER.baseline and SERVER.proc is not None and SERVER.proc.poll() is None:
        live = SERVER.baseline
    for g in hw["gpus"]:
        for l in live["gpus"]:
            if l["index"] == g["index"]:
                g["vram_used"], g["vram_free"] = l["vram_used"], l["vram_free"]
    hw["ram"] = live["ram"]
    hw["disk"] = live["disk"]
    return hw


def _model_profile(spec):
    """spec = {"id": modèle local} ou {"repo", "file", "size"} (distant)."""
    if spec.get("id"):
        m = models.find(spec["id"])
        if not m:
            raise ValueError("modèle introuvable")
        p = models.profile_local(m["path"])
        return p, m, True
    if spec.get("repo") and spec.get("file"):
        p = models.profile_remote(spec["repo"], spec["file"], int(spec.get("size") or 0))
        m = {"name": spec["file"], "path": "", "size": p["file_size"], "repo": spec["repo"], "file": spec["file"]}
        return p, m, False
    raise ValueError("modèle non précisé")


def _draft_profile(cfg):
    d = cfg.get("draft_model")
    if cfg.get("spec_type", "").startswith("draft") and d and os.path.exists(d):
        try:
            return models.profile_local(d)
        except Exception:
            return None
    return None


def _estimate_ctx(spec, cfg):
    p, m, present = _model_profile(spec)
    hw = hw_for_estimate()
    cfg = dict(cfg)
    cfg["model_present"] = present
    cfg["models_dir_bytes"] = models.models_dir_bytes()
    if m.get("mmproj") and not p.get("mmproj_bytes"):
        try:
            cfg["mmproj_size"] = os.path.getsize(m["mmproj"])
        except OSError:
            pass
    return p, m, hw, cfg


YOUTUBE_CTX = 65536   # ≈ 4 h de parole ; le cache de contexte du 27B y prend 4 Go
STUDIO_CTX = 32768    # projets vidéo (mode Expert) : histoire, fiches et découpage


def _server_ctx():
    """Contexte réel du llama-server lancé (il peut l'avoir réduit pour tenir en VRAM)."""
    try:
        with urllib.request.urlopen(SERVER.base_url() + "/props", timeout=5) as r:
            return json.loads(r.read())["default_generation_settings"]["n_ctx"]
    except (OSError, ValueError, KeyError):
        return (SERVER.cfg or {}).get("ctx", 8192) or YOUTUBE_CTX


def _llm_for_youtube(job, need=0, mid=None, where="menu « Modèle » de l'onglet YouTube", ctx=YOUTUBE_CTX):
    """Adresse du llama-server pour l'onglet YouTube : celui qui tourne (quel que soit son
    modèle), sinon le modèle des résumés (ou `mid`, ex. celui des projets vidéo), lancé avec la configuration conseillée et un
    contexte de 64k (ou `ctx`). `need` : jetons à lire et à écrire ; s'ils ne tiennent pas dans le
    contexte du modèle lancé, il est relancé à 64k (ou `ctx`). Appelé dans une tâche de la file « gen » :
    une génération d'image ou de musique en cours est d'abord terminée."""
    if need > YOUTUBE_CTX:
        raise RuntimeError(f"vidéo trop longue pour le modèle : {need} jetons à lire, {YOUTUBE_CTX} au plus (≈ 4 h de parole)")
    if SERVER.state == "ready" and SERVER.flyx:
        # FLYX n'a pas /tokenize ni /props, et Whisper doit pouvoir tourner à côté
        job.set(detail="relance du modèle avec llama.cpp (FLYX ne sert pas aux résumés)…")
        SERVER.stop()
    if SERVER.state == "ready" and need > _server_ctx():
        job.set(detail=f"relance du modèle avec un contexte de {ctx // 1024}k ({need} jetons à lire)…")
        SERVER.stop()
    if SERVER.state == "ready":
        return SERVER.base_url()
    if SERVER.state != "starting":
        mid = mid or youtube.model_id()
        m = models.find(mid) if mid else None
        if not m:
            raise RuntimeError(f"aucun modèle choisi ({where})")
        job.set(detail=f"chargement du modèle {m['name']}…")
        if services.claim_gpu("llama"):   # carte libérée AVANT l'estimation, qui lit la VRAM libre
            time.sleep(3)
        p, _, hw, cfg = _estimate_ctx({"id": mid}, {})
        cfg = recommend.recommend(p, hw, "balanced", _draft_profile(cfg), cfg)["cfg"]
        for k in ("mmproj_size", "model_present", "models_dir_bytes"):
            cfg.pop(k, None)
        cfg["ctx"] = ctx
        # Pas de MTP ici : à 64k, Whisper (lancé sans libérer la carte) n'aurait plus la
        # place, et un résumé génère trop peu de jetons pour que le gain compte.
        cfg["spec_type"] = "none"
        SERVER.start(cfg, m)
    while SERVER.state == "starting":
        if job.cancel_requested:
            raise RuntimeError("annulé pendant le chargement du modèle")
        time.sleep(1)
    if SERVER.state != "ready":
        raise RuntimeError("le modèle n'a pas démarré : " + (SERVER.status().get("error") or "voir l'onglet Journaux"))
    if need > _server_ctx():
        raise RuntimeError(f"vidéo trop longue : {need} jetons à lire, le modèle n'a pu prendre qu'un contexte de {_server_ctx()}")
    return SERVER.base_url()


def _llm_for_hermes(job):
    """llama-server avec le modèle de Hermes (onglet Hermes), lancé avec le réglage « agent »
    du launcher et le contexte choisi dans l'onglet. Un autre modèle lancé est remplacé, une fois
    ses requêtes en cours terminées. Appelé dans une tâche de la file « gen »."""
    s = hermes.settings()
    m = models.find(s["model"]) if s["model"] else None
    if not m:
        raise RuntimeError("aucun modèle choisi pour Hermes (onglet Hermes)")
    if SERVER.state == "ready" and not SERVER.flyx and (SERVER.model or {}).get("id") == m["id"] \
            and _server_ctx() >= s["ctx"]:
        return SERVER.base_url()
    if SERVER.state != "starting":
        while SERVER.state == "ready" and activite()["llm_en_cours"]:
            job.set(detail="attente de la fin d'une réponse du modèle déjà lancé…")
            if job.cancel_requested:
                raise RuntimeError("annulé")
            time.sleep(2)
        job.set(detail=f"chargement du modèle {m['name']}…")
        if services.claim_gpu("aucun"):   # carte libérée AVANT l'estimation, qui lit la VRAM libre
            time.sleep(3)
        p, _, hw, cfg = _estimate_ctx({"id": m["id"]}, {})
        cfg = recommend.recommend(p, hw, "agent", _draft_profile(cfg), cfg)["cfg"]
        for k in ("mmproj_size", "model_present", "models_dir_bytes"):
            cfg.pop(k, None)
        cfg["ctx"] = s["ctx"]   # pas plus : Whisper (résumés) doit pouvoir tourner à côté
        SERVER.start(cfg, m)
        journal.log(f"Hermes : chargement de {m['name']} (contexte {cfg['ctx']})")
    while SERVER.state == "starting":
        if job.cancel_requested:
            raise RuntimeError("annulé pendant le chargement du modèle")
        time.sleep(1)
    if SERVER.state != "ready":
        raise RuntimeError("le modèle n'a pas démarré : " + (SERVER.status().get("error") or "voir l'onglet Journaux"))
    if (SERVER.model or {}).get("id") != m["id"]:
        raise RuntimeError("un autre modèle vient d'être lancé depuis le launcher")
    return SERVER.base_url()


def _podcast_job(furl, eid, who="", title=""):
    """Tâche « résumé d'un épisode » dans la file des générations ; celle déjà en cours pour
    le même épisode si elle existe (clic pendant un résumé automatique, double clic…)."""
    j = next((x for x in jobs.running("podcast") if getattr(x, "episode", None) == eid), None)
    if not j:
        j = jobs.start("podcast", f"Résumé podcast — {title or eid}", lambda job: podcast.run(job, furl, eid, _llm_for_youtube),
                       queue="gen", who=who)
        j.episode = eid
    return j


def _titre_youtube(job, vid):
    t = youtube.oembed_title(vid)
    if t and job.label.endswith(vid):
        job.label = f"Résumé YouTube — {t}"


PODCAST_CHECK = 3600   # vérification des abonnements dus : au démarrage, puis toutes les heures


def _suivre_podcasts():
    while True:
        try:
            n = podcast.check(lambda f, e: _podcast_job(f["url"], e["id"], "suivi des podcasts", e["title"]))
            if n:
                journal.log(f"podcasts suivis : {n} nouvel(s) épisode(s) à résumer")
        except Exception:  # noqa: BLE001
            journal.log(f"erreur du suivi des podcasts :\n{traceback.format_exc()}")
        time.sleep(PODCAST_CHECK)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # silence
        pass

    def log_request(self, code="-", size="-"):
        """Journal : les actions (POST) et les refus ou erreurs, pas les GET de suivi (1 par seconde)."""
        try:
            code = int(code)
        except (TypeError, ValueError):
            code = 0
        err, self._err = getattr(self, "_err", ""), ""   # connexion keep-alive : ne pas le reporter
        if self.command == "POST" or code >= 400:
            journal.log(f"{self._who()} {self.command} {self.path} → {code}{' : ' + err if err else ''}")

    def _who(self):
        """Qui demande : l'IP réelle (derrière YunoHost et le portier) et le type d'appareil."""
        ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()
        ua = self.headers.get("User-Agent", "")
        if ua.startswith("Hermes"):   # outils du launcher appelés par l'agent (hermes_mcp.py)
            return "Hermes"
        dev = next((k for k in ("Android", "iPhone", "iPad", "Windows", "Macintosh", "Linux") if k in ua), "?")
        return f"{ip} ({dev})"

    # ---------------------------------------------------------------- utilitaires
    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._err = str(obj.get("error") or "")[:300] if code >= 400 and isinstance(obj, dict) else ""
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def _file(self, path):
        p = (UI_DIR / path).resolve()
        if not str(p).startswith(str(UI_DIR)) or not p.is_file():
            self.send_error(404)
            return
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(str(p))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path != "/api/activity":
            _ACTIVITE["derniere"] = time.time()
        if u.path.startswith(("/proxy/", "/hermes/")):
            _ACTIVITE["usage"] = time.time()
        try:
            self._get(u.path, q)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            journal.log(f"erreur sur GET {self.path} :\n{traceback.format_exc()}")
            self._json({"error": str(e)}, 500)

    def _get(self, path, q):
        if path.startswith("/proxy/"):
            return self._proxy("GET", path[len("/proxy"):], b"")
        if path == "/hermes/v1/models":   # sans charger le modèle : Hermes le demande au démarrage
            return self._json({"object": "list", "data": [{"id": hermes.ALIAS, "object": "model", "owned_by": "ialauncher"}]})
        if path.startswith("/hermes/"):   # sondes de Hermes (type de serveur…) : ni file ni chargement
            if SERVER.state == "ready":
                return self._proxy("GET", path[len("/hermes"):], b"")
            return self._json({"error": {"message": "modèle pas encore chargé", "type": "not_found"}}, 404)
        if path == "/":
            return self._file("index.html")
        if path.startswith("/static/"):
            return self._file(path[len("/static/"):])
        if path == "/api/hardware":
            return self._json(hw_inventory(max_age=0 if q.get("refresh") else 30))
        if path == "/api/activity":
            return self._json(activite())
        if path == "/api/youtube":
            return self._json({"tools": youtube.status(), "history": youtube.history(), "lang": youtube.summary_lang(),
                               "model": youtube.model_id(),
                               "llm": SERVER.status()["model"] if SERVER.state == "ready" and not SERVER.flyx else None})
        if path == "/api/youtube/thumb":
            data = youtube.thumb(q.get("id", ""))
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=604800")   # une miniature ne change pas
            self.end_headers()
            return self.wfile.write(data)
        if path == "/api/youtube/item":
            rec = youtube.load(q.get("id", ""))
            return self._json(youtube.public(rec) if rec else {"error": "vidéo inconnue"}, 200 if rec else 404)
        if path == "/api/youtube/mp3":
            return self._json({"files": youtube.mp3_list()})
        if path == "/api/youtube/mp3/file":
            f = youtube.mp3_file(q.get("name", ""))
            if not f:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(f.stat().st_size))
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(f.name))
            self.end_headers()
            with open(f, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, 1 << 20)
            return
        if path == "/api/podcasts":
            subs = podcast.feeds()
            ids = {f["id"] for f in subs}
            return self._json({"tools": youtube.status(), "feeds": [podcast._public_feed(f) for f in subs],
                               "singles": [h for h in podcast.history() if h["feed"] not in ids],   # épisodes isolés
                               "lang": youtube.summary_lang(), "model": youtube.model_id(),
                               "llm": SERVER.status()["model"] if SERVER.state == "ready" and not SERVER.flyx else None,
                               "running": {j.episode: j.id for j in jobs.running("podcast") if getattr(j, "episode", None)}})
        if path == "/api/podcasts/episodes":
            return self._json({"episodes": podcast.feed_episodes(q.get("feed", ""))})
        if path == "/api/podcasts/item":
            rec = podcast.load(q.get("id", ""))
            return self._json(youtube.public(rec) if rec else {"error": "épisode inconnu"}, 200 if rec else 404)
        if path == "/api/podcasts/thumb":
            data = podcast.thumb(q.get("id", ""))
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=604800")
            self.end_headers()
            return self.wfile.write(data)
        if path == "/api/autounload":
            return self._json({"minutes": decharge_minutes()})
        if path == "/api/live":
            return self._json({**hardware.live(), "paused": jobs.paused,
                               "waiting": len([j for j in jobs.running() if j.queue == "gen"])})
        if path == "/api/engine":
            return self._json(engine.status())
        if path == "/api/flyx":
            return self._json(flyx.status())
        if path == "/api/jobs":
            # toutes les tâches en cours (une rafale de requêtes Hermes ne les cache pas), puis les 20 dernières finies
            lst = jobs.all_jobs()
            out = [j.to_dict() for j in lst if j.state == "running"] + [j.to_dict() for j in lst if j.state != "running"][:20]
            if q.get("light"):      # liste de la barre de gauche : sans les journaux
                for d in out:
                    d.pop("log")
            return self._json(out)
        if path == "/api/logs":
            return self._json(journal.files())
        if path.startswith("/api/logs/"):
            try:
                return self._json(journal.tail(unquote(path[len("/api/logs/"):]), int(q.get("lines", 500))))
            except ValueError as e:
                return self._json({"error": str(e)}, 404)
        if path.startswith("/api/jobs/"):
            j = jobs.get(path.split("/")[3])
            return self._json(j.to_dict() if j else {"error": "inconnu"}, 200 if j else 404)
        if path == "/api/models":
            return self._json({"models": models.scan(), "dirs": [{"label": l, "path": str(p), "kind": k} for l, p, k in models.source_dirs()],
                               "models_dir": str(paths.models_dir()), "models_dir_bytes": models.models_dir_bytes()})
        if path == "/api/models/profile":
            m = models.find(q.get("id", ""))
            if not m:
                return self._json({"error": "modèle introuvable"}, 404)
            p = models.profile_local(m["path"])
            return self._json({"profile": _slim(p), "model": m})
        if path == "/api/catalog":
            return self._json({"entries": catalog.CATALOG, "tags": catalog.TAG_HELP})
        if path == "/api/hf/repo":
            return self._json(models.hf_repo(q["repo"]))
        if path == "/api/hf/search":
            return self._json(models.hf_search(q.get("q", ""), int(q.get("limit", 20))))
        if path == "/api/hf/profile":
            p = models.profile_remote(q["repo"], q["file"], int(q.get("size") or 0))
            return self._json({"profile": _slim(p)})
        if path == "/api/optimize":   # réglage mesuré pour ce modèle et cet objectif ({} sans)
            m = models.find(q.get("id", ""))
            return self._json((optimize.get(m, q.get("goal", "balanced"), hw_inventory()) if m else None) or {})
        if path == "/api/presets":
            return self._json(presets.list_all())
        if path == "/api/server":
            return self._json(SERVER.status())
        if path == "/api/agents":
            st = SERVER.status()
            port = st["port"] or int(q.get("port", 8080))
            alias = st.get("alias") or q.get("alias") or "modele"
            ctx = int((st.get("cfg") or {}).get("ctx") or q.get("ctx") or 32768)
            base = f"http://127.0.0.1:{port}"
            proxy = f"http://127.0.0.1:{self.server.server_address[1]}/proxy"
            return self._json({"installed": agents.installed(), "base_url": base, "alias": alias, "ctx": ctx,
                               "specs": agents.specs(base, alias, ctx, proxy, st.get("vision", False)),
                               "ready": st["state"] == "ready"})
        if path.startswith("/outputs/"):
            return self._output(path[len("/outputs/"):])
        if path == "/api/gen/status":
            return self._json({"sd": sdcpp.status(), "music": music.status()})
        # ---- vidéo, mode Expert : projets (studio.py) et ComfyUI
        if path == "/api/studio":
            return self._json({"projects": studio.projects(), "model": studio.model_id(), "comfy": comfyui.status(),
                               "llm": SERVER.status()["model"] if SERVER.state == "ready" and not SERVER.flyx else None,
                               "vision": SERVER.state == "ready" and SERVER.vision,
                               "image_model": (studio.image_model() or {}).get("name"),
                               "wan": {m["id"]: m["installed"] for m in sdcpp.models("video")
                                       if m["id"] in ("wan2.2-t2v-a14b", "wan2.2-i2v-a14b")},
                               "lightning": {k: comfyui.lightning_installed(k == "i2v") for k in ("t2v", "i2v")},
                               "fast": studio.fast(), "sound": sound.status()})
        if path == "/api/studio/project":
            return self._json(studio.load(q.get("id", "")))
        if path == "/api/studio/asset":
            f = studio.asset_path(q.get("id", ""), q.get("f", ""))
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(str(f))[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=604800")   # un fichier d'image ne change jamais
            self.end_headers()
            return self.wfile.write(data)
        if path == "/api/gen/models":
            return self._json({"models": sdcpp.models(q.get("kind", "image")), "tags": gen_catalog.TAG_HELP,
                               "families": sdcpp.families(),
                               "webui": [str(w) for w in sdcpp.webui_installs()]})
        if path == "/api/gen/previews":
            return self._json(sdcpp.previews(q.get("kind", "image")))
        if path == "/api/gen/loras":
            return self._json(sdcpp.loras(q.get("model", "")))
        if path == "/api/gen/outputs":
            return self._json(sdcpp.outputs(q.get("kind", "image")))
        if path == "/api/gen/grids/pending":
            return self._json(sdcpp.grids_pending(q.get("kind", "image")))
        if path == "/api/gen/outputs/dir":
            return self._json(sdcpp.outputs_info())
        if path == "/api/storage":
            return self._json(storage.scan())
        if path == "/api/cleanup/settings":
            return self._json(cleanup.settings())
        if path == "/api/cleanup":
            return self._json({"soon": cleanup.status(seen=True), "days": cleanup.UNUSED_DAYS})
        if path == "/api/civitai/base-prefill":
            return self._json(updates.prefill_base(q.get("model", "0"), q.get("version", "0")))
        if path == "/api/civitai/search":
            return self._json(civitai.search(q.get("q", ""), q.get("type", "Checkpoint"), q.get("family", ""),
                                             q.get("sort", "Most Downloaded"), q.get("cursor", "")))
        if path == "/api/updates/engines":
            return self._json({"engines": updates.engines()})
        if path == "/api/updates/models":
            return self._json(updates.scan(force=q.get("refresh") == "1"))
        if path == "/api/updates/prefill":
            return self._json(updates.prefill(q["ref"], q["repo"], q.get("type", "version")))
        if path == "/api/updates/user":
            return self._json(updates.load_user())
        if path == "/api/hermes":
            return self._json(hermes.status())
        if path == "/api/hermes/sessions":
            return self._json({"sessions": hermes.sessions()})
        if path == "/api/hermes/messages":
            return self._json({"messages": hermes.messages(q.get("id", ""))})
        if path == "/api/hermes/icon":    # logo de Hermes, pris dans son installation (pas copié dans ce dépôt)
            f = hermes.root() / "hermes-agent" / "assets" / "icon-master.svg"
            if not f.is_file():
                self.send_error(404)
                return
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/paths":
            return self._json({"home": str(paths.home()), "models": str(paths.models_dir()),
                               "engines": str(paths.engines_dir()), "logs": str(paths.logs_dir())})
        self.send_error(404)

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        u = urlparse(self.path)
        _ACTIVITE["derniere"] = _ACTIVITE["usage"] = time.time()
        try:
            if u.path.startswith("/proxy/"):
                n = int(self.headers.get("Content-Length") or 0)
                return self._proxy("POST", u.path[len("/proxy"):] + ("?" + u.query if u.query else ""), self.rfile.read(n))
            if u.path.startswith("/hermes/"):
                n = int(self.headers.get("Content-Length") or 0)
                return self._hermes_relay("POST", u.path[len("/hermes"):], self.rfile.read(n))
            if u.path == "/api/gen/grid/png":           # morceau binaire de la grille d'un tableau X/Y/Z
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                return self._json(sdcpp.grid_png_part(q.get("kind", "image"), q.get("dir", ""), q.get("token", ""),
                                                      int(q.get("offset", 0)), data, q.get("last") == "1"))
            if u.path == "/api/podcasts/import":       # fichier envoyé tel quel (sauvegarde Podcast Addict, OPML)
                items = podcast.parse_import(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                if not items:
                    return self._json({"error": "aucun abonnement dans ce fichier"}, 400)
                new = podcast.import_subs(items)
                j = jobs.start("podcast-import", f"Import de {len(new)} podcast{'s' if len(new) > 1 else ''}",
                               lambda job: podcast.refresh(job, new), who=self._who()) if new else None
                return self._json({"found": len(items), "added": len(new), "job": j.to_dict() if j else None})
            body = self._body()
            self._post(u.path, body)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            journal.log(f"erreur sur POST {self.path} :\n{traceback.format_exc()}")
            self._json({"error": str(e)}, 500)

    def _post(self, path, b):
        if path == "/api/engine/install":
            if jobs.running("engine"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            j = jobs.start("engine", f"Installation du moteur — {b.get('label', '')}",
                           lambda job: engine.install(job, b["method"], b.get("variant", ""), b.get("label", "")))
            return self._json({"job": j.to_dict()})
        if path == "/api/flyx/install":
            if jobs.running("flyx"):
                return self._json({"error": "une installation de FLYX est déjà en cours"}, 409)
            return self._json({"job": jobs.start("flyx", "Installation de FLYX", flyx.install).to_dict()})
        if path == "/api/engine/custom":
            p = b.get("path", "")
            if not os.path.isfile(p):
                return self._json({"error": "fichier introuvable"}, 400)
            engine.set_bin(p)
            return self._json(engine.status())
        if path == "/api/engine/select":
            engine.set_bin(b["path"])
            return self._json(engine.status())
        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            j = jobs.get(path.split("/")[3])
            if j:
                j.cancel_requested = True
            return self._json({"ok": bool(j)})
        if path == "/api/models/delete":
            models.delete(b["id"])
            return self._json({"ok": True})
        if path == "/api/models/dirs":
            d = b.get("path", "")
            if not os.path.isdir(d):
                return self._json({"error": "dossier introuvable"}, 400)
            models.add_dir(d)
            return self._json({"ok": True})
        if path == "/api/hf/download":
            j = jobs.start("download", f"Téléchargement — {Path(b['file']).name}",
                           lambda job: models.download_hf(job, b["repo"], b["file"], int(b.get("size") or 0),
                                                          b.get("mmproj"), b.get("draft")))
            return self._json({"job": j.to_dict()})
        if path == "/api/hf/analyze":
            hw = hw_for_estimate()
            j = jobs.start("analyze", f"Analyse — {b['repo']}",
                           lambda job: models.analyze_repo(job, b["repo"], hw, b.get("goal", "balanced")))
            return self._json({"job": j.to_dict()})
        if path == "/api/estimate":
            p, m, hw, cfg = _estimate_ctx(b["model"], b.get("cfg") or {})
            e = estimate.estimate(p, cfg, hw, _draft_profile(cfg))
            return self._json({"estimate": e, "profile": _slim(p), "model": m})
        if path == "/api/recommend":
            p, m, hw, cfg = _estimate_ctx(b["model"], b.get("cfg") or {})
            r = recommend.recommend(p, hw, b.get("goal", "balanced"), _draft_profile(cfg), cfg)
            r["profile"] = _slim(p)
            return self._json(r)
        if path == "/api/optimize":
            m = models.find(b["model"].get("id", "")) if b.get("model") else None
            if not m:
                return self._json({"error": "le modèle doit être sur le disque pour être optimisé"}, 400)
            if jobs.running("optimize"):
                return self._json({"error": "une optimisation est déjà en cours"}, 409)
            goal = b.get("goal", "balanced")
            margin = min(2048, max(512, int(b.get("margin_mib") or 1024))) * 1024 ** 2
            p, _, hw, cfg = _estimate_ctx({"id": m["id"]}, {})
            cfg = recommend.recommend(p, hw, goal, None, cfg)["cfg"]
            cfg.update(port=int(b.get("port") or 8080), extra_args=b.get("extra_args") or "")
            j = jobs.start("optimize", f"Optimisation — {m['name']}",
                           lambda job: optimize.run(job, m, p, cfg, goal, margin, hw_inventory()),
                           queue="gen", who=self._who())
            return self._json({"job": j.to_dict()})
        if path == "/api/fit":
            return self._json(_run_fit(b))
        if path == "/api/cmdline":
            from .server import build_args, command_line, model_alias
            m = models.find(b["model"].get("id", "")) if b.get("model") else None
            path_ = m["path"] if m else "<modèle.gguf>"
            mm = (m or {}).get("mmproj") or None
            cfg = b.get("cfg") or {}
            if cfg.get("engine") == "flyx":
                return self._json({"cmd": command_line(str(flyx.bin_path() or "flyx"),
                                                        flyx.build_args(cfg, path_, mm, alias=model_alias(m or {})))})
            return self._json({"cmd": command_line(engine.current_bin() or "llama-server",
                                                    build_args(cfg, path_, mm, alias=model_alias(m or {})))})
        if path == "/api/presets":
            return self._json(presets.save(b["name"], b["model"], b["cfg"], b.get("id")))
        if path == "/api/presets/delete":
            presets.delete(b["id"])
            return self._json({"ok": True})
        if path == "/api/server/start":
            m = models.find(b["model"]["id"]) if b.get("model", {}).get("id") else None
            if not m:
                return self._json({"error": "modèle introuvable (il doit être sur le disque)"}, 400)
            services.claim_gpu("llama")
            SERVER.start(b["cfg"], m, b.get("mmproj"))
            return self._json(SERVER.status())
        if path == "/api/server/stop":
            SERVER.stop()
            return self._json(SERVER.status())
        if path == "/api/autounload":
            cfg = engine.load_config()
            cfg["unload_idle_min"] = max(0, int(b.get("minutes", DECHARGE_DEFAUT)))
            engine.save_config(cfg)
            return self._json({"minutes": cfg["unload_idle_min"]})
        if path == "/api/pause":
            # pause : tout est déchargé, les tâches restent en file (la tâche en cours repart au
            # début) jusqu'à « reprendre ». Gardée dans config.json : elle survit à un redémarrage.
            cfg = engine.load_config()
            cfg["paused"] = bool(b.get("on"))
            engine.save_config(cfg)
            n = jobs.pause(cfg["paused"])
            stopped = []
            if cfg["paused"]:
                stopped = services.claim_gpu("aucun")
                # une tâche interrompue a pu relancer son serveur entre-temps
                threading.Timer(3, lambda: services.claim_gpu("aucun")).start()
            journal.log(f"{'pause' if cfg['paused'] else 'reprise'} demandée par {self._who()} ({n} tâche(s) en file)")
            return self._json({"paused": jobs.paused, "waiting": n, "stopped": stopped})
        if path == "/api/unload":
            # tout décharger : les générations en cours sont annulées, sinon elles relanceraient leur serveur
            for j in jobs.running("gen"):
                j.cancel_requested = True
            return self._json({"stopped": services.claim_gpu("aucun")})
        if path == "/api/chat":
            return self._chat(b)
        # ---- image / vidéo / musique
        if path == "/api/gen/engine/install":
            if jobs.running("sd-engine"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            j = jobs.start("sd-engine", f"Installation de stable-diffusion.cpp — {b.get('label', '')}",
                           lambda job: sdcpp.install(job, b["method"], b.get("variant", ""), b.get("label", "")))
            return self._json({"job": j.to_dict()})
        if path == "/api/gen/download":
            e = gen_catalog.find(b["id"])
            if not e:
                return self._json({"error": "modèle inconnu"}, 404)
            label = f"Téléchargement — {e['name']}"
            if any(x.label == label for x in jobs.running("gen-download")):
                return self._json({"error": "ce modèle est déjà en cours de téléchargement"}, 409)
            j = jobs.start("gen-download", label, lambda job: sdcpp.download_model(job, b["id"]))
            return self._json({"job": j.to_dict()})
        if path == "/api/gen/run":
            # une seule génération à la fois sur la carte graphique : les suivantes (autre onglet,
            # autre navigateur, autre personne) attendent leur tour dans la file « gen »
            fn = music.generate if b.get("kind") == "music" else sdcpp.generate_grid if b.get("grid") else sdcpp.generate
            labels = {"image": "Image", "video": "Vidéo", "music": "Musique"}
            what = "Tableau " + "×".join(str(len(a["values"])) for a in b["grid"] if a.get("values")) if b.get("grid") \
                else labels.get(b.get("kind"), "Génération")
            j = jobs.start("gen", f"{what} — {b.get('prompt', '')[:50]}",
                           lambda job: fn(job, b), queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/studio/create":
            return self._json(studio.create(b.get("title", ""), b.get("plot", ""), b.get("duree", 60)))
        if path == "/api/studio/update":
            return self._json(studio.update(b["id"], b))
        if path == "/api/studio/delete":
            studio.delete(b["id"])
            return self._json({"ok": True})
        if path == "/api/studio/asset":
            return self._json(studio.add_asset(b["id"], b.get("name", ""), b.get("data", "")))
        if path == "/api/studio/asset/update":
            return self._json(studio.update_asset(b["id"], b["file"], b.get("name"), b.get("note")))
        if path == "/api/studio/asset/delete":
            return self._json(studio.delete_asset(b["id"], b["file"]))
        if path == "/api/studio/model":
            if not models.find(b.get("id", "")):
                return self._json({"error": "modèle introuvable"}, 400)
            studio.set_model(b["id"])
            return self._json({"model": studio.model_id()})
        if path == "/api/studio/fast":
            studio.set_fast(b.get("on"))
            return self._json({"fast": studio.fast()})
        if path == "/api/studio/ai":
            # le LLM passe par la file « gen » : une génération en cours sur la carte se termine d'abord
            labels = {"analyse": "lecture de l'idée", "etoffer": "version étoffée", "generer": "génération",
                      "corriger": "correction", "decrire": "description d'une image"}
            p = studio.load(b["id"])
            # 32k suffisent (un découpage complet ≈ 10k jetons) : à 64k, le 27B ne tient plus tout entier sur 24 Go
            llm = lambda job, need=0: _llm_for_youtube(job, need, studio.model_id(),
                                                       "menu « Modèle » du mode Expert de l'onglet Vidéo", STUDIO_CTX)
            j = jobs.start("studio", f"Projet « {p['title']} » — {labels.get(b.get('action'), b.get('action'))}"
                           + (f" ({b['stage']})" if b.get("stage") and b.get("action") in ("generer", "corriger") else ""),
                           lambda job: studio.ai(job, llm, b["id"], b["action"], b.get("stage"), b.get("instruction", ""),
                                                 b.get("index")), queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/studio/shot":
            p = studio.load(b["id"])
            j = jobs.start("gen", f"Vidéo — {p['title']}, plan {int(b['index']) + 1} (ComfyUI)",
                           lambda job: studio.shot_video(job, b["id"], int(b["index"])), queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/studio/fiche-image":
            p = studio.load(b["id"])
            nom = p["stages"]["personnages"][b["key"]][int(b["index"])]["nom"]
            j = jobs.start("studio", f"Projet « {p['title']} » — image de référence de « {nom} »",
                           lambda job: studio.fiche_image(job, b["id"], b["key"], int(b["index"])),
                           queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/studio/shot-image":
            p = studio.load(b["id"])
            j = jobs.start("studio", f"Projet « {p['title']} » — image de départ du plan {int(b['index']) + 1}",
                           lambda job: studio.shot_image(job, b["id"], int(b["index"])), queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/studio/shot-image/set":
            return self._json(studio.set_shot_image(b["id"], int(b["index"]), b.get("file", "")))
        if path == "/api/studio/take":
            return self._json(studio.set_take(b["id"], int(b["index"]), b["url"], b["action"]))
        if path in ("/api/studio/voice", "/api/studio/shot-voice", "/api/studio/shot-foley"):
            p, i = studio.load(b["id"]), int(b.get("index") or 0)
            if path == "/api/studio/voice":
                nom = "du narrateur" if b["key"] == "narrateur" else f"de « {studio._speaker(p, b['key'], i)['nom']} »"
                label, fn = f"voix {nom}", lambda job: studio.voice_design(job, b["id"], b["key"], i)
            elif path == "/api/studio/shot-voice":
                label, fn = f"répliques du plan {i + 1}", lambda job: studio.shot_voice(job, b["id"], i)
            else:
                label, fn = f"bruitages du plan {i + 1}", lambda job: studio.shot_foley(job, b["id"], i)
            j = jobs.start("studio", f"Projet « {p['title']} » — {label}", fn, queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/studio/voice/upload":
            return self._json(studio.voice_upload(b["id"], b["key"], int(b.get("index") or 0), b.get("data", ""),
                                                  b.get("texte", "")))
        if path == "/api/sound/install":
            if jobs.running("sound-install"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            what = "foley" if b.get("what") == "foley" else "tts"
            j = jobs.start("sound-install", f"Installation de {'ThinkSound' if what == 'foley' else 'Qwen3-TTS'}",
                           lambda job: sound.install(job, what))
            return self._json({"job": j.to_dict()})
        if path == "/api/studio/montage":
            p = studio.load(b["id"])   # ffmpeg, sans la carte graphique : pas de file d'attente
            j = jobs.start("studio", f"Projet « {p['title']} » — montage du film",
                           lambda job: studio.montage(job, b["id"]), who=self._who())
            return self._json({"job": j.to_dict()})
        if path == "/api/comfyui/install":
            if jobs.running("comfyui-install"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            j = jobs.start("comfyui-install", "Installation de ComfyUI", comfyui.install)
            return self._json({"job": j.to_dict()})
        if path == "/api/comfyui/stop":
            services.COMFY.stop()
            return self._json({"ok": True})
        if path == "/api/gen/stop":
            (services.MUSIC if b.get("service") == "music" else services.SD).stop()
            return self._json({"ok": True})
        if path == "/api/gen/dirs":
            if not os.path.isdir(b.get("path", "")):
                return self._json({"error": "dossier introuvable"}, 400)
            sdcpp.add_dir(b["path"])
            return self._json({"ok": True})
        if path == "/api/gen/outputs/dir":
            return self._json(sdcpp.set_outputs_dir(b.get("path", "")))
        if path == "/api/gen/outputs/open":
            sdcpp.open_outputs(b.get("kind", "image"))
            return self._json({"ok": True})
        if path == "/api/gen/outputs/keep":
            return self._json(sdcpp.keep_output(b["kind"], b["name"], bool(b.get("keep"))))
        if path == "/api/gen/adult-card":
            return self._json(sdcpp.set_adult_card(b["key"], bool(b.get("adult"))))
        if path == "/api/gen/outputs/adult":
            return self._json(sdcpp.flag_output(b["kind"], b["name"], "adult", bool(b.get("adult"))))
        if path == "/api/gen/outputs/delete":
            sdcpp.delete_output(b["kind"], b["name"])
            return self._json({"ok": True})
        if path == "/api/gen/models/delete":   # menu « ⋯ » d'une carte : même suppression que l'onglet Stockage
            i = "catalog:" + b["id"] if b.get("id") else cleanup._item_of(b.get("path"))
            if not i:
                raise RuntimeError("fichier utilisé en place (WebUI, autre dossier) : supprimez-le depuis ce programme")
            storage.delete(i)
            return self._json({"ok": True})
        if path == "/api/storage/delete":
            storage.delete(b["id"])
            return self._json({"ok": True})
        if path == "/api/cleanup/keep":
            cleanup.keep(b["id"], bool(b.get("always")))
            return self._json({"ok": True})
        if path == "/api/cleanup/unkeep":
            cleanup.unkeep(b["id"])
            return self._json({"ok": True})
        if path == "/api/cleanup/enable":
            cleanup.set_enabled(bool(b.get("on")))
            return self._json({"ok": True})
        if path == "/api/civitai/token":
            civitai.set_token(b.get("token", ""))
            return self._json({"ok": True})
        if path == "/api/civitai/download":
            label = f"Civitai — {b['model']['name']}"
            if any(x.label == label for x in jobs.running("gen-download")):
                return self._json({"error": "ce fichier est déjà en cours de téléchargement"}, 409)
            j = jobs.start("gen-download", label, lambda job: civitai.download_file(job, b["type"], b))
            return self._json({"job": j.to_dict()})
        if path == "/api/youtube/install":
            if jobs.running("youtube-install"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            j = jobs.start("youtube-install", "Installation de yt-dlp et Deno", youtube.install)
            return self._json({"job": j.to_dict()})
        if path == "/api/youtube/install-whisper":
            if jobs.running("youtube-install"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            j = jobs.start("youtube-install", "Installation de Whisper (whisper.cpp)", youtube.install_whisper)
            return self._json({"job": j.to_dict()})
        if path == "/api/youtube/run":
            vid = youtube.video_id(b.get("url", ""))
            if not vid:
                return self._json({"error": "ce n'est pas une adresse de vidéo YouTube"}, 400)
            rec = youtube.load(vid)
            if rec and not b.get("again"):
                return self._json({"item": youtube.public(rec)})
            # même file que les générations d'image, de vidéo et de musique : une seule chose à la
            # fois sur la carte graphique, dans l'ordre des demandes ; la même vidéo demandée deux
            # fois → la tâche déjà en file
            j = next((x for x in jobs.running("youtube") if getattr(x, "video", None) == vid), None)
            if not j:
                title = (rec or {}).get("meta", {}).get("title", "")
                j = jobs.start("youtube", f"Résumé YouTube — {title or vid}", lambda job: youtube.run(job, b["url"], _llm_for_youtube),
                               queue="gen", who=self._who())
                j.video = vid
                if not title:   # titre lu en tâche de fond, pour la file d'attente
                    threading.Thread(target=_titre_youtube, args=(j, vid), daemon=True).start()
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/youtube/model":
            if not models.find(b.get("id", "")):
                return self._json({"error": "modèle introuvable"}, 400)
            youtube.set_model(b["id"])
            return self._json({"model": youtube.model_id()})
        if path == "/api/youtube/lang":
            youtube.set_summary_lang(b.get("lang", ""))
            return self._json({"lang": youtube.summary_lang()})
        if path == "/api/youtube/delete":
            return self._json({"deleted": youtube.delete(b.get("ids") or [])})
        if path == "/api/youtube/mp3":
            url = b.get("url", "").strip()
            if not youtube.video_id(url):
                return self._json({"error": "adresse YouTube non reconnue"}, 400)
            j = jobs.start("youtube-mp3", f"MP3 — {url}", lambda job: youtube.mp3(job, url), who=self._who())
            return self._json({"job": j.to_dict()})
        if path == "/api/youtube/mp3/delete":
            f = youtube.mp3_file(b.get("name", ""))
            if f:
                f.unlink()
            return self._json({"files": youtube.mp3_list()})
        if path == "/api/youtube/ask":
            j = jobs.start("youtube", f"Question YouTube — {b['question'][:50]}",
                           lambda job: youtube.ask_saved(job, b["id"], b["question"], _llm_for_youtube),
                           queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/podcasts/add":
            return self._json(podcast.add(b.get("url", ""), bool(b.get("follow"))))
        if path == "/api/podcasts/follow":
            return self._json({"feed": podcast.set_follow(b["feed"], bool(b.get("follow")))})
        if path == "/api/podcasts/remove":
            podcast.remove(b["feed"])
            return self._json({"ok": True})
        if path == "/api/podcasts/check":   # le portier réveille le launcher pour ça (ondemand.py --podcasts)
            return self._json({"started": podcast.check(lambda f, e: _podcast_job(f["url"], e["id"], "suivi des podcasts", e["title"]))})
        if path == "/api/podcasts/lookup":
            return self._json(podcast.lookup(b.get("url", "")))
        if path == "/api/podcasts/run":
            rec = podcast.load(b.get("id", ""))
            if rec and not b.get("again"):
                return self._json({"item": youtube.public(rec)})
            # flux : celui donné (épisode isolé), celui de l'abonnement, ou celui du résumé à refaire
            furl = b.get("url") or next((f["url"] for f in podcast.feeds() if f["id"] == b.get("feed")), "") \
                or (rec or {}).get("meta", {}).get("feed_url", "")
            j = _podcast_job(furl, b["id"], self._who(),
                             b.get("title") or (rec or {}).get("meta", {}).get("title", ""))
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/podcasts/delete":
            return self._json({"deleted": podcast.delete(b.get("ids") or [])})
        if path == "/api/podcasts/ask":
            j = jobs.start("podcast-ask", f"Question podcast — {b['question'][:50]}",
                           lambda job: podcast.ask_saved(job, b["id"], b["question"], _llm_for_youtube),
                           queue="gen", who=self._who())
            return self._json({"job": j.to_dict(), "ahead": len(jobs.ahead(j))})
        if path == "/api/music/install":
            if jobs.running("music-install"):
                return self._json({"error": "une installation est déjà en cours"}, 409)
            j = jobs.start("music-install", "Installation d'ACE-Step", music.install)
            return self._json({"job": j.to_dict()})
        if path == "/api/updates/accept":
            return self._json(updates.accept(b))
        if path == "/api/cuda/update":
            if jobs.running("cuda") or jobs.running("engine") or jobs.running("sd-engine"):
                return self._json({"error": "une installation ou une compilation est déjà en cours"}, 409)
            j = jobs.start("cuda", f"CUDA Toolkit {b.get('version', '')}", lambda job: updates.update_cuda(job, b.get("version", "")))
            return self._json({"job": j.to_dict()})
        if path == "/api/updates/upgrade":
            j = jobs.start("model-upgrade", f"Mise à jour — {b.get('label', '')}", lambda job: updates.upgrade(job, b))
            return self._json({"job": j.to_dict()})
        if path == "/api/updates/ignore":
            updates.ignore(b["repo"])
            return self._json({"ok": True})
        if path == "/api/updates/revert":
            return self._json(updates.revert(b["kind"], b["key"]))
        if path == "/api/hermes/install":
            if not hermes.supported():
                return self._json({"error": "Hermes s'installe sous Linux, macOS ou WSL"}, 400)
            j = next(iter(jobs.running("hermes-install")), None) or jobs.start(
                "hermes-install", "Installation de Hermes Agent", hermes.update if hermes.installed() else hermes.install,
                who=self._who())
            return self._json(j.to_dict())
        if path == "/api/hermes/settings":
            if "model" in b or "ctx" in b:
                if b.get("model") and not models.find(b["model"]):
                    return self._json({"error": "modèle introuvable"}, 400)
                hermes.save_settings(**{k: (int(b[k]) if k == "ctx" else b[k]) for k in ("model", "ctx") if k in b})
                hermes.configure()
            if "discord_user" in b or b.get("token"):
                hermes.set_discord(b.get("discord_user"), b.get("token"))
            return self._json(hermes.status())
        if path == "/api/hermes/sessions/new":
            return self._json(hermes.api("POST", "/api/sessions", {"title": b.get("title") or None})["session"])
        if path == "/api/hermes/sessions/delete":
            hermes.api("DELETE", "/api/sessions/" + quote(b.get("id", ""), safe=""))
            return self._json({"ok": True})
        if path == "/api/hermes/chat":
            return self._hermes_chat(b.get("id", ""), b.get("input", ""))
        if path == "/api/hermes/enable":
            hermes.set_enabled(bool(b.get("on")))
            return self._json(hermes.status())
        if path == "/api/agents/test":
            if SERVER.state != "ready":
                return self._json({"ok": False, "detail": "le serveur n'est pas prêt"})
            return self._json(agents.test_tool_call(SERVER.base_url()))
        if path == "/api/agents/scripts":
            st = SERVER.status()
            base = SERVER.base_url() or f"http://127.0.0.1:{b.get('port', 8080)}"
            proxy = f"http://127.0.0.1:{self.server.server_address[1]}/proxy"
            return self._json(agents.write_scripts(base, st.get("alias") or b.get("alias", "modele"),
                                                   int((st.get("cfg") or {}).get("ctx") or b.get("ctx") or 32768), proxy,
                                                   st.get("vision", False)))
        if path == "/api/agents/open":
            st = SERVER.status()
            base = SERVER.base_url() or f"http://127.0.0.1:{b.get('port', 8080)}"
            proxy = f"http://127.0.0.1:{self.server.server_address[1]}/proxy"
            sc = agents.write_scripts(base, st.get("alias") or "modele", int((st.get("cfg") or {}).get("ctx") or 32768), proxy,
                                      st.get("vision", False))
            s = sc[b["tool"]]
            return self._json({"ok": True, "terminal": agents.open_terminal(s["sh"], s["cmd"], b.get("cwd"))})
        self.send_error(404)

    def _output(self, rel):
        """Fichier généré (image, vidéo, musique), avec les requêtes « Range » dont les
        lecteurs audio/vidéo des navigateurs ont besoin pour se déplacer dans le fichier."""
        root = paths.outputs_dir().resolve()
        p = (root / rel).resolve()
        if root not in p.parents or not p.is_file():
            self.send_error(404)
            return
        size = p.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, z = rng[6:].partition("-")
            start = int(a) if a else max(0, size - int(z))
            end = int(z) if a and z else size - 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", mimetypes.guess_type(str(p))[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    # ---------------------------------------------------------------- relais agents
    def _proxy(self, method, path, body):
        """Fait suivre la requête à llama-server en corrigeant ce que les outils envoient
        de non standard. Claude Code, par exemple, glisse un message « system » AU MILIEU
        de la conversation ; les gabarits Qwen exigent qu'il soit en tête et refusent la
        requête. On le fusionne dans le champ « system » de tête. Le flux (SSE) est
        renvoyé tel quel."""
        if SERVER.state != "ready":
            return self._json({"type": "error", "error": {"type": "overloaded_error", "message": "le serveur llama.cpp n'est pas prêt"}}, 503)
        if method == "POST" and path.split("?")[0] in ("/v1/messages", "/v1/messages/count_tokens"):
            body = agents.normalize_anthropic(body)
        hdrs = {k: v for k, v in self.headers.items()
                if k.lower() not in ("host", "content-length", "transfer-encoding", "connection", "accept-encoding")}
        hdrs["Content-Length"] = str(len(body))
        req = urllib.request.Request(SERVER.base_url() + path, data=body if method == "POST" else None,
                                     headers=hdrs, method=method)
        try:
            resp = urllib.request.urlopen(req, timeout=3600)
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", e.headers.get("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        ctype = resp.headers.get("Content-Type", "application/json")
        self.send_response(resp.status)
        self.send_header("Content-Type", ctype)
        for k in ("x-request-id", "anthropic-version", "request-id"):
            if resp.headers.get(k):
                self.send_header(k, resp.headers[k])
        if "text/event-stream" in ctype:
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")   # derrière nginx : pas de mise en tampon du flux
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                broken = False
                with resp:
                    while True:
                        try:
                            chunk = resp.readline()
                        except Exception:  # noqa: BLE001 — llama-server arrêté en pleine réponse
                            chunk, broken = b"", True
                        if not chunk:
                            break
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                if broken or (jobs.paused and SERVER.state != "ready"):
                    # modèle arrêté par la pause au milieu de la réponse : connexion coupée sans fin
                    # de flux, pour que le client (Hermes) voie une erreur et renvoie sa demande
                    self.close_connection = True
                    return
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        data = resp.read()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _hermes_chat(self, sid, text):
        """Un tour de discussion avec Hermes (onglet Hermes) : flux SSE de son serveur d'API
        (texte, outils, fin du tour) relayé tel quel au navigateur."""
        if not sid or not text.strip():
            return self._json({"error": "conversation ou message manquant"}, 400)
        resp = hermes.api("POST", f"/api/sessions/{quote(sid, safe='')}/chat/stream", {"input": text},
                          timeout=hermes.STALE, stream=True)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            with resp:
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _client_gone(self):
        """Le client a-t-il raccroché pendant l'attente ? (connexion lisible mais vide)"""
        import select
        import socket
        try:
            r, _, _ = select.select([self.connection], [], [], 0)
            return bool(r) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _hermes_relay(self, method, path, body):
        """Requête de Hermes : une tâche de la file des générations. Elle attend que ce qui
        est en cours (images, vidéos, résumés) soit fini, charge le modèle de Hermes s'il le
        faut, et la file reste réservée le temps de la réponse."""
        turn, done, err = threading.Event(), threading.Event(), {}

        def fn(job):
            try:
                _llm_for_hermes(job)
            except Exception as e:
                err["e"] = e
                raise
            finally:
                turn.set()
            job.set(0.5, "Hermes réfléchit…")
            done.wait()

        job = jobs.start("hermes", "Hermes", fn, queue="gen", who="Hermes")
        try:
            while not turn.wait(1):
                if self._client_gone():
                    job.cancel_requested = True
                    return
            if "e" in err:
                return self._json({"error": {"message": f"IA Launcher : {err['e']}", "type": "server_error"}}, 503)
            self._proxy(method, path, body)
        finally:
            done.set()

    # ---------------------------------------------------------------- chat (relais SSE)
    def _chat(self, b):
        if SERVER.state != "ready":
            return self._json({"error": "le serveur n'est pas prêt"}, 409)
        payload = json.dumps({"messages": b.get("messages", []), "stream": True,
                              **{k: v for k, v in b.items() if k not in ("messages",)}}).encode()
        req = urllib.request.Request(SERVER.base_url() + "/v1/chat/completions", data=payload,
                                     headers={"Content-Type": "application/json"})
        try:
            resp = urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError as e:
            return self._json({"error": e.read().decode("utf-8", "replace")[:500]}, e.code)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            with resp:
                while True:
                    chunk = resp.readline()
                    if not chunk:
                        break
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return
        self.wfile.write(b"0\r\n\r\n")


def _slim(p):
    """Le profil sans le détail des couches (lourd et inutile à l'interface)."""
    d = {k: v for k, v in p.items() if k != "layers"}
    d["layer_bytes"] = [L["bytes"] for L in p["layers"]]
    # la couche MTP (chargée seulement avec --spec-type draft-mtp) n'est pas une couche du modèle
    d["k_elems"] = sum(L["k_elems"] for L in p["layers"] if L["kind"] == "attn" and not L.get("mtp"))
    d["v_elems"] = sum(L["v_elems"] for L in p["layers"] if L["kind"] == "attn" and not L.get("mtp"))
    d["layer_kinds"] = ["mtp" if L.get("mtp") else L["kind"] for L in p["layers"]]
    return d


def _run_fit(b):
    """Deuxième avis : llama-fit-params (livré avec le moteur) projette la mémoire
    avec les mêmes règles que llama-server, sans charger les poids (≈ 1-2 s)."""
    bin_path = engine.current_bin()
    if not bin_path:
        return {"error": "aucun moteur"}
    fit = Path(bin_path).with_name("llama-fit-params" + (".exe" if sys.platform == "win32" else ""))
    if not fit.exists():
        return {"error": "llama-fit-params absent de ce moteur"}
    m = models.find(b["model"].get("id", ""))
    if not m:
        return {"error": "le modèle doit être sur le disque"}
    from .server import build_args
    # on retire les options propres au serveur, inconnues de fit-params
    clean, skip = [], False
    for a in build_args(b.get("cfg") or {}, m["path"]):
        if skip:
            skip = False
            continue
        if a in ("--host", "--port", "--alias", "--cache-ram", "-np", "--reasoning", "--reasoning-budget"):
            skip = True
            continue
        clean.append(a)
    out = engine.run_bin(str(fit), [*clean, "-lv", "4"], timeout=60)
    proj = [l for l in out.splitlines() if "breakdown" in l or "projected" in l or "fit_impl" in l or "fitted" in l]
    fitted = [l for l in out.splitlines() if l.startswith("-")]
    return {"lines": [l.split(" I ", 1)[-1].split(" W ", 1)[-1] for l in proj], "fitted": fitted[-1] if fitted else "",
            "raw": out[-4000:]}


def _open_browser(url):
    """Sous WSL, xdg-open ne connaît pas le navigateur Windows : passer par cmd.exe."""
    import shutil
    import subprocess
    import webbrowser
    if "microsoft" in os.uname().release.lower() and shutil.which("cmd.exe"):
        subprocess.Popen(["cmd.exe", "/c", "start", "", url],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    webbrowser.open(url)


def serve(port=8765, open_browser=True, host="127.0.0.1"):
    from .server import pick_port
    free = pick_port(port, host)
    if free != port:
        print(f"port {port} occupé (une autre instance ?) → {free}", flush=True)
    port = free
    from .server import kill_orphan
    orphan = kill_orphan()
    if orphan:
        print(f"un llama-server d'une session précédente (pid {orphan}) a été arrêté", flush=True)
    for s in (services.SD, services.MUSIC, services.COMFY):
        if s.kill_orphan():
            print(f"un {s.name} d'une session précédente a été arrêté", flush=True)
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    print(f"IA Launcher : {url}   (Ctrl+C pour quitter)", flush=True)
    if host != "127.0.0.1":
        print(f"⚠ écoute sur {host} : le launcher n'a PAS d'authentification ; limitez l'accès à ce port "
              "(pare-feu) au seul proxy qui en a une, ex. le SSO YunoHost", flush=True)
    jobs.paused = bool(engine.load_config().get("paused"))
    if jobs.paused:
        print("en pause : les générations, résumés et demandes de Hermes attendent « reprendre »", flush=True)
    threading.Thread(target=_decharger_si_inactif, daemon=True).start()
    threading.Thread(target=_suivre_podcasts, daemon=True).start()
    threading.Thread(target=cleanup.loop, daemon=True).start()
    hermes.LAUNCHER_PORT = port
    threading.Thread(target=hermes.watch, daemon=True).start()
    if open_browser:
        threading.Timer(0.8, lambda: _open_browser(url)).start()
    import signal

    def _quit(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _quit)   # kill « propre » → on arrête aussi llama-server
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        SERVER.stop()
        services.SD.stop()
        services.MUSIC.stop()
        services.COMFY.stop()
