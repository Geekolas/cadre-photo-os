#!/bin/bash
# Construit l'image du cadre photo à partir de Raspberry Pi OS Lite (arm64).
# À lancer en root sur Linux (arm64 natif, ou x86_64 avec qemu-user-static + binfmt).
#   sudo ./build/build-image.sh [version]
# Résultat : deploy/cadre-photo-os-<version>.img.xz (+ .sha256)
#           deploy/cadre-app-<version>.tar.gz (+ .sha256) : paquet de mise à jour par internet
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT_DIR="$PWD"
VERSION="${1:-$(date +%Y.%m.%d)}"
# Image de base figée (structure connue) ; modifiable via la variable BASE_URL
BASE_URL="${BASE_URL:-https://downloads.raspberrypi.com/raspios_lite_arm64/images/raspios_lite_arm64-2024-11-19/2024-11-19-raspios-bookworm-arm64-lite.img.xz}"
ROOT_EXTRA_MB="${ROOT_EXTRA_MB:-900}"   # place ajoutée à la racine pour nos paquets
DATA_MB="${DATA_MB:-256}"               # partition données initiale (agrandie au 1er démarrage)
WORK="$ROOT_DIR/work"
OUT="$ROOT_DIR/deploy"
MNT="$WORK/mnt"
NAME="cadre-photo-os-$VERSION"
mkdir -p "$WORK" "$OUT"

LOOP=""
cleanup() {
  set +e
  for m in "$MNT/data" "$MNT/boot/firmware" "$MNT/dev/pts" "$MNT/dev" "$MNT/proc" "$MNT/sys" "$MNT/run" "$MNT"; do
    mountpoint -q "$m" && umount -l "$m"
  done
  [ -n "$LOOP" ] && losetup -d "$LOOP"
}
trap cleanup EXIT

echo "== Téléchargement de l'image de base"
BASE_XZ="$WORK/$(basename "$BASE_URL")"
if [ ! -s "$BASE_XZ" ]; then
  curl -fL --retry 5 -o "$BASE_XZ.part" "$BASE_URL" && mv "$BASE_XZ.part" "$BASE_XZ"
fi
if curl -fsL --retry 3 -o "$BASE_XZ.sha256" "$BASE_URL.sha256"; then
  (cd "$WORK" && sha256sum -c "$(basename "$BASE_XZ").sha256")
fi

IMG="$WORK/$NAME.img"
echo "== Décompression"
xz -dc "$BASE_XZ" > "$IMG"

echo "== Partitionnement : racine agrandie + partition données"
truncate -s +$((ROOT_EXTRA_MB + DATA_MB + 4))M "$IMG"
LOOP="$(losetup -fP --show "$IMG")"
sleep 1
P2_START=$(parted -ms "$LOOP" unit MiB print | awk -F: '$1=="2"{gsub("MiB","",$2); print int($2)}')
TOTAL=$(parted -ms "$LOOP" unit MiB print | awk -F: 'NR==2{gsub("MiB","",$2); print int($2)}')
ROOT_END=$((TOTAL - DATA_MB - 2))
parted -s "$LOOP" unit MiB resizepart 2 "$ROOT_END"
parted -s "$LOOP" unit MiB mkpart primary ext4 "$((ROOT_END + 1))" "$((TOTAL - 1))"
# ré-attache le fichier pour que le noyau voie la nouvelle table de partitions
losetup -d "$LOOP"; sleep 1
LOOP="$(losetup -fP --show "$IMG")"
for _ in $(seq 10); do [ -b "${LOOP}p3" ] && break; sleep 1; done
parted -s "$LOOP" unit MiB print
e2fsck -fy "${LOOP}p2" || true
resize2fs "${LOOP}p2"
mkfs.ext4 -F -q -L CADREDATA -O ^metadata_csum_seed "${LOOP}p3" 2>/dev/null || mkfs.ext4 -F -q -L CADREDATA "${LOOP}p3"

echo "== Montage"
mkdir -p "$MNT"
mount "${LOOP}p2" "$MNT"
mount "${LOOP}p1" "$MNT/boot/firmware"
mkdir -p "$MNT/data"
mount "${LOOP}p3" "$MNT/data"
mount --bind /dev "$MNT/dev"; mount --bind /dev/pts "$MNT/dev/pts"
mount -t proc proc "$MNT/proc"; mount -t sysfs sys "$MNT/sys"
mount -t tmpfs tmpfs "$MNT/run"
mv "$MNT/etc/resolv.conf" "$WORK/resolv.conf.orig" 2>/dev/null || true
cp -L /etc/resolv.conf "$MNT/etc/resolv.conf"

echo "== Copie des fichiers du cadre"
cp -a --no-preserve=ownership "$ROOT_DIR/rootfs/." "$MNT/"
cp "$ROOT_DIR/boot/cadre.txt" "$MNT/boot/firmware/cadre.txt"
cp "$ROOT_DIR/build/chroot-setup.sh" "$MNT/tmp/chroot-setup.sh"
mkdir -p "$MNT/data/photos/Général" "$MNT/data/config"
if [ -d "$ROOT_DIR/demo-photos" ]; then cp -a "$ROOT_DIR/demo-photos/." "$MNT/data/photos/Général/"; fi

echo "== Installation dans le chroot"
chroot "$MNT" /usr/bin/env CADRE_VERSION="$VERSION" /bin/bash /tmp/chroot-setup.sh
rm -f "$MNT/tmp/chroot-setup.sh"

echo "== fstab, cmdline.txt, config.txt"
grep -q CADREDATA "$MNT/etc/fstab" || cat >> "$MNT/etc/fstab" <<FSTAB
LABEL=CADREDATA  /data  ext4  defaults,noatime,commit=30,nofail,x-systemd.device-timeout=20s  0  2
tmpfs            /tmp   tmpfs defaults,nosuid,nodev,size=128M  0  0
FSTAB
CMD="$MNT/boot/firmware/cmdline.txt"
cp "$CMD" "$WORK/cmdline.orig.txt"
# - plus d'agrandissement automatique de la racine (la partition données s'en charge)
# - console déplacée hors de l'écran, logo et curseur masqués
sed -i -e 's# init=/usr/lib/raspberrypi-sys-mods/firstboot##' \
       -e 's#console=tty1#console=tty3#' \
       -e 's#$# loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0#' "$CMD"
grep -q " quiet" "$CMD" || sed -i 's#$# quiet#' "$CMD"
tr -s ' ' < "$CMD" | tr -d '\n' > "$CMD.tmp" && mv "$CMD.tmp" "$CMD"; echo >> "$CMD"
echo "cmdline.txt : $(cat "$CMD")"
CFG="$MNT/boot/firmware/config.txt"
cat >> "$CFG" <<CONF

[all]
# --- Cadre photo ---
disable_splash=1
dtparam=watchdog=on
# pas d'arc-en-ciel ni d'avertissement de sous-tension à l'écran
avoid_warnings=1
CONF

echo "== Nettoyage"
rm -f "$MNT/etc/resolv.conf"
if [ -e "$WORK/resolv.conf.orig" ] || [ -L "$WORK/resolv.conf.orig" ]; then mv "$WORK/resolv.conf.orig" "$MNT/etc/resolv.conf"; else : > "$MNT/etc/resolv.conf"; fi
rm -rf "$MNT/var/cache/apt/archives/"*.deb "$MNT/var/log/"*.log "$MNT/root/.bash_history"
sync
cleanup
trap - EXIT
LOOP=""
L2="$(losetup -fP --show "$IMG")"; sleep 1
e2fsck -fy "${L2}p2" || true
e2fsck -fy "${L2}p3" || true
losetup -d "$L2"

echo "== Compression"
xz -T0 -6 -f -c "$IMG" > "$OUT/$NAME.img.xz"
(cd "$OUT" && sha256sum "$NAME.img.xz" > "$NAME.img.xz.sha256")
rm -f "$IMG"

echo "== Paquet de mise à jour de l'appli"
"$ROOT_DIR/build/build-app.sh" "$VERSION"
ls -lh "$OUT"
