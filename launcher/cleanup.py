"""Ménage automatique : un modèle de texte, un modèle d'image/vidéo du catalogue, un
checkpoint ou un LoRA téléchargé par le launcher, inutilisé depuis UNUSED_DAYS jours,
est supprimé. L'interface l'annonce d'abord : la suppression n'a lieu qu'au moins
NOTICE_DAYS jours après que l'avertissement a été affiché, même si le launcher n'a pas
tourné entre-temps. « Garder » repart pour UNUSED_DAYS jours ; « toujours garder »
l'exclut du ménage.

Désactivable dans l'onglet Stockage (l'utilisation reste suivie).

usage.json : {"used": {id: date}, "warned": {id: date}, "keep": [id], "off": bool}. Les id sont ceux
de l'onglet Stockage (storage.scan) : la suppression passe par storage.delete, comme
le bouton « supprimer »."""
import json
import threading
import time
import traceback
from pathlib import Path

from . import paths, journal, jobs, storage
from .server import SERVER
from .services import SD

UNUSED_DAYS = 60
NOTICE_DAYS = 7
DAY = 86400
_lock = threading.Lock()


def _file():
    return paths.home() / "usage.json"


def _load():
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"used": d.get("used", {}), "warned": d.get("warned", {}), "keep": d.get("keep", []), "off": d.get("off", False)}


def _save(d):
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(_file())


def _item_of(path):
    """Élément de Stockage auquel appartient un fichier utilisé ; None s'il est hors du
    launcher (Ollama, LM Studio, WebUI, LoRA de la WebUI liés par lien symbolique)."""
    if not path:
        return None
    home = paths.home().resolve()
    p = Path(path).resolve()
    if home not in p.parents:
        return None
    if paths.models_dir().resolve() in p.parents:          # un dossier par dépôt
        return "path:" + str(Path(*p.relative_to(home).parts[:2]))
    d = paths.diffusion_dir().resolve()
    if p.parent in (d / "checkpoints", d / "loras"):
        return "path:" + str(p.relative_to(home))
    return None


def touch(ids):
    ids = [i for i in ids if i]
    if not ids:
        return
    with _lock:
        d = _load()
        now = time.time()
        for i in ids:
            d["used"][i] = now
            d["warned"].pop(i, None)
        _save(d)


def touch_llm(model, cfg=None):
    """llama-server lancé : le modèle, sa projection d'images et son modèle de brouillon."""
    touch([_item_of(model.get("path")), _item_of(model.get("mmproj")), _item_of((cfg or {}).get("draft_model"))])


def touch_sd(m, loras=()):
    """Génération d'image ou de vidéo : le modèle (ou le checkpoint et le modèle du
    catalogue qui lui prête encodeur et VAE) et les LoRA appliqués."""
    ids = ["catalog:" + m["companion"]] if m.get("companion") else []
    ids.append(_item_of(m["path"]) if m.get("local") else "catalog:" + m["id"])
    touch(ids + [_item_of(l.get("path")) for l in loras])


def _in_use():
    """Ce qui est chargé en ce moment compte comme utilisé (un modèle peut rester lancé des semaines)."""
    ids = []
    if SERVER.proc is not None and SERVER.proc.poll() is None and SERVER.model:
        ids += [_item_of(SERVER.model.get("path")), _item_of((SERVER.cfg or {}).get("draft_model"))]
    if SD.alive() and SD.info.get("id"):
        from . import sdcpp
        m = sdcpp.find(SD.info["id"])
        if m:
            ids += ["catalog:" + m["companion"]] if m.get("companion") else []
            ids.append(_item_of(m.get("path")) if m.get("local") else "catalog:" + m["id"])
    return [i for i in ids if i]


def _eligible():
    """Éléments concernés par le ménage, d'après l'onglet Stockage."""
    out = []
    for g in storage.scan()["groups"]:
        for it in g["items"]:
            i = it["id"]
            if it.get("deletable") and (i.startswith("catalog:") or i.startswith("path:models/")
                                        or i.startswith("path:diffusion/checkpoints/")
                                        or i.startswith("path:diffusion/loras/")):
                out.append(it)
    return out


def status(seen=False):
    """Éléments qui seront supprimés bientôt. seen=True : l'interface les affiche, le
    compte à rebours de NOTICE_DAYS jours commence pour ceux qui n'avaient pas été annoncés."""
    items = _eligible()
    now = time.time()
    with _lock:
        d = _load()
        ids = {it["id"] for it in items}
        for k in ("used", "warned"):            # éléments disparus : un retéléchargement repart de zéro
            d[k] = {i: t for i, t in d[k].items() if i in ids}
        d["keep"] = [i for i in d["keep"] if i in ids]
        for it in items:                         # jamais vu : le compte part d'aujourd'hui
            d["used"].setdefault(it["id"], now)
        for i in _in_use():
            d["used"][i] = now
            d["warned"].pop(i, None)
        if d["off"]:
            d["warned"] = {}
            _save(d)
            return []
        soon = []
        for it in items:
            i = it["id"]
            if i in d["keep"]:
                continue
            last = d["used"][i]
            if now - last < (UNUSED_DAYS - NOTICE_DAYS) * DAY:
                d["warned"].pop(i, None)
                continue
            if seen and i not in d["warned"]:
                d["warned"][i] = now
            w = d["warned"].get(i)
            soon.append({"id": i, "label": it["label"], "size": it["size"], "last": last, "warned": w,
                         "due": max(last + UNUSED_DAYS * DAY, (w or now) + NOTICE_DAYS * DAY)})
        _save(d)
    return sorted(soon, key=lambda s: s["due"])


def keep(item_id, always=False):
    with _lock:
        d = _load()
        if always:
            d["keep"] = [i for i in d["keep"] if i != item_id] + [item_id]
        else:
            d["used"][item_id] = time.time()
        d["warned"].pop(item_id, None)
        _save(d)


def settings():
    """Pour l'onglet Stockage : ménage actif ou non, éléments toujours gardés."""
    d = _load()
    keep = [{"id": it["id"], "label": it["label"], "size": it["size"]} for it in _eligible() if it["id"] in d["keep"]]
    return {"enabled": not d["off"], "days": UNUSED_DAYS, "notice": NOTICE_DAYS, "keep": keep}


def set_enabled(on):
    with _lock:
        d = _load()
        d["off"] = not on
        _save(d)


def unkeep(item_id):
    """« Ne plus garder » : l'élément repart pour UNUSED_DAYS jours."""
    with _lock:
        d = _load()
        d["keep"] = [i for i in d["keep"] if i != item_id]
        d["used"][item_id] = time.time()
        _save(d)


def run():
    """Supprime ce qui est dû. Rien pendant qu'une tâche tourne (génération, téléchargement…)."""
    now = time.time()
    for s in status():
        if not s["warned"] or now < s["due"]:
            continue
        if jobs.running():
            return
        try:
            storage.delete(s["id"])
            journal.log(f"ménage automatique : {s['label']} supprimé ({s['size'] / 1e9:.1f} Go), "
                        f"inutilisé depuis le {time.strftime('%d/%m/%Y', time.localtime(s['last']))}")
        except Exception as e:  # noqa: BLE001
            journal.log(f"ménage automatique : {s['label']} non supprimé : {e}")


def loop(every=6 * 3600):
    time.sleep(120)
    while True:
        try:
            run()
        except Exception:  # noqa: BLE001
            journal.log(f"erreur du ménage automatique :\n{traceback.format_exc()}")
        time.sleep(every)
