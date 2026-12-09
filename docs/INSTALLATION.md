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

**Touchez une vignette** pour voir la photo en grand. Le bouton **Afficher sur le cadre** la montre tout de suite sur l'écran, et le diaporama reprend ensuite à partir d'elle.

Une photo masquée n'est pas supprimée : le lien **🙈 photos masquées**, sous les albums, permet de la réafficher ou de la supprimer définitivement.

Pour **supprimer, déplacer ou masquer** des photos, touchez le rond en haut à droite des vignettes pour les sélectionner, puis choisissez l'action :

<img src="images/3-selection.jpg" width="300" alt="Sélection de photos">

Les photos du téléphone (y compris les photos HEIC d'iPhone) sont automatiquement réduites à la taille de l'écran. La position GPS est retirée.

---

## Étape 8 : régler l'affichage

L'onglet **Affichage** permet de choisir, avec un effet immédiat :

- la **durée** de chaque photo (de 5 secondes à 24 heures) ;
- l'**ordre** : aléatoire (sans répétition avant d'avoir tout montré), chronologique ou par nom ;
- le **passage d'une photo à l'autre** : fondu, glissement, fondu au noir, au hasard ou direct, en rapide, normal ou lent ;
- le **zoom lent** (effet Ken Burns) : la photo avance ou recule doucement pendant qu'elle est affichée ;
- le **cadrage** : photo entière avec un fond flou, ou plein écran rogné ;
- la **rotation** de l'écran, si le cadre est accroché en portrait ;
- **deux photos à la fois** (option) : sur un écran en largeur (0° ou 180°), deux photos portrait côte à côte ; sur un écran en hauteur (90° ou 270°), deux photos paysage l'une au-dessus de l'autre. Les autres photos restent seules ;
- les **albums diffusés** ;
- l'**heure et la date** à l'écran ;
- la **mise en veille la nuit**, par exemple écran éteint de 23 h à 7 h ;
- le **mode événement**, qui montre en priorité les photos qui viennent d'arriver ;
- un **QR code dans un coin de l'écran**, avec le coin et la taille de votre choix (voir « Au quotidien »).

<img src="images/4-affichage.jpg" width="300" alt="Onglet Affichage">

L'onglet **Système** permet de changer de Wi-Fi, de renommer le cadre, de gérer les mises à jour, de recevoir des photos par Telegram ou par e-mail (étape 9), de redémarrer ou d'éteindre le cadre. Les mots de passe se changent dans l'onglet **Comptes**.

---

## Étape 9 (facultative) : recevoir des photos par Telegram ou par e-mail

La famille peut envoyer des photos au cadre **depuis son téléphone, même loin de chez vous**, sans se connecter à la page du cadre. Les photos arrivent directement sur l'écran. Seules les personnes que vous acceptez peuvent en envoyer, et il n'y a rien à régler sur votre box.

Vous pouvez activer Telegram, l'e-mail, ou les deux. Tout se passe dans **Système**, carte **Recevoir des photos par Telegram et e-mail**. Commencez par y choisir :

- l'**album** où ranger les photos reçues (créez-le d'abord dans **Photos** si besoin, par exemple « Reçues ») ;
- si chaque photo qui arrive doit **s'afficher tout de suite** sur le cadre (coché par défaut).

Appuyez sur **Enregistrer**.

### Telegram : le plus rapide (quelques secondes)

Il faut l'application **Telegram** sur votre téléphone (gratuite). Vous allez créer un « bot » : un contact Telegram qui appartient à votre cadre, et à qui la famille envoie ses photos.

**Créer le bot (une seule fois, 2 minutes)**

1. Dans Telegram, cherchez **@BotFather** (avec la coche bleue officielle) et ouvrez la conversation, ou ouvrez le lien <https://t.me/BotFather>.
2. Appuyez sur **Démarrer**, puis envoyez le message **`/newbot`**.
3. BotFather demande un **nom** : c'est celui que verra la famille, par exemple `Cadre de Mamie`.
4. Il demande ensuite un **identifiant**, qui doit finir par `bot` et ne pas être déjà pris, par exemple `cadre_mamie_dupont_bot`.
5. BotFather répond par un message qui contient le **code du bot** (*token*), de la forme `123456789:AAH…` (une quarantaine de caractères). Appuyez longuement dessus pour le copier.
   ⚠️ Ce code est secret : quiconque l'a peut piloter votre bot. Ne le partagez pas.

**Relier le bot au cadre**

6. Sur la page du cadre, ouvrez **Système**. Dans la partie **📨 Telegram**, collez le code dans le champ **Code du bot** et appuyez sur **Activer**.
7. Le cadre vérifie le code auprès de Telegram et affiche le nom du bot, par exemple **@cadre_mamie_dupont_bot**, avec son lien **t.me/cadre_mamie_dupont_bot**.

**Autoriser la famille**

8. Envoyez ce lien `t.me/…` à chaque personne (SMS, WhatsApp, e-mail…). Faites-le aussi pour vous-même.
9. La personne ouvre le lien et appuie sur **Démarrer**. Le bot lui répond que sa demande est transmise.
10. Dans **Système**, la demande apparaît sous **Demandes en attente**, avec son nom. Si cette personne a un compte sur le cadre, choisissez-le dans la liste : elle pourra ensuite gérer ses photos depuis la page du cadre. Appuyez sur **Accepter**. Le bot la prévient que c'est bon.
    *La demande n'apparaît pas ? Rechargez la page.*

**Envoyer des photos**

- La personne envoie une ou plusieurs photos au bot, comme à n'importe quel contact. Le bot répond « 📷 Merci, c'est sur le cadre ! ».
- Le texte écrit avec la photo devient sa **légende**. Pour la voir sur l'écran, cochez **Afficher la légende** dans **Affichage**.
- Pour garder la qualité d'origine, on peut envoyer la photo « en tant que fichier » (trombone, puis **Fichier**). Les photos d'iPhone (HEIC) sont acceptées.
- Les vidéos et les autocollants ne sont pas affichés.

Une demande dont vous ne voulez pas : **Ignorer** l'efface (la personne pourra redemander), **Bloquer** la met en liste noire (le bot ne lui répond plus, et **Débloquer** sous **Bloqués** annule). Pour retirer quelqu'un, appuyez sur **Retirer** à côté de son nom : ses photos déjà reçues restent sur le cadre. **Désactiver Telegram** arrête la réception en gardant la liste des personnes.

### E-mail (Gmail) : le plus simple pour ceux qui n'ont pas Telegram

Il suffit d'envoyer un e-mail normal, avec les photos en pièce jointe, à l'adresse du cadre. Le cadre relève sa boîte **toutes les 3 minutes**.

**Créer une adresse Gmail pour le cadre (une seule fois, 10 minutes)**

Utilisez une adresse **réservée au cadre** plutôt que la vôtre : le cadre y lit tous les messages qui arrivent.

1. Créez un compte Google sur <https://accounts.google.com/signup>, par exemple `cadre.famille.dupont@gmail.com`. Notez son mot de passe.
2. Connectez-vous avec ce compte, puis ouvrez <https://myaccount.google.com/security>. Activez la **Validation en deux étapes**, avec votre numéro de téléphone. Google l'exige pour l'étape suivante.
3. Ouvrez <https://myaccount.google.com/apppasswords> (ou cherchez « Mots de passe des applications » dans la barre de recherche du compte Google). Tapez un nom, par exemple `Cadre photo`, puis appuyez sur **Créer**.
4. Google affiche un **mot de passe d'application** de 16 lettres, par exemple `abcd efgh ijkl mnop`. Copiez-le : il ne sera plus affiché ensuite. C'est ce mot de passe-là qu'il faut donner au cadre, **pas** celui du compte Google.

**Relier la boîte au cadre**

5. Sur la page du cadre, ouvrez **Système**. Dans la partie **✉️ E-mail**, ouvrez **Configurer une boîte mail pour le cadre**.
6. Tapez l'adresse Gmail du cadre, collez le mot de passe d'application (les espaces ne gênent pas) et laissez **Serveur IMAP** vide.
7. Appuyez sur **Enregistrer et tester**. Le cadre se connecte à la boîte : si Google refuse, un message explique quoi vérifier.

**Choisir qui peut envoyer**

Pas besoin de taper les adresses : demandez simplement à chacun d'envoyer un premier e-mail avec une photo à l'adresse du cadre.

8. Dans **Système**, chaque e-mail avec photos venant d'une adresse inconnue apparaît sous **E-mails avec photos à trier** : nom et adresse de l'expéditeur, objet, nombre de photos et miniatures. Ces photos attendent votre décision et ne passent pas encore sur le cadre.
9. Pour chaque expéditeur :
   - **Autoriser** le met dans la **liste blanche** : ses photos en attente arrivent aussitôt sur le cadre, puis tous ses prochains e-mails aussi. Choisissez avant, si vous voulez, son compte sur le cadre : il pourra gérer ses photos depuis la page du cadre.
   - **Bloquer** le met dans la **liste noire** (publicité, inconnu…) : ses photos en attente sont effacées, et ses prochains e-mails seront ignorés sans plus apparaître.
   - **Effacer** retire la ligne sans décider : s'il réécrit, il réapparaîtra.
10. En cas d'erreur, rien n'est définitif : **Retirer** sort une adresse de la liste blanche, et **Débloquer**, sous **Bloqués**, la sort de la liste noire. Ses prochains e-mails vous seront alors de nouveau proposés.

Les e-mails sans photo d'une adresse inconnue sont ignorés, sans rien proposer. Pour autoriser une adresse à l'avance, utilisez **Ajouter une adresse à la main**. Le cadre garde au plus les 6 dernières photos de chaque inconnu.

**Envoyer des photos**

- Un e-mail normal à l'adresse du cadre, avec une ou plusieurs photos **en pièce jointe**. Les photos collées dans le texte et celles envoyées avec le bouton Partager du téléphone marchent aussi.
- L'**objet** de l'e-mail devient la légende des photos (les « Fwd: », « TR: »… sont retirés). Le texte du message est ignoré.
- Les photos arrivent sur le cadre **en 3 minutes au plus**. Le bouton **Relever maintenant** lance une relève tout de suite.
- Les petites images (logos, signatures) sont ignorées.

> **Autre messagerie que Gmail** : ça marche avec la plupart des adresses (Outlook, Orange, Free, SFR, La Poste, Yahoo, iCloud…). Le cadre trouve tout seul le serveur pour ces messageries ; pour les autres, indiquez le **serveur IMAP** donné par votre fournisseur. Beaucoup demandent aussi un mot de passe d'application.

---

## Au quotidien

- **Mises à jour** : le cadre installe tout seul les nouvelles versions, chaque nuit à 3 h 30 (heure réglable dans **Système → Mises à jour**). Vos photos, comptes, Wi-Fi et réglages sont conservés. Le bouton **Mettre à jour maintenant** installe tout de suite la dernière version.
- **Débrancher le cadre** : vos photos ne risquent rien. Pour plus de sécurité, utilisez quand même **Système**, puis **Éteindre**, et attendez 20 secondes avant de débrancher.
- **Rallumer** : rebranchez simplement l'alimentation.
- **Déménager le cadre ou changer de box** : si le cadre ne trouve plus son Wi-Fi, il ouvre de lui-même le réseau « Cadre-Photo-Setup » au bout d'une minute environ. Les photos continuent de défiler, avec en haut à gauche un encart « Wi-Fi perdu » et son QR code : scannez-le, la page du cadre s'ouvre, connectez-vous avec un compte administrateur et choisissez la nouvelle box. Vous pouvez aussi renseigner le nouveau Wi-Fi dans `cadre.txt` depuis un ordinateur : il est relu à chaque démarrage.
- **Laisser des invités ajouter leurs photos** (fête, vacances) : dans **Affichage**, choisissez le QR code **Invité** puis **Enregistrer**. Un QR code apparaît dans le coin des photos choisi, à la taille choisie (petit, moyen ou grand) : vos invités le scannent (connectés au même Wi-Fi que le cadre) et ajoutent leurs photos sans créer de compte. Après la fête, choisissez **Aucun** : leur accès est coupé. Le QR code **Standard** mène simplement à la page de connexion.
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
| Telegram : « Telegram refuse ce code » | Recopiez le code du bot en entier depuis le message de BotFather. Si vous l'avez régénéré (`/revoke`), collez le nouveau. |
| Telegram : « Ce bot est déjà utilisé par un autre cadre » | Un même bot ne peut servir qu'à un seul cadre : créez un bot par cadre. |
| E-mail : « Gmail refuse la connexion » | Utilisez un **mot de passe d'application** (étape 9), pas le mot de passe du compte Google. Vérifiez que la validation en deux étapes est toujours active. |
| Un e-mail envoyé n'arrive pas sur le cadre | Vérifiez que l'adresse de l'expéditeur est dans la liste (sinon elle apparaît sous « E-mails avec photos à trier », ou sous « Bloqués » si elle a été bloquée), et que l'e-mail n'est pas parti dans les spams de la boîte du cadre. |
| Une photo n'apparaît pas | Le format n'est peut-être pas reconnu : un message s'affiche alors sous la barre d'envoi. Les photos que le cadre n'arrive pas à afficher sont listées dans **Système**. |

> **Réinitialisation complète** (photos comprises) : même manipulation que pour le mot de passe oublié, mais écrivez le mot `photos` dans le fichier `reset`.

Toujours bloqué ? Activez l'accès de dépannage en ajoutant `SSH=oui` et `SSH_MOT_DE_PASSE=...` dans `cadre.txt`, puis ouvrez une *issue* sur le dépôt GitHub en décrivant ce que vous voyez à l'écran.
