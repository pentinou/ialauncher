"""Optimisation d'un modèle par essais réels (bouton « Optimiser » de l'onglet Texte).

L'estimation (estimate.py) ne voit pas tout : réserve du pilote sous WSL, tampons que
--fit ne compte pas, cache d'experts… On part donc de la configuration conseillée pour
l'objectif choisi, puis on lance vraiment llama-server :
  1. placement : le plus de poids possible sur le GPU (MoE : --n-cpu-moe le plus petit,
     dense : -ngl le plus grand) qui charge en laissant la marge de VRAM demandée ;
     si rien ne tient, le contexte est divisé par deux (jusqu'à 8k) ;
  2. vitesse mesurée (lecture d'un long prompt, génération) : décodage spéculatif MTP
     (aucun, 2 ou 3 jetons) et cache d'experts en VRAM (--moe-cache-mib) ne sont gardés
     que s'ils accélèrent vraiment ;
  3. sous 2 jetons/s, le modèle est déclaré trop lent pour cette machine.
Le meilleur réglage est écrit dans optimisations.json, par modèle et par objectif, avec
la machine pour laquelle il vaut (cartes, RAM, moteur) : l'interface le reprend quand on
choisit le modèle, tant que la machine n'a pas changé."""
import json
import math
import time
import urllib.request
from pathlib import Path

from . import engine, hardware, journal, paths
from .server import SERVER

MiB = 1024 ** 2
GiB = 1024 ** 3
MIN_TPS = 2.0          # en dessous, le modèle n'est pas utilisable sur cette machine
CACHE_MIB = 2048       # cache d'experts essayé (valeur conseillée par Unsloth et llama.cpp)
CTX_MIN = 8192
N_GEN = 128            # jetons générés pour mesurer la vitesse
OOM = ("out of memory", "failed to allocate", "unable to allocate", "cudamalloc failed",
       "erroroutofdevicememory", "hipmalloc failed")
TEXTE = ("Le vent soufflait sur la lande depuis l'aube, et les bergers avaient rentré les bêtes plus tôt "
         "que d'habitude. Au village, on parlait de la foire d'automne, des récoltes, du prix du blé et de "
         "la nouvelle école que le maire promettait depuis trois ans. ")


# ---------------------------------------------------------------- registre

def _file():
    return paths.home() / "optimisations.json"


def _load():
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}


def signature(hw):
    """Ce qui rend un résultat valable : les cartes, la RAM et le moteur."""
    ram = hw.get("ram", {})
    return {"gpus": [f"{g['name']} {g['vram_total'] / GiB:.0f} Gio" for g in hw.get("gpus", [])],
            "ram": f"{(ram.get('host_total') or ram.get('total') or 0) / GiB:.0f} Gio",
            "moteur": Path(engine.current_bin() or "").parent.name}


def get(model, goal, hw):
    """Résultat enregistré pour ce modèle et cet objectif, avec « valid » : même machine,
    même fichier. None s'il n'y en a pas."""
    e = _load().get(model["id"], {}).get(goal)
    if e:
        e["valid"] = e["signature"] == signature(hw) and e["model_size"] == model.get("size")
    return e


def _save(model, goal, entry):
    d = _load()
    d.setdefault(model["id"], {})[goal] = entry
    _file().write_text(json.dumps(d, indent=1, ensure_ascii=False))


# ---------------------------------------------------------------- essais

_HELP = {}


def _supports(flag):
    b = engine.current_bin() or ""
    if b not in _HELP:
        _HELP[b] = engine.run_bin(b, ["--help"], timeout=30) if b else ""
    return flag in _HELP[b]


def _complete(prompt, n_predict):
    body = {"prompt": prompt, "n_predict": n_predict, "ignore_eos": True, "cache_prompt": False}
    req = urllib.request.Request(SERVER.base_url() + "/completion", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read()).get("timings", {})


def _min_free(cfg):
    gpus = hardware.live()["gpus"]
    if cfg.get("devices"):
        gpus = [g for g in gpus if str(g["index"]) in cfg["devices"]]
    return min((g["vram_free"] for g in gpus), default=None)


class Essais:
    def __init__(self, job, model, margin):
        self.job, self.model, self.margin = job, model, margin
        self.log = []      # [{essai, ok, libre, tg, pp, note}]
        self.n = 0

    def _say(self, s):
        self.job.logline(s)

    def load(self, cfg, desc):
        """Lance llama-server avec cfg. Renvoie la VRAM libre (octets, None sans GPU) si le
        modèle a chargé en laissant la marge, False sinon. Une autre erreur interrompt tout."""
        self.n += 1
        self.job.set(progress=min(0.95, self.n / 12), detail=f"essai {self.n} : {desc}")
        SERVER.stop()
        SERVER.start(cfg, self.model)
        while SERVER.state == "starting":
            if self.job.cancel_requested:
                SERVER.stop()
                raise RuntimeError("optimisation annulée")
            time.sleep(1)
        if SERVER.state != "ready":
            tail = "\n".join(SERVER.log[-80:]).lower()
            if any(k in tail for k in OOM):
                self._say(f"✗ {desc} : mémoire insuffisante au chargement")
                self.log.append({"essai": desc, "ok": False, "note": "mémoire insuffisante"})
                return False
            raise RuntimeError(f"le serveur n'a pas démarré ({desc}) : {SERVER.error}")
        _complete("Bonjour", 8)   # premier calcul : tampons alloués pour de bon
        time.sleep(1)
        free = _min_free(cfg)
        if free is not None and free < self.margin:
            self._say(f"✗ {desc} : chargé, mais {free / MiB:.0f} Mio libres (marge voulue {self.margin / MiB:.0f})")
            self.log.append({"essai": desc, "ok": False, "libre": free, "note": "marge insuffisante"})
            return False
        self._say(f"✓ {desc} : chargé" + (f", {free / MiB:.0f} Mio de VRAM libres" if free is not None else ""))
        self.log.append({"essai": desc, "ok": True, "libre": free})
        return free if free is not None else True

    def ensure(self, cfg, desc):
        """Comme load, sans relancer si le serveur tourne déjà avec ce réglage. Vrai s'il tourne."""
        if SERVER.state == "ready" and _same(SERVER.cfg or {}, cfg):
            return True
        return self.load(cfg, desc) is not False

    def bench(self, desc):
        """Vitesse du serveur lancé : lecture d'un prompt d'≈ 1 500 jetons, puis génération."""
        self.job.set(detail=f"essai {self.n} : mesure de la vitesse ({desc})")
        pp = _complete(TEXTE * 30, 1).get("prompt_per_second") or 0
        tg = _complete("Il était une fois, dans un village au bord de la mer,", N_GEN).get("predicted_per_second") or 0
        self._say(f"   {desc} : génération {tg:.1f} jetons/s, lecture du prompt {pp:.0f} jetons/s")
        self.log.append({"essai": desc, "ok": True, "tg": round(tg, 2), "pp": round(pp, 1)})
        return tg, pp


def _search(test, lo, hi, guess):
    """Plus petite valeur v de [lo, hi] pour laquelle test(v) réussit, test étant monotone
    (s'il réussit pour v, il réussit au-dessus). On part de guess (l'estimation), on s'en
    écarte par pas doublés pour encadrer, puis dichotomie. None si même hi échoue."""
    bad, good = lo - 1, None
    v = min(max(guess, lo), hi)
    if test(v):
        good = v
    else:
        bad = v
    step = 1
    while good is None:
        if bad >= hi:
            return None
        v = min(hi, bad + step)
        if test(v):
            good = v
        else:
            bad = v
        step *= 2
    step = 1
    while good - bad > 1 and good - step > bad:
        v = good - step
        if test(v):
            good = v
            step *= 2
        else:
            bad = v
    while good - bad > 1:
        v = (good + bad) // 2
        if test(v):
            good = v
        else:
            bad = v
    return good


def run(job, model, profile, cfg, goal, margin, hw):
    """Tâche « Optimiser ». cfg = configuration conseillée pour l'objectif (point de départ),
    margin = VRAM à laisser libre (octets), hw = inventaire de la machine (pour le registre)."""
    from . import services
    services.claim_gpu("llama")
    e = Essais(job, model, margin)
    p = profile
    n_layer = p["n_layer"]
    has_gpu = bool(hardware.live()["gpus"]) and cfg.get("ngl") != 0
    cfg = dict(cfg, fit="off", cpu_moe_all=False)   # réglages exacts : llama.cpp ne retouche rien
    for k in ("mmproj_size", "model_present", "models_dir_bytes"):
        cfg.pop(k, None)
    mtp = bool(p.get("n_mtp")) and _supports("draft-mtp")
    if mtp:   # placement trouvé avec la variante MTP la plus gourmande : les autres y tiennent aussi
        cfg.update(spec_type="draft-mtp", spec_n_max=3, draft_model="")
    elif cfg.get("spec_type") == "draft-mtp" and not cfg.get("draft_model"):
        cfg["spec_type"] = "none"
    journal.log(f"optimisation de {model['name']} (objectif {goal}, marge {margin / MiB:.0f} Mio)")

    # -- 1. placement
    knob = None
    if has_gpu and p["is_moe"] and p.get("expert_bytes"):
        knob = "n_cpu_moe"
        cfg["ngl"] = "all"
        lo, hi, guess = 0, n_layer, int(cfg.get("n_cpu_moe") or 0)
        setv = lambda c, v: c.update(n_cpu_moe=v)   # noqa: E731
        desc = lambda c: f"experts de {c['n_cpu_moe']} couches en RAM, contexte {c['ctx'] // 1024}k"   # noqa: E731
    elif has_gpu:
        knob = "ngl"   # v = couches laissées hors du GPU (sortie comprise), à minimiser
        cur = cfg.get("ngl", "all")
        lo, hi = 0, n_layer + 1
        guess = 0 if cur in ("all", -1, "-1", "", None) else max(0, n_layer + 1 - int(cur))
        setv = lambda c, v: c.update(ngl="all" if v == 0 else n_layer + 1 - v)   # noqa: E731
        desc = lambda c: (("toutes les couches" if c["ngl"] == "all" else f"{c['ngl']} couches") +   # noqa: E731
                          f" sur le GPU, contexte {c['ctx'] // 1024}k")
    if knob:
        while True:
            def test(v):
                c = dict(cfg)
                setv(c, v)
                return e.load(c, desc(c)) is not False
            v = _search(test, lo, hi, guess)
            if v is not None:
                setv(cfg, v)
                break
            if cfg["ctx"] // 2 < CTX_MIN:
                raise RuntimeError("le modèle ne tient pas sur cette machine, même avec le contexte minimal : "
                                   "prenez une quantification plus petite")
            cfg["ctx"] //= 2
            e._say(f"→ rien ne tient avec ce contexte : essai à {cfg['ctx'] // 1024}k")
    # -- 2. vitesse : variantes de décodage spéculatif au placement trouvé
    variants = [("none", 0), ("draft-mtp", 2), ("draft-mtp", 3)] if mtp else \
        [(cfg.get("spec_type", "none"), cfg.get("spec_n_max", 0))]
    best = None   # (cfg, tg, pp, VRAM libre)
    for spec, nmax in variants:
        c = dict(cfg, spec_type=spec, spec_n_max=nmax or cfg.get("spec_n_max", 3))
        d = "sans décodage spéculatif" if spec == "none" else f"MTP {nmax} jetons" if spec == "draft-mtp" else spec
        if not e.ensure(c, d):
            continue
        tg, pp = e.bench(d)
        if best is None or tg > best[1]:
            best = (c, tg, pp, _min_free(c))
        if tg < MIN_TPS:
            break   # trop lent : les autres variantes ne feront pas ×2
    if best is None:
        raise RuntimeError("le modèle ne charge pas sur cette machine")

    # -- 3. cache d'experts en VRAM : moins de couches d'experts sur le GPU, mais les plus utiles
    if knob == "n_cpu_moe" and best[0]["n_cpu_moe"] > 0 and best[1] >= MIN_TPS and _supports("--moe-cache-mib"):
        base = dict(best[0], moe_cache_mib=CACHE_MIB)
        d = lambda v: f"cache d'experts {CACHE_MIB} Mio, experts de {v} couches en RAM"   # noqa: E731
        per_layer = p["expert_bytes"] / n_layer
        guess = min(n_layer, base["n_cpu_moe"] + math.ceil(CACHE_MIB * MiB / per_layer))
        v = _search(lambda v: e.load(dict(base, n_cpu_moe=v), d(v)) is not False, base["n_cpu_moe"], n_layer, guess)
        if v is not None and e.ensure(dict(base, n_cpu_moe=v), d(v)):
            c = dict(base, n_cpu_moe=v)
            tg, pp = e.bench(d(v))
            if tg > best[1]:
                best = (c, tg, pp, _min_free(c))
    cfg, tg, pp, free = best

    # -- 4. verdict, registre, et le meilleur réglage reste chargé
    slow = tg < MIN_TPS
    entry = {"goal": goal, "date": time.time(), "cfg": cfg, "tg": round(tg, 2), "pp": round(pp, 1),
             "libre": free, "marge": margin, "trop_lent": slow, "essais": e.log,
             "signature": signature(hw), "model_size": model.get("size")}
    _save(model, goal, entry)
    if slow:
        SERVER.stop()
        msg = (f"trop lent sur cette machine : {_fr(tg)} jeton/s au mieux (il en faut au moins {MIN_TPS:.0f}). "
               "Prenez une quantification plus petite ou un modèle plus petit.")
    else:
        e.ensure(cfg, "meilleur réglage")
        msg = (f"{_fr(tg)} jetons/s en génération, {pp:.0f} jetons/s en lecture du prompt, contexte "
               f"{cfg['ctx'] // 1024}k" + (f", {_fr(free / GiB)} Go de VRAM libres" if free else "") +
               f" ({e.n} chargements). Réglage enregistré, modèle chargé.")
    journal.log(f"optimisation de {model['name']} : {msg}")
    job.set(progress=1, detail=msg)
    entry["message"] = msg
    return entry


def _fr(x):
    return f"{x:.1f}".replace(".", ",")


def _same(a, b):
    keys = ("ctx", "ngl", "n_cpu_moe", "spec_type", "spec_n_max", "moe_cache_mib", "type_k", "type_v")
    return all(str(a.get(k, "")) == str(b.get(k, "")) for k in keys)
