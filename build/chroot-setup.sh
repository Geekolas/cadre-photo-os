#!/bin/bash
# Exécuté DANS le système de fichiers de l'image (chroot arm64).
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8

# pas de démarrage de services dans le chroot
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
chmod +x /usr/sbin/policy-rc.d

apt-get update
apt-get install -y --no-install-recommends \
  python3 python3-flask python3-waitress python3-pil python3-numpy python3-qrcode \
  libsdl2-2.0-0 libgles2 libegl1 libgl1-mesa-dri libgbm1 fonts-dejavu-core \
  libheif-examples libheif1 \
  ffmpeg mpv \
  avahi-daemon libnss-mdns network-manager dnsmasq-base iw rfkill wireless-regdb \
  cloud-guest-utils e2fsprogs
# racine en lecture seule (option LECTURE_SEULE de cadre.txt)
apt-get install -y --no-install-recommends overlayroot || echo "overlayroot indisponible"
# décodage HEIC natif dans Pillow si le paquet existe dans cette version de Debian
apt-get install -y --no-install-recommends python3-pillow-heif || true
apt-get clean
rm -rf /var/lib/apt/lists/*

# utilisateur de maintenance (mot de passe verrouillé ; SSH activable via cadre.txt)
if ! id cadre >/dev/null 2>&1; then
  useradd -m -s /bin/bash -G sudo,video,render,input,netdev cadre || useradd -m -s /bin/bash cadre
fi
passwd -l cadre || true

# pas d'assistant de création d'utilisateur au 1er démarrage (il prendrait l'écran)
for u in userconfig.service; do systemctl disable "$u" 2>/dev/null || true; systemctl mask "$u" || true; done
rm -f /etc/ssh/sshd_config.d/rename_user.conf
# pas de console de connexion sur l'écran
systemctl mask getty@tty1.service
# SSH désactivé par défaut
systemctl disable ssh 2>/dev/null || true
touch /etc/cadre-ssh-off
# services inutiles pour un cadre
for u in apt-daily.timer apt-daily-upgrade.timer man-db.timer dphys-swapfile.service \
         ModemManager.service triggerhappy.service triggerhappy.socket \
         keyboard-setup.service rpi-eeprom-update.service; do
  systemctl disable "$u" 2>/dev/null || true
done
# l'ancien mécanisme d'agrandissement de la racine est remplacé par la partition de données
systemctl disable resize2fs_once.service 2>/dev/null || true

# Wi-Fi débloqué (Raspberry Pi OS le bloque tant que le pays n'est pas choisi)
mkdir -p /var/lib/systemd/rfkill
for f in /var/lib/systemd/rfkill/*; do [ -e "$f" ] && echo 0 > "$f"; done

# nos services
chmod +x /usr/local/sbin/cadre-boot /usr/local/sbin/cadre-wifi /usr/local/sbin/cadre-app /usr/local/sbin/cadre-update
systemctl enable NetworkManager avahi-daemon cadre-boot cadre-slideshow cadre-web cadre-network cadre-update.timer

# version de l'image
echo "${CADRE_VERSION:-dev}" > /etc/cadre-version
echo "${CADRE_VERSION:-dev}" > /opt/cadre/VERSION

rm -f /usr/sbin/policy-rc.d
