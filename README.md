# IA Launcher

Un lanceur d'IA locales **didactique** : il installe le moteur ([llama.cpp](https://github.com/ggml-org/llama.cpp)),
propose des modèles, **montre où va la mémoire** (VRAM / RAM / SSD) à mesure que vous
changez les réglages, propose une **configuration optimale pour votre machine** et lance
le serveur — avec un petit chat pour vérifier que tout répond, et de quoi brancher
**Claude Code, Codex ou OpenCode** sur le modèle local.

Trois autres onglets génèrent des **images**, des **vidéos** et de la **musique** : le
launcher installe les moteurs ([stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp)
et [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5)), télécharge les modèles, et
tout se règle dans son interface — pas de ComfyUI, pas de nœuds.

L'onglet **YouTube** résume une vidéo avec le modèle de texte lancé : l'essentiel en une
phrase (un point par sujet), l'explication en un clic, et vos propres questions sur la vidéo.
L'onglet **Podcasts** fait de même pour les épisodes d'un podcast (flux RSS) : galerie de vos
abonnements (importables de Podcast Addict) avec leurs nouveaux épisodes, et épisodes isolés.

Python 3.10+ **sans aucune dépendance** (bibliothèque standard uniquement). Interface web
vanilla (HTML/JS/CSS), servie sur `127.0.0.1` ; accessible depuis d'autres appareils à
travers un portail avec connexion (YunoHost, nginx…), voir [Installation](#installation-et-démarrage).
Linux, WSL2, Windows, macOS.

```bash
git clone https://github.com/pentinou/ialauncher.git
cd ialauncher
python3 ialauncher.py          # ouvre http://127.0.0.1:8765 dans le navigateur
```

![Modèles détectés et répartition VRAM / RAM / SSD pour Qwen 3.8 Flash Next](docs/memoire.png)

Inspiré d'[ajean](https://github.com/nathaninline/ajean) (Go) pour l'organisation
générale ; le code est indépendant.

## Sommaire

- [Pourquoi ce projet](#pourquoi-ce-projet)
- [Prérequis](#prérequis)
- [Installation et démarrage](#installation-et-démarrage)
- [Ce que fait chaque étape](#ce-que-fait-chaque-étape)
- [Utiliser le modèle depuis d'autres applications](#utiliser-le-modèle-depuis-dautres-applications)
- [Image, vidéo, musique](#image-vidéo-musique)
- [Résumé de vidéos YouTube](#résumé-de-vidéos-youtube)
- [Résumé de podcasts](#résumé-de-podcasts)
- [Pause : libérer le PC](#pause--libérer-le-pc)
- [Agent Hermes sur Discord](#agent-hermes-sur-discord)
- [Espace disque](#espace-disque)
- [Mises à jour des moteurs et des modèles](#mises-à-jour-des-moteurs-et-des-modèles)
- [Configurations enregistrées (presets)](#configurations-enregistrées-presets)
- [Où sont les fichiers](#où-sont-les-fichiers)
- [Précision de l'estimation](#précision-de-lestimation)
- [Exemple : Qwen 3.8 Flash Next sur 24 Go de VRAM](#exemple--qwen-38-flash-next-sur-24-go-de-vram--64-go-de-ram)
- [Agents de code : testé](#agents-de-code--testé)
- [Dépannage](#dépannage)
- [Limites connues](#limites-connues)
- [Structure du code](#structure-du-code)
- [API HTTP du launcher](#api-http-du-launcher)
- [Désinstallation](#désinstallation)
- [Licence](#licence)

## Pourquoi ce projet

Faire tourner un modèle de langage chez soi, c'est surtout une question de **mémoire** :
où mettre les poids, combien coûte le contexte, que sacrifier quand ça ne tient pas.
Les outils grand public (Ollama, LM Studio) cachent ces choix ; llama.cpp les expose
tous (`-ngl`, `--n-cpu-moe`, `-ctk/-ctv`, `-c`, `-fa`, décodage spéculatif…) mais sans
dire ce qu'ils coûtent. IA Launcher se place entre les deux : **chaque réglage est
expliqué, et son effet sur la mémoire est visible avant de lancer**.

Ce que le launcher ne fait pas (volontairement) : pas de mémoire de conversation, pas
d'outils/MCP, pas de gestion multi-utilisateurs. C'est un lanceur, pas une plateforme.

## Prérequis

| | Obligatoire | Pour le moteur GPU |
|---|---|---|
| **Tous** | Python ≥ 3.10, un navigateur, connexion internet (Hugging Face, GitHub) | — |
| **Windows** | — | Pilote NVIDIA à jour (binaire CUDA officiel), sinon Vulkan (AMD/Intel/NVIDIA) |
| **macOS** | — | Rien : le binaire officiel utilise Metal |
| **Linux + NVIDIA** | — | Il n'existe **pas de binaire CUDA officiel** : le launcher compile llama.cpp. Il faut `cmake`, `g++` (ou `clang++`) et le CUDA Toolkit (`nvcc`, cherché dans le PATH ou `/usr/local/cuda/bin`). Sans ces outils, il propose le binaire Vulkan. |
| **Linux + AMD** | — | Runtime ROCm installé (binaire ROCm officiel), sinon Vulkan |
| **WSL2 + NVIDIA** | — | Comme Linux + NVIDIA : **compilez en CUDA** (les builds Vulkan ne voient pas le GPU sous WSL2) |

Sur Debian/Ubuntu, pour la compilation CUDA :

```bash
sudo apt install cmake g++ cuda-toolkit    # cuda-toolkit depuis le dépôt NVIDIA
```

Pas de GPU ? Tout fonctionne sur CPU ; les petits modèles (≤ 4-8 milliards de
paramètres, quantifiés en Q4) restent utilisables.

## Installation et démarrage

Deux rôles, sur une seule machine ou sur deux :

- le **serveur de calcul** : le launcher et la carte graphique (Linux, Windows + WSL2, macOS) ;
- le **portail** (facultatif) : la page web, protégée par une connexion, qui ouvre le launcher
  depuis d'autres appareils (téléphone, autre PC, extérieur) — YunoHost ou un serveur web.

| Vous voulez… | Étapes |
|---|---|
| l'utiliser sur cette machine seulement | [1](#1-installer-le-launcher) |
| l'ouvrir d'ailleurs, portail sur **la même machine** que le calcul | [1](#1-installer-le-launcher) → [2](#2-démarrage-automatique-et-accès-réseau-portier) → [3](#3-le-portail) |
| l'ouvrir d'ailleurs, portail sur **une autre machine** (ex. YunoHost sur un petit serveur, calcul sur le PC de jeu) | [1](#1-installer-le-launcher) → [2](#2-démarrage-automatique-et-accès-réseau-portier) avec l'adresse du portail → [3](#3-le-portail) |

Le launcher n'a **pas de mot de passe** : ne l'exposez jamais directement sur Internet.
C'est le portail qui demande la connexion ; le portier (étape 2) n'accepte que lui.

### 1. Installer le launcher

Sur le serveur de calcul ([prérequis](#prérequis)) :

```bash
git clone https://github.com/pentinou/ialauncher.git
cd ialauncher
python3 ialauncher.py          # ouvre http://127.0.0.1:8765
```

Aucun `pip install`. Sous Windows sans WSL, `py ialauncher.py` (le portier de l'étape 2,
lui, demande Linux, macOS ou WSL2).

### 2. Démarrage automatique et accès réseau (portier)

Le **portier** (`ondemand.py`) écoute à la place du launcher sur le port 8765, le démarre à
la première visite et l'arrête après 10 min sans usage (la carte graphique est libérée).
Il n'accepte que les adresses autorisées : cette machine, plus l'adresse du portail s'il
est ailleurs. Dans le dossier `ialauncher` :

| Serveur de calcul | Installer le démarrage automatique |
|---|---|
| Linux (systemd) | `sudo sh linux/installer-service.sh` |
| Windows + WSL2 (dans WSL) | `powershell.exe -ExecutionPolicy Bypass -File "$(wslpath -w windows/installer-portier.ps1)" -Dossier "$PWD"` |
| macOS, ou pour essayer | `python3 ondemand.py` (au premier plan) |

Portail sur une autre machine : ajoutez son adresse, `--allow 192.168.1.10` (Linux,
`ondemand.py`) ou `-Autorisees 192.168.1.10` (WSL). Sous WSL, le script ouvre aussi le port
dans le pare-feu et vérifie que WSL partage l'adresse du PC (`networkingMode=mirrored` dans
`%UserProfile%\.wslconfig`, Windows 11 22H2+). Autres réglages : `--idle 0` (ne jamais
arrêter), `--port`, `--podcasts 21600` (s'il y a un abonnement à un podcast, le portier réveille le
launcher toutes les 6 h pour qu'il cherche les nouveaux épisodes ; `0` = jamais). Vérifier depuis le portail : `curl -I http://ADRESSE_DU_CALCUL:8765`
→ `200` (`403` : adresse non autorisée ; pas de réponse : pare-feu ou mode réseau de WSL).
`GET /__portier__` donne l'état du portier, du launcher (« figé » s'il tourne sans répondre) et de la carte NVIDIA, sans réveiller le launcher.

Sous WSL, le script installe aussi une **surveillance** (tâche « IA Launcher - surveillance »,
toutes les 5 min). Un problème vu à deux passages de suite déclenche une relance, de la plus
légère à la plus lourde :

| Problème | Relance |
|---|---|
| le launcher tourne mais ne répond plus (figé) | le portier, qui arrête le launcher ; il redémarre à la visite suivante |
| le portier ne répond plus, WSL répond | le portier seul |
| WSL ne répond plus | WSL (`wsl --shutdown`), puis le portier |
| la carte NVIDIA ne répond plus dans WSL | WSL ; si la carte ne répond toujours pas, le pilote |
| la carte ne répond plus sous Windows | le pilote NVIDIA (`pnputil /restart-device`, écran noir quelques secondes) |
| la carte ne répond toujours pas moins d'une heure après le redémarrage du pilote | le PC, annoncé une minute avant (`shutdown /a` l'annule) |

Arrêter WSL coupe tout ce qui y tourne. Après un redémarrage du PC, la surveillance n'en refait pas
tant qu'elle n'a pas revu la carte en bon état : une carte vraiment en panne ne fait pas redémarrer
le PC en boucle. Elle ne fait rien si la tâche du portier est désactivée. Son journal, `%ProgramData%\IA Launcher\surveillance.log`,
recopie aussi les erreurs du pilote NVIDIA (`nvlddmkm`, réinitialisations « TDR »).

### 3. Le portail

**YunoHost** : la tuile est un paquet de la branche `yunohost` (`ynh/`). Sur le serveur
YunoHost :

```bash
git clone -b yunohost https://github.com/pentinou/ialauncher.git
sudo yunohost app install ./ialauncher/ynh
```

Il demande le domaine, l'adresse du launcher (`http://127.0.0.1:8765` sur la même machine,
`http://ADRESSE_DU_CALCUL:8765` sinon) et, en option, l'adresse MAC du serveur de calcul
pour un bouton « Réveiller le PC » (Wake-on-LAN) quand il est éteint. La connexion est celle
du portail YunoHost ; aucun identifiant n'est transmis au launcher.

**Autre serveur web** (nginx ; mêmes réglages pour Caddy, Apache, Traefik…), en HTTPS :

```nginx
location / {
    auth_basic "IA Launcher";                    # ou votre SSO
    auth_basic_user_file /etc/nginx/ialauncher.htpasswd;   # sudo htpasswd -c … moi  (apache2-utils)
    proxy_pass http://127.0.0.1:8765;            # ou http://ADRESSE_DU_CALCUL:8765
    proxy_http_version 1.1;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;   # journal : qui a demandé quoi
    proxy_set_header Authorization "";           # le mot de passe ne part pas vers le launcher
    proxy_read_timeout 3600;                     # longues générations, réponses en flux
    client_max_body_size 50m;                    # images d'entrée (img2img)
}
```

### Lancer à la main, mettre à jour

Pour **mettre à jour puis lancer** en une commande (Linux, macOS, WSL2) :

```bash
./start.sh                     # git pull, moteur llama.cpp si une release plus récente existe, lancement
```

`start.sh` accepte les mêmes options qu'`ialauncher.py`. Le moteur est réinstallé par la
méthode d'origine (recompilation CUDA ou binaire officiel) et l'ancienne version reste
dans `engines/`. Une mise à jour qui échoue (hors ligne, modifications locales…) est
signalée et n'empêche pas le lancement.

Options :

```
python3 ialauncher.py --port 9000     # port de l'interface (défaut 8765 ; si occupé, le suivant libre)
python3 ialauncher.py --no-browser    # ne pas ouvrir le navigateur
python3 ialauncher.py --host 0.0.0.0  # écouter sur le réseau (défaut 127.0.0.1) — SANS authentification
                                      # ni filtrage : préférez le portier (étape 2)
IALAUNCHER_HOME=/data/ia python3 ialauncher.py   # changer le dossier de données (voir plus bas)
```

`Ctrl+C` (ou `SIGTERM`) arrête le launcher **et** le `llama-server` qu'il a lancé. Si un
`llama-server` d'une session précédente traîne encore (fichier PID), il est arrêté au
démarrage suivant.

Au premier lancement, suivez les onglets dans l'ordre : **Moteur → Modèle → Réglages →
Lancer → Chat**. Chaque écran explique ce qu'il fait ; les boutons « ? » détaillent
chaque réglage.

## Ce que fait chaque étape

1. **Moteur** — détecte GPU / OS et propose la bonne façon d'obtenir `llama-server` :
   binaires officiels précompilés (Windows CUDA/Vulkan/CPU, macOS Metal, Linux
   Vulkan/ROCm/CPU) ou compilation locale CUDA (Linux + NVIDIA, si `nvcc` et `cmake`
   sont présents — il n'existe pas de binaire CUDA officiel pour Linux). On peut aussi
   pointer un `llama-server` déjà installé. La version prise est la dernière release
   stable de llama.cpp ; la compilation produit aussi `llama-fit-params` (voir étape 4).
2. **Modèle** — liste les `.gguf` déjà sur le disque (dossier du launcher, Ollama, LM
   Studio, dossiers ajoutés), un catalogue commenté de modèles conseillés (Qwen 3.5/3.6/3.8,
   Gemma 4, gpt-oss, GLM… uniquement depuis des quantiseurs reconnus : unsloth, ggml-org,
   bartowski), et la recherche Hugging Face (dépôts GGUF = versions quantifiées prêtes pour
   llama.cpp). L'en-tête GGUF est lu **à distance** (quelques Mo par fragment) : les
   estimations et la configuration fonctionnent avant même de télécharger. Dans un dépôt,
   **« Analyser les versions pour ma machine »** profile chaque quantification, de la plus
   petite à la plus grosse, et dit laquelle est la meilleure qui tienne (tout en VRAM,
   experts en RAM, ou pas du tout). Les fichiers `mmproj` (vision/audio) et les brouillons
   MTP publiés à part (décodage spéculatif) sont proposés au téléchargement et activés
   automatiquement. Les téléchargements sont **reprenables** (fichier `.part` + `Range`).
3. **Réglages** — chaque réglage a un bouton « ? » qui explique ce qu'il fait, son
   effet sur la mémoire, la vitesse et la qualité. « Proposer la configuration
   optimale » part de l'idéal (tout sur le GPU, cache KV en f16, contexte 32k) et ne
   sacrifie que le nécessaire, dans l'ordre le moins coûteux : cache KV en q8_0, contexte
   (jusqu'à 8k), experts MoE déportés en RAM (`--n-cpu-moe`), puis couches sur CPU
   (`-ngl`), et en dernier recours tout sur CPU. Un champ « options supplémentaires »
   permet de passer n'importe quelle option de `llama-server`.

   ![Réglages : configuration proposée avec ses raisons, et explications dépliées](docs/reglages.png)

4. **Où va la mémoire ?** — trois jauges (VRAM par carte, RAM, SSD) découpées en
   segments : poids sur GPU, cache KV, tampon de calcul, pilote, poids côté CPU, experts
   en RAM, cache de prompts, tenseurs lus à la demande, poids relus depuis le SSD faute
   de RAM… Les avertissements disent quoi faire quand ça ne tient pas. Le bouton
   « vérifier avec llama.cpp » demande un second avis à `llama-fit-params` (projection
   en ~1,5 s sans charger les poids).
5. **Lancer** — affiche la commande `llama-server` exacte (copiable, pour la relancer à
   la main), lance le serveur, puis compare **prévu vs réel** en lisant les tailles de
   tampons dans le journal (`logs/llama-server.log`). Le port demandé est 8080 ; s'il est
   pris, le launcher prend le suivant libre et l'affiche.
6. **Outils de code** — branche **Claude Code, Codex ou OpenCode** sur le modèle local.
   llama-server expose nativement `/v1/messages` (API Anthropic), `/v1/responses` (API
   Responses) et `/v1/chat/completions` : chaque outil reçoit ses réglages au lancement
   (variables d'environnement, options `-c`, config inline), sans toucher à vos fichiers
   de configuration. Le launcher vérifie que le modèle sait appeler des outils (bouton de
   test), propose des réglages « agent » (≥ 64k de contexte, KV q8_0, `--cache-reuse`) et
   génère des scripts `~/.ialauncher/agents/*-local.sh|.cmd` à relancer plus tard sans
   passer par l'interface. Les requêtes de Claude Code passent par un relais du launcher
   (`/proxy/…`) qui remet en tête le message « system » qu'il glisse au milieu de la
   conversation — les gabarits Qwen le refusent sinon.

   ![Outils de code : vérifications, variables d'environnement et commandes générées](docs/agents.png)

7. **Chat** — flux avec raisonnement replié, tok/s. Sert à vérifier que le serveur
   répond ; ce n'est pas un client de chat complet.

## Utiliser le modèle depuis d'autres applications

Une fois lancé, `llama-server` est un serveur HTTP ordinaire compatible **OpenAI**
(`http://127.0.0.1:8080` par défaut, le port réel est affiché dans l'onglet Lancer).
Tout client qui parle l'API OpenAI s'y branche : Open WebUI, Continue, Cline, Jan,
scripts Python avec le paquet `openai`… La clé API est ignorée (mettez n'importe quoi).

```bash
curl http://127.0.0.1:8080/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Bonjour"}]}'
```

Endpoints utiles : `/v1/chat/completions`, `/v1/completions`, `/v1/messages`
(Anthropic), `/v1/responses`, `/health`, `/props`, et l'interface web intégrée de
llama.cpp sur `/`.

Par défaut le serveur n'écoute que sur `127.0.0.1`. Pour l'exposer sur le réseau local,
ajoutez `--host 0.0.0.0` (et de préférence `--api-key …`) dans les « options
supplémentaires » des réglages — sans clé, n'importe qui sur le réseau peut l'utiliser.

## Image, vidéo, musique

Les onglets **Image**, **Vidéo** et **Musique** suivent la même idée que l'onglet Texte :
le launcher installe un moteur, télécharge les modèles et le pilote par son API locale.
Le prompt et tous les réglages se font dans le launcher, jamais dans un autre programme.

**Une seule carte graphique pour tout.** Un modèle de diffusion ou de musique ne tient
pas dans la VRAM à côté d'un LLM : lancer une génération arrête `llama-server` (après
confirmation) et l'autre générateur ; lancer le serveur de texte arrête les générateurs.
Le bouton « libérer la carte graphique » décharge le modèle d'image / de musique ; le
bouton **⏏ tout décharger** de l'en-tête arrête tous les serveurs (texte, image / vidéo,
musique) et rend la VRAM et la RAM qu'ils occupaient (une génération en cours est annulée).
Le menu voisin (**auto : 10 min** par défaut ; 30 min, 1 h ou jamais) le fait tout seul quand
personne ne s'en sert : ni génération, ni discussion, ni requête d'un agent à `llama-server`.
Un onglet resté ouvert sans rien faire ne compte pas. Le launcher reste ouvert et la demande
suivante recharge le modèle (quelques secondes à une minute). Un agent qui ne demande rien
pendant ce délai retrouvera `llama-server` arrêté : relancez-le ou choisissez « jamais ».

**Plusieurs navigateurs en même temps.** Les générations (image, vidéo, musique) passent
une à la fois, dans l'ordre des demandes : celle demandée pendant qu'une autre tourne
(autre onglet, téléphone, autre personne) attend son tour, avec « en attente : N tâches
avant celle-ci » et, au-dessus de sa barre de progression, la liste de ces tâches (celle en
cours et son avancement, puis celles en attente, avec l'appareil qui les a demandées) ; elle
peut être annulée avant de démarrer. Après un rechargement de
page, chaque navigateur ne reprend que les générations qu'il a lancées.

### Image et vidéo : stable-diffusion.cpp

Le « llama.cpp de la diffusion » : même bibliothèque ggml, fichiers GGUF quantifiés,
binaire compilé pour la carte, serveur HTTP (`sd-server`). Installation comme pour
llama.cpp : compilation CUDA sous Linux + NVIDIA (≈ 15 min, il n'existe pas de binaire
CUDA Linux officiel), binaires officiels ailleurs (CUDA Windows, ROCm, Vulkan, Metal).
Le launcher lance `sd-server` sur le modèle choisi et lui soumet les générations par son
API native asynchrone (`/sdcpp/v1/img_gen`, `/sdcpp/v1/vid_gen`) ; le modèle reste chargé
entre deux générations, changer de modèle relance le serveur.

Catalogue (un modèle = plusieurs fichiers, téléchargés ensemble) :

| Modèle | Usage | Fichiers | Licence |
|---|---|---|---|
| Z-Image Turbo | image, 8 étapes, photo, texte dans l'image | 11,2 Go | Apache 2.0 |
| FLUX.2 klein 9B | image, 4 étapes, retouche par image de référence | 19,0 Go | FLUX Non-Commercial |
| Qwen-Image 2.1 | image, qualité, texte long, retouche | 18,2 Go | Qwen Research |
| Anima | image, illustration anime, très léger | 3,2 Go | CircleStone Non-Commercial |
| Krea 2 Turbo | image, 8 étapes, photo | 18,2 Go | Krea 2 Community |
| Wan 2.2 TI2V 5B | vidéo 24 i/s, texte→vidéo et image→vidéo | 12,8 Go | Apache 2.0 |
| Wan 2.2 T2V A14B | vidéo 16 i/s, deux experts (bruit fort / faible) | 25,6 Go | Apache 2.0 |
| MiniMax-H3 | vidéo **avec son**, image de départ / de fin | 35,5 Go | MiniMax H3 Community ⚠ |

⚠ **MiniMax-H3** : la licence exclut l'usage dans l'**Union européenne**, au Royaume-Uni,
aux États-Unis et en Corée du Sud sans autorisation écrite de MiniMax (formulaire sur
[huggingface.co/MiniMaxAI/MiniMax-H3](https://huggingface.co/MiniMaxAI/MiniMax-H3)). Le
launcher le rappelle et demande confirmation avant le téléchargement. Sur une carte de
24 Go, il tourne en déchargeant ses poids en RAM : c'est lent.

**Choisir un modèle : modèle → checkpoint → LoRA.** La section 1 des onglets Image et
Vidéo se lit en trois niveaux. En haut, les modèles défilent horizontalement (flèches ‹ ›
ou ← →) et celui qui est choisi est entouré d'un halo : ceux du catalogue, plus une carte
par famille de checkpoints tout-en-un (SD 1.5, SDXL / Pony / Illustrious, SD 3.5…). En
dessous, ses **checkpoints** : les poids d'origine, puis les versions retravaillées
(Civitai, WebUI, vos dossiers) qui en dérivent. Enfin les **LoRA** : un LoRA est entraîné
sur un modèle de base, il marche avec les checkpoints de sa famille ; ceux faits pour la
même base que le checkpoint (Pony pour un checkpoint Pony…) sont en tête, les autres de la
famille ensuite. Un clic ajoute le LoRA au prompt avec ses mots déclencheurs, un second
l'en retire. Chaque modèle, checkpoint et LoRA porte une **image d'exemple de Civitai** :
les fichiers de la WebUI y sont retrouvés par leur empreinte courte (« AutoV1 », 64 Ko lus,
confirmée par la taille du fichier ; empreinte complète en secours pour les petits
fichiers), ce qui donne aussi leur vrai nom, un lien vers leur page et leur base exacte
(Pony, Illustrious…), utilisée pour trier les LoRA. Résultat gardé dans
`cache/civitai-ids.json` (un fichier inconnu de Civitai est recherché de nouveau au bout
d'une semaine). Seules les images tout public s'affichent, sauf si la case « contenu
adulte » de la recherche Civitai est cochée.

**Stable Diffusion WebUI n'est pas nécessaire** : le moteur est stable-diffusion.cpp, que
le launcher installe lui-même. Si une WebUI ou Forge est présente, ses fichiers sont
simplement réutilisés :

**Vos checkpoints Stable Diffusion WebUI / Forge** (SD 1.5, SDXL, Pony, Illustrious,
SD 3.5 tout-en-un) sont trouvés automatiquement — dossiers `*webui*` / `*forge*` du
dossier personnel et, sous WSL, des lecteurs Windows (`/mnt/c`, `/mnt/d`…) et des profils
utilisateurs — et utilisés en place. L'architecture est lue dans l'en-tête safetensors.
Les **LoRA** sont réunis dans `diffusion/loras/` : ceux venus de Civitai, plus des liens
symboliques vers ceux de la WebUI (`webui-<nom>/`), si bien que tous servent à tous les
modèles de la bonne famille. La famille d'un LoRA (SD 1.5, SDXL, Z-Image…) est lue dans
ses métadonnées ; l'interface met en avant ceux qui correspondent au modèle choisi et
ajoute leurs mots déclencheurs. La syntaxe `<lora:nom:0.8>` dans le prompt fonctionne
comme dans la WebUI (le launcher la traduit pour l'API de sd-server, qui refuse les
balises).

**Civitai.** L'onglet Image (et Vidéo, pour les LoRA) cherche sur
[civitai.com](https://civitai.com/models) : checkpoints ou LoRA, par famille, popularité
ou date, avec ou sans contenu adulte. Seules les familles que stable-diffusion.cpp sait
charger sont proposées : SD 1.5, SDXL / Pony / Illustrious / NoobAI (checkpoints
tout-en-un), Z-Image, FLUX.2 klein 9B, Qwen-Image 2.1, Anima, Krea 2 (le checkpoint
Civitai ne contient que le modèle de diffusion : l'encodeur de texte et le VAE viennent
du modèle de base du catalogue, à télécharger une fois), et les LoRA Wan 2.2 et
MiniMax-H3 pour la vidéo. Le type **« Modèles de base »** montre les familles que
stable-diffusion.cpp documente mais que le launcher n'a pas encore (MOSS Image, FLUX.1,
Chroma, Qwen-Image, FLUX.3 klein…), une carte par famille. « Préparer la fiche » lit la
page de la documentation de sd.cpp (`docs/<modèle>.md`) : fichiers à prendre sur Hugging
Face (GGUF de préférence, pas de clé Civitai nécessaire ; un fichier déjà téléchargé pour
un autre modèle, même nom et même taille, est réutilisé), réglages de l'exemple complétés
par la description Civitai (« 50 steps with CFG 3 »). Après validation, le modèle rejoint
le catalogue (`catalog-user.json`), se télécharge, et sa famille devient cherchable :
ses checkpoints et ses LoRA Civitai apparaissent alors dans les autres types. Le
rapprochement entre le nom Civitai et la page de doc se fait par le nom : vérifiez la
page citée sur la fiche (ex. « HiDream » est rapproché de la doc de HiDream-O1). Civitai exige une **clé API** (compte gratuit,
civitai.com/user/account → API Keys) pour tout téléchargement ; elle est gardée dans
`config.json`. Les fichiers au format pickle (`.ckpt`, `.pt`), qui peuvent exécuter du
code à l'ouverture, ne sont pas proposés. Pour SDXL, le launcher télécharge une
fois le VAE corrigé `sdxl-vae-fp16-fix` (0,33 Go), sans quoi le VAE d'origine peut
déborder en fp16 et donner des images noires. Réglages disponibles : taille (formats
prédéfinis), étapes, CFG, sampler, planning, graine, lot, clip skip, hires fix,
img2img, image de référence (retouche), image de départ / de fin (vidéo), durée et
cadence (vidéo), placement des poids (auto / RAM / disque), VAE par tuiles.

Mémoire : `sd-server` place lui-même les poids (`--auto-fit` : VRAM, puis RAM, puis
disque) ; « RAM » force `--offload-to-cpu`, « disque » `--params-backend disk` (le moins
de RAM, le plus lent).

### Musique : ACE-Step 1.5

Chansons avec paroles (50+ langues), de 10 s à 10 min, licence MIT. C'est un programme
Python : le launcher clone le dépôt dans `apps/ACE-Step-1.5`, installe
[uv](https://docs.astral.sh/uv/) s'il manque, puis `uv sync` crée l'environnement
(Python 3.12, PyTorch CUDA…, ≈ 6 Go) — rien n'est installé dans le Python du système.
Les poids (10 Go pour le modèle de base, 20 Go de plus pour un modèle XL) sont
téléchargés par le launcher lui-même avant le premier lancement : le téléchargement
intégré d'ACE-Step (huggingface_hub) s'est figé sans erreur lors des essais. Ensuite le
launcher démarre le serveur REST `acestep-api` et lui soumet style, paroles, langue,
durée, tempo, tonalité, mesure, étapes et graine.

Mesuré sur RTX 3090 (WSL2, Ryzen 3950X), temps de calcul hors premier chargement :

| Génération | Temps |
|---|---|
| Z-Image Turbo, 1024×1024, 8 étapes | ≈ 10 s par image (2 images en 20 s) ; 23 s à froid |
| SDXL (checkpoint Pony de la WebUI) + LoRA, 1024×1024, 25 étapes | 47 s à froid, checkpoint lu depuis `D:` |
| Anima, 1024×1024, 30 étapes | 35 s à froid |
| Krea 2 Turbo, 1024×1024, 8 étapes | 26 s à froid |
| Wan 2.2 TI2V 5B, 832×480, 49 images (2 s), 30 étapes | ≈ 3 min 10 s |
| ACE-Step Turbo + LM 1,7B, chanson d'1 min, 2 variantes | 13 s ; ≈ 1 min 50 au premier lancement (chargement du LM) |

**LoRA vraiment appliqués.** sd-server essaie chaque LoRA sur l'encodeur de texte, le réseau
de diffusion et le VAE, et note combien de ses tenseurs il a reconnus. Le launcher relève ces
lignes : sous l'image, « LoRA nom ×poids ✓ » s'il a été appliqué, « aucun effet » si aucun
tenseur ne correspond au modèle (LoRA d'une autre famille) ; champ `loras_applied` du `.json`.
« ✕ retirer les LoRA du prompt » (niveau 3) revient au checkpoint seul.

Tout ce qui est généré est rangé dans `outputs/image`, `outputs/video` et
`outputs/music`, avec un `.json` des réglages à côté : la galerie permet de revoir un
résultat et de reprendre ses réglages (graine comprise). Le bouton « ☆ garder avec ses
réglages » marque une image ou une vidéo réussie (`"kept": true` dans son `.json`) : la
galerie l'affiche alors avec son prompt, son négatif et ses paramètres, et la conserve
même quand elle n'est plus parmi les 60 dernières. Le menu « ⋯ » d'une vignette (au survol,
toujours visible sur téléphone) supprime le fichier ou le marque 🔞 18+ (`"adult": true`) : il
est alors masqué de la galerie tant que la case « Contenu adulte » de l'onglet est décochée. Les PNG portent aussi les réglages
dans leurs métadonnées (bloc `parameters` écrit par stable-diffusion.cpp, au format A1111).

**Tableau de variations X/Y/Z** (onglet Image, comme le « X/Y/Z plot » de la WebUI) : une
image par combinaison de valeurs, X en colonnes, Y en lignes, Z = un tableau par valeur.
Axes possibles : graine, étapes, CFG, sampler, planning, checkpoint, poids d'un LoRA du
prompt (`0, 5` ou `-2-3 [6]`), chercher / remplacer dans le prompt (et le négatif),
largeur, hauteur, clip skip, force img2img. Écritures :
`1, 3, 5` ; `1-5` (de 1 en 1) ; `1-5 (+2)` → 1, 3, 5 ; `10-4 (-3)` → 10, 7, 4 ;
`1-10 [4]` → 1, 4, 7, 10 ; textes séparés par des virgules, entre guillemets s'ils en
contiennent. Pour « chercher / remplacer », la 1re valeur est le texte du prompt remplacé
tour à tour par chacune (`:0.8>, :0.4>` fait varier le poids d'un LoRA). Une graine
aléatoire est tirée une fois pour tout le tableau ; les cases sont générées checkpoint
par checkpoint (un seul chargement de chaque) ; une case ratée n'arrête pas les autres.
« Chercher / remplacer » a deux champs : le texte cherché dans le prompt (ou le négatif), puis
ses remplaçants, une image par valeur ; 1er champ vide = écriture de la WebUI. Si une balise
`<lora:…>` disparaîtrait d'une image (piège classique : chercher la balise entière et la
remplacer par un nombre), le formulaire le signale. La galerie montre la **grille titrée**
(un PNG, tous les tableaux Z l'un sous l'autre, cases réduites pour rester sous 16 Mpx),
avec « voir les images séparées » ; les images elles-mêmes sont rangées dans
`outputs/image/tableaux/<date>/` (champ `xyz` de leur `.json`), et supprimer la grille les
supprime aussi. La grille est dessinée par le navigateur puis envoyée par morceaux de 700 Ko
(le proxy de YunoHost refuse les requêtes de plus de 1 Mo) ; si aucun navigateur n'était
ouvert à la fin du tableau, le prochain qui ouvre la galerie s'en charge.
200 images au plus, 50 valeurs par axe.

## Résumé de vidéos YouTube

Beaucoup de vidéos durent 15 minutes pour une information qui tient en une ligne. L'onglet
**▶ YouTube** prend l'adresse d'une vidéo et donne :

- **l'essentiel en une phrase** : la réponse, la conclusion ou le conseil, pas le sujet.
  Une revue d'actualité (des nouvelles sans lien entre elles) donne un point par nouvelle,
  5 au plus ; un test, un classement, une interview ou un débat reste un seul point, même long ;
- **l'explication** en puces courtes (chiffres et noms compris ; flèches pour un raisonnement
  en plusieurs étapes) en cliquant sur la phrase ; chaque puce se déplie (▸) en 1 à 4
  sous-puces qui la creusent, préparées avec le résumé (rien à attendre). Un avis porte
  l'étiquette colorée de qui le défend (une couleur par personne), un fait n'en a pas ; Whisper
  ne disant pas qui parle, un intervenant n'est nommé que s'il est reconnaissable (débat aux
  camps nommés, invité d'une interview) ; les animateurs habituels d'un podcast restent
  « les animateurs » ;
- **Divers** : ce que le résumé a laissé de côté et qui peut intéresser (nouvelles au-delà des
  5 points, avis sur autre chose que le thème, conseils, chiffres), 12 lignes au plus, avec le
  moment de la vidéo en lien pour vérifier. Le modèle est interrogé une seconde fois, juste après
  le résumé : quelques secondes de plus. L'encart n'apparaît pas s'il n'y a rien à y mettre ;
  pour un ancien résumé, « refaire le résumé » l'ajoute sans nouvelle transcription ;
- **une fenêtre de questions** : le modèle répond d'après ce qui est dit dans la vidéo, en
  citant le moment (mm:ss), et dit quand la vidéo n'aborde pas la question.

![Onglet YouTube : résumé déplié et une question](docs/youtube.png)

**Comment.** Le texte de la vidéo vient, dans l'ordre :

1. des **sous-titres écrits par l'auteur** : ceux de la langue de la vidéo si elle est en
   français ou en anglais ; pour une autre langue, sa traduction française, sinon anglaise,
   sinon ses sous-titres d'origine ;
2. sinon, de **Whisper**, qui transcrit l'audio (voir plus bas).

Les sous-titres que YouTube génère lui-même ne sont **jamais** utilisés : chiffres, noms de
produits et accents y sont trop souvent faux (« RTX 570 490 performance at 549 » là où
Whisper entend « RTX 5070, 4090 performance at $549 »). [yt-dlp](https://github.com/yt-dlp/yt-dlp)
lit la vidéo ; YouTube impose un moteur JavaScript pour ses vérifications :
[Deno](https://deno.com). Les deux (~100 Mo) s'installent d'un clic dans `engines/youtube/`.
Le texte part ensuite au `llama-server` lancé dans l'onglet Texte, qui répond dans un format
JSON imposé (grammaire), sans raisonnement (« thinking »). Résumés et réponses sont rédigés
dans la langue choisie à côté du bouton « Résumer » (français par défaut ; anglais, espagnol,
allemand, italien, portugais), quelle que soit celle de la vidéo : le modèle traduit en
résumant (testé sur des vidéos anglaises et allemandes). Ce choix est un réglage du launcher
(`youtube_lang` dans `config.json`), le même sur tous les appareils.

**Sponsors retirés.** Avant le résumé, les passages repérés par la communauté
[SponsorBlock](https://sponsor.ajay.app) (sponsor, autopromotion, « abonnez-vous », intro,
générique, digression) sont retirés du texte ; l'onglet affiche la durée retirée. Seuls les
4 premiers caractères du SHA-256 de l'identifiant de la vidéo sont envoyés à SponsorBlock.
Sans données pour la vidéo, ou si le service ne répond pas, rien n'est retiré.

**Whisper.** Indispensable en pratique : la plupart des vidéos n'ont pas de sous-titres
écrits par leur auteur. Un clic installe
[whisper.cpp](https://github.com/ggml-org/whisper.cpp) : compilé ici (CUDA si le CUDA Toolkit
est présent, sinon pour le processeur ; ~5 à 10 min, il faut cmake et g++), modèle
`large-v3-turbo` quantifié (575 Mo, ~1 Go de VRAM : il cohabite avec le modèle de texte), et
ffmpeg s'il n'est pas déjà installé (version autonome, 160 Mo ; sous macOS : `brew install
ffmpeg`). L'audio de la vidéo est transcrit dans sa langue (piste d'origine si la vidéo est
doublée). Mesuré sur RTX 3090 : 35 min de vidéo transcrites en 70 s (+ ~30 s de
téléchargement de l'audio) ; une vidéo de 15 min est résumée en ~1 min de bout en bout.

**Quel modèle.** Le menu **Modèle des résumés** (réglage du launcher, `youtube_model` dans
`config.json`) désigne le modèle à charger quand aucun modèle de texte ne tourne : l'onglet le
lance tout seul au premier résumé ou à la première question (configuration conseillée par le
launcher, contexte 64k, ~30 s). Si un modèle de texte tourne déjà (pour un agent, par exemple),
c'est lui qui sert, à condition que la transcription tienne dans son contexte ; sinon il est
relancé avec le modèle des résumés à 64k. Résumés et questions passent dans **la même file d'attente que les
générations** d'image, de vidéo et de musique : demandés pendant une génération, ils attendent
qu'elle finisse (« en attente : N tâches avant celle-ci »), puis libèrent la carte graphique
pour le modèle de texte. Le bouton « Résumer » reste actif : collez une autre adresse pendant
un résumé, elle se met en file derrière (chaque demande a son bloc de suivi ; la même vidéo
demandée deux fois ne fait qu'un résumé). La barre de progression donne le titre de la vidéo dès
qu'il est connu (lu tout de suite auprès de YouTube, pour la file d'attente). Le contexte de **64k** couvre environ 4 h de parole (2 h 18 de débat = 36 600 jetons).
Mesuré avec Qwen 3.8 27B (Q4_K_S, RTX 3090) : 64k tiennent en VRAM (18,2 Go, 23,9 Go avec
Whisper sur une carte de 24 Go) ; 10 à 30 s par résumé d'une vidéo de 30 min, 44 s pour 2 h 18
(lecture de la transcription à ~1 300 jetons/s). Si le résumé échoue, la transcription reste
dans `youtube/<id>.part` : un nouvel essai ne la refait pas. Les questions
suivantes sur la même vidéo répondent en 2 à 5 s : `llama-server` garde la transcription en
cache et ne relit que la question.

**Galerie.** Chaque vidéo résumée est enregistrée dans `youtube/<id>.json` (métadonnées,
transcription, résumé, questions) avec sa miniature (`<id>.jpg`, 320 × 180, ~20 Ko, prise une
fois chez YouTube). « Déjà résumées » les montre en galerie : un clic rouvre le résumé et ses
questions, instantanément. ✕ sur une miniature supprime ce résumé ; **Faire le ménage**
supprime ceux de plus de 7 ou 30 jours, ou tous. « refaire le résumé » redemande
un résumé au modèle sur la transcription déjà enregistrée (quelques secondes, questions
gardées). Pour relire la vidéo elle-même (une vidéo résumée autrefois à partir des sous-titres
automatiques, par exemple), supprimez-la de la galerie puis résumez-la à nouveau.

**yt-dlp à jour.** YouTube casse régulièrement les anciennes versions (erreurs 403) :
l'onglet **🔄 Mises à jour** compare yt-dlp, Deno et whisper.cpp aux dernières versions
publiées et les remplace d'un clic.

Choix et pistes écartées : [docs/youtube.md](docs/youtube.md).

## Résumé de podcasts

**🎙 Podcasts** prend le **flux RSS** d'un podcast, son lien **Apple Podcasts** (le flux est
demandé à l'API d'iTunes) ou l'adresse de sa page web (si elle annonce son flux), et liste ses
derniers épisodes ; « Résumer » en donne le résumé, présenté comme dans l'onglet YouTube (même
modèle, même langue, mêmes questions libres). Spotify ne publie pas les flux de
ses podcasts : passez par leur lien Apple Podcasts. L'audio de l'épisode est téléchargé
directement depuis le flux puis transcrit par Whisper (les podcasts n'ont pas de sous-titres) ;
les chapitres écrits dans la description (« 10:47 - … ») sont repris. Le prompt ajoute une
consigne pour les épisodes longs : une puce par chapitre jusqu'aux conclusions, et la réponse à
la question du titre (sans elle, un épisode de 1 h 46 n'était résumé que sur sa première
demi-heure). Mesuré sur un épisode de 1 h 46 (Qwen 3.8 27B, RTX 3090) : ~6 min de bout en
bout, dont 4 min 30 de Whisper et 20 s de résumé.

Deux galeries :

- **Mes abonnements** (« S'abonner ») : la pochette de chaque podcast, ceux qui ont de
  **nouveaux épisodes** en tête (badge « N nouveaux » : parus depuis la dernière fois qu'on l'a
  ouvert). Autres tris (mémorisés sur l'appareil) : épisode le plus récent, plus d'épisodes
  publiés, derniers abonnements, nom. Un clic l'ouvre : ses derniers épisodes, puis ses autres épisodes déjà résumés ; un
  épisode se résume d'un clic (« voir le résumé » s'il l'est déjà). Le launcher relit le flux de
  chaque abonnement une fois par jour (à son démarrage puis toutes les heures, il relit ceux qui
  ne l'ont pas été depuis 23 h) ; derrière le portier, qui l'éteint quand il ne sert pas,
  celui-ci le réveille toutes les 6 h (`--podcasts`) tant qu'il y a un abonnement.
  **Résumé auto** (case dans le podcast ouvert) : ses épisodes publiés ensuite sont résumés tout
  seuls, dans la file des générations (flux relu toutes les heures, au plus 2 nouveaux épisodes
  par vérification).
- **Épisodes isolés** (« Un seul épisode ») : un épisode résumé sans s'abonner à son podcast.
  Lien d'un épisode (Apple Podcasts `…?i=…`, retrouvé grâce à l'API d'iTunes, ou page de
  l'épisode) : il est résumé tout de suite ; lien d'un podcast : choisissez parmi ses 30 derniers
  épisodes. Se désabonner d'un podcast range ses résumés ici.

**Importer de Podcast Addict** : sa sauvegarde (Paramètres → Sauvegarde/Restauration, fichier
`.backup` : une archive zip de sa base SQLite, dont on lit la table `podcasts`, abonnements
seulement, et leurs pochettes) ou un export OPML (le format commun des applis de podcasts).
Les abonnements absents sont ajoutés sans résumé auto, puis leurs flux lus dans une tâche ; un
flux injoignable est signalé sur sa vignette. Tout est rangé dans `podcasts/` :
`feeds.json` (les podcasts), `<id>.json` par épisode résumé, et les pochettes réduites à 320 px.

## Pause : libérer le PC

**⏸ pause** (en-tête) : tout est déchargé (llama-server, sd-server, ACE-Step) et les tâches de
la file des générations attendent **▶ reprendre** : images, vidéos, résumés, demandes de Hermes.
La tâche en cours est interrompue et remise en tête de file, avec le même identifiant (qui
l'attendait, comme Hermes, l'attend toujours) : elle repart au début (un résumé garde sa
transcription si elle était finie). Une réponse de Hermes en cours d'écriture est coupée net :
Hermes la redemande, et sa demande attend la reprise (il patiente jusqu'à 12 h) ; sa
conversation, elle, est gardée. La pause est gardée dans `config.json` (`paused`) : elle
survit à un redémarrage du launcher, mais les tâches en attente, gardées en mémoire, non.

## Agent Hermes sur Discord

**☤ Hermes** installe [Hermes Agent](https://hermes-agent.nousresearch.com/) (Nous Research) avec
son script officiel, dans `hermes/` du dossier du launcher (`HERMES_HOME`) : une autre
installation de Hermes (`~/.hermes`) n'est ni lue ni modifiée. Linux, macOS ou WSL.

- **Modèle** : un modèle de la bibliothèque, qui appelle bien les outils (Qwen…), avec au
  moins 64k de contexte. Hermes ne parle pas à llama-server mais au relais `/hermes/v1` du
  launcher : chaque requête devient une tâche de la **file des générations**. Elle attend la
  fin des images, vidéos et résumés en cours, puis le modèle est chargé (réglage « agent »,
  contexte de l'onglet) s'il ne l'est pas. Les sondes de Hermes (GET) ne chargent rien.
- **Discord** : le jeton du bot (gardé dans le `.env` de Hermes, droits 600, jamais renvoyé
  à l'interface) et votre identifiant Discord, le seul auquel le bot répond. Le lien
  d'invitation du bot est déduit du jeton.
- **Bot actif** : `hermes gateway run --replace --external-supervisor`, détaché du launcher.
  Il reste connecté quand le portier arrête le launcher, et ses requêtes passent par le portier,
  ce qui réveille le launcher. S'il s'arrête, le launcher le relance (chaque minute ; abandon
  après 3 arrêts en 10 min), et le portier réveille le launcher pour ça. Journal : celui de
  Hermes (`hermes/logs/gateway.log`) dans l'onglet, sa sortie brute dans `logs/hermes.log`.

- **Outils du launcher** : `hermes_mcp.py`, serveur MCP (stdio) que Hermes lance lui-même
  (`mcp_servers.ialauncher`, délai d'une heure par outil). Il appelle l'API du launcher via
  le portier : `ialauncher_image`, `ialauncher_video` (tâches de la file des générations ;
  Hermes cite le chemin du fichier, joint à sa réponse Discord), `ialauncher_resume_youtube`,
  `ialauncher_resume_podcast` (lien d'épisode, ou liste des épisodes puis `episode`),
  `ialauncher_modeles`, `ialauncher_etat`. Ces tâches apparaissent « par Hermes ».

- **Discuter dans l'onglet** : Hermes ouvre son serveur d'API en local (`127.0.0.1:8642`, clé
  gardée dans son `.env`, jamais envoyée au navigateur) ; le launcher relaie la conversation
  (`/api/hermes/chat`, flux SSE : texte, outils, fin du tour). Même mémoire et mêmes outils que
  sur Discord ; la liste montre aussi les conversations de Discord et du terminal. Les images et
  vidéos que Hermes cite s'affichent dans la conversation. Discord est facultatif.
- **Outils visibles d'emblée** (`tools.tool_search.enabled: off`) : sinon un modèle local passe
  deux ou trois appels à chercher les outils du launcher avant de s'en servir.

Le bot a les outils de Hermes, dont le **terminal** de ce PC : seul votre identifiant
Discord peut s'en servir, et Hermes demande confirmation avant une commande dangereuse.

## Espace disque

L'onglet **Stockage** mesure tout ce qu'occupe le launcher, groupé : modèles de texte,
modèles d'image / vidéo (un fichier partagé entre deux modèles n'est compté qu'une fois
et n'est supprimé qu'avec le dernier qui l'utilise), moteurs (les versions en service ne
sont pas supprimables), ACE-Step (programme et poids), créations, cache. Il affiche aussi,
sans permettre de les supprimer, les modèles lus en place (WebUI, Ollama, LM Studio), et
le cache de `uv` (partagé avec vos autres projets uv, vidable). Chaque téléchargement
vérifie d'abord l'espace libre.

## Mises à jour des moteurs et des modèles

L'onglet **🔄 Mises à jour** réunit :

- **Moteurs** : version installée et dernière version de llama.cpp, stable-diffusion.cpp,
  ACE-Step et, pour l'onglet YouTube, yt-dlp + Deno et whisper.cpp, avec un bouton de mise à
  jour (même installation que dans leurs onglets : compilation locale ou binaire officiel ;
  l'ancienne version de llama.cpp / sd.cpp reste installée, yt-dlp, Deno et whisper.cpp sont
  remplacés). Un modèle récent demande souvent un moteur récent.
- **Nouvelles versions des modèles** (bouton « Chercher les nouvelles versions », résultat
  gardé 6 h). Le nom de chaque modèle (catalogue texte, GGUF téléchargés, catalogue
  image et vidéo) est découpé en famille, numéro de version et autres mots
  (`Qwen3.6-35B-A3B` → qwen / 3.6 / 35b a3b). Le launcher cherche ensuite sur Hugging
  Face les dépôts GGUF de la même famille publiés depuis, chez le même auteur et chez
  quelques quantiseurs reconnus (unsloth, ggml-org ; leejet, QuantStack, city96 pour
  l'image). Il propose une **nouvelle version** (numéro plus élevé à taille comparable :
  FLUX.2 klein → FLUX.3 image klein) ou une **variante** (même version, nom en partie
  différent : Turbo, base, MTP…). Une taille différente (4B / 27B) n'est pas proposée.
- **Remplacer** met le modèle retenu à la place de l'ancien dans le catalogue. Rien n'est
  téléchargé et les fichiers déjà présents restent : l'onglet Stockage permet de les
  supprimer. Pour l'image et la vidéo, le launcher prépare d'abord une **fiche** :
  - il cherche la page de la documentation de stable-diffusion.cpp qui cite le modèle et
    en lit la commande d'exemple (encodeur de texte, VAE, étapes, CFG, sampler, image de
    référence), ainsi que les réglages propres à la branche (section « Turbo »…) ;
  - pour chaque fichier, il reprend d'abord un fichier déjà au catalogue, sinon celui de
    l'ancien modèle s'il s'agit d'une variante, sinon un dépôt cité par la doc (les
    dépôts protégés sont écartés), sinon celui de l'ancien modèle ;
  - il signale si le stable-diffusion.cpp installé est antérieur à cette page de doc.

  La fiche est modifiable avant validation. « Ignorer » écarte un dépôt des recherches
  suivantes.
- **Choix déjà validés** : chaque remplacement peut être annulé (l'ancien modèle revient).
  Les choix sont enregistrés dans `catalog-user.json` ; le catalogue intégré au code n'est
  pas modifié. Un modèle d'image remplacé reste connu du launcher, car les checkpoints
  Civitai de sa famille utilisent encore son encodeur et son VAE.

## Configurations enregistrées (presets)

Un preset = un modèle + ses réglages, sauvegardé dans `presets/<nom>.json`. Enregistrez
depuis l'onglet Réglages, rechargez d'un clic. Les fichiers sont du JSON lisible, on
peut les copier d'une machine à l'autre (les chemins de modèles doivent exister).

## Où sont les fichiers

`~/.ialauncher` (Linux/macOS) ou `%LOCALAPPDATA%\ialauncher` (Windows), modifiable par
la variable `IALAUNCHER_HOME` :

```
engines/   binaires llama.cpp et stable-diffusion.cpp (un sous-dossier par version/variante, fichier VERSION) ;
           youtube/ : yt-dlp, Deno, ffmpeg (si absent du système), whisper/ (whisper-cli et son modèle)
models/    .gguf téléchargés par le launcher (+ mmproj, brouillons MTP)
diffusion/ modèles d'image et de vidéo (un sous-dossier par dépôt Hugging Face),
           checkpoints/ et loras/ (Civitai, avec un .json de métadonnées ; loras/webui-*/ = liens vers la WebUI)
apps/      ACE-Step-1.5 (code, environnement Python .venv, checkpoints/)
outputs/   image/, video/, music/ : les générations et leurs réglages (.json)
youtube/   par vidéo résumée : <id>.json (métadonnées, transcription, résumé, questions), <id>.jpg (miniature)
presets/   configurations enregistrées (JSON)
agents/    scripts générés pour Claude Code / Codex / OpenCode
cache/     en-têtes GGUF déjà lus, catalogue Hugging Face, sources llama.cpp
logs/      launcher.log : qui a demandé quoi (IP, appareil), refus, erreurs, tâches
           (début, attente, fin) ; llama-server.log, sd-server.log, ace-step.log : sortie
           des serveurs, un bloc par lancement. Taille plafonnée (launcher.log 3 × 2 Mo,
           les autres 2 × 5 Mo). Avec /var/log/ialauncher (ci-dessous), ils vont là.
config.json   moteur choisi, dossiers de modèles ajoutés
catalog-user.json  remplacements validés dans l'onglet Mises à jour, dépôts ignorés
```

**Journaux dans /var/log (Linux).** `sudo sh linux/installer-logs.sh` crée
`/var/log/ialauncher` (au nom de l'utilisateur) et `/etc/logrotate.d/ialauncher` : roulement
quotidien, 7 jours gardés et compressés, au-delà de 20 Mo roulés au passage suivant de logrotate.
Le launcher y écrit dès qu'il trouve ce dossier (après relance). L'onglet **📜 Journaux** les
affiche en direct, où qu'ils soient.

Les modèles trouvés dans les dossiers d'**Ollama** (`~/.ollama/models`,
`/usr/share/ollama/.ollama/models`, et les profils Windows vus depuis WSL) et de
**LM Studio** (`~/.lmstudio/models`, `~/.cache/lm-studio/models`) sont utilisés en place,
jamais copiés. On peut ajouter n'importe quel autre dossier depuis l'onglet Modèle.

## Précision de l'estimation

L'estimateur reprend les règles de llama.cpp (placement des couches, cache KV par type
de couche — attention complète, fenêtre glissante, récurrente —, tampons calibrés sur
la projection de `--fit`). Sur les modèles testés il est à ± 3 % des tailles réelles
pour les poids et le cache KV ; le tampon de calcul est volontairement prudent (le
tampon réellement réservé recycle ses intermédiaires).

En résumé, ce qui est compté :

| Segment | Calcul |
|---|---|
| Poids par couche | offsets exacts lus dans l'en-tête GGUF |
| Cache KV | `ctx × Σ(n_head_kv × key_len × octets)` sur les couches d'attention seulement (les couches récurrentes/SWA coûtent beaucoup moins) |
| Tampon de calcul | ≈ `ubatch × (n_vocab + 4·n_embd) × 4` (+ `ubatch × ctx × n_head × 4` sans flash-attention) |
| Surcoût CUDA | ≈ 520 Mio par carte (contexte + pilote) |
| Tenseurs « lazy » | embeddings par couche (Gemma E4B, Qwen Flash Next) lus à la demande sur le SSD : comptés sur la jauge SSD, pas en RAM |

## Exemple : Qwen 3.8 Flash Next sur 24 Go de VRAM + 64 Go de RAM

Ce modèle (125B, 6B actifs) embarque **51B d'embeddings n-gram** (26,8 Gio dans tous
les GGUF) que llama.cpp lit **à la demande depuis le SSD** (mode lazy) : ils ne
comptent ni en VRAM ni en RAM. Ce qui doit être résident, ce sont les experts (26 à
55 Gio selon la quantification) et l'attention (~3-4 Gio). Le launcher place
l'attention et une partie des experts sur le GPU, le reste des experts en RAM
(`--n-cpu-moe`) :

| Version | Experts | RAM nécessaire | Verdict (RTX 3090 + 31 Go WSL / 48 Go / 64 Go natif) |
|---|---|---|---|
| REAP-256 UD-Q3_K_XL (experts élagués) | 26 Gio | 14 Gio | ✅ / ✅ / ✅ |
| unsloth UD-IQ1_S | 37 Gio | 24 Gio | ✅ (juste) / ✅ / ✅ |
| unsloth UD-Q2_K_XL | 43 Gio | 30 Gio | ❌ / ✅ / ✅ |
| unsloth UD-IQ4_XS | 55 Gio | 41 Gio | ❌ / ❌ / ✅ |

Sous WSL2, la RAM vue par défaut est la moitié du PC : `%UserProfile%\.wslconfig`
avec `[wsl2]` / `memory=51GB` puis `wsl --shutdown` (le launcher le signale).

## Agents de code : testé

Avec Qwen 3.8 27B (IQ2_XXS) en contexte 131k sur la RTX 3090 : Claude Code (`claude -p`)
lit un fichier avec l'outil `Read` et répond en 26 s (dont ~20 s pour ingérer son prompt
système de ~15k jetons la première fois) ; OpenCode répond via la config inline. Codex
n'a pas pu être testé ici (non installé) : la commande générée suit le format documenté.

Ce que fait chaque script généré :

- **Claude Code** : `ANTHROPIC_BASE_URL` pointe sur le relais du launcher,
  `ANTHROPIC_AUTH_TOKEN` factice, `ANTHROPIC_MODEL` / `ANTHROPIC_DEFAULT_*_MODEL` /
  `CLAUDE_CODE_SUBAGENT_MODEL` sur le modèle local, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`
  aligné sur le contexte.
- **Codex** : `codex -c model_provider=… -c model_providers.<x>.base_url=… -c
  model_providers.<x>.wire_api="responses"` + `OPENAI_API_KEY` factice.
- **OpenCode** : configuration inline via `OPENCODE_CONFIG_CONTENT`, avec les
  `modalities` du modèle (`image` ajouté quand un mmproj est chargé : sans cette
  déclaration, OpenCode remplace chaque image jointe par « this model does not support
  image input » et le modèle dit ne pas pouvoir lire les images).

Rien n'est écrit dans `~/.claude`, `~/.codex` ou `~/.config/opencode`.

## Dépannage

| Symptôme | Cause / remède |
|---|---|
| « port 8765 occupé » au démarrage | Une autre instance tourne, ou le port est pris : le launcher bascule sur le suivant et l'affiche. |
| Le GPU n'est pas détecté sous WSL2 | Vous avez un binaire Vulkan : compilez en CUDA (onglet Moteur → « compiler »). Installez d'abord `cuda-toolkit`, `cmake`, `g++`. |
| La VRAM « déjà utilisée » est élevée alors que rien ne tourne | Sous WSL2, `nvidia-smi` compte l'usage de Windows (bureau, navigateur…). Le launcher prend la valeur la plus prudente entre `nvidia-smi` et `llama-server --list-devices`. |
| La RAM affichée est la moitié de celle du PC | WSL2 ne donne que 50 % par défaut : `%UserProfile%\.wslconfig` → `[wsl2]` / `memory=…GB`, puis `wsl --shutdown`. |
| « wrong number of tensors » au chargement d'un blob Ollama | Le blob embarque un encodeur vision/audio dans le même fichier (gemma4, qwen3.5 du registre Ollama) : llama.cpp officiel ne sait pas le lire. Téléchargez le GGUF depuis Hugging Face. |
| Un modèle « tient » d'après les jauges mais le serveur échoue | Cliquez « vérifier avec llama.cpp » (`llama-fit-params`) et lisez `logs/llama-server.log` ; le tampon de calcul dépend de `-ub` (ubatch) : réduisez-le. |
| Claude Code : « System message must be at the beginning » | Lancez Claude Code via le script généré (il passe par `/proxy/`), pas directement sur le port de llama-server. |
| Réponses très lentes avec un MoE | Trop d'experts en RAM (`--n-cpu-moe`) ou trop de couches sur CPU : essayez une quantification plus petite, KV q8_0, ou un contexte réduit pour remonter des couches sur le GPU. |

## Limites connues

- Les blobs Ollama qui embarquent un encodeur vision/audio dans le même fichier
  (`gemma4`, `qwen3.5` du registre Ollama) ne sont pas chargeables par llama.cpp
  officiel : le launcher le signale ; les blobs texte seul (et leur projecteur séparé)
  fonctionnent.
- Sous WSL2, la VRAM « déjà utilisée » vue par `nvidia-smi` inclut l'usage Windows ;
  la RAM affichée est celle allouée à WSL (`.wslconfig`).
- Les builds Vulkan ne voient généralement pas le GPU sous WSL2 : compilez en CUDA.
- Détection GPU : NVIDIA via `nvidia-smi`, AMD via sysfs (Linux), Apple via la mémoire
  unifiée. Un GPU Intel ou AMD sous Windows n'est pas listé (le moteur Vulkan l'utilise
  quand même, mais sans jauge VRAM).
- Un seul `llama-server` à la fois, et un seul modèle sur la carte graphique à la fois
  (texte, image / vidéo ou musique).
- Image / vidéo : ControlNet seulement pour SD 1.5 (limite de stable-diffusion.cpp) ; pas
  d'inpainting par masque dans l'interface. Les checkpoints FLUX « tout-en-un » ne sont
  pas pris en charge (utilisez le catalogue).
- Musique : l'API d'ACE-Step n'a pas d'annulation ; une génération annulée se termine
  en arrière-plan.
- YouTube : au-delà de ~4 h de parole, la transcription dépasse le contexte de 64k (pas de
  découpage) : la tâche s'arrête avec un message clair. Pas de binaire whisper.cpp prêt
  à l'emploi : il faut cmake et un compilateur C++.
- Interface et explications en français uniquement.

## Structure du code

```
ialauncher.py          point d'entrée (argparse, lance web.serve)
hermes_mcp.py          outils du launcher pour Hermes (serveur MCP stdio : images, vidéos, résumés)
ondemand.py            portier : accès réseau filtré par adresse, démarrage à la demande, arrêt après inactivité
start.sh               mise à jour (git pull, moteur llama.cpp) puis lancement
launcher/
  web.py               serveur HTTP (ThreadingHTTPServer), routes /api/*, relais /proxy/*
  hardware.py          inventaire GPU / RAM / CPU / disque (nvidia-smi, sysfs, /proc, sysctl, ctypes)
  engine.py            obtention de llama-server : prebuilt (releases GitHub), build CUDA, custom
  download.py          HTTP (JSON, Range, téléchargement reprenable)
  gguf.py              lecteur d'en-tête GGUF (local ou à distance par Range)
  models.py            inventaire des .gguf (launcher, Ollama, LM Studio, dossiers ajoutés), Hugging Face
  catalog.py           catalogue statique de modèles conseillés
  profile.py           profil d'un modèle : architecture, couches, experts, tenseurs lazy
  estimate.py          estimation mémoire par segment (VRAM / RAM / SSD) pour une config
  recommend.py         configuration optimale pour la machine (ordre des sacrifices)
  server.py            cycle de vie de llama-server : ligne de commande, démarrage, journal, PID
  agents.py            scripts et relais pour Claude Code / Codex / OpenCode
  jobs.py              tâches longues (téléchargement, compilation) avec progression ; file d'attente des générations
  journal.py           journaux : launcher.log, sortie des serveurs, lecture pour l'onglet Journaux
  presets.py           presets JSON
  paths.py             dossiers de données (IALAUNCHER_HOME)
  services.py          serveurs de génération en arrière-plan (sd-server, ACE-Step), carte graphique partagée
  sdcpp.py             image / vidéo : installation de stable-diffusion.cpp, modèles, checkpoints WebUI, génération
  gen_catalog.py       catalogue des modèles d'image et de vidéo (fichiers, réglages conseillés)
  music.py             musique : installation d'ACE-Step (uv), poids, génération
  civitai.py           recherche sur Civitai (modèles de base, checkpoints, LoRA) et téléchargement
  storage.py           espace disque : mesure et suppression
  updates.py           mises à jour : moteurs, nouvelles versions des modèles, fiches, catalogue utilisateur
  hermes.py            Hermes Agent : installation (script officiel, HERMES_HOME à part), réglages, bot Discord détaché
  youtube.py           résumé de vidéos : yt-dlp + Deno, sous-titres ou Whisper, SponsorBlock, résumé et questions par llama-server, historique
ui/
  index.html, app.js, style.css   interface, sans framework ni build
  gen.js               onglets Image, Vidéo, Musique
  updates.js           onglet Mises à jour
  logs.js              onglet Journaux (suivi en direct)
  youtube.js           onglet YouTube
  hermes.js            onglet Hermes
linux/
  installer-service.sh   démarrage automatique (service systemd du portier)
  installer-logs.sh, logrotate-ialauncher   journaux dans /var/log/ialauncher, roulement par logrotate
windows/
  installer-portier.ps1  démarrage automatique sous WSL (tâche planifiée, pare-feu de WSL)
  surveillance-portier.ps1  relance du launcher, du portier, de WSL, du pilote NVIDIA ou du PC
```

Pour vérifier l'inventaire matériel seul : `python3 -m launcher.hardware`.

## API HTTP du launcher

L'interface web n'utilise que ces routes (JSON), utilisables aussi en script :

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/activity` | activité (tâches, requêtes en cours) : le portier n'arrête pas un launcher occupé |
| GET/POST | `/api/autounload` | délai du déchargement automatique (`{"minutes": 10}` ; 0 = jamais) |
| GET | `/api/hardware`, `/api/live` | inventaire matériel ; valeurs qui bougent (VRAM, RAM, disque) |
| GET/POST | `/api/engine`, `/api/engine/install`, `/api/engine/custom`, `/api/engine/select` | état et installation du moteur |
| GET/POST | `/api/jobs`, `/api/jobs/<id>`, `/api/jobs/<id>/cancel` | tâches longues |
| GET/POST | `/api/gen/grids/pending`, `/api/gen/grid/png?dir=&token=&offset=&last=` | tableaux X/Y/Z sans grille ; envoi de la grille PNG par morceaux |
| GET | `/api/logs`, `/api/logs/<fichier>?lines=` | journaux présents ; leurs dernières lignes (onglet Journaux) |
| GET/POST | `/api/models`, `/api/models/profile`, `/api/models/dirs` | modèles locaux, profil, dossiers |
| GET/POST | `/api/catalog`, `/api/hf/search`, `/api/hf/repo`, `/api/hf/profile`, `/api/hf/download`, `/api/hf/analyze` | catalogue et Hugging Face |
| POST | `/api/estimate`, `/api/recommend`, `/api/fit`, `/api/cmdline` | estimation, config optimale, second avis llama-fit-params, ligne de commande |
| GET/POST | `/api/presets`, `/api/presets/delete` | presets |
| GET/POST | `/api/server`, `/api/server/start`, `/api/server/stop` | llama-server |
| POST | `/api/chat` | chat de test (flux) |
| GET/POST | `/api/agents`, `/api/agents/test`, `/api/agents/scripts`, `/api/agents/open` | outils de code |
| * | `/proxy/…` | relais vers llama-server (normalise les messages Anthropic) |
| GET | `/api/gen/status`, `/api/gen/models?kind=image\|video`, `/api/gen/loras?model=`, `/api/gen/previews?kind=`, `/api/gen/outputs?kind=` | image / vidéo / musique : état, modèles, LoRA, images et fiches Civitai de l'arborescence, galerie |
| POST | `/api/gen/engine/install`, `/api/gen/download`, `/api/music/install` | installation des moteurs et modèles |
| POST | `/api/gen/run`, `/api/gen/stop`, `/api/gen/dirs`, `/api/gen/outputs/keep`, `/api/gen/outputs/delete` | générer (`kind` : image, video, music ; `grid` : tableau X/Y/Z), libérer la carte, dossiers, galerie (garder, supprimer) |
| GET/POST | `/api/storage`, `/api/storage/delete` | espace disque |
| GET/POST | `/api/civitai/search` (`type` : Checkpoint, LORA, Base), `/api/civitai/base-prefill?model=&version=`, `/api/civitai/token`, `/api/civitai/download` | Civitai (`base-prefill` : fiche d'un modèle de base d'après la doc de sd.cpp) |
| GET | `/api/updates/engines`, `/api/updates/models?refresh=1`, `/api/updates/prefill?ref=&repo=&type=`, `/api/updates/user` | mises à jour : moteurs, nouvelles versions, fiche image / vidéo, choix validés |
| POST | `/api/updates/accept`, `/api/updates/ignore`, `/api/updates/revert` | valider un remplacement, ignorer un dépôt, annuler |
| GET | `/api/youtube`, `/api/youtube/item?id=`, `/api/youtube/thumb?id=` | YouTube : outils installés, modèle lancé, langue des résumés, historique ; une vidéo résumée ; sa miniature |
| POST | `/api/youtube/install`, `/api/youtube/install-whisper`, `/api/youtube/lang`, `/api/youtube/model`, `/api/youtube/run`, `/api/youtube/ask`, `/api/youtube/delete` | installer yt-dlp et Deno ; installer Whisper ; langue des résumés (`lang` : fr, en, es, de, it, pt) ; modèle des résumés (`id`) ; supprimer (`ids`) ; résumer (`url`, `again` pour refaire ; tâche de la file « gen », ou résultat enregistré) ; question (`id`, `question` ; tâche de la file « gen », réponse dans `result.answer`) |
| GET | `/api/hermes` | Hermes : installé, version, réglages, bot en ligne, ce qui manque, journal |
| GET/POST | `/api/hermes/sessions`, `/api/hermes/messages?id=`, `/api/hermes/sessions/new`, `/api/hermes/sessions/delete`, `/api/hermes/chat` | discussion avec Hermes : conversations, historique, nouvelle, supprimer, un tour (`id`, `input` ; flux SSE de son API) |
| GET | `/api/hermes/icon` | logo de Hermes (pris dans son installation) |
| POST | `/api/pause` | pause (`on`) : tout décharger, la file des générations attend la reprise |
| POST | `/api/hermes/install`, `/api/hermes/settings`, `/api/hermes/enable` | installer ou mettre à jour ; modèle (`model`, `ctx`) et Discord (`discord_user`, `token`) ; bot actif (`on`) |
| * | `/hermes/v1/…` | relais de Hermes : POST = tâche de la file « gen » (modèle de Hermes chargé au besoin) ; GET = transmis seulement si un modèle tourne |
| GET | `/outputs/<kind>/<fichier>` | fichiers générés (requêtes Range pour les lecteurs audio / vidéo) |

## Désinstallation

Supprimez le dossier du dépôt et le dossier de données (`~/.ialauncher` ou
`%LOCALAPPDATA%\ialauncher`, ou `IALAUNCHER_HOME`). Les modèles Ollama / LM Studio ne sont
pas touchés. Si vous avez installé le démarrage automatique ou les journaux système :

```bash
sudo systemctl disable --now ialauncher && sudo rm /etc/systemd/system/ialauncher.service   # Linux
sudo rm -r /var/log/ialauncher /etc/logrotate.d/ialauncher                                  # journaux
```

```powershell
Unregister-ScheduledTask -TaskName "IA Launcher - portier" -Confirm:$false   # Windows + WSL (administrateur)
Unregister-ScheduledTask -TaskName "IA Launcher - surveillance" -Confirm:$false
Remove-Item -Recurse "$env:ProgramFiles\IA Launcher", "$env:ProgramData\IA Launcher"
Remove-NetFirewallHyperVRule -Name "IA-Launcher-portier"
```

## Licence

[MIT](LICENSE).
