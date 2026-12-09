# Cadre photo OS

Une image à flasher sur une carte microSD pour transformer un Raspberry Pi en cadre photo numérique : il démarre directement en diaporama plein écran, et les photos s'ajoutent depuis un téléphone ou un ordinateur via une page web locale.

Modèles visés : Raspberry Pi 3 B / B+ (Full HD maximum), Pi 4, Pi 5, Pi Zero 2 W. Le Pi 1, le Pi 2 et le Zero premier modèle ne sont pas pris en charge.

> **Première installation ?** Suivez le [mode d'emploi pas à pas pour débutant](docs/INSTALLATION.md).

## Guide rapide

### 1. Récupérer l'image

Sur la page [Releases](../../releases) du dépôt, téléchargez `cadre-photo-os-<version>.img.xz` (inutile de le décompresser).

Les images construites à chaque modification sont aussi dans l'onglet **Actions** : ouvrez le dernier « Construire l'image » réussi, puis l'artefact en bas de page. Il faut alors dézipper l'artefact pour obtenir le `.img.xz`.

### 2. Flasher la carte (8 Go minimum)

1. Ouvrez [Raspberry Pi Imager](https://www.raspberrypi.com/software/).
2. Appareil : votre modèle. Système : **Use custom / Utiliser une image personnalisée**, puis choisissez le fichier `.img.xz`.
3. Si Imager propose de **modifier les réglages** (personnalisation de l'OS), vous pouvez y saisir votre Wi-Fi : c'est pris en charge. Pas besoin de créer un utilisateur, ni d'activer SSH.
4. Écrivez la carte.

balenaEtcher fonctionne aussi (sans la personnalisation).

### 3. Renseigner le Wi-Fi (si vous ne l'avez pas fait dans Imager)

Retirez puis réinsérez la carte dans l'ordinateur : une partition **bootfs** apparaît. Ouvrez le fichier `cadre.txt` avec le Bloc-notes (Windows) ou TextEdit (Mac), puis retirez le `#` devant ces deux lignes et complétez-les :

```
WIFI_NOM=Nom-exact-de-votre-box
WIFI_MOT_DE_PASSE=mot-de-passe-du-wifi
```

Enregistrez, puis éjectez la carte proprement.

Plusieurs réseaux sont possibles avec `WIFI_NOM_2` / `WIFI_MOT_DE_PASSE_2` et `WIFI_NOM_3` / `WIFI_MOT_DE_PASSE_3` : le cadre se connecte à celui qui est à portée. Les réseaux choisis ensuite depuis l'interface web s'ajoutent à ceux-ci (les 5 derniers sont gardés).

Autres options dans le même fichier : nom du cadre, fuseau horaire, SSH, racine en lecture seule.

Avec un câble Ethernet branché, il n'y a rien à renseigner.

### 4. Démarrer

Insérez la carte, branchez l'écran HDMI, puis l'alimentation. Le premier démarrage prend 1 à 2 minutes : le cadre agrandit sa partition de données à toute la carte.

L'écran affiche ensuite un accueil avec l'adresse du cadre, par exemple `http://cadre-4f2a.local`, son adresse IP et un QR code.

**Sans réseau** : au bout d'une minute environ, le cadre ouvre un Wi-Fi **Cadre-Photo-Setup** et l'écran affiche deux QR codes. Le premier connecte votre téléphone à ce Wi-Fi, le second ouvre la page `http://10.42.0.1` où vous choisissez votre box. Il faut d'abord créer le compte administrateur. Si le cadre perd son Wi-Fi alors qu'il a déjà des photos (box changée, déménagement), il ouvre ce même réseau et les photos continuent de défiler avec un encart « Wi-Fi perdu » et son QR code.

### 5. Ajouter des photos

Ouvrez l'adresse affichée depuis un appareil connecté au même réseau. À la première visite, créez le compte administrateur (un nom et un mot de passe). Ensuite :

- **Photos** : créer des albums, envoyer des photos (sélection multiple, glisser-déposer), supprimer, déplacer, ouvrir une photo en grand et l'**afficher tout de suite sur le cadre**, et piloter la photo en cours (précédente, pause, suivante, masquer). Une photo masquée ne passe plus sur le cadre mais reste conservée : la page « Photos masquées » (lien sous les albums) permet de la réafficher ou de la supprimer définitivement.
- **Affichage** : durée par photo, ordre, passage d'une photo à l'autre (fondu, glissement, fondu au noir, au hasard ; vitesse réglable), zoom lent (effet Ken Burns), cadrage, fond flou, rotation, deux photos à la fois (2 portraits côte à côte, ou 2 paysages l'un au-dessus de l'autre sur un écran en hauteur), albums diffusés, heure à l'écran, mise en veille la nuit, mode événement.
- **Système** : Wi-Fi, nom, fuseau horaire, mises à jour, réception par Telegram et e-mail, redémarrer, éteindre.
- **Recevoir des photos par Telegram ou e-mail** (Système) : la famille envoie ses photos depuis son téléphone, même hors de la maison, sans port à ouvrir sur la box. **Telegram** : créez un bot avec @BotFather, collez son code dans Système, envoyez le lien `t.me/…` à la famille ; chaque personne appuie sur Démarrer et vous l'acceptez dans Système. **E-mail** : une adresse dédiée (Gmail avec mot de passe d'application, ou autre IMAP), relevée toutes les 3 minutes ; les e-mails avec photos d'une adresse inconnue s'affichent dans Système avec leurs miniatures : « Autoriser » (liste blanche, les photos arrivent) ou « Bloquer » (liste noire), modifiable ensuite. Le texte de la photo ou l'objet du mail devient la légende. Pas à pas : [mode d'emploi, étape 9](docs/INSTALLATION.md#étape-9-facultative--recevoir-des-photos-par-telegram-ou-par-e-mail).
- **Comptes** : un compte par membre de la famille. Un **membre** ajoute des photos et peut supprimer ou déplacer celles qu'il a ajoutées ; il ne voit ni l'affichage ni le système. Un **administrateur** a tous les droits. Chaque vignette indique qui a ajouté la photo.
- **QR code invité** (Affichage → « QR code dans un coin de l'écran ») : un QR code s'affiche dans le coin choisi des photos, en petit, moyen ou grand. En mode **Standard** il ouvre la page de connexion du cadre (adresse IP). En mode **Invité** il connecte sans compte : l'invité peut ajouter des photos et supprimer les siennes, rien d'autre. Repasser sur « Aucun » ou « Standard » coupe aussitôt l'accès des invités, et le réactiver crée un nouveau QR code (bouton « Nouveau QR code invité » pour le changer sans couper).

- **Vidéos** : elles s'envoient comme les photos (page web, Telegram, e-mail) et passent dans le diaporama le temps de leur propre durée, une fois par défaut (répétition réglable dans Affichage : 2 ou 3 fois, ou en boucle jusqu'à la durée d'une photo). Le bouton haut-parleur de la page Photos coupe ou active le son (HDMI), même en pleine vidéo. Le Pi lit en matériel le H.264 jusqu'en 1080p : ces vidéos sont prêtes en quelques secondes. Les autres (HEVC des iPhone, 4K…) sont converties en 720p sur le cadre, en tâche de fond : comptez quelques minutes par minute de vidéo sur un Pi Zero 2 W. Les vidéos sont coupées à la durée maximale choisie dans Affichage (1 min par défaut). Telegram limite les fichiers reçus par un bot à 20 Mo. Sur un cadre mis à jour par internet depuis une version sans vidéo, le lecteur (ffmpeg et mpv) s'installe tout seul à l'arrivée de la première vidéo (internet nécessaire).

Une photo ajoutée apparaît dans le diaporama en quelques secondes.

### Mises à jour par internet

Le cadre cherche chaque jour, à l'heure choisie (3 h 30 par défaut), une nouvelle version sur la page [Releases](../../releases) et l'installe tout seul. S'il est éteint à cette heure-là, il le fait dès qu'il est rallumé. Dans **Système → Mises à jour**, on voit la version installée, et on peut :

- **Mettre à jour maintenant** : cherche et installe tout de suite la nouvelle version ; si le cadre est déjà à jour, rien ne se passe ;
- **Réinstaller la version** : retélécharge et réinstalle la version en cours ;
- régler l'heure de la mise à jour automatique, ou la désactiver ;
- **Revenir à la version précédente**.

Seul le programme du cadre (afficheur et interface web) est remplacé : **photos, comptes, Wi-Fi et réglages sont conservés**, inutile de reflasher la carte. Si la nouvelle version ne démarre pas correctement, le cadre revient tout seul à la précédente, y compris après une coupure de courant pendant l'installation. Les changements du système lui-même (paquets Debian, services) demandent encore de reflasher.

Les cadres flashés avec une version antérieure à celle qui apporte cette fonction doivent être reflashés une dernière fois.

### Réinitialisation

Créez un fichier vide nommé `reset` sur la partition bootfs : au démarrage suivant, les comptes et les réglages sont effacés, mais les photos sont conservées. Si vous écrivez `photos` dans ce fichier, tout est effacé.

## Dépannage

| Symptôme | Piste |
| --- | --- |
| `cadre-xxxx.local` ne répond pas | Utilisez l'adresse IP affichée à l'écran. Sur Android, ou sur Windows sans Bonjour, `.local` ne fonctionne pas toujours. |
| Écran noir après le logo | Activez `SSH=oui` dans `cadre.txt`, puis `ssh cadre@<ip>` et `journalctl -u cadre-slideshow -b`. Essayez aussi `AFFICHAGE=sdl`. |
| Le Wi-Fi ne se connecte pas | Vérifiez majuscules et espaces dans `WIFI_NOM`. Le Pi 3 et le Zero 2 W ne captent que le 2,4 GHz. |

## Comment c'est construit

- **Base** : Raspberry Pi OS Lite arm64 (Bookworm), image officielle figée, personnalisée dans un chroot : `build/build-image.sh` et `build/chroot-setup.sh`.
- **Partitions** : `bootfs` (FAT32, avec `cadre.txt`), `rootfs` (système) et `CADREDATA` (ext4, montée sur `/data`, agrandie au 1er démarrage). Photos, réglages et mot de passe sont tous dans `/data`.
- **Afficheur** (`/opt/cadre/slideshow.py`) : Python + Pillow, sans X ni navigateur. Les photos sont envoyées au GPU (OpenGL ES par SDL2 en KMS/DRM, voir `gpu.py`), qui calcule transitions et zoom lent, calés sur le rafraîchissement de l'écran ; repli sur le framebuffer (`/dev/fb0`) si le GPU n'est pas utilisable. Il gère l'orientation EXIF, les transitions, le fond flou, la rotation et le planning de veille (extinction du signal HDMI).
- **Interface web** (`/opt/cadre/web/app.py`) : Flask + waitress sur le port 80. Les photos sont redimensionnées pour l'écran, et leurs métadonnées (GPS compris) sont supprimées à l'envoi. Le HEIC passe par `heif-convert`. Les vidéos sont préparées par `video.py` (ffmpeg, file d'attente dans `/data/.videos`) et jouées par `mpv` (sortie DRM, décodage matériel `v4l2m2m`), que l'afficheur lance et pilote par sa socket de commandes.
- **Réseau** : NetworkManager, avec repli en point d'accès et portail captif (`cadre-wifi`), et Avahi pour le nom en `.local`.
- **Mises à jour** (`/usr/local/sbin/cadre-update`, minuteur `cadre-update.timer`) : chaque release contient `cadre-app-<version>.tar.gz` (le contenu de `/opt/cadre`, construit par `build/build-app.sh`). Le paquet est vérifié (SHA-256), installé dans `/data/app/versions/<version>`, puis `/data/app/current` pointe dessus ; les services passent par `cadre-app`, qui lance cette version ou, à défaut, celle de l'image. Si les services ne tiennent pas 20 secondes sans planter, retour à la version d'avant.
- **Fiabilité** : services systemd redémarrés automatiquement, watchdog matériel, journaux en RAM, écritures atomiques. Racine en lecture seule en option (`LECTURE_SEULE=oui`, via l'overlay officiel de raspi-config).

### Construire soi-même

Sur Linux, en root (sur arm64 natif, ou sur x86_64 avec `qemu-user-static`) :

```
sudo apt install parted xz-utils e2fsprogs qemu-user-static
sudo ./build/build-image.sh 0.1.0
```

L'Action GitHub `.github/workflows/build.yml` fait la même chose à chaque push et publie une pré-version `test-AAAAMMJJ-HHMM-commit`. Pour publier une vraie release : onglet **Actions**, « Construire l'image », **Run workflow** sur `main` avec un numéro de version (par exemple `v2026.12.01`), ou pousser un tag `v*`.

Tests hors matériel : `python3 tests/test_cadre.py` et `python3 tests/test_recevoir.py` (Telegram et e-mail, avec de faux serveurs).

## État et limites (version de test)

Pas encore fait (lots 4 et 5 du cahier des charges) : mise à jour complète du système (A/B), export ZIP, compte contributeur, SMB/WebDAV, effet Ken Burns, HDMI-CEC.

Les services tournent en root pour simplifier cette première version.
