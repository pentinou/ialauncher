# Surveillance du portier d'IA Launcher sous WSL : lancée toutes les 5 min, avec les droits
# administrateur, par la tâche planifiée « IA Launcher - surveillance » qu'installe
# installer-portier.ps1 (copiée dans %ProgramFiles%\IA Launcher : elle doit rester lisible
# quand WSL ne répond plus).
#
# Contrôles : le portier répond-il (GET /__portier__, qui ne réveille pas le launcher) ? La carte
# NVIDIA répond-elle, vue de WSL (le portier lance nvidia-smi) et vue de Windows (état du
# périphérique, nvidia-smi.exe) ? Les erreurs du pilote (nvlddmkm, réinitialisations « TDR »)
# sont recopiées dans le journal.
#
# Un problème vu à 2 contrôles de suite (environ 10 min) déclenche, du plus léger au plus lourd :
#   launcher figé (tourne, muet)    → relance du portier, qui arrête le launcher (relancé à la visite suivante)
#   portier muet, WSL répond        → arrêt du portier dans WSL, puis relance de sa tâche
#   portier muet, WSL ne répond pas → arrêt de WSL (wsl --shutdown), puis relance du portier
#   carte en panne vue de WSL       → arrêt de WSL et relance ; encore en panne ensuite → pilote
#   carte en panne vue de Windows   → arrêt de WSL, redémarrage du pilote NVIDIA (écran noir
#                                     quelques secondes), relance du portier
#   carte encore en panne moins d'une heure après le redémarrage du pilote → redémarrage du PC,
#                                     annoncé 1 min avant (« shutdown /a » l'annule) ; pas d'autre
#                                     tant que la carte n'a pas été revue en bon état (pas de boucle)
# Arrêter WSL coupe tout ce qui y tourne, pas seulement le launcher.
# Rien n'est fait si la tâche du portier est absente ou désactivée.
#
# Journal : %ProgramData%\IA Launcher\surveillance.log (changements d'état et actions seulement).
# Essai sans rien toucher : ajouter -Simulation -Dossier <dossier de test>.

param(
    [int]$Port = 8765,
    [string]$Distro = "",          # distribution WSL du portier ; vide = celle par défaut
    [string]$Utilisateur = "",     # utilisateur Linux ; vide = celui par défaut de la distribution
    [string]$Tache = "IA Launcher - portier",
    [string]$Dossier = (Join-Path $env:ProgramData "IA Launcher"),   # état et journal
    [switch]$Simulation            # écrit dans le journal ce qui serait fait, sans le faire
)
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force -Path $Dossier | Out-Null
$journal = Join-Path $Dossier "surveillance.log"
$fichierEtat = Join-Path $Dossier "surveillance.json"
$wsl = Join-Path $env:SystemRoot "System32\wsl.exe"
$cible = @()
if ($Distro) { $cible += @("-d", $Distro) }
if ($Utilisateur) { $cible += @("-u", $Utilisateur) }

function Noter([string]$texte) {
    $ligne = "{0} {1}{2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $(if ($Simulation) { "[simulation] " } else { "" }), $texte
    Add-Content -LiteralPath $journal -Value $ligne -Encoding UTF8
}

function Lancer([string]$exe, [string]$arguments, [int]$secondes) {
    # @{ fini ; code ; sortie } ; un programme qui n'a pas fini à temps est tué (fini = $false)
    $out = Join-Path $Dossier "sortie.txt"
    $err = Join-Path $Dossier "erreurs.txt"
    $p = Start-Process -FilePath $exe -ArgumentList $arguments -NoNewWindow -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Handle   # sans cela, Windows PowerShell perd le code de sortie
    if (-not $p.WaitForExit($secondes * 1000)) {
        try { $p.Kill() } catch {}
        return @{ fini = $false; code = $null; sortie = "" }
    }
    $texte = (@(Get-Content -Raw -LiteralPath $out, $err -ErrorAction SilentlyContinue) -join " ") -replace "\x00", "" -replace "\s+", " "
    @{ fini = $true; code = $p.ExitCode; sortie = $texte.Trim() }
}

function Carte {
    Get-PnpDevice -Class Display -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -like "PCI\VEN_10DE*" } | Select-Object -First 1
}

function GpuWindows {
    # "ok", un message d'erreur, ou $null s'il n'y a pas de carte NVIDIA
    $carte = Carte
    if (-not $carte) { return $null }
    if ($carte.Status -ne "OK") { return "périphérique en état $($carte.Status) ($($carte.Problem))" }
    $smi = Join-Path $env:SystemRoot "System32\nvidia-smi.exe"
    if (-not (Test-Path -LiteralPath $smi)) { return $null }
    $r = Lancer $smi "--query-gpu=name --format=csv,noheader" 30
    if (-not $r.fini) { return "nvidia-smi.exe ne répond pas (30 s)" }
    if ($r.code -ne 0) { return "nvidia-smi.exe : code $($r.code) $($r.sortie)" }
    "ok"
}

function Portier {
    # l'état renvoyé par le portier, ou $null s'il ne répond pas
    try {
        # 45 s : le portier attend nvidia-smi (20 s au plus) puis le launcher (15 s au plus)
        $e = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 45 "http://127.0.0.1:$Port/__portier__").Content | ConvertFrom-Json
        if ($e.portier -eq "ok") { return $e }
    } catch {}
    $null
}

function ErreursPilote([datetime]$depuis) {
    $ev = @(Get-WinEvent -FilterHashtable @{ LogName = "System"; ProviderName = "nvlddmkm"; StartTime = $depuis } -ErrorAction SilentlyContinue)
    $ev += @(Get-WinEvent -FilterHashtable @{ LogName = "System"; ProviderName = "Display"; Id = 4101; StartTime = $depuis } -ErrorAction SilentlyContinue)
    $ev = @($ev | Sort-Object TimeCreated)
    foreach ($e in ($ev | Select-Object -First 10)) {
        $texte = if ($e.ProviderName -eq "nvlddmkm" -and $e.Properties.Count -gt 1) { $e.Properties[1].Value } else { $e.Message -replace "\s+", " " }
        Noter ("pilote NVIDIA, événement {0} à {1:HH:mm:ss} : {2}" -f $e.Id, $e.TimeCreated, $texte)
    }
    if ($ev.Count -gt 10) { Noter "pilote NVIDIA : $($ev.Count - 10) autres événements" }
}

function LancerTachePortier {
    for ($i = 0; $i -lt 30 -and (Get-ScheduledTask -TaskName $Tache).State -eq "Running"; $i++) { Start-Sleep 1 }
    Start-ScheduledTask -TaskName $Tache
}

function ArreterWsl {
    $r = Lancer $wsl "--shutdown" 90
    if (-not $r.fini) {
        Noter "wsl --shutdown ne répond pas : redémarrage du service WSL"
        Get-Service WSLService, LxssManager -ErrorAction SilentlyContinue | Restart-Service -Force -ErrorAction SilentlyContinue
    }
}

function Relancer([string]$quoi, [string]$raison) {
    Noter "ACTION, $raison : relance $(@{ portier = 'du portier'; wsl = 'de WSL'; pilote = 'du pilote NVIDIA' }[$quoi])"
    if ($Simulation) { return }
    switch ($quoi) {
        "portier" {
            # SIGTERM : le portier arrête le launcher ; s'il est bloqué, on force, launcher compris
            $motif = "[o]ndemand\.py --port $Port "
            $launcher = "[i]alauncher\.py --port 8770 --no-browser"
            $arret = "pkill -f '$motif'; for i in `$(seq 70); do pgrep -f '$motif' >/dev/null || break; sleep 1; done; " +
                     "pkill -9 -f '$motif'; pkill -f '$launcher'; for i in `$(seq 60); do pgrep -f '$launcher' >/dev/null || break; sleep 1; done; " +
                     "pkill -9 -f '$launcher'; true"
            $r = Lancer $wsl ((@($cible) + @("-e", "sh", "-c", "`"$arret`"")) -join " ") 180
            if (-not $r.fini) { Noter "l'arrêt du portier dans WSL ne répond pas : arrêt de WSL"; ArreterWsl }
            LancerTachePortier
        }
        "wsl" { ArreterWsl; LancerTachePortier }
        "pilote" {
            ArreterWsl   # WSL garde la carte ouverte
            $carte = Carte
            if ($carte -and $carte.Present) {
                $r = Lancer "pnputil.exe" "/restart-device `"$($carte.InstanceId)`"" 180
                Noter "pnputil : $(if ($r.fini) { $r.sortie } else { 'pas de réponse en 3 min' })"
                Start-Sleep 15
                Noter "carte vue de Windows après le redémarrage du pilote : $(GpuWindows)"
            } else {
                Noter "carte NVIDIA absente : seul un redémarrage du PC peut la ramener"
            }
            LancerTachePortier
        }
    }
    for ($i = 0; $i -lt 24; $i++) {
        Start-Sleep 5
        $p = Portier
        if ($p) { Noter "portier de nouveau joignable (carte vue de WSL : $(if ($p.gpu) { $p.gpu } else { 'pas de carte NVIDIA' }))"; return }
    }
    Noter "portier toujours muet 2 min après la relance"
}

function RedemarrerPc([string]$raison) {
    Noter "ACTION, $raison : redémarrage du PC dans 1 min (« shutdown /a » l'annule)"
    if ($Simulation) { return }
    $message = "IA Launcher : la carte NVIDIA ne répond plus malgré le redémarrage du pilote. " +
               "Redémarrage du PC dans 1 minute (pour l'annuler : shutdown /a)."
    $r = Lancer "shutdown.exe" "/r /t 60 /c `"$message`"" 30
    if (-not $r.fini -or $r.code -ne 0) { Noter "shutdown a échoué (code $($r.code)) : $($r.sortie)" }
}

if ($MyInvocation.InvocationName -eq ".") { return }   # chargé pour essai : fonctions seulement

$t = Get-ScheduledTask -TaskName $Tache -ErrorAction SilentlyContinue
if (-not $t -or $t.State -eq "Disabled") { return }   # portier désinstallé ou mis en pause : on ne le relance pas

if ((Test-Path -LiteralPath $journal) -and (Get-Item -LiteralPath $journal).Length -gt 300KB) {
    $lignes = @(Get-Content -LiteralPath $journal -Encoding UTF8)
    $lignes[-1000..-1] | Set-Content -LiteralPath $journal -Encoding UTF8
}
$etat = @{ portier = 0; launcher = 0; gpuWsl = 0; gpuWindows = 0; relanceWslPourGpu = ""; pilote = ""; redemarrage = ""; controle = "" }
if (Test-Path -LiteralPath $fichierEtat) {
    try { (Get-Content -Raw -LiteralPath $fichierEtat | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $etat[$_.Name] = $_.Value } } catch {}
}
function IlYaMoinsDe($quand, [int]$minutes) { $quand -and ((Get-Date) - [datetime]$quand).TotalMinutes -lt $minutes }

ErreursPilote $(if ($etat.controle) { [datetime]$etat.controle } else { (Get-Date).AddMinutes(-5) })
$etat.controle = (Get-Date).ToString("o")

function Suivre([string]$cle, [string]$probleme, [string]$libelle) {
    if ($probleme) {
        if ($etat[$cle] -eq 0) { Noter "$libelle : $probleme" }
        $etat[$cle] = [int]$etat[$cle] + 1
    } else {
        if ($etat[$cle] -gt 0) { Noter "$libelle : de nouveau OK" }
        $etat[$cle] = 0
    }
}
$p = Portier
$gw = GpuWindows
Suivre "portier" $(if (-not $p) { "ne répond pas" }) "portier"
Suivre "gpuWindows" $(if ($gw -and $gw -ne "ok") { $gw }) "carte vue de Windows"
if ($p) {   # portier muet : inconnus
    Suivre "gpuWsl" $(if ($p.gpu -and $p.gpu -ne "ok") { $p.gpu }) "carte vue de WSL"
    Suivre "launcher" $(if ($p.launcher -eq "figé") { "figé (il tourne mais ne répond plus)" }) "launcher"
}
if ($etat.redemarrage -and $p -and $etat.gpuWindows -eq 0 -and $etat.gpuWsl -eq 0) {
    Noter "carte de nouveau en bon état depuis le redémarrage du PC"
    $etat.redemarrage = ""
}

$action = $null
if ($etat.gpuWindows -ge 2) {
    $action = "pilote"; $raison = "carte en panne vue de Windows ($gw)"
} elseif ($etat.portier -ge 2) {
    $r = Lancer $wsl ((@($cible) + @("-e", "true")) -join " ") 30
    if ($r.fini -and $r.code -eq 0) { $action = "portier"; $raison = "portier muet, WSL répond" }
    else { $action = "wsl"; $raison = "portier muet, WSL ne répond pas" }
} elseif ($etat.gpuWsl -ge 2) {
    if (IlYaMoinsDe $etat.relanceWslPourGpu 30) {
        $action = "pilote"; $raison = "carte encore en panne vue de WSL après une relance de WSL ($($p.gpu))"
    } else {
        $action = "wsl"; $raison = "carte en panne vue de WSL ($($p.gpu))"; $etat.relanceWslPourGpu = (Get-Date).ToString("o")
    }
} elseif ($etat.launcher -ge 2) {
    $action = "portier"; $raison = "launcher figé"
}
if ($action -eq "pilote" -and (IlYaMoinsDe $etat.pilote 60)) {
    # le redémarrage du pilote n'a pas suffi : celui du PC, une seule fois tant que la carte n'est pas revenue
    if ($etat.redemarrage) {
        Noter ("{0} : PC déjà redémarré le {1:dd/MM à HH:mm} sans que la carte revienne, rien de plus (à voir sur place)" -f $raison, [datetime]$etat.redemarrage)
        $action = $null
    } else {
        $action = "pc"; $raison = "{0}, malgré le redémarrage du pilote à {1:HH:mm}" -f $raison, [datetime]$etat.pilote
    }
    $etat.gpuWindows = 0; $etat.gpuWsl = 0
}
if ($action) {
    if ($action -eq "pilote") { $etat.pilote = (Get-Date).ToString("o"); $etat.relanceWslPourGpu = "" }
    if ($action -eq "pc") { $etat.redemarrage = (Get-Date).ToString("o") }
    $etat.portier = 0; $etat.launcher = 0; $etat.gpuWsl = 0; $etat.gpuWindows = 0
    $etat | ConvertTo-Json | Set-Content -LiteralPath $fichierEtat -Encoding UTF8   # noté avant : une relance de WSL peut durer
    if ($action -eq "pc") { RedemarrerPc $raison } else { Relancer $action $raison }
}
$etat | ConvertTo-Json | Set-Content -LiteralPath $fichierEtat -Encoding UTF8
