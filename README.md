# Reels automatiques pour ta Page Facebook

Chaque exécution d'`auto_reel.py` enchaîne 4 étapes :

1. **Écriture** : une IA écrit l'histoire (hook, texte de la voix off, mots-clés visuels, description et hashtags). Elle évite les sujets déjà traités grâce à `historique.json`.
2. **Visuels** : des vidéos libres de droits sont téléchargées sur Pixabay, verticales en priorité (des photos si aucune vidéo ne convient).
3. **Montage** : voix off IA, sous-titres animés mot par mot, hook à l'écran, musique.
4. **Publication** en Reel sur ta Page, via l'API officielle de Meta.

Chaque reel est rangé dans `sorties/<date>_<titre>/`, avec la vidéo, le texte et les visuels.

---

## 1. Installation (une seule fois)

```
winget install ffmpeg          (Mac : brew install ffmpeg)
pip install -r requirements.txt
```

La police Montserrat est déjà incluse dans `fonts/`.

## 2. Les clés

Copie `config.exemple.json` en `config.json`, puis remplis la partie `"cles"` :

| Clé | Où la trouver | Coût |
|---|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com → API Keys | quelques centimes par histoire |
| `PIXABAY_API_KEY` | connecte-toi sur pixabay.com, puis va sur pixabay.com/api/docs : ta clé est affichée dans la section « Parameters » | gratuit |
| `FB_PAGE_ID` + `FB_PAGE_TOKEN` | voir étape 3 | gratuit |

Tu préfères OpenAI ? Mets `"fournisseur": "openai"` et remplis `OPENAI_API_KEY`.

## 3. Token Facebook (10 min, une seule fois)

1. Va sur **developers.facebook.com**, clique sur « Créer une app », choisis le type **Entreprise**, puis ajoute le produit **Facebook Login for Business**.
2. Ouvre l'**Explorateur de l'API Graph** et sélectionne ton app.
3. Ajoute les permissions `pages_show_list`, `pages_read_engagement` et `pages_manage_posts`, puis clique sur « Generate Access Token ».
4. Lance `python obtenir_token.py` et colle l'App ID, l'App Secret et ce token. Le script choisit ta Page et écrit dans `config.json` un token de Page **qui n'expire pas**.

Tant que tu publies seulement sur ta propre Page avec ton compte admin, l'app peut rester en mode développement : aucune validation de Meta n'est nécessaire.

## 4. Tester, puis publier

```
python auto_reel.py --sans-publier     # génère le reel sans le publier : regarde-le d'abord
python auto_reel.py                    # génère et publie
python auto_reel.py --nb 3             # 3 reels d'affilée
```

## 5. Automatiser (1 reel par jour)

### Option recommandée : GitHub Actions (rien à laisser allumé)

Le fichier `.github/workflows/reel-quotidien.yml` lance le pipeline chaque jour à 18h30, heure de Paris (19h30 en été), directement sur les serveurs de GitHub.

1. Sur GitHub, va dans **Settings → Secrets and variables → Actions → New repository secret** et crée ces secrets :
   - `ANTHROPIC_API_KEY` (ou `OPENAI_API_KEY`)
   - `PIXABAY_API_KEY`
   - `FB_PAGE_ID`
   - `FB_PAGE_TOKEN` (récupère les deux valeurs Facebook dans ton `config.json` local, après `obtenir_token.py`)
2. Pour un **premier test**, ouvre l'onglet **Actions**, puis « Reel quotidien » → **Run workflow**, et coche « Générer sans publier ». Une fois le run fini, télécharge la vidéo depuis la section **Artifacts** du run.
3. Si le test est bon, il n'y a plus rien à faire : la publication tourne toute seule chaque jour.

À savoir :

- Les réglages (thème, voix, musique…) sont lus dans **`config.exemple.json`**. Modifie ce fichier sur GitHub pour les changer. Les clés, elles, restent dans les Secrets.
- Pour changer l'heure ou publier plusieurs fois par jour, modifie les lignes `cron` du workflow. Elles sont en heure UTC.
- `historique.json` est mis à jour par le bot après chaque reel, pour que l'IA ne se répète pas.
- Ça ne coûte rien : un run prend environ 5 minutes. C'est gratuit sur un dépôt public, et sur un dépôt privé ça reste dans les 2 000 minutes gratuites par mois.
- GitHub peut décaler un run planifié de quelques minutes.

### Sur ton PC ou un VPS

**Windows** (le PC doit être allumé à l'heure choisie) :
```
schtasks /create /sc daily /st 18:30 /tn ReelAuto /tr "python C:\chemin\reel_auto\auto_reel.py"
```

**VPS Linux** (tourne 24h/24) : lance `crontab -e` et ajoute
```
30 18 * * * cd /home/toi/reel_auto && /usr/bin/python3 auto_reel.py >> log.txt 2>&1
```

Pour plusieurs reels par jour, ajoute plusieurs horaires. Meta limite l'API à 30 reels par 24 h.

## Réglages (config.json)

- `theme` / `ton` : la ligne éditoriale. C'est le réglage le plus important.
- `montage.voix` : `fr-FR-HenriNeural`, `fr-FR-DeniseNeural`, `fr-FR-RemyMultilingualNeural`…
- `montage.musique` : chemin d'un mp3 libre de droits placé dans le dossier (par exemple `musique.mp3`).
- `montage.duree_plan` : secondes par plan. Plus c'est court, plus le reel est dynamique.
- `mention` : texte ajouté à la fin de chaque description.
- `banque_images` : `pixabay` (par défaut) ou `pexels` si tu as déjà une ancienne clé Pexels.

## Monter à la main (sans IA ni publication)

```
python montage.py --texte exemple_histoire.txt --medias mes_images --sortie reel.mp4
```

## Bonnes pratiques

- **Relis les premiers reels** avec `--sans-publier`. L'IA peut se tromper sur des faits réels.
- **Signale l'IA** : Meta demande d'indiquer les contenus réalistes générés par IA. La `mention` en fin de description sert à ça.
- **Varie** les thèmes et les voix de temps en temps. Les pages 100 % identiques plafonnent vite.

---

## Mode « série animée IA » (format fruit drama) — activé par défaut

Avec `"format": "drama"` dans `config.exemple.json`, chaque run produit **un épisode** d'une mini-série animée :

1. Claude invente la série (personnages, arc en 7 épisodes) et écrit chaque épisode : scènes, dialogues, suspense, cliffhanger.
2. **fal.ai** génère les personnages (une image de référence chacun, gardée dans `personnages/`), puis l'image de chaque scène avec **Nano Banana**, et l'anime en vidéo avec **Kling**.
3. Chaque personnage a sa propre voix, plus un narrateur. Viennent ensuite les sous-titres et le montage.
4. Publication en Reel. L'état de la série est gardé dans `serie.json`.

**Clé en plus :** `FAL_KEY`. Crée ton compte sur fal.ai, ajoute du crédit, puis va dans Dashboard → **API Keys**. Ajoute la clé dans les secrets GitHub.

**Coût :** environ 3 à 4 $ par épisode, soit à peu près 25 $ pour une semaine (7 épisodes).

**Réglages** dans la section `"drama"` :
- `idee` : le point de départ de la série
- `nb_episodes` : 7 par défaut
- `nb_scenes` : 8 par défaut
- `modele_video` : le modèle d'animation
- `nouvelle_serie_auto` : `true` pour enchaîner automatiquement une nouvelle série

Un run `--sans-publier` compte l'épisode : si la vidéo te plaît, publie-la à la main. Le mode `--pilote` (3 scènes) ne compte pas. `max_scenes_10s` limite le nombre de clips de 10 s, qui coûtent le double. Pour repartir de zéro avec une nouvelle série, supprime `serie.json` et le dossier `personnages/`.

Pour revenir au format « histoires vraies avec images Pixabay », mets `"format": "histoire"`.
