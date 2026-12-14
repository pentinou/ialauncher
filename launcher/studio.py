"""Mode Expert de l'onglet Vidéo : un projet de film, étape par étape, validé par l'auteur.

Un projet = un dossier studio/<id>/ : project.json et assets/ (images de référence fournies
par l'auteur : son personnage principal, un décor…). Les étapes se suivent :

  1. histoire       l'idée de l'auteur ; si elle est simple, le LLM propose une version étoffée
  2. personnages    fiches des personnages et des lieux (apparence stable, image de référence)
  3. plans          le découpage technique : un plan = quelques secondes de vidéo

Puis, plan par plan : une image de départ (stable-diffusion.cpp, avec les images de référence
de ses personnages et de son lieu), des prises vidéo (Wan 2.2 dans ComfyUI : l'image animée,
ou le texte seul), la prise retenue ; enfin le montage des prises retenues (ffmpeg).

Chaque étape est proposée par le LLM puis montrée à l'auteur, qui peut la modifier à la
main, donner une consigne de correction (toute l'étape ou un seul élément) et la valider.
Une étape ne se génère que si la précédente est validée ; modifier une étape fait passer
les suivantes « à revoir ». Le LLM est le llama-server du launcher (modèle choisi dans le
mode Expert) ; s'il lit les images (mmproj), il voit aussi les images de référence."""
import base64
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import engine, paths, youtube

STAGES = ["histoire", "personnages", "plans"]
_LOCK = threading.Lock()
IMG_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

SYSTEM = """Tu es scénariste et assistant réalisateur pour de courts films générés par IA : chaque plan dure quelques secondes et est produit par un modèle vidéo (Wan 2.2) à partir d'une description.
Tu écris en français, sauf les champs « prompt » et « sons », en anglais.
Tu respectes ce que l'auteur a écrit et ses images de référence : tu complètes, tu ne contredis pas, tu ne changes pas ses personnages."""


def root():
    return paths.sub("studio")


def _dir(pid):
    if not re.fullmatch(r"[0-9a-f]{12}", pid or ""):
        raise RuntimeError("projet inconnu")
    d = root() / pid
    if not (d / "project.json").exists():
        raise RuntimeError("projet introuvable")
    return d


def load(pid):
    return json.loads((_dir(pid) / "project.json").read_text())


def _save(p):
    p["updated"] = time.time()
    f = root() / p["id"] / "project.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1))
    tmp.replace(f)
    return p


def projects():
    out = []
    for f in root().glob("*/project.json"):
        try:
            p = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        out.append({"id": p["id"], "title": p["title"], "updated": p.get("updated", 0),
                    "stage": next((s for s in STAGES if p["stages"][s]["state"] != "valide"), "terminé")})
    return sorted(out, key=lambda x: -x["updated"])


def create(title, plot, duree):
    pid = uuid.uuid4().hex[:12]
    (root() / pid / "assets").mkdir(parents=True)
    p = {"id": pid, "title": title.strip() or "Sans titre", "created": time.time(), "plot": plot.strip(),
         "duree": int(duree or 60), "assets": [],
         "stages": {s: {"state": "vide", "history": []} for s in STAGES}}
    p["stages"]["histoire"].update(text="", remarque="", simple=None)
    p["stages"]["personnages"].update(personnages=[], lieux=[])
    p["stages"]["plans"].update(items=[])
    return _save(p)


def delete(pid):
    import shutil
    shutil.rmtree(_dir(pid))


def _stale_after(p, stage):
    """Les étapes suivantes déjà produites doivent être revues."""
    for s in STAGES[STAGES.index(stage) + 1:]:
        if p["stages"][s]["state"] in ("propose", "valide"):
            p["stages"][s]["state"] = "a_revoir"


def update(pid, b):
    """Modifications faites à la main dans la page : titre, idée, durée, contenu d'une étape,
    validation."""
    with _LOCK:
        p = load(pid)
        for k in ("title", "plot"):
            if k in b:
                p[k] = str(b[k])
        if "duree" in b:
            p["duree"] = max(5, int(b["duree"]))
        if "narrateur" in b:
            _speaker(p, "narrateur")["voix"] = str(b["narrateur"])
        st = b.get("stage")
        if st:
            s = p["stages"][st]
            changed = False
            for k in ("text", "personnages", "lieux", "items"):
                if k in b:
                    old, s[k] = s.get(k), b[k]
                    changed = True
                    if k == "items":    # un plan retiré : son image de départ générée part avec lui
                        for x in old:
                            _drop_frame(p, x.get("image"))
            if changed:
                s["state"] = "propose" if s["state"] != "vide" or st == "histoire" else s["state"]
                _stale_after(p, st)
            if b.get("state") == "valide":
                i = STAGES.index(st)
                if i and p["stages"][STAGES[i - 1]]["state"] != "valide":
                    raise RuntimeError("validez d'abord l'étape précédente")
                if s["state"] == "vide":
                    raise RuntimeError("rien à valider : l'étape n'a pas encore été proposée")
                s["state"] = "valide"
            elif b.get("state") == "propose":   # « rouvrir » une étape validée
                s["state"] = "propose"
                _stale_after(p, st)
        return _save(p)


# ---------------------------------------------------------------- images de référence

def add_asset(pid, name, data_url):
    m = re.match(r"data:([\w/+.-]+);base64,(.*)", data_url or "", re.S)
    if not m or m.group(1) not in IMG_TYPES:
        raise RuntimeError("image PNG, JPEG ou WebP attendue")
    with _LOCK:
        p = load(pid)
        f = f"{uuid.uuid4().hex[:8]}.{IMG_TYPES[m.group(1)]}"
        (_dir(pid) / "assets" / f).write_bytes(base64.b64decode(m.group(2)))
        p["assets"].append({"file": f, "name": name.strip() or f, "note": ""})
        return _save(p)


def asset_path(pid, f):
    p = _dir(pid) / "assets" / f
    if not re.fullmatch(r"[0-9a-f]{8}\.(png|jpg|webp|wav|mp3|ogg|flac|m4a)", f or "") or not p.exists():
        raise RuntimeError("fichier introuvable")
    return p


def update_asset(pid, f, name=None, note=None):
    with _LOCK:
        p = load(pid)
        a = next(a for a in p["assets"] if a["file"] == f)
        if name is not None:
            a["name"] = name
        if note is not None:
            a["note"] = note
        return _save(p)


def delete_asset(pid, f):
    with _LOCK:
        p = load(pid)
        asset_path(pid, f).unlink()
        p["assets"] = [a for a in p["assets"] if a["file"] != f]
        for c in (p["stages"]["personnages"]["personnages"] + p["stages"]["personnages"]["lieux"]
                  + p["stages"]["plans"]["items"]):
            if c.get("image") == f:
                c["image"] = ""
        return _save(p)


# ---------------------------------------------------------------- LLM

S_STR = {"type": "string"}
S_PERSO = {"type": "object", "required": ["nom", "role", "apparence", "tenue", "voix", "image", "prompt"], "properties": {
    "nom": S_STR, "role": S_STR, "apparence": S_STR, "tenue": S_STR, "voix": S_STR, "image": S_STR, "prompt": S_STR}}
S_LIEU = {"type": "object", "required": ["nom", "description", "image", "prompt"], "properties": {
    "nom": S_STR, "description": S_STR, "image": S_STR, "prompt": S_STR}}
S_PLAN = {"type": "object", "required": ["lieu", "personnages", "action", "camera", "dialogue", "sons", "duree", "prompt"],
          "properties": {"lieu": S_STR, "personnages": {"type": "array", "items": S_STR}, "action": S_STR,
                         "camera": S_STR, "dialogue": S_STR, "sons": S_STR, "duree": {"type": "number"}, "prompt": S_STR}}
SCHEMAS = {
    "analyse": {"type": "object", "required": ["simple", "remarque", "titre", "histoire"], "properties": {
        "simple": {"type": "boolean"}, "remarque": S_STR, "titre": S_STR, "histoire": S_STR}},
    "histoire": {"type": "object", "required": ["remarque", "histoire"], "properties": {"remarque": S_STR, "histoire": S_STR}},
    "personnages": {"type": "object", "required": ["personnages", "lieux"], "properties": {
        "personnages": {"type": "array", "items": S_PERSO}, "lieux": {"type": "array", "items": S_LIEU}}},
    "plans": {"type": "object", "required": ["plans"], "properties": {"plans": {"type": "array", "items": S_PLAN}}},
}
STORY_FORM = ("titre, ton et style visuel, personnages (apparence), lieux, puis le déroulé scène par scène "
              "jusqu'à la fin")
PERSO_RULES = """Pour chaque personnage : « apparence » = description physique précise et stable (âge, visage, cheveux, corpulence, signes distinctifs), « tenue » = ses vêtements, « voix » = sa voix pour la synthèse vocale (sexe, âge, timbre, ton, débit, accent éventuel), « image » = le nom de fichier de l'image de référence qui le montre ("" s'il n'y en a pas), « prompt » = sa description visuelle en anglais pour un générateur d'images (sans son nom).
Pour chaque lieu : « description », « image » (fichier de référence ou ""), « prompt » en anglais.
Une image de référence fait foi : l'apparence la décrit fidèlement."""
PLAN_RULES = """Un plan = 2 à 5 secondes, une seule action simple, un seul mouvement de caméra.
« personnages » = les noms (tels que dans les fiches) présents dans le plan ; « camera » = cadrage et mouvement (plan large, gros plan, travelling avant…) ; « dialogue » = les répliques dites pendant le plan, une par ligne, au format « Nom : réplique » (le nom de la fiche, ou « Narrateur » pour une voix off), ou "" ; elles doivent tenir dans la durée du plan.
« sons » = en anglais, ce qu'on entend dans le plan hors paroles et musique (bruits des actions, ambiance du lieu), pour un générateur de bruitages.
« prompt » = description autonome en anglais pour le modèle vidéo : sujet (avec l'apparence et la tenue complètes des personnages, sans leur nom), action, lieu, lumière, mouvement de caméra, style. Le modèle ne connaît ni l'histoire ni les autres plans : tout ce qui doit se voir est dans le prompt."""


def _assets_text(p):
    if not p["assets"]:
        return ""
    lines = [f"- {a['file']} : « {a['name']} »" + (f" — {a['note']}" if a["note"] else "") for a in p["assets"]]
    return "Images de référence fournies par l'auteur (nom de fichier : légende — description) :\n" + "\n".join(lines)


def _images(p, vision):
    """Parties « image » du message (si le modèle lancé lit les images)."""
    if not vision:
        return []
    out = []
    for a in p["assets"]:
        out += [{"type": "text", "text": f"Image {a['file']} (« {a['name']} ») :"},
                {"type": "image_url", "image_url": {"url": _data_url(asset_path(p["id"], a["file"]))}}]
    return out


def _ask(job, llm, p, schema, text, with_images=False):
    """Une requête au LLM, réponse JSON conforme à `schema`."""
    from .server import SERVER
    base = llm(job, 0)
    content = [{"type": "text", "text": text}] + _images(p, with_images and SERVER.vision)
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]
    need = youtube._tokens(base, [{"content": SYSTEM}, {"content": text}]) + 1500 * len(p["assets"]) + 8192
    base = llm(job, need)
    job.set(detail="le modèle écrit…")
    out, _ = youtube._chat(base, {"messages": messages, "temperature": 0.7, "response_format": {
        "type": "json_schema", "json_schema": {"name": "reponse", "schema": SCHEMAS[schema]}}}, 1800)
    return json.loads(out)


def _story(p):
    return p["stages"]["histoire"]["text"] or p["plot"]


def _fiches_text(p):
    s = p["stages"]["personnages"]
    return json.dumps({"personnages": s["personnages"], "lieux": s["lieux"]}, ensure_ascii=False, indent=1)


def ai(job, llm, pid, action, stage=None, instruction="", index=None):
    """Travail du LLM sur une étape. action : analyse (idée → histoire), etoffer (version
    étoffée même si l'idée est détaillée), generer (personnages ou plans), corriger (consigne
    de l'auteur, sur toute l'étape ou sur l'élément `index`), decrire (image de référence)."""
    p = load(pid)
    if action == "decrire":
        return _describe(job, llm, p, instruction)
    if action in ("analyse", "etoffer"):
        stage = "histoire"
    if stage not in STAGES:
        raise RuntimeError("étape inconnue")
    i = STAGES.index(stage)
    if action == "generer" and i and p["stages"][STAGES[i - 1]]["state"] != "valide":
        raise RuntimeError("validez d'abord l'étape précédente")
    duree = f"Durée visée du film : {p['duree']} secondes environ."
    ctx = "\n\n".join(x for x in [duree, _assets_text(p)] if x)
    s = p["stages"][stage]
    if action == "analyse":
        r = _ask(job, llm, p, "analyse", f"""{ctx}

Idée de l'auteur :
<<<
{p['plot']}
>>>

Décide si cette idée est « simple » (une idée en quelques phrases, sans déroulé précis) ou « détaillée » (personnages, lieux et déroulé déjà décrits).
- simple : écris dans « histoire » une version étoffée ({STORY_FORM}), pour une vidéo de la durée visée, donc peu de scènes.
- détaillée : laisse « histoire » vide, l'histoire de l'auteur sera gardée telle quelle.
« titre » : un titre court. « remarque » : une ou deux phrases pour l'auteur : ce que tu as ajouté, ou ce qui manque encore à son texte.""", True)
        upd = {"simple": r["simple"], "remarque": r["remarque"],
               "text": r["histoire"].strip() if r["simple"] and r["histoire"].strip() else p["plot"]}
        title = r["titre"].strip() if p["title"] == "Sans titre" else None
    elif action == "etoffer":
        r = _ask(job, llm, p, "histoire", f"""{ctx}

Texte de l'auteur :
<<<
{p['plot']}
>>>

Écris une version étoffée de ce texte ({STORY_FORM}), pour une vidéo de la durée visée. Garde tout ce que l'auteur a écrit.
{('Consigne de l’auteur : ' + instruction) if instruction else ''}
« remarque » : une ou deux phrases sur ce que tu as ajouté.""", True)
        upd, title = {"simple": True, "remarque": r["remarque"], "text": r["histoire"].strip()}, None
    elif action == "generer" and stage == "personnages":
        r = _ask(job, llm, p, "personnages", f"""{ctx}

Histoire validée :
<<<
{_story(p)}
>>>

Établis les fiches de tous les personnages et de tous les lieux de cette histoire.
{PERSO_RULES}""", True)
        upd, title = {"personnages": r["personnages"], "lieux": r["lieux"]}, None
    elif action == "generer" and stage == "plans":
        n = max(1, round(p["duree"] / 4))
        r = _ask(job, llm, p, "plans", f"""{duree}

Histoire validée :
<<<
{_story(p)}
>>>

Fiches des personnages et des lieux (validées) :
{_fiches_text(p)}

Fais le découpage technique de toute l'histoire en environ {n} plans.
{PLAN_RULES}""")
        upd, title = {"items": _keep_media(s["items"], r["plans"])}, None
    elif action == "corriger":
        if not instruction.strip():
            raise RuntimeError("écrivez la consigne de correction")
        upd, title = _correct(job, llm, p, stage, instruction, index, ctx), None
    else:
        raise RuntimeError("action inconnue")
    with _LOCK:
        p = load(pid)
        s = p["stages"][stage]
        if "personnages" in upd:   # la voix créée d'un personnage reste à son nom
            old = {c["nom"].strip().lower(): c for c in s.get("personnages", [])}
            for c in upd["personnages"]:
                o = old.get(c["nom"].strip().lower(), {})
                c.update({k: o[k] for k in VOICE_KEYS if k in o})
        s.update(upd)
        s["state"] = "propose"
        if action in ("corriger", "etoffer") and instruction:
            s["history"].append({"at": time.time(), "instruction": instruction,
                                 "element": index if index is not None else None})
        if title:
            p["title"] = title
        _stale_after(p, stage)
        _save(p)
    return {"stage": stage}


def _correct(job, llm, p, stage, instruction, index, ctx):
    s = p["stages"][stage]
    if stage == "histoire":
        r = _ask(job, llm, p, "histoire", f"""{ctx}

Histoire actuelle :
<<<
{s['text'] or p['plot']}
>>>

Consigne de l'auteur : {instruction}

Réécris l'histoire en appliquant la consigne, sans rien changer d'autre. « remarque » : ce que tu as changé, en une phrase.""", True)
        return {"text": r["histoire"].strip(), "remarque": r["remarque"]}
    if stage == "personnages":
        if index is not None:   # index : "p3" (personnage 3) ou "l1" (lieu 1)
            key = "personnages" if str(index)[0] == "p" else "lieux"
            k = int(str(index)[1:])
            r = _ask(job, llm, p, "personnages", f"""{ctx}

Fiches actuelles :
{_fiches_text(p)}

Consigne de l'auteur pour la fiche « {s[key][k]['nom']} » : {instruction}

Renvoie seulement cette fiche corrigée (dans la liste « {key} », l'autre liste vide).
{PERSO_RULES}""", True)
            items = list(s[key])
            items[k] = (r[key] or [items[k]])[0]
            return {key: items}
        r = _ask(job, llm, p, "personnages", f"""{ctx}

Histoire :
<<<
{_story(p)}
>>>

Fiches actuelles :
{_fiches_text(p)}

Consigne de l'auteur : {instruction}

Renvoie toutes les fiches, corrigées selon la consigne ; ne change rien d'autre.
{PERSO_RULES}""", True)
        return {"personnages": r["personnages"], "lieux": r["lieux"]}
    plans = json.dumps(s["items"], ensure_ascii=False, indent=1)
    if index is not None:
        k = int(index)
        r = _ask(job, llm, p, "plans", f"""Fiches des personnages et des lieux :
{_fiches_text(p)}

Découpage actuel :
{plans}

Consigne de l'auteur pour le plan n° {k + 1} : {instruction}

Renvoie seulement ce plan corrigé (liste « plans » d'un seul élément).
{PLAN_RULES}""")
        items = list(s["items"])
        items[k] = (r["plans"] or [items[k]])[0]
        return {"items": _keep_media(s["items"], items, k)}
    r = _ask(job, llm, p, "plans", f"""Histoire :
<<<
{_story(p)}
>>>

Fiches des personnages et des lieux :
{_fiches_text(p)}

Découpage actuel :
{plans}

Consigne de l'auteur : {instruction}

Renvoie tout le découpage corrigé selon la consigne ; ne change pas les plans qu'elle ne concerne pas.
{PLAN_RULES}""")
    return {"items": _keep_media(s["items"], r["plans"])}


def _describe(job, llm, p, f):
    """Description d'une image de référence par le modèle (s'il lit les images)."""
    from .server import SERVER
    a = next((a for a in p["assets"] if a["file"] == f), None)
    if not a:
        raise RuntimeError("image introuvable")
    llm(job, 0)
    if not SERVER.vision:
        raise RuntimeError("le modèle lancé ne lit pas les images (pas de fichier mmproj) : décrivez-la à la main")
    one = dict(p, assets=[a])
    r = _ask(job, llm, one, "histoire", f"""Image de référence « {a['name']} » fournie par l'auteur pour son film.
Dans « histoire », décris précisément ce qu'elle montre, pour qu'un personnage ou un lieu reste identique d'un plan à l'autre : s'il s'agit d'une personne, âge apparent, visage, cheveux, corpulence, tenue, signes distinctifs ; sinon le lieu, la lumière, les couleurs, le style. Trois à six phrases.
« remarque » : vide.""", True)
    update_asset(p["id"], f, note=r["histoire"].strip())
    return {"note": r["histoire"].strip()}


# ---------------------------------------------------------------- réglages

def model_id():
    """Modèle du mode Expert : le sien, sinon celui de Hermes, sinon celui des résumés."""
    from . import hermes
    return engine.load_config().get("studio_model") or hermes.settings()["model"] or youtube.model_id()


def set_model(mid):
    cfg = engine.load_config()
    cfg["studio_model"] = mid
    engine.save_config(cfg)


def fast():
    """Prises rapides : LoRA Lightning (4 étapes) quand elles sont téléchargées. Oui par défaut."""
    return engine.load_config().get("studio_fast", True)


def set_fast(on):
    cfg = engine.load_config()
    cfg["studio_fast"] = bool(on)
    engine.save_config(cfg)


# ---------------------------------------------------------------- images générées (stable-diffusion.cpp)

# Modèles d'image, par préférence : les deux premiers reprennent des images de référence
# (le personnage d'une fiche reste le même d'un plan à l'autre).
IMAGE_MODELS = ["flux2-klein-9b", "qwen-image-2.1", "z-image-turbo"]
W, H, FPS = 832, 480, 16    # format des plans (Wan 2.2 A14B)


def image_model():
    """Le premier modèle d'IMAGE_MODELS téléchargé (catalogue seul : sans parcourir les
    checkpoints des disques Windows, lents à lister)."""
    from . import gen_catalog, sdcpp
    for mid in IMAGE_MODELS:
        e = gen_catalog.find(mid)
        if e and all(ok for _, _, ok, _ in sdcpp._files_of(e)):
            return e
    return None


def _data_url(f):
    mime = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[f.suffix[1:]]
    return f"data:{mime};base64,{base64.b64encode(f.read_bytes()).decode()}"


def _gen_image(job, pid, prompt, width, height, refs=()):
    """Une image par stable-diffusion.cpp, rangée dans assets/ du projet (pas dans la galerie).
    Renvoie son nom de fichier."""
    from . import sdcpp
    m = image_model()
    if not m:
        raise RuntimeError("aucun modèle d'image téléchargé : FLUX.2 klein 9B est conseillé "
                           "(il reprend les images de référence) — onglet Image, carte du modèle")
    d = m["defaults"]
    req = {"model": m["id"], "prompt": prompt, "width": width, "height": height, "steps": d["steps"],
           "cfg": d["cfg"], "sampler": d.get("sampler", ""), "scheduler": d.get("scheduler", ""), "seed": -1,
           "batch": 1, "negative": d.get("negative_prompt", "") if d.get("negative") else ""}
    if refs and "ref_images" in (m.get("features") or []):
        req["ref_images"] = [_data_url(asset_path(pid, f)) for f in refs]
        job.logline(f"{len(refs)} image(s) de référence : {', '.join(refs)}")
    r = sdcpp.generate(job, req)
    if not r:
        return None
    src = sdcpp._output_path("image", r["files"][0]["name"])
    name = f"{uuid.uuid4().hex[:8]}.png"
    shutil.move(src, _dir(pid) / "assets" / name)
    src.with_suffix(".json").unlink(missing_ok=True)
    return name


def fiche_image(job, pid, key, i):
    """Image de référence d'une fiche (personnage ou lieu) générée à partir de son prompt :
    elle rejoint les images de référence du projet et la fiche s'y rattache."""
    x = load(pid)["stages"]["personnages"][key][i]
    if key == "personnages":
        prompt = (f"{x['prompt']}. Character reference: full body, front view, standing, neutral expression, "
                  "plain light grey background, soft even lighting, sharp details.")
        name = _gen_image(job, pid, prompt, 768, 1024)
        note = " ".join(t for t in (x.get("apparence", ""), x.get("tenue", "")) if t)
    else:
        prompt = f"{x['prompt']}. Wide establishing shot of the empty location, no people, cinematic lighting."
        name = _gen_image(job, pid, prompt, 1024, 576)
        note = x.get("description", "")
    if not name:
        return None
    with _LOCK:
        p = load(pid)
        p["assets"].append({"file": name, "name": x["nom"], "note": note})
        items = p["stages"]["personnages"][key]
        if i < len(items) and items[i]["nom"] == x["nom"]:
            items[i]["image"] = name
        _save(p)
    return {"file": name}


def _refs_of(p, shot):
    """Images de référence des personnages et du lieu d'un plan (d'après leurs fiches)."""
    s = p["stages"]["personnages"]
    names = {n.strip().lower() for n in shot.get("personnages") or []}
    refs = [c["image"] for c in s["personnages"] if c.get("image") and c["nom"].strip().lower() in names]
    refs += [c["image"] for c in s["lieux"] if c.get("image") and c["nom"].strip().lower() == (shot.get("lieu") or "").strip().lower()]
    return [f for f in refs if (_dir(p["id"]) / "assets" / f).exists()]


def _drop_frame(p, f):
    """Supprime une image de départ générée qui n'est plus utilisée (pas les images de l'auteur)."""
    if f and f not in {a["file"] for a in p["assets"]} and not any(
            x.get("image") == f for x in p["stages"]["plans"]["items"]):
        (_dir(p["id"]) / "assets" / f).unlink(missing_ok=True)


def shot_image(job, pid, index):
    """Image de départ d'un plan : son prompt, avec les images de référence de ses personnages
    et de son lieu (le modèle d'image les reprend), au format du plan."""
    p = load(pid)
    shot = p["stages"]["plans"]["items"][index]
    name = _gen_image(job, pid, f"{shot['prompt']} Cinematic film still, first frame of the shot.", W, H,
                      _refs_of(p, shot))
    if not name:
        return None
    return set_shot_image(pid, index, name)


def set_shot_image(pid, index, f):
    """Choisit (f = nom de fichier) ou retire (f = "") l'image de départ d'un plan."""
    with _LOCK:
        p = load(pid)
        if f:
            asset_path(pid, f)
        x = p["stages"]["plans"]["items"][index]
        old, x["image"] = x.get("image", ""), f
        _drop_frame(p, old)
        return _save(p)


# ---------------------------------------------------------------- vidéo d'un plan (ComfyUI)

def shot_video(job, pid, index):
    """Une prise d'un plan avec Wan 2.2 A14B dans ComfyUI : l'image de départ du plan animée
    (I2V) s'il en a une, sinon le prompt seul (T2V). Les prises s'ajoutent, l'auteur retient
    la meilleure."""
    from . import comfyui, gen_catalog
    p = load(pid)
    if p["stages"]["plans"]["state"] not in ("propose", "valide"):
        raise RuntimeError("le découpage n'est pas prêt")
    shot = p["stages"]["plans"]["items"][index]
    image = str(asset_path(pid, shot["image"])) if shot.get("image") else None
    frames = min(81, 4 * round(float(shot.get("duree") or 3) * FPS / 4) + 1)
    quick = fast() and comfyui.lightning_installed(image)
    g, seed = comfyui.wan14b(shot["prompt"], gen_catalog.WAN_NEG, image=image, width=W, height=H, frames=frames, fps=FPS,
                             fast=quick)
    model = "wan2.2-i2v-a14b" if image else "wan2.2-t2v-a14b"
    try:
        r = comfyui.run(job, g, {"kind": "video", "engine": "comfyui", "model": model, "prompt": shot["prompt"],
                                 "seed": seed, "frames": frames, "fps": FPS, "projet": p["title"], "plan": index + 1,
                                 "lightning": quick})
    finally:
        if image:   # la copie de l'image de départ dans input/ de ComfyUI
            (comfyui.app_dir() / "input" / f"ialauncher-{shot['image']}").unlink(missing_ok=True)
    if r:
        with _LOCK:
            p = load(pid)
            items = p["stages"]["plans"]["items"]
            if index < len(items):
                items[index].setdefault("videos", []).append(r["files"][0]["url"])
                _save(p)
    return r


def set_take(pid, index, url, action):
    """Prise d'un plan : la retenir pour le montage (action « retenir ») ou la retirer du plan
    (« retirer » ; le fichier reste dans la galerie)."""
    with _LOCK:
        p = load(pid)
        x = p["stages"]["plans"]["items"][index]
        if url not in x.get("videos", []):
            raise RuntimeError("prise inconnue")
        if action == "retenir":
            x["retenue"] = url
        else:
            x["videos"].remove(url)
            if x.get("retenue") == url:
                x.pop("retenue")
        return _save(p)


MEDIA = ("image", "videos", "retenue", "voix", "voix_texte", "bruitages")   # ce qui a été généré pour un plan


def _keep_media(old, new, index=None):
    """Un découpage réécrit par le LLM garde les images et les prises déjà faites : celles du
    plan corrigé (index) ou, sinon, celles des plans dont le prompt n'a pas changé."""
    if index is not None:
        new[index].update({k: old[index][k] for k in MEDIA if k in old[index]})
        return new
    by_prompt = {o["prompt"]: o for o in old}
    for x in new:
        o = by_prompt.get(x.get("prompt"))
        if o:
            x.update({k: o[k] for k in MEDIA if k in o})
    return new


# ---------------------------------------------------------------- son : voix (Qwen3-TTS) et bruitages (ThinkSound)

VOICE_KEYS = ("voix_ref", "voix_texte")   # extrait de la voix d'un personnage (fichier de assets/) et ce qu'il dit
AUDIO_TYPES = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/vnd.wave": "wav",
               "audio/mpeg": "mp3", "audio/ogg": "ogg", "audio/flac": "flac", "audio/x-flac": "flac",
               "audio/mp4": "m4a", "audio/x-m4a": "m4a"}
NARRATEUR = "Voix off de narrateur : homme d'une quarantaine d'années, voix grave, posée et chaleureuse, diction claire."
NARRATEURS = ("narrateur", "narratrice", "voix off")


def _speaker(p, key, i=0):
    """La fiche qui porte une voix : un personnage (key « personnages », index i) ou le narrateur."""
    if key == "narrateur":
        return p.setdefault("narrateur", {"nom": "Narrateur", "voix": NARRATEUR})
    return p["stages"]["personnages"]["personnages"][i]


def _lines(p, shot, warn=None):
    """Répliques d'un plan : [((key, i), texte)]. Une ligne « Nom : réplique » va au personnage
    de ce nom ; une ligne sans nom, au seul personnage du plan s'il est seul, sinon au narrateur."""
    persos = {c["nom"].strip().lower(): ("personnages", i)
              for i, c in enumerate(p["stages"]["personnages"]["personnages"])}
    here = [n.strip().lower() for n in shot.get("personnages") or [] if n.strip().lower() in persos]
    out = []
    for ln in (shot.get("dialogue") or "").splitlines():
        ln = ln.strip().lstrip("-–— ")
        m = re.match(r"([^:«»\"]{1,40}?)\s*:\s*(.+)", ln)
        who, text = (m.group(1).strip().lower(), m.group(2)) if m else ("", ln)
        text = text.strip(" «»\"“”")
        if not text:
            continue
        if who in persos:
            out.append((persos[who], text))
        elif not who and len(here) == 1:
            out.append((persos[here[0]], text))
        else:
            if who and who not in NARRATEURS and warn:
                warn(f"« {m.group(1).strip()} » n'a pas de fiche : sa réplique est dite par le narrateur")
            out.append((("narrateur", 0), text))
    return out


def _first_line(p, key, i):
    for shot in p["stages"]["plans"]["items"]:
        for spk, text in _lines(p, shot):
            if spk == (key, i) or key == "narrateur" == spk[0]:
                return text
    return None


def _set_voice(pid, key, i, nom, f, texte):
    with _LOCK:
        p = load(pid)
        x = _speaker(p, key, i)
        if x["nom"] != nom:
            raise RuntimeError("les fiches ont changé pendant la création de la voix")
        old = x.get("voix_ref")
        x["voix_ref"], x["voix_texte"] = f, texte
        if old and old != f:
            (_dir(pid) / "assets" / old).unlink(missing_ok=True)
        return _save(p)


def voice_design(job, pid, key, i=0):
    """Crée la voix d'un personnage (ou du narrateur) d'après la description de sa fiche :
    un court extrait, qui sert ensuite de modèle pour toutes ses répliques."""
    from . import sound
    p = load(pid)
    x = _speaker(p, key, i)
    instruct = (x.get("voix") or "").strip() or ". ".join(t for t in (x.get("role"), x.get("apparence")) if t)
    if not instruct:
        raise RuntimeError(f"décrivez d'abord la voix de « {x['nom']} »")
    sample = _first_line(p, key, i) or f"Bonjour, je m'appelle {x['nom']}. Voici ma voix, telle qu'on l'entendra dans le film."
    f = f"{uuid.uuid4().hex[:8]}.wav"
    sound.tts(job, [{"mode": "design", "text": sample, "instruct": instruct, "out": str(_dir(pid) / "assets" / f)}])
    if job.cancel_requested:
        return None
    _set_voice(pid, key, i, x["nom"], f, sample)
    return {"file": f}


def voice_upload(pid, key, i, data_url, texte=""):
    """Votre extrait (quelques secondes d'une voix) devient la voix d'un personnage ; sa
    transcription, si vous la donnez, rend le clonage plus fidèle."""
    m = re.match(r"data:([\w/+.-]+);base64,(.*)", data_url or "", re.S)
    if not m or m.group(1) not in AUDIO_TYPES:
        raise RuntimeError("fichier audio attendu (WAV, MP3, OGG, FLAC ou M4A)")
    data = base64.b64decode(m.group(2))
    if len(data) > 30e6:
        raise RuntimeError("extrait trop long : quelques secondes suffisent (30 Mo au plus)")
    f = f"{uuid.uuid4().hex[:8]}.{AUDIO_TYPES[m.group(1)]}"
    (_dir(pid) / "assets" / f).write_bytes(data)
    try:
        return _set_voice(pid, key, i, _speaker(load(pid), key, i)["nom"], f, texte.strip())
    except Exception:
        (_dir(pid) / "assets" / f).unlink(missing_ok=True)
        raise


def shot_voice(job, pid, index):
    """Les répliques d'un plan, dites chacune avec la voix de son personnage (créée d'après sa
    fiche si elle manque), en un seul fichier."""
    from . import sound
    p = load(pid)
    shot = p["stages"]["plans"]["items"][index]
    lines = _lines(p, shot, job.logline)
    if not lines:
        raise RuntimeError("ce plan n'a pas de dialogue")
    for spk in dict.fromkeys(spk for spk, _ in lines):
        x = _speaker(p, *spk)
        if not x.get("voix_ref") or not (_dir(pid) / "assets" / x["voix_ref"]).exists():
            job.logline(f"création de la voix de « {x['nom']} » d'après sa fiche")
            voice_design(job, pid, *spk)
            if job.cancel_requested:
                return None
    p = load(pid)
    items = []
    for spk, text in lines:
        x = _speaker(p, *spk)
        items.append({"text": text, "ref": str(_dir(pid) / "assets" / x["voix_ref"]), "ref_text": x.get("voix_texte", "")})
    f = f"{uuid.uuid4().hex[:8]}.wav"
    sound.tts(job, [{"mode": "clone", "lines": items, "gap": 0.4, "out": str(_dir(pid) / "assets" / f)}])
    if job.cancel_requested:
        return None
    with _LOCK:
        p = load(pid)
        plans = p["stages"]["plans"]["items"]
        if index >= len(plans):
            (_dir(pid) / "assets" / f).unlink(missing_ok=True)
            raise RuntimeError("le plan a été retiré entre-temps")
        old = plans[index].get("voix")
        plans[index]["voix"], plans[index]["voix_texte"] = f, shot.get("dialogue", "")
        if old:
            (_dir(pid) / "assets" / old).unlink(missing_ok=True)
        _save(p)
    return {"file": f}


def _duration(ff, f):
    """Durée d'un fichier audio ou vidéo, lue dans l'en-tête affiché par ffmpeg."""
    import subprocess
    r = subprocess.run([ff, "-hide_banner", "-i", str(f)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    if not m:
        raise RuntimeError(f"durée illisible : {Path(f).name}")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _take(shot):
    """URL et fichier de la prise d'un plan qui entre dans le film : la retenue, sinon la dernière."""
    from . import sdcpp
    url = shot.get("retenue") or (shot.get("videos") or [None])[-1]
    f = sdcpp._output_path("video", url.rsplit("/", 1)[-1]) if url else None
    return (url, f) if f and f.exists() else (None, None)


def shot_foley(job, pid, index):
    """Bruitages de la prise du plan qui entre dans le film, générés à partir de ses images
    et de la description « sons » du plan (sinon de son prompt)."""
    from . import comfyui, sound
    shot = load(pid)["stages"]["plans"]["items"][index]
    url, v = _take(shot)
    if not url:
        raise RuntimeError("ce plan n'a pas encore de prise")
    desc = (shot.get("sons") or "").strip() or shot["prompt"]
    f = f"{uuid.uuid4().hex[:8]}.wav"
    sound.foley(job, v, round(_duration(comfyui.ffmpeg(job), v), 2), desc.split(".")[0][:120],
                desc + " No music, no speech.", _dir(pid) / "assets" / f)
    with _LOCK:
        p = load(pid)
        plans = p["stages"]["plans"]["items"]
        if index >= len(plans) or url not in plans[index].get("videos", []):
            (_dir(pid) / "assets" / f).unlink(missing_ok=True)
            raise RuntimeError("la prise a été retirée entre-temps")
        b = plans[index].setdefault("bruitages", {})
        if b.get(url):
            (_dir(pid) / "assets" / b[url]).unlink(missing_ok=True)
        b[url] = f
        _save(p)
    return {"file": f}


# ---------------------------------------------------------------- montage (ffmpeg)

def montage(job, pid):
    """Le film : la prise retenue de chaque plan (sinon la dernière), dans l'ordre, ramenée
    au même format, avec son son : les bruitages de la prise et les répliques du plan (qui
    commencent 0,3 s après le début du plan ; si elles durent plus que la prise, sa dernière
    image est prolongée). Le MP4 est rangé dans la galerie vidéo."""
    import subprocess
    import tempfile
    from . import comfyui, sdcpp
    p = load(pid)
    ff = comfyui.ffmpeg(job)
    inputs, vs, missing = [], [], []

    def add(f):
        inputs.append(str(f))
        return len(inputs) - 1

    norm = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS}"
    stereo = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
    graph = []
    for i, x in enumerate(p["stages"]["plans"]["items"]):
        url, clip = _take(x)
        if not clip:
            missing.append(i + 1)
            continue
        k, d = len(vs), _duration(ff, clip)
        voice = _dir(pid) / "assets" / x["voix"] if x.get("voix") else None
        voice = voice if voice and voice.exists() else None
        fol = (x.get("bruitages") or {}).get(url)
        fol = _dir(pid) / "assets" / fol if fol and (_dir(pid) / "assets" / fol).exists() else None
        length = max(d, 0.6 + _duration(ff, voice)) if voice else d
        graph.append(f"[{add(clip)}:v]{norm}" + (f",tpad=stop_mode=clone:stop_duration={length - d:.3f}" if length > d else "")
                     + f"[v{k}]")
        parts = []
        if fol:
            graph.append(f"[{add(fol)}:a]{stereo},volume={0.6 if voice else 1.0}[f{k}]")
            parts.append(f"[f{k}]")
        if voice:
            graph.append(f"[{add(voice)}:a]{stereo},adelay=300:all=1[s{k}]")
            parts.append(f"[s{k}]")
        if not parts:
            graph.append(f"anullsrc=r=44100:cl=stereo[n{k}]")
            parts.append(f"[n{k}]")
        mix = f"amix=inputs={len(parts)}:duration=longest:normalize=0," if len(parts) > 1 else ""
        graph.append("".join(parts) + f"{mix}apad,atrim=0:{length:.3f},asetpts=PTS-STARTPTS[a{k}]")
        vs.append(k)
    if not vs:
        raise RuntimeError("aucun plan n'a encore de prise")
    if missing:
        job.logline(f"⚠ plans sans prise, absents du film : {', '.join(map(str, missing))}")
    job.set(0.1, f"assemblage de {len(vs)} plans…")
    graph.append("".join(f"[v{k}][a{k}]" for k in vs) + f"concat=n={len(vs)}:v=1:a=1[out][aout]")
    with tempfile.TemporaryDirectory() as tmp:
        out = f"{tmp}/film.mp4"
        cmd = [ff, "-y", "-loglevel", "error"] + sum((["-i", f] for f in inputs), []) + [
            "-filter_complex", ";".join(graph), "-map", "[out]", "-map", "[aout]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-crf", "18", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("ffmpeg : " + (r.stderr.strip()[-400:] or f"code {r.returncode}"))
        data = open(out, "rb").read()
    saved = sdcpp._save("video", data, "mp4", {"kind": "video", "engine": "ffmpeg", "montage": True,
                                               "projet": p["title"], "plans": len(vs), "seed": 0})
    with _LOCK:
        p = load(pid)
        p["montage"] = {"url": saved["url"], "at": time.time(), "plans": len(vs), "manquants": missing}
        _save(p)
    job.set(1.0, f"film assemblé : {len(vs)} plans")
    return saved
