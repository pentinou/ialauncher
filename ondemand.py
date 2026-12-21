#!/usr/bin/env python3
"""Portier à la demande d'IA Launcher.

Écoute à la place du launcher (par défaut 0.0.0.0:8765), le démarre à la première
requête, lui transmet tout le trafic, et l'arrête — avec llama-server, sd-server et
ACE-Step — après --idle secondes sans activité : aucune requête reçue (l'interface
ouverte en envoie toutes les 3 s), aucune connexion en cours, aucune tâche
(génération, téléchargement, compilation) et aucune requête que llama-server serait
en train de traiter pour un agent (voir /api/activity).

    python3 ondemand.py [--allow IP_DU_PORTAIL] [--listen 0.0.0.0] [--port 8765] [--idle 600] [--podcasts 21600]

Bot Hermes (onglet Hermes) : il tourne à côté du launcher et lui parle via ce portier, ce qui
réveille le launcher quand le bot a besoin du modèle. S'il s'est arrêté alors qu'il est censé
tourner, le portier réveille le launcher, qui le relance.

Abonnements de l'onglet Podcasts : le portier réveille le launcher toutes les --podcasts
secondes pour qu'il cherche les nouveaux épisodes (une fois par jour par podcast ; à chaque
réveil et résumés tout seuls pour ceux en « résumé auto ») ; il se rendort ensuite.

Pensé pour être joint par un portail qui, lui, demande une connexion (YunoHost, nginx
avec mot de passe…) : comme le launcher, le portier n'a PAS d'authentification.
--allow liste les adresses acceptées (les autres reçoivent un refus 403). Par défaut,
seule cette machine (127.0.0.1) : portail sur la même machine. Portail sur une autre
machine : --allow 127.0.0.1,ADRESSE_DU_PORTAIL.

GET /__portier__ : contrôle de santé, sans réveiller le launcher ni compter comme une activité.
Renvoie l'état du launcher (« figé » s'il tourne mais ne répond plus) et celui de la carte NVIDIA
vue d'ici (nvidia-smi) ; sous WSL, la tâche Windows de surveillance (windows/surveillance-portier.ps1)
s'en sert.
"""
import argparse
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ICI = Path(__file__).resolve().parent
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}

PAGE_DEMARRAGE = """<!doctype html><meta charset="utf-8"><title>IA Launcher : démarrage</title>
<meta http-equiv="refresh" content="2">
<body style="font:16px system-ui;max-width:34em;margin:4em auto;padding:0 1em;color:#ddd;background:#0f1115">
<h1>Démarrage d'IA Launcher…</h1><p>Le launcher s'éteint après {idle} minutes sans utilisation pour
libérer le PC ; il redémarre à la demande. Cette page se recharge toute seule.</p>"""


class Launcher:
    """Le processus IA Launcher, démarré à la demande et arrêté après inactivité."""

    def __init__(self, idle, podcasts=0, port=8765):
        self.idle = idle
        self.port_portier = port
        self.podcasts = podcasts
        self.reveil = time.time()
        self.proc = None
        self.port = None
        self.pret = False
        self.depuis = 0   # heure du dernier démarrage
        self.verrou = threading.Lock()
        self.derniere = time.time()
        self.connexions = 0
        self.verrou_cx = threading.Lock()

    def compter(self, delta):
        with self.verrou_cx:
            self.connexions += delta

    def vivant(self):
        return self.proc is not None and self.proc.poll() is None

    def demarrer(self):
        with self.verrou:
            if self.vivant():
                return
            self.pret, self.port, self.depuis = False, None, time.time()
            print(f"[{time.strftime('%T')}] démarrage d'IA Launcher", flush=True)
            # port 0 impossible (il choisit le premier libre à partir de celui demandé) :
            # on lit le port réel dans sa première ligne « IA Launcher : http://127.0.0.1:NNNN »
            self.proc = subprocess.Popen(
                [sys.executable, str(ICI / "ialauncher.py"), "--port", "8770", "--no-browser"],
                cwd=str(ICI), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                start_new_session=True,
                # Hermes passe par le portier pour joindre le modèle : ses requêtes réveillent le launcher
                env={**os.environ, "IALAUNCHER_PORTIER": f"http://127.0.0.1:{self.port_portier}"})
            threading.Thread(target=self._lire_sortie, args=(self.proc,), daemon=True).start()

    def _lire_sortie(self, proc):
        for ligne in proc.stdout:
            sys.stdout.write("  │ " + ligne)
            sys.stdout.flush()
            m = re.search(r"IA Launcher : http://127\.0\.0\.1:(\d+)", ligne)
            if m and proc is self.proc:
                self.port = int(m.group(1))

    def attendre(self, delai=60):
        """Attend que le launcher réponde ; False si toujours pas prêt."""
        fin = time.time() + delai
        while time.time() < fin and self.vivant():
            if self.port:
                try:
                    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
                    c.request("GET", "/api/activity")
                    ok = c.getresponse().status == 200
                    c.close()
                    if ok:
                        self.pret = True
                        return True
                except OSError:
                    pass
            time.sleep(0.5)
        return False

    def arreter(self, raison):
        with self.verrou:
            if not self.vivant():
                return
            print(f"[{time.strftime('%T')}] arrêt d'IA Launcher ({raison})", flush=True)
            # SIGTERM : le launcher arrête lui-même llama-server, sd-server et ACE-Step
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc, self.pret, self.port = None, False, None

    def occupe(self):
        """Le launcher signale-t-il une activité récente ou en cours ?"""
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("GET", "/api/activity")
            a = json.loads(c.getresponse().read())
            c.close()
        except (OSError, ValueError):
            return True   # dans le doute, on n'arrête pas
        return a.get("occupe") or time.time() - a.get("derniere_requete", 0) < self.idle

    def etat(self):
        """Pour la surveillance : "arrêté", "démarrage", "prêt", ou "figé" s'il tourne sans répondre
        (déjà prêt, ou lancé depuis plus de 5 min)."""
        if not self.vivant():
            return "arrêté"
        if self.port:
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
                c.request("GET", "/api/activity")   # ne compte pas comme une activité
                ok = c.getresponse().status == 200
                c.close()
                if ok:
                    return "prêt"
            except (OSError, http.client.HTTPException):
                pass
        return "figé" if self.pret or time.time() - self.depuis > 300 else "démarrage"

    def suivi_podcasts(self):
        """Y a-t-il un abonnement ? (fichier de l'onglet Podcasts, lu sans démarrer le launcher)"""
        sys.path.insert(0, str(ICI))
        from launcher import paths
        try:
            return bool(json.loads((paths.home() / "podcasts" / "feeds.json").read_text()))
        except (OSError, ValueError):
            return False

    def bot_hermes_arrete(self):
        """Le bot Hermes est-il censé tourner alors qu'il est arrêté ? (lu sans démarrer le launcher)"""
        sys.path.insert(0, str(ICI))
        from launcher import hermes
        try:
            return hermes.supported() and hermes.settings()["enabled"] and not hermes.gateway_pid()
        except Exception:  # noqa: BLE001
            return False

    def surveiller(self):
        dernier_bot = 0
        while True:
            time.sleep(30)
            if not self.vivant() and time.time() - dernier_bot > 300 and self.bot_hermes_arrete():
                dernier_bot = time.time()
                print(f"[{time.strftime('%T')}] réveil : le bot Hermes s'est arrêté, le launcher le relance", flush=True)
                self.demarrer()
                self.attendre()
                self.derniere = time.time()
            if self.podcasts and time.time() - self.reveil > self.podcasts:
                self.reveil = time.time()
                if not self.vivant() and self.suivi_podcasts():
                    # au démarrage, le launcher relit les flux dus et lance les résumés auto ;
                    # ses tâches le gardent éveillé, puis l'arrêt après inactivité reprend
                    print(f"[{time.strftime('%T')}] réveil pour les abonnements aux podcasts", flush=True)
                    self.demarrer()
                    self.attendre()
                    self.derniere = time.time()
            if (self.idle and self.vivant() and self.pret and self.connexions == 0
                    and time.time() - self.derniere > self.idle and not self.occupe()):
                self.arreter(f"{self.idle} s sans activité")


def etat_gpu():
    """La carte NVIDIA répond-elle ? "ok", un message d'erreur, ou None sans carte NVIDIA."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        r = subprocess.run([smi, "--query-gpu=name", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return "nvidia-smi ne répond pas (20 s)"
    if r.returncode != 0:
        return (r.stdout + r.stderr).strip()[:300] or f"nvidia-smi : code {r.returncode}"
    return "ok"


def fabriquer_handler(lanceur, autorisees):
    class Portier(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _relayer(self):
            if autorisees and self.client_address[0] not in autorisees:
                print(f"[{time.strftime('%T')}] refusé : {self.client_address[0]}", flush=True)
                return self._repondre(403, "text/plain; charset=utf-8", "Accès refusé".encode())
            if self.command == "GET" and self.path == "/__portier__":
                etat = {"portier": "ok", "gpu": etat_gpu(), "launcher": lanceur.etat()}
                self.close_connection = True   # la surveillance n'y revient pas : sinon elle coupe, et une erreur s'affiche
                return self._repondre(200, "application/json; charset=utf-8", json.dumps(etat, ensure_ascii=False).encode())
            lanceur.derniere = time.time()
            if not lanceur.vivant() or not lanceur.pret:
                lanceur.demarrer()
                navigateur = self.command == "GET" and "text/html" in self.headers.get("Accept", "")
                # une page affichée tout de suite plutôt qu'une attente muette ; les appels
                # d'API, eux, attendent que le launcher soit prêt
                if navigateur and not lanceur.attendre(delai=1):
                    return self._repondre(200, "text/html; charset=utf-8",
                                          PAGE_DEMARRAGE.format(idle=lanceur.idle // 60).encode())
                if not lanceur.attendre():
                    return self._repondre(502, "text/plain; charset=utf-8", "IA Launcher ne démarre pas".encode())
            n = int(self.headers.get("Content-Length") or 0)
            corps = self.rfile.read(n) if n else None
            entetes = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            lanceur.compter(+1)
            try:
                c = http.client.HTTPConnection("127.0.0.1", lanceur.port, timeout=3600)
                c.request(self.command, self.path, body=corps, headers=entetes)
                r = c.getresponse()
                self.send_response(r.status, r.reason)
                for k, v in r.getheaders():
                    if k.lower() not in HOP:
                        self.send_header(k, v)
                flux = r.getheader("Content-Length") is None
                if flux:   # SSE, réponses découpées : relayées au fil de l'eau
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    while True:
                        bloc = r.read1(65536)
                        if not bloc:
                            break
                        self.wfile.write(f"{len(bloc):x}\r\n".encode() + bloc + b"\r\n")
                        self.wfile.flush()
                        lanceur.derniere = time.time()
                    self.wfile.write(b"0\r\n\r\n")
                else:
                    donnees = r.read()
                    self.send_header("Content-Length", str(len(donnees)))
                    self.end_headers()
                    self.wfile.write(donnees)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except OSError as e:
                self._repondre(502, "text/plain; charset=utf-8", f"IA Launcher injoignable : {e}".encode())
            finally:
                lanceur.compter(-1)
                lanceur.derniere = time.time()

        def _repondre(self, code, ctype, data):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _relayer

    return Portier


def main():
    if sys.platform == "win32":   # groupes de processus POSIX : Linux, macOS, WSL
        sys.exit("Le portier tourne sous Linux, macOS ou WSL ; sous Windows, lancez-le dans WSL.")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", default="0.0.0.0", help="adresse d'écoute (défaut 0.0.0.0)")
    ap.add_argument("--port", type=int, default=8765, help="port d'écoute (défaut 8765)")
    ap.add_argument("--idle", type=int, default=600,
                    help="secondes d'inactivité avant l'arrêt (défaut 600 ; 0 = ne jamais arrêter)")
    ap.add_argument("--allow", default="127.0.0.1",
                    help="adresses IP acceptées, séparées par des virgules (défaut 127.0.0.1 : cette machine "
                         "seulement ; « * » = toutes, sans aucune protection)")
    ap.add_argument("--podcasts", type=int, default=21600,
                    help="secondes entre deux réveils du launcher pour les abonnements aux podcasts (défaut 21600 = 6 h ; "
                         "0 = jamais ; seulement s'il y a un abonnement)")
    a = ap.parse_args()
    autorisees = {x.strip() for x in a.allow.split(",") if x.strip() and x.strip() != "*"}

    lanceur = Launcher(a.idle, a.podcasts if a.idle else 0, a.port)
    threading.Thread(target=lanceur.surveiller, daemon=True).start()
    httpd = ThreadingHTTPServer((a.listen, a.port), fabriquer_handler(lanceur, autorisees))
    httpd.daemon_threads = True
    print(f"portier IA Launcher : http://{a.listen}:{a.port} ("
          f"{f'arrêt après {a.idle} s d’inactivité' if a.idle else 'jamais arrêté'} ; "
          f"adresses acceptées : {', '.join(sorted(autorisees)) or 'toutes'})", flush=True)

    def quitter(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, quitter)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        lanceur.arreter("arrêt du portier")


if __name__ == "__main__":
    main()
