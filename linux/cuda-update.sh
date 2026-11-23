#!/bin/sh
# Met à jour le CUDA Toolkit depuis le dépôt NVIDIA pour WSL. Ce dépôt ne contient pas de
# pilote Linux : sous WSL, c'est le pilote Windows qui fait tourner la carte, et il ne faut
# surtout pas installer les paquets « cuda » ou « cuda-drivers ». Seul cuda-toolkit-X-Y est
# installé ; l'ancienne version reste à côté.
#
# Le bouton de l'onglet Mises à jour lance ce script avec sudo, sans mot de passe, pour ce
# seul script. À autoriser une fois (copie détenue par root, que le launcher ne peut pas
# modifier, et règle sudoers limitée à cette copie) :
#
#   sudo sh linux/cuda-update.sh --installer
#
# Usage direct : sudo ialauncher-cuda-update 13-5
# Enlever : sudo rm /usr/local/sbin/ialauncher-cuda-update /etc/sudoers.d/ialauncher-cuda
set -e
CIBLE=/usr/local/sbin/ialauncher-cuda-update
REGLE=/etc/sudoers.d/ialauncher-cuda

if [ "$1" = "--installer" ]; then
    [ "$(id -u)" = 0 ] || { echo "à lancer avec sudo"; exit 1; }
    U=${SUDO_USER:?lancez avec sudo depuis votre compte}
    install -o root -g root -m 755 "$0" "$CIBLE"
    printf '%s ALL=(root) NOPASSWD: %s\n' "$U" "$CIBLE" > "$REGLE.tmp"
    chmod 440 "$REGLE.tmp"
    visudo -cf "$REGLE.tmp" >/dev/null && mv "$REGLE.tmp" "$REGLE"
    echo "OK : $U peut lancer « sudo $CIBLE X-Y » sans mot de passe."
    exit 0
fi

case "$1" in
    [0-9][0-9]-[0-9]|[0-9][0-9]-[0-9][0-9]) ;;
    *) echo "version attendue au format 13-5"; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { echo "à lancer avec sudo"; exit 1; }
ls /etc/apt/sources.list.d/ | grep -q "cuda-wsl-ubuntu" || { echo "dépôt NVIDIA pour WSL absent : rien n'est installé"; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends "cuda-toolkit-$1"
