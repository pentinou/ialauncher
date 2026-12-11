"""Tâches de fond (téléchargement, compilation…) suivies par l'interface.
Chaque tâche a un id, un état, une progression 0-1 et les dernières lignes de log."""
import itertools
import threading
import time
import traceback
import uuid

from . import journal

_jobs = {}
_lock = threading.Lock()
_seq = itertools.count()
# Pause (bouton « pause » de l'en-tête) : les tâches de la file « gen » attendent ; celle en
# cours a été interrompue et repart au début, à la même place et avec le même id.
paused = False


class Job:
    def __init__(self, kind, label):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.label = label
        self.state = "running"      # running | done | error | cancelled
        self.progress = 0.0
        self.detail = ""
        self.result = None
        self.error = ""
        self.log = []
        self.started = time.time()
        self.ended = None
        self.cancel_requested = False
        self.queue = None           # file d'attente partagée (ex. « gen » : une génération à la fois)
        self.seq = next(_seq)
        self.who = ""
        self.active = False         # sortie de la file : fn tourne
        self.restart = False        # interrompue par la pause : à relancer après la reprise

    def logline(self, s):
        self.log.append(s.rstrip())
        del self.log[:-400]

    def set(self, progress=None, detail=None):
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if detail is not None:
            self.detail = detail

    def to_dict(self):
        d = {"id": self.id, "kind": self.kind, "label": self.label, "state": self.state,
             "progress": self.progress, "detail": self.detail, "error": self.error,
             "result": self.result, "log": self.log[-60:], "elapsed": time.time() - self.started, "seq": self.seq,
             "ended_ago": time.time() - self.ended if self.ended else None}
        if self.state == "running" and self.queue:
            # ce qui passe avant cette tâche dans sa file : celle en cours, puis celles en attente
            d["ahead"] = [{"label": j.label, "who": j.who, "progress": j.progress, "active": not ahead(j)}
                          for j in sorted(ahead(self), key=lambda x: x.seq)]
        return d


def start(kind, label, fn, queue=None, who=""):
    """Lance fn(job) dans un thread. fn renvoie le résultat ou lève une exception.
    Avec `queue`, les tâches de la même file passent l'une après l'autre, dans l'ordre
    des demandes (plusieurs navigateurs peuvent demander une génération en même temps)."""
    job = Job(kind, label)
    job.queue = queue
    job.who = who
    with _lock:
        _jobs[job.id] = job
    journal.log(f"tâche {job.id} demandée{' par ' + who if who else ''} : {label}")

    def run():
        while True:
            try:
                _wait_turn(job)
                job.active = True
                t0 = time.time()
                job.result = fn(job)
                if job.restart:
                    _requeue(job)
                    continue
                job.state = "cancelled" if job.cancel_requested else "done"
                job.progress = 1.0
                journal.log(f"tâche {job.id} {'annulée' if job.cancel_requested else 'terminée'} en {time.time() - t0:.0f} s")
            except Exception as e:  # noqa: BLE001 — on veut tout remonter à l'UI
                if job.restart:
                    _requeue(job)
                    continue
                job.state = "cancelled" if job.cancel_requested else "error"
                job.error = str(e) or e.__class__.__name__
                job.logline(traceback.format_exc())
                journal.log(f"tâche {job.id} {'annulée' if job.cancel_requested else 'en erreur : ' + job.error}")
            job.active = False
            job.ended = time.time()
            return
    threading.Thread(target=run, daemon=True).start()
    return job


def _requeue(job):
    job.restart = job.cancel_requested = job.active = False
    job.progress, job.result = 0.0, None
    job.logline("— interrompue par la pause : reprendra au début —")
    journal.log(f"tâche {job.id} interrompue par la pause, remise en tête de file")


def pause(on):
    """Pause : la tâche en cours de la file « gen » est interrompue et remise en tête (une
    requête de Hermes, elle, se termine quand son modèle est arrêté : Hermes la renvoie et
    elle attend la reprise). Renvoie le nombre de tâches en attente."""
    global paused
    paused = bool(on)
    if paused:
        for j in running():
            if j.queue == "gen" and j.active and j.kind != "hermes":
                j.restart = j.cancel_requested = True
    return len([j for j in running() if j.queue == "gen"])


def ahead(job):
    """Tâches de la même file demandées avant celle-ci et pas encore finies."""
    return [j for j in list(_jobs.values())
            if job.queue and j.queue == job.queue and j.state == "running" and j.seq < job.seq]


def _wait_turn(job):
    n0 = None
    while True:
        n = len(ahead(job))
        if paused and job.queue == "gen":
            if job.cancel_requested:
                raise RuntimeError("annulé pendant la pause")
            if n0 != "pause":
                job.set(detail="en pause : reprendra au clic sur « reprendre »")
                n0 = "pause"
            time.sleep(1)
            continue
        if not n:
            break
        if job.cancel_requested:
            raise RuntimeError("annulé avant son tour")
        if n != n0:
            job.set(detail=f"en attente : {n} tâche{'s' if n > 1 else ''} avant celle-ci")
            if n0 is None:
                journal.log(f"tâche {job.id} en attente derrière {n} autre(s)")
            n0 = n
        time.sleep(0.5)
    if n0 is not None:
        job.started = time.time()
        job.set(detail="à votre tour…")


def get(job_id):
    return _jobs.get(job_id)


def running(kind=None):
    return [j for j in _jobs.values() if j.state == "running" and (kind is None or j.kind == kind)]


def all_jobs():
    return sorted(_jobs.values(), key=lambda j: j.started, reverse=True)
