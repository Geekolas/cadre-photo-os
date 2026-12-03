# Installer son cadre photo : le guide pas à pas

Ce guide s'adresse à quelqu'un qui n'a jamais utilisé de Raspberry Pi. Il n'y a **aucune ligne de commande** à taper, et il ne faut **ni clavier ni souris** branchés sur le Raspberry Pi. Comptez environ 20 minutes, dont la moitié à attendre que la carte s'écrive.

---

## Ce qu'il vous faut

| Matériel | Remarque |
| --- | --- |
| Un Raspberry Pi | Pi 3 B / B+, Pi 4, Pi 5 ou Pi Zero 2 W |
| Son alimentation officielle | Une alimentation trop faible provoque des plantages. Pi 3 : 5 V / 2,5 A (micro-USB). Pi 4 : USB-C 3 A. |
| Une carte microSD de 8 Go ou plus | 32 Go conseillés pour stocker beaucoup de photos |
| Un écran ou une télé avec une entrée HDMI | Et un câble HDMI. Le Pi Zero 2 W a besoin d'un adaptateur mini-HDMI. |
| Un ordinateur avec un lecteur de carte microSD | Windows, Mac ou Linux. Un adaptateur USB à quelques euros suffit. |
| Un smartphone ou un ordinateur | Pour envoyer les photos par la suite |

> **Wi-Fi** : le Pi 3 et le Pi Zero 2 W ne captent que le Wi-Fi **2,4 GHz**. Si votre box sépare ses réseaux 2,4 GHz et 5 GHz (souvent avec un nom finissant par « -5G »), choisissez celui **sans** « 5G ».

---

## Étape 1 : télécharger le système du cadre

1. Ouvrez la page des versions : <https://github.com/Geekolas/cadre-photo-os/releases>
2. Dans la version la plus récente, en haut de la page, ouvrez la rubrique **Assets**.
3. Cliquez sur le fichier qui finit par **`.img.xz`** (environ 850 Mo).
4. Laissez le fichier tel quel : **inutile de le décompresser**.

---

## Étape 2 : installer Raspberry Pi Imager

Raspberry Pi Imager est le logiciel officiel et gratuit qui sert à écrire la carte microSD.

1. Téléchargez-le sur <https://www.raspberrypi.com/software/>, en choisissant la version pour votre ordinateur (Windows, macOS ou Ubuntu).
2. Installez-le comme n'importe quel logiciel.

---

## Étape 3 : écrire la carte microSD

1. Insérez la carte microSD dans votre ordinateur.
   *Si Windows propose de « formater le disque », cliquez sur **Annuler**.*
2. Ouvrez **Raspberry Pi Imager**.
3. **Appareil** : choisissez votre modèle de Raspberry Pi (par exemple « Raspberry Pi 3 »).
4. **Système d'exploitation** : descendez tout en bas de la liste et choisissez **« Utiliser une image personnalisée »** (*Use custom*), puis sélectionnez le fichier `.img.xz` téléchargé à l'étape 1.
5. **Stockage** : choisissez votre carte microSD.
   ⚠️ Vérifiez bien la taille indiquée : tout le contenu de ce disque sera effacé.
6. Cliquez sur **Suivant**.

### Renseigner le Wi-Fi dans Imager (le plus simple)

Imager vous demande ensuite si vous voulez **personnaliser le système** (*OS customisation*).

- Répondez **Modifier les réglages** (*Edit settings*).
- Cochez **Configurer le Wi-Fi**, puis tapez le **nom exact** de votre réseau (SSID) et son **mot de passe**. Choisissez **FR** comme pays.
- Le reste est facultatif. Si Imager exige un nom d'utilisateur et un mot de passe, mettez ce que vous voulez : ils ne serviront pas au cadre.
- Enregistrez, puis répondez **Oui** pour appliquer ces réglages.

> Si Imager ne propose pas la personnalisation pour cette image, ce n'est pas grave : écrivez la carte quand même, puis suivez l'étape 4 juste après.

7. Confirmez l'écriture. Comptez 5 à 10 minutes. Quand Imager affiche « Écriture réussie », retirez la carte.

---

## Étape 4 : renseigner le Wi-Fi sans Imager

*Ne faites cette étape que si vous n'avez pas pu saisir le Wi-Fi dans Imager. Si votre cadre est relié à la box par un câble Ethernet, passez directement à l'étape 5.*

1. Retirez puis **réinsérez** la carte dans l'ordinateur. Un disque nommé **bootfs** apparaît.
   *Si Windows propose de formater un autre disque, cliquez sur **Annuler** : c'est normal, Windows ne sait pas lire la partie système de la carte.*
2. Dans **bootfs**, ouvrez le fichier **`cadre.txt`** :
   - sous **Windows**, clic droit, puis **Ouvrir avec**, puis **Bloc-notes** ;
   - sous **Mac**, clic droit, puis **Ouvrir avec**, puis **TextEdit**.
3. Repérez ces deux lignes :
   ```
   #WIFI_NOM=MaBox-1234
   #WIFI_MOT_DE_PASSE=motdepasse-du-wifi
   ```
4. **Effacez le `#`** en début de ligne, puis remplacez l'exemple par vos informations :
   ```
   WIFI_NOM=Livebox-A1B2
   WIFI_MOT_DE_PASSE=MaCleWifiSecrete
   ```
   - Respectez exactement les **majuscules, minuscules et espaces**.
   - Ne mettez pas d'espace autour du signe `=`.
5. Enregistrez (Ctrl+S sur Windows, Cmd+S sur Mac), en gardant le même nom de fichier.
6. **Éjectez la carte proprement** avant de la retirer : sous Windows, clic droit sur bootfs puis Éjecter ; sur Mac, la flèche ⏏ à côté de bootfs.

> **Plusieurs Wi-Fi** (maison, résidence secondaire, partage de connexion du téléphone…) : faites de même avec les lignes `WIFI_NOM_2` / `WIFI_MOT_DE_PASSE_2` et `WIFI_NOM_3` / `WIFI_MOT_DE_PASSE_3`. Le cadre se connecte à celui qui est à portée.

> Dans le même fichier, vous pouvez aussi donner un nom à votre cadre, par exemple `NOM_CADRE=cadre-salon`. Il sera alors joignable à l'adresse `http://cadre-salon.local`.

---

## Étape 5 : premier démarrage

1. Insérez la carte microSD dans le Raspberry Pi (contacts dorés vers la carte du Pi).
2. Branchez le câble **HDMI** à l'écran, et allumez l'écran.
3. Branchez l'**alimentation** en dernier : le Pi démarre tout seul, il n'a pas de bouton.
4. **Patientez 1 à 2 minutes.** Au premier démarrage, le cadre prépare la carte. L'écran peut rester noir un moment : c'est normal.

L'écran d'accueil apparaît ensuite :

![Écran d'accueil du cadre](images/ecran-accueil.jpg)

Il affiche l'**adresse du cadre** (par exemple `http://cadre-4f2a.local`), son adresse IP et un QR code. Notez ces adresses, vous en aurez besoin à l'étape suivante.

### Si l'écran affiche « Aucun Wi-Fi connu n'a été trouvé »

![Écran de configuration Wi-Fi](images/ecran-configuration.jpg)

Le cadre n'a pas réussi à rejoindre votre Wi-Fi : le nom ou le mot de passe est peut-être erroné, ou le réseau est en 5 GHz. Le cadre crée alors son propre petit réseau Wi-Fi, pour que vous puissiez le configurer depuis votre téléphone :

1. Avec l'appareil photo du téléphone, scannez le **QR code n° 1**. Le téléphone se connecte au Wi-Fi **Cadre-Photo-Setup**.
   *Le téléphone peut afficher « pas d'accès à Internet » : acceptez de rester connecté.*
2. Scannez le **QR code n° 2**, ou ouvrez `http://10.42.0.1` dans le navigateur. Souvent, la page s'ouvre même toute seule.
3. Créez le mot de passe du cadre (voir l'étape 6), puis, dans **Système**, choisissez votre box dans la liste, tapez sa clé Wi-Fi et appuyez sur **Se connecter**.
4. Le téléphone est déconnecté : c'est normal. Il revient sur votre Wi-Fi habituel, et l'écran du cadre affiche sa nouvelle adresse.

En cas d'erreur de mot de passe, le cadre rouvre « Cadre-Photo-Setup » au bout d'une minute environ : il suffit de recommencer.

---

## Étape 6 : se connecter au cadre et créer votre compte

1. Sur votre téléphone ou votre ordinateur, **connecté au même Wi-Fi que le cadre**, scannez le QR code de l'écran ou tapez l'adresse affichée dans le navigateur.
   *Sur certains téléphones Android, l'adresse en `.local` ne fonctionne pas : tapez alors l'adresse IP, par exemple `http://192.168.1.42`.*
2. À la première visite, choisissez votre **nom** et un **mot de passe** d'au moins 6 caractères : c'est le compte administrateur. Il protège l'accès à vos photos. Notez-le bien.
3. Pour que d'autres personnes ajoutent des photos, ouvrez **Comptes** et créez un compte par personne (rôle **Membre**). Donnez-lui son nom, son mot de passe et l'adresse du cadre. Un membre peut ajouter des photos et supprimer ou déplacer les siennes, mais ne peut pas changer les réglages ni le Wi-Fi. Il peut changer son mot de passe depuis l'onglet à son nom.

<img src="images/1-premier-demarrage.jpg" width="300" alt="Création du mot de passe">

> Astuce : ajoutez la page à l'écran d'accueil de votre téléphone. Sur iPhone : bouton Partager, puis « Sur l'écran d'accueil ». Sur Android : menu ⋮, puis « Ajouter à l'écran d'accueil ».

---

## Étape 7 : ajouter des photos

Dans l'onglet **Photos** :

1. Choisissez un album (« Général » existe d'office) ou créez-en un avec **+ Album**.
2. Touchez la zone **📷 Ajouter des photos**, puis sélectionnez une ou plusieurs photos de votre galerie. Sur ordinateur, vous pouvez aussi les glisser-déposer.
3. Une barre de progression s'affiche. Les photos apparaissent sur le cadre **en quelques secondes**.

<img src="images/2-photos.jpg" width="300" alt="Onglet Photos">

En haut de la page, **En ce moment** montre la photo affichée sur le cadre, avec les boutons précédente ⏮, pause ⏸ et suivante ⏭. Le bouton **Masquer** retire du diaporama une photo affichée par erreur.

Pour **supprimer ou déplacer** des photos, touchez les vignettes pour les sélectionner, puis choisissez l'action :

<img src="images/3-selection.jpg" width="300" alt="Sélection de photos">

Les photos du téléphone (y compris les photos HEIC d'iPhone) sont automatiquement réduites à la taille de l'écran. La position GPS est retirée.

---

## Étape 8 : régler l'affichage

L'onglet **Affichage** permet de choisir, avec un effet immédiat :

- la **durée** de chaque photo (de 5 secondes à 24 heures) ;
- l'**ordre** : aléatoire (sans répétition avant d'avoir tout montré), chronologique ou par nom ;
- le **fondu** entre les photos ;
- le **cadrage** : photo entière avec un fond flou, ou plein écran rogné ;
- la **rotation** de l'écran, si le cadre est accroché en portrait ;
- **deux photos à la fois** (option) : sur un écran en largeur (0° ou 180°), deux photos portrait côte à côte ; sur un écran en hauteur (90° ou 270°), deux photos paysage l'une au-dessus de l'autre. Les autres photos restent seules ;
- les **albums diffusés** ;
- l'**heure et la date** à l'écran ;
- la **mise en veille la nuit**, par exemple écran éteint de 23 h à 7 h.

<img src="images/4-affichage.jpg" width="300" alt="Onglet Affichage">

L'onglet **Système** permet de changer de Wi-Fi, de renommer le cadre, de redémarrer ou d'éteindre le cadre. Les mots de passe se changent dans l'onglet **Comptes**.

---

## Au quotidien

- **Débrancher le cadre** : vos photos ne risquent rien. Pour plus de sécurité, utilisez quand même **Système**, puis **Éteindre**, et attendez 20 secondes avant de débrancher.
- **Rallumer** : rebranchez simplement l'alimentation.
- **Déménager le cadre ou changer de box** : si le cadre ne trouve plus son Wi-Fi, il ouvre de lui-même le réseau « Cadre-Photo-Setup » au bout d'une minute environ. Les photos continuent de défiler, avec en haut à gauche un encart « Wi-Fi perdu » et son QR code : scannez-le, la page du cadre s'ouvre, connectez-vous avec un compte administrateur et choisissez la nouvelle box. Vous pouvez aussi renseigner le nouveau Wi-Fi dans `cadre.txt` depuis un ordinateur : il est relu à chaque démarrage.
- **Laisser des invités ajouter leurs photos** (fête, vacances) : dans **Affichage**, choisissez le QR code **Invité** puis **Enregistrer**. Un QR code apparaît dans un coin des photos : vos invités le scannent (connectés au même Wi-Fi que le cadre) et ajoutent leurs photos sans créer de compte. Après la fête, choisissez **Aucun** : leur accès est coupé. Le QR code **Standard** mène simplement à la page de connexion.
- **Offrir le cadre avec des photos** : ajoutez les photos chez vous, puis le destinataire configure son Wi-Fi avec « Cadre-Photo-Setup ».

---

## En cas de problème

| Ce que vous voyez | Que faire |
| --- | --- |
| Écran noir pendant plus de 3 minutes | Vérifiez que l'écran est sur la bonne entrée HDMI, puis débranchez et rebranchez l'alimentation du Pi. Branchez le câble HDMI **avant** l'alimentation. |
| Le cadre redémarre tout seul ou se fige | L'alimentation est sans doute trop faible : utilisez l'alimentation officielle. |
| « Aucun Wi-Fi connu n'a été trouvé » | Vérifiez le nom et le mot de passe (majuscules, espaces) et que le réseau est en 2,4 GHz, ou configurez-le avec le téléphone (étape 5). |
| L'adresse `http://cadre-xxxx.local` ne s'ouvre pas | Tapez plutôt l'adresse IP affichée à l'écran. Vérifiez que le téléphone est sur le même Wi-Fi que le cadre, et pas en 4G/5G. |
| Un membre a oublié son mot de passe | Un administrateur ouvre **Comptes** et touche **Mot de passe** à côté de son nom. |
| Mot de passe administrateur oublié | Éteignez le cadre, mettez la carte dans l'ordinateur et créez sur **bootfs** un fichier vide nommé `reset` (`reset.txt` marche aussi, par exemple avec le Bloc-notes). Au démarrage suivant, vous recréerez le compte administrateur, puis ceux de la famille. Les réglages d'affichage reviennent aux valeurs par défaut, mais vos photos sont conservées. |
| Une photo n'apparaît pas | Le format n'est peut-être pas reconnu : un message s'affiche alors sous la barre d'envoi. Les photos que le cadre n'arrive pas à afficher sont listées dans **Système**. |

> **Réinitialisation complète** (photos comprises) : même manipulation que pour le mot de passe oublié, mais écrivez le mot `photos` dans le fichier `reset`.

Toujours bloqué ? Activez l'accès de dépannage en ajoutant `SSH=oui` et `SSH_MOT_DE_PASSE=...` dans `cadre.txt`, puis ouvrez une *issue* sur le dépôt GitHub en décrivant ce que vous voyez à l'écran.
