#!/bin/bash
# Construit le paquet de mise à jour par internet : l'appli du cadre seule
# (afficheur + interface web, contenu de rootfs/opt/cadre), sans le système.
#   ./build/build-app.sh <version> [dossier de sortie]
# Résultat : deploy/cadre-app-<version>.tar.gz (+ .sha256)
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:?version manquante}"
OUT="${2:-$PWD/deploy}"
NAME="cadre-app-$VERSION.tar.gz"
mkdir -p "$OUT"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -a rootfs/opt/cadre/. "$STAGE/"
# fichiers système réinstallés par l'appli au démarrage (Wi-Fi, heure) : voir
# cadre_common.SYSTEM_FILES ; le reste du système ne change qu'en reflashant
for f in usr/local/sbin/cadre-wifi usr/local/sbin/cadre-boot etc/systemd/timesyncd.conf.d/cadre.conf; do
  install -D -m "$(stat -c %a "rootfs/$f")" "rootfs/$f" "$STAGE/systeme/$f"
done
find "$STAGE" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} +
echo "$VERSION" > "$STAGE/VERSION"
# format 1 : remplace seulement /opt/cadre (paquets système inchangés)
printf '{"format": 1, "version": "%s"}\n' "$VERSION" > "$STAGE/manifest.json"
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@${SOURCE_DATE_EPOCH:-$(date +%s)}" \
  -C "$STAGE" -czf "$OUT/$NAME" .
(cd "$OUT" && sha256sum "$NAME" > "$NAME.sha256")
echo "paquet : $OUT/$NAME ($(du -h "$OUT/$NAME" | cut -f1))"
