"""Hermes Agent (Nous Research) branché sur le launcher.

Hermes est installé par son propre script officiel, mais dans le dossier du launcher
(HERMES_HOME = ~/.ialauncher/hermes) : une installation de Hermes déjà présente
(~/.hermes) n'est ni lue ni modifiée.

Deux morceaux :
  • le bot (« hermes gateway run ») : connecté en permanence à Discord, sans carte
    graphique. Lancé détaché du launcher : il survit à l'arrêt du launcher par le portier,
    et le launcher le relance s'il s'arrête.
  • le modèle : Hermes ne parle pas à llama-server mais au relais /hermes/v1 du launcher
    (via le portier s'il y en a un, ce qui réveille le launcher). Chaque requête y devient
    une tâche de la file des générations : elle attend que les images, vidéos et résumés
    en cours soient finis, puis le modèle choisi ici est chargé s'il ne l'est pas.

Réglages du launcher : ialauncher.json (modèle, contexte, bot actif, identifiant Discord
autorisé). Le jeton du bot reste dans le .env de Hermes (droits 600), jamais renvoyé à
l'interface."""
import base64
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import paths, journal

INSTALL_URL = "https://hermes-agent.nousresearch.com/install.sh"
ALIAS = "ialauncher"           # nom du modèle vu par Hermes (llama-server l'ignore)
DEFAULT_CTX = 65536            # minimum demandé par Hermes pour une session
STALE = 43200                  # Hermes attend jusqu'à 12 h la première réponse (file d'attente, pause)
LAUNCHER_PORT = 0              # fixé par web.serve
API_PORT = 8642                # serveur d'API de Hermes (127.0.0.1), pour la discussion de l'onglet
_lock = threading.Lock()
_ver = {"at": 0, "v": None}
_starts = []                   # lancements récents du bot (pour ne pas boucler sur un plantage)
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def supported():
    return sys.platform != "win32"


def root():
    return paths.home() / "hermes"


def bin_path():
    return root() / "hermes-agent" / ".hermes" / "bin" / "hermes"


def installed():
    return bin_path().exists()


def _settings_file():
    return root() / "ialauncher.json"


def settings():
    try:
        d = json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"enabled": bool(d.get("enabled")), "model": d.get("model", ""), "ctx": int(d.get("ctx") or DEFAULT_CTX),
            "discord_user": d.get("discord_user", "")}


def save_settings(**kw):
    with _lock:
        d = settings()
        d.update(kw)
        root().mkdir(parents=True, exist_ok=True)
        tmp = _settings_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        tmp.replace(_settings_file())
    return d


def env():
    e = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    e["HERMES_HOME"] = str(root())
    return e


def run(args, timeout=120):
    return subprocess.run([str(bin_path()), *args], env=env(), capture_output=True, text=True,
                          timeout=timeout, cwd=str(root()))


def version(force=False):
    if not installed():
        return None
    if force or not _ver["v"] or time.time() - _ver["at"] > 600:
        try:
            out = run(["--version"], timeout=60).stdout
            m = re.search(r"Hermes Agent v([\w.]+)(?: \(([\d.]+)\))?", out)
            _ver["v"] = (m.group(1) + (f" ({m.group(2)})" if m.group(2) else "")) if m else out.strip()[:60]
            _ver["up_to_date"] = "Up to date" in out
        except (OSError, subprocess.SubprocessError):
            _ver["v"] = "?"
        _ver["at"] = time.time()
    return _ver["v"]


# ---------------------------------------------------------------- installation
def _stream(job, cmd, steps=()):
    """Lance cmd et recopie sa sortie dans le journal de la tâche ; `steps` : (motif, avancement)."""
    p = subprocess.Popen(cmd, env=env(), cwd=str(root()), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    for line in p.stdout:
        line = ANSI.sub("", line).rstrip()
        if not line:
            continue
        job.logline(line)
        for pat, prog in steps:
            if pat in line:
                job.set(prog, line.strip("✓→ ")[:120])
        if job.cancel_requested:
            p.terminate()
    if p.wait() != 0:
        raise RuntimeError(f"échec (code {p.returncode}) : voir le journal de la tâche")


def install(job):
    if not supported():
        raise RuntimeError("Hermes s'installe sous Linux, macOS ou WSL")
    root().mkdir(parents=True, exist_ok=True)
    job.set(0.02, "téléchargement du script d'installation officiel…")
    script = paths.cache_dir() / "hermes-install.sh"
    with urllib.request.urlopen(INSTALL_URL, timeout=60) as r:
        script.write_bytes(r.read())
    # Pas de navigateur intégré ni de pilotage de l'écran : inutiles pour un bot, et lourds.
    _stream(job, ["bash", str(script), "--hermes-home", str(root()), "--non-interactive",
                  "--skip-browser", "--skip-computer-use"],
            steps=(("uv", 0.1), ("venv", 0.4), ("dependencies installed", 0.5), ("Building the TUI", 0.6),
                   ("Building the web UI", 0.75), ("Syncing bundled skills", 0.9)))
    job.set(0.95, "réglage du modèle…")
    configure()
    _ver["at"] = 0
    return {"version": version(force=True)}


def update(job):
    was = gateway_pid() is not None
    _stream(job, [str(bin_path()), "update", "--yes", "--no-gateway-restart"],
            steps=(("Fetching", 0.2), ("dependencies", 0.5), ("Building", 0.7), ("skills", 0.9)))
    configure()
    if was:
        restart_gateway()
    _ver["at"] = 0
    return {"version": version(force=True)}


# ---------------------------------------------------------------- configuration
def launcher_url():
    """Adresse du launcher vue par Hermes : le portier s'il y en a un (il réveille le launcher)."""
    return (os.environ.get("IALAUNCHER_PORTIER") or f"http://127.0.0.1:{LAUNCHER_PORT or 8765}").rstrip("/")


def relay_url():
    return launcher_url() + "/hermes/v1"


MCP_SCRIPT = Path(__file__).resolve().parent.parent / "hermes_mcp.py"


def _env_file():
    return root() / ".env"


def _read_env():
    try:
        return _env_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def env_get(key):
    for line in _read_env():
        k, _, v = line.partition("=")
        if k.strip() == key:
            return v.strip().strip("'\"")
    return ""


def env_set(values):
    """Met à jour des lignes CLE=valeur du .env de Hermes (les autres sont gardées)."""
    lines, done = _read_env(), set()
    for i, line in enumerate(lines):
        k = line.partition("=")[0].strip()
        if k in values:
            lines[i] = f"{k}={values[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in values.items() if k not in done]
    root().mkdir(parents=True, exist_ok=True)
    f = _env_file()
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(f, 0o600)


def configure():
    """Branche Hermes sur le relais du launcher (fournisseur « custom ») et lui donne les outils
    du launcher (serveur MCP hermes_mcp.py, lancé par Hermes ; une génération vidéo peut durer)."""
    if not installed():
        return
    s = settings()
    for k, v in (("model.provider", "custom"), ("model.base_url", relay_url()), ("model.default", ALIAS),
                 ("model.context_length", str(s["ctx"])), ("agent.local_stream_stale_timeout", str(STALE)),
                 ("mcp_servers.ialauncher.command", str(MCP_SCRIPT)),
                 ("mcp_servers.ialauncher.env.IALAUNCHER_URL", launcher_url()),
                 ("mcp_servers.ialauncher.timeout", str(STALE)), ("mcp_servers.ialauncher.connect_timeout", "60"),
                 # tous les outils visibles d'emblée : sans ça, un modèle local passe 2-3 appels à les
                 # chercher (tool_search, tool_describe) avant de s'en servir
                 ("tools.tool_search.enabled", "off")):
        r = run(["config", "set", k, v])
        if r.returncode != 0:
            raise RuntimeError(f"hermes config set {k} : {(r.stderr or r.stdout).strip()[-300:]}")
    # Serveur d'API de Hermes, en local seulement : la discussion de l'onglet passe par lui
    # (via le launcher, qui garde la clé) avec les mêmes outils et la même mémoire que Discord.
    env_set({"HERMES_API_TIMEOUT": str(STALE + 600), "API_SERVER_ENABLED": "true", "API_SERVER_HOST": "127.0.0.1",
             "API_SERVER_PORT": str(API_PORT), "API_SERVER_KEY": env_get("API_SERVER_KEY") or secrets.token_urlsafe(32)})


def set_discord(user=None, token=None):
    vals = {}
    if user is not None:
        user = re.sub(r"\D", "", user)
        save_settings(discord_user=user)
        vals["DISCORD_ALLOWED_USERS"] = user
    if token:
        token = token.strip()
        if not re.fullmatch(r"[\w-]{20,}\.[\w-]{4,}\.[\w-]{20,}", token):
            raise ValueError("ce n'est pas un jeton de bot Discord (trois parties séparées par des points)")
        vals["DISCORD_BOT_TOKEN"] = token
    if vals:
        env_set(vals)
        if gateway_pid():
            restart_gateway()


def bot_id():
    """Identifiant de l'application : la 1re partie du jeton est cet identifiant en base64."""
    tok = env_get("DISCORD_BOT_TOKEN")
    try:
        part = tok.split(".")[0]
        bid = base64.b64decode(part + "=" * (-len(part) % 4)).decode()
        return bid if bid.isdigit() else ""
    except (ValueError, UnicodeDecodeError):
        return ""


def invite_url():
    bid = bot_id()
    # Afficher les salons, envoyer des messages (et dans les fils), liens, fichiers, historique, réactions
    return (f"https://discord.com/oauth2/authorize?client_id={bid}&scope=bot+applications.commands"
            f"&permissions=274878286912") if bid else ""


# ---------------------------------------------------------------- bot (gateway)
def _pidfile():
    return root() / "ialauncher-gateway.pid"


def gateway_pid():
    try:
        pid = int(_pidfile().read_text())
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"hermes" in f.read():
                return pid
    except (OSError, ValueError):
        pass
    return None


def ready():
    """Ce qui manque pour lancer le bot (liste vide : tout y est)."""
    s, missing = settings(), []
    if not installed():
        missing.append("Hermes n'est pas installé")
    if not s["model"]:
        missing.append("aucun modèle choisi")
    if env_get("DISCORD_BOT_TOKEN") and not s["discord_user"]:
        missing.append("votre identifiant Discord manque (sans lui, le bot ne répond à personne)")
    return missing


# ---------------------------------------------------------------- discussion (API de Hermes)
def api(method, path, body=None, timeout=30, stream=False):
    """Appel au serveur d'API de Hermes (clé ajoutée ici : elle ne va pas au navigateur)."""
    req = urllib.request.Request(f"http://127.0.0.1:{API_PORT}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {env_get('API_SERVER_KEY')}",
                                          "Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Hermes : HTTP {e.code} {e.read()[:300].decode('utf-8', 'replace')}") from None
    except OSError:
        raise RuntimeError("Hermes ne répond pas : activez-le (interrupteur « Hermes actif »)") from None
    if stream:
        return r
    with r:
        return json.loads(r.read() or b"{}")


def sessions(limit=40):
    out = []
    for x in api("GET", f"/api/sessions?limit={limit}").get("data", []):
        if x.get("hidden") or x.get("is_internal_child") or x.get("archived"):
            continue
        out.append({k: x.get(k) for k in ("id", "source", "title", "preview", "last_active", "started_at", "message_count")})
    return out


def messages(sid):
    """Historique lisible : messages, et pour chaque appel d'outil son nom et son aperçu."""
    out = []
    for m in api("GET", f"/api/sessions/{urllib.parse.quote(sid)}/messages?inline_images=false&limit=500").get("data", []):
        if m.get("role") == "user":
            out.append({"role": "user", "content": m.get("content") or ""})
        elif m.get("role") == "assistant":
            for c in m.get("tool_calls") or []:
                f = c.get("function") or {}
                out.append({"role": "tool", "name": f.get("name", ""), "preview": (f.get("arguments") or "")[:160]})
            if m.get("content"):
                out.append({"role": "assistant", "content": m["content"]})
    return out


def start_gateway():
    with _lock:
        if gateway_pid():
            return
        missing = ready()
        if missing:
            raise RuntimeError(" ; ".join(missing))
        configure()
        logf = journal.open_service_log("hermes")
        # Session à part : le portier arrête le launcher avec tout son groupe de processus,
        # le bot doit rester connecté. --replace : remplace la passerelle qu'une commande
        # « hermes » lance pour elle-même (et qui s'arrête au bout d'un moment) ;
        # --external-supervisor : un /restart ou /update depuis Discord rend la main au
        # launcher (relance dans la minute) au lieu de lancer une copie détachée.
        p = subprocess.Popen([str(bin_path()), "gateway", "run", "--replace", "--external-supervisor"],
                             env=env(), cwd=str(root()),
                             stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        logf.close()
        _pidfile().write_text(str(p.pid))
        _starts.append(time.time())
        journal.log(f"Hermes : bot Discord lancé (pid {p.pid})")


def stop_gateway():
    pid = gateway_pid()
    if not pid:
        return False
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        os.kill(pid, signal.SIGTERM)
    for _ in range(40):
        if not gateway_pid():
            break
        time.sleep(0.5)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    journal.log("Hermes : bot Discord arrêté")
    return True


def restart_gateway():
    stop_gateway()
    start_gateway()


def set_enabled(on):
    if on:
        start_gateway()     # lève une erreur claire s'il manque quelque chose
    save_settings(enabled=bool(on))
    if not on:
        stop_gateway()
    _starts.clear()


def watch(every=60):
    """Relance le bot s'il s'est arrêté (au démarrage du launcher, puis chaque minute) ; abandonne
    après 3 plantages en 10 min pour ne pas boucler."""
    while True:
        try:
            if supported() and settings()["enabled"] and not gateway_pid() and not ready():
                recent = [t for t in _starts if time.time() - t < 600]
                _starts[:] = recent
                if len(recent) >= 3:
                    save_settings(enabled=False)
                    journal.log("Hermes : le bot s'est arrêté 3 fois en 10 min, il est désactivé (voir le journal hermes.log)")
                else:
                    start_gateway()
        except Exception as e:  # noqa: BLE001
            journal.log(f"Hermes : relance du bot impossible : {e}")
        time.sleep(every)


def log_tail(n=80):
    """Fin du journal de la passerelle tenu par Hermes (messages reçus, erreurs) ; sa sortie
    brute (plantages) est dans hermes.log, onglet Journaux."""
    p = root() / "logs" / "gateway.log"
    try:
        with open(p, "rb") as f:
            f.seek(max(0, p.stat().st_size - 40000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return [ANSI.sub("", l) for l in lines[-n:]]


def status():
    s = settings()
    pid = gateway_pid() if supported() else None
    return {"supported": supported(), "installed": installed(), "version": version() if installed() else None,
            "home": str(root()), "settings": s, "has_token": bool(env_get("DISCORD_BOT_TOKEN")),
            "invite": invite_url(), "running": bool(pid), "pid": pid, "missing": ready(),
            "relay": relay_url(), "log": log_tail(), "outputs": str(paths.outputs_dir())}
